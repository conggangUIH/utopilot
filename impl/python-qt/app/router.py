"""模型路由：按探测延迟择优，把一个有序候选队列交给 worker（PRD 6.3 / 6.4）。

原则：
- 同一 Provider 内换模型优先，跨 Provider 兜底（MP-30/31）；
- 用户设了首选模型且可用时先用它（MP-21）；
- 没有任何探测数据时不报错，退回「默认 → 第一个」（MP-22）。
"""
from . import store


def _enabled_providers():
    return {p["id"]: p for p in store.get_providers() if p.get("enabled", True)}


def _usable(m):
    return m.get("ok") is True


def _ttft(m):
    v = m.get("ttft_ms")
    return v if isinstance(v, int) and v > 0 else 10 ** 9


def _item(provider, model, reason=""):
    return {
        "provider": provider,
        "provider_id": provider["id"],
        "provider_name": provider.get("name", ""),
        "model_name": model["model_name"],
        "model_id": model.get("id"),
        "ttft_ms": model.get("ttft_ms"),
        "context_window": model.get("context_window"),
        "vision": model.get("vision", False),
        "reason": reason,
    }


def plan(provider_id=None, mode=None):
    """生成一次提问的路由计划。

    返回 {mode, picked, reason, candidates, total}：
    - `candidates` 为有序候选，worker 按序尝试，失败换下一个；
    - `picked` 为第一个候选的模型名（用于「正在选择模型」时的预期展示）。
    """
    settings = store.get_settings()
    mode = mode or settings.get("routing.mode", "auto")
    provs = _enabled_providers()
    models = [m for m in store.get_models() if m.get("provider_id") in provs]
    empty = {"mode": mode, "picked": None, "reason": "no_model", "candidates": [], "total": 0}
    if not models:
        return empty

    default = next((m for m in models if m.get("is_default")), None)
    primary_id = provider_id or (default or {}).get("provider_id")

    def group(pid):
        rows = [m for m in models if m.get("provider_id") == pid]
        good = sorted([m for m in rows if _usable(m)], key=lambda m: (_ttft(m), m["model_name"]))
        d = next((m for m in good if m.get("is_default")), None)
        if d:                                   # 首选模型排在本组首位
            good = [d] + [m for m in good if m is not d]
        bad = [m for m in rows if not _usable(m)]
        return ([_item(provs[pid], m, "default" if m is d else "lowest_ttft") for m in good],
                [_item(provs[pid], m, "fallback") for m in bad])

    cands, reason = [], "lowest_ttft"
    if primary_id in provs:
        good, bad = group(primary_id)
        cands.extend(good)
        if good:
            reason = good[0]["reason"]
        cands.extend(bad)                       # 无探测数据的模型也留作兜底
    if mode != "manual":                        # 手动模式不跨 Provider（MP-25）
        for pid in provs:
            if pid == primary_id:
                continue
            good, bad = group(pid)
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
    }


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
    """写入轮次的 route 字段（MP-23 / 14.2）。"""
    return {
        "mode": pl.get("mode", "auto"),
        "picked": used_model,
        "reason": pl.get("reason", ""),
        "attempts": attempt,
        "candidates": pl.get("total", 0),
    }
