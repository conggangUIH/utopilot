"""模型路由：按延迟择优，把一个有序候选队列交给 worker（PRD 6.3 / 6.4）。

原则：
- 同一 Provider 内换模型优先，跨 Provider 兜底（MP-30/31）；
- 用户设了首选模型且可用时先用它（MP-21），但它**实测明显偏慢**时降级（MP-27）；
- 没有任何数据时不报错，退回「默认 → 第一个」（MP-22）。

v3.47 的关键变化：排序不再只信探测值。探测用 `max_tokens:1` + `hi`，量的是
「空载首字」；真实提问带长 system + 历史 + 结构化输出要求，实测能差一个数量级
（本机：探测 0.17~2.35s，实测 13~17s，而同一个网关里另一个模型实测 0.3s）。
拿探测值排序，等于用「空车油耗」给满载卡车排队——所以有实测值就优先用实测值。
"""
from . import config, store


def _enabled_providers():
    return {p["id"]: p for p in store.get_providers() if p.get("enabled", True)}


def _usable(m):
    return m.get("ok") is True


def live_ttft(m):
    """实测首字（FL-15）；没有样本返回 None（不是 0，也别当无穷）。"""
    v = m.get("live_ttft_ms")
    return v if isinstance(v, int) and v > 0 else None


def effective_ttft(m):
    """有效延迟（MP-26）：实测优先 → 探测 → 无穷（排最后）。"""
    live = live_ttft(m)
    if live is not None:
        return live
    probe = m.get("ttft_ms")
    if isinstance(probe, int) and probe > 0:
        return probe
    return 10 ** 9


def _ttft(m):
    return effective_ttft(m)


def slow_default(default, good, settings=None):
    """首选模型是否该本轮降级（MP-27）。

    三条同时满足才降级，避免「一次抖动就把用户的选择踢掉」：
    ① 首选与最优候选**都有实测值**（只凭探测值不做这个决定）；
    ② 首选实测 > `LIVE_TTFT_SLOW_MS`（6s，用户能明确感觉到慢）；
    ③ 首选实测 > 最优候选实测 × 2（差距不是噪声）。
    `manual` 模式与关闭开关时一律不降级。
    """
    s = settings or store.get_settings()
    if not s.get("routing.demoteSlowDefault", True):
        return False
    if (s.get("routing.mode") or "auto") == "manual":
        return False
    mine = live_ttft(default)
    if mine is None or mine <= config.LIVE_TTFT_SLOW_MS:
        return False
    best = min((live_ttft(m) for m in good
                if m is not default and live_ttft(m) is not None), default=None)
    if best is None:
        return False
    return mine > best * config.LIVE_TTFT_SLOW_RATIO


def _item(provider, model, reason=""):
    return {
        "provider": provider,
        "provider_id": provider["id"],
        "provider_name": provider.get("name", ""),
        "model_name": model["model_name"],
        "model_id": model.get("id"),
        "ttft_ms": model.get("ttft_ms"),
        "live_ttft_ms": model.get("live_ttft_ms"),
        "context_window": model.get("context_window"),
        "vision": model.get("vision", False),
        "reason": reason,
    }


def plan(provider_id=None, mode=None):
    """生成一次提问的路由计划。

    返回 {mode, picked, reason, candidates, total, demoted}：
    - `candidates` 为有序候选，worker 按序尝试（v3.47 起支持对冲：可能并行启动前几个）；
    - `picked` 为第一个候选的模型名（用于「正在选择模型」时的预期展示）；
    - `reason` 取 `default` / `default_slow` / `live_ttft` / `probe_ttft` / `no_model`。
    """
    settings = store.get_settings()
    mode = mode or settings.get("routing.mode", "auto")
    provs = _enabled_providers()
    models = [m for m in store.get_models() if m.get("provider_id") in provs]
    empty = {"mode": mode, "picked": None, "reason": "no_model", "candidates": [],
             "total": 0, "demoted": None}
    if not models:
        return empty

    default = next((m for m in models if m.get("is_default")), None)
    primary_id = provider_id or (default or {}).get("provider_id")

    def group(pid):
        rows = [m for m in models if m.get("provider_id") == pid]
        good = sorted([m for m in rows if _usable(m)], key=lambda m: (_ttft(m), m["model_name"]))
        bad = [m for m in rows if not _usable(m)]
        d = next((m for m in good if m.get("is_default")), None)
        demoted = None
        if d:
            if slow_default(d, good, settings):     # v3.47：慢了就让位，但仍留在候选里
                good = [m for m in good if m is not d] + [d]
                demoted = d["model_name"]
            else:                                   # 首选模型排在本组首位
                good = [d] + [m for m in good if m is not d]
        return ([_item(provs[pid], m, _reason_of(m, d, demoted)) for m in good],
                [_item(provs[pid], m, "fallback") for m in bad],
                demoted)

    cands, reason, demoted_any = [], "lowest_ttft", None
    if primary_id in provs:
        good, bad, demoted_any = group(primary_id)
        cands.extend(good)
        if good:
            reason = good[0]["reason"]
        if demoted_any:
            # 本轮「为什么不是首选」比「为什么是它」更值得记（MP-27）
            reason = "default_slow"
        cands.extend(bad)                       # 无探测数据的模型也留作兜底
    if mode != "manual":                        # 手动模式不跨 Provider（MP-25）
        for pid in provs:
            if pid == primary_id:
                continue
            good, bad, _d = group(pid)
            cands.extend(good)
            cands.extend(bad)

    if not cands:
        return empty

    # 去重（同 provider + model）
    seen, uniq = set(), []
    for c in cands:
        k = (c["provider_id"], c["model_name"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(c)

    return {
        "mode": mode,
        "picked": uniq[0]["model_name"],
        "reason": reason,
        "candidates": uniq,
        "total": len(uniq),
        "demoted": demoted_any,
    }


def _reason_of(model, default, demoted):
    """单个候选的入选理由，同时作为本轮 `route.reason` 的来源（MP-26）。"""
    name = model["model_name"]
    if demoted and name == demoted:
        return "default_slow"
    if default is not None and model is default:
        return "default"
    return "live_ttft" if live_ttft(model) is not None else "probe_ttft"


def has_usable_model():
    """是否至少有一个「已探测可用」或「有默认但未探测」的模型（FL-2 用）。"""
    models = store.get_models()
    if not models:
        return False
    provs = _enabled_providers()
    alive = [m for m in models if m.get("provider_id") in provs]
    return bool(alive)


def has_usable_key():
    """是否至少有一个启用中的 Provider 已配置密钥（FL-43 拦截用，MP-7 已解析来源）。"""
    return any(p.get("api_key") for p in _enabled_providers().values())


def route_record(pl, used_model, attempt):
    """写入轮次的 route 字段（MP-23 / 14.2）。

    `attempts` 是**启动次数**（v3.47 起对冲也计入），不要读成「失败了几次」：
    首字偏慢触发一次对冲、胜者一次成功，这里就是 2。`demoted` 记下本轮被让位的
    首选模型名（MP-27），排查「为什么用的不是默认模型」时直接看它。
    """
    return {
        "mode": pl.get("mode", "auto"),
        "picked": used_model,
        "reason": pl.get("reason", ""),
        "attempts": attempt,
        "candidates": pl.get("total", 0),
        "demoted": pl.get("demoted"),
    }
