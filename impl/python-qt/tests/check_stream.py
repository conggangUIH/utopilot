"""流式管线离屏自检（v3.47 / FL-14 / FL-15 / FL-44 / MP-26 / MP-27）。

只测「不依赖网络也能确定对错」的部分——用假的 `llm.chat_stream` 喂事件，
把并发、预算、终态这些最容易悄悄出错的地方钉死：

1. 对冲：慢模型先发、快模型后发 → 只上屏快模型的内容，慢模型一个字都不许漏出来；
2. 预算：全失败时启动次数不超过 `1 + retryMax`，且只报一次错；
3. 停止：等待期按停止 → 只发一次 aborted，不发 succeeded；
4. 上下文裁剪：轮次与字数两个上限同时生效；
5. 路由：实测优先于探测；首选实测明显偏慢时降级，`manual` 与关开关时不降级。

跑法：`.venv/Scripts/python.exe tests/check_stream.py`（不需要 API Key，不联网）
"""
import os
import sys
import tempfile
import threading
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
# 必须在 import app 之前：config 在 import 期就把数据目录定下来了，
# 不隔离会读到（并可能写脏）用户真实的 llm_models.json / settings.json。
os.environ.setdefault("UTOPILOT_DATA_DIR", tempfile.mkdtemp(prefix="utopilot-chk-"))

from PyQt5.QtCore import QCoreApplication  # noqa: E402

from app import config, llm, router, store  # noqa: E402
from app.core import ai as ai_core  # noqa: E402

FAILS = []
OKS = []


def check(name, cond, detail=""):
    if cond:
        OKS.append(name)
        print(f"  ✓ {name}")
    else:
        FAILS.append(f"{name} {detail}".strip())
        print(f"  ✗ {name}  {detail}")


# ---------------------------------------------------------------- 假流
def streamer(script):
    """按 `script[model]` 造一条假 SSE 流。字段：ttft(秒) / text / error / step_delay。"""

    def chat_stream(provider, model_name, messages, stop=None, holder=None, first_timeout=20):
        stop = stop or (lambda: False)
        sp = script.get(model_name) or {}
        if sp.get("error"):
            yield {"type": "error", "code": sp["error"], "reason": "fake-" + sp["error"],
                   "status": sp.get("status", 500)}
            return
        t0 = time.perf_counter()
        wait_until = t0 + float(sp.get("ttft", 0.05))
        while time.perf_counter() < wait_until:
            if stop():
                yield {"type": "stopped", "text": ""}
                return
            time.sleep(0.01)
        if stop():
            yield {"type": "stopped", "text": ""}
            return
        ttft = int((time.perf_counter() - t0) * 1000)
        yield {"type": "first", "ms": ttft}
        full = ""
        for ch in sp.get("text", "答案"):
            if stop():
                yield {"type": "stopped", "text": full}
                return
            full += ch
            yield {"type": "delta", "text": ch}
            time.sleep(float(sp.get("step_delay", 0.002)))
        yield {"type": "done", "text": full, "ttft_ms": ttft,
               "total_ms": int((time.perf_counter() - t0) * 1000)}

    return chat_stream


def setup_models(rows, default_name=None, settings=None):
    """写一套临时模型 / 设置，返回 (provider, models)。"""
    store.upsert_provider({"name": "fake", "base_url": "https://fake.local/v1", "api_key": "k"})
    pid = store.get_providers()[0]["id"]
    models = []
    for i, r in enumerate(rows):
        m = {
            "id": f"{pid}:{r['model_name']}",
            "provider_id": pid,
            "model_name": r["model_name"],
            "ok": r.get("ok", True),
            "ttft_ms": r.get("ttft_ms"),
            "live_ttft_ms": r.get("live_ttft_ms"),
            "live_n": r.get("live_n", 0),
            "is_default": r["model_name"] == default_name,
            "streaming": True,
            "vision": False,
        }
        models.append(m)
    store.save_models(models)
    s = {"routing.mode": "auto", "routing.retryMax": 3, "routing.hedgeMs": 300,
         "routing.demoteSlowDefault": True, "firstTokenTimeout": 20}
    s.update(settings or {})
    store.save_settings(s)
    return store.get_providers()[0], models


class Collect:
    """把 worker 的信号收集成计数器，同时校验「终态只发一次」。"""

    def __init__(self, worker):
        self.phases, self.deltas, self.terminal = [], [], []
        self.meta = None
        worker.phase.connect(lambda k, i: self.phases.append((k, i)))
        worker.delta.connect(lambda t: self.deltas.append(t))
        worker.succeeded.connect(lambda t, m: self.terminal.append(("ok", t)))
        worker.failed.connect(lambda e: self.terminal.append(("failed", e)))
        worker.aborted.connect(lambda t, m: self.terminal.append(("aborted", t)))

    @property
    def text(self):
        return "".join(self.deltas)


# ---------------------------------------------------------------- 用例
def test_hedge():
    print("\n[对冲 FL-14]")
    setup_models([{"model_name": "slow-model", "ttft_ms": 100},      # 探测看着最快
                  {"model_name": "fast-model", "ttft_ms": 900}],
                 default_name="slow-model")
    llm.chat_stream = streamer({
        "slow-model": {"ttft": 3.0, "text": "慢模型的字"},
        "fast-model": {"ttft": 0.05, "text": "快模型答案"},
    })
    w = ai_core.StreamWorker([{"role": "user", "content": "hi"}])
    c = Collect(w)
    t0 = time.perf_counter()
    w.run()                                   # 直接跑（不起线程）：确定、无事件循环依赖
    cost = time.perf_counter() - t0

    check("胜者是快模型", c.terminal and c.terminal[0][0] == "ok"
          and c.terminal[0][1] == "快模型答案", f"terminal={c.terminal[:1]}")
    check("慢模型的字没漏到界面", "慢模型的字" not in c.text, f"deltas={c.text!r}")
    check("对冲确实启动了第二个候选", any(k == "hedging" for k, _ in c.phases),
          f"phases={[k for k, _ in c.phases]}")
    check("胜出耗时远小于慢模型首字（3s）", cost < 2.0, f"{cost:.2f}s")
    check("终态只发一次", len(c.terminal) == 1, f"{len(c.terminal)} 次")


def test_budget():
    print("\n[预算与失败 FL-31]")
    setup_models([{"model_name": f"bad{i}"} for i in range(6)],
                 default_name="bad0", settings={"routing.hedgeMs": 0})
    llm.chat_stream = streamer({f"bad{i}": {"error": "model_busy"} for i in range(6)})
    w = ai_core.StreamWorker([{"role": "user", "content": "hi"}])
    c = Collect(w)
    w.run()
    launched = sum(1 for k, _ in c.phases if k == "waiting")
    check("启动次数 ≤ 1+retryMax", launched <= 4, f"launched={launched}")
    check("全失败报一次错", len(c.terminal) == 1 and c.terminal[0][0] == "failed",
          f"terminal={[t[0] for t in c.terminal]}")
    check("错误里带上了已尝试的模型", "已尝试" in ((c.terminal[0][1] or {}).get("detail") or ""),
          f"detail={(c.terminal[0][1] or {}).get('detail')!r}")


def test_stop():
    print("\n[停止 FL-21]")
    setup_models([{"model_name": "hang-model"}], default_name="hang-model",
                 settings={"routing.hedgeMs": 0})
    llm.chat_stream = streamer({"hang-model": {"ttft": 5.0, "text": "不该出现"}})
    w = ai_core.StreamWorker([{"role": "user", "content": "hi"}])
    c = Collect(w)
    threading.Timer(0.3, w.stop).start()
    t0 = time.perf_counter()
    w.run()
    cost = time.perf_counter() - t0
    check("停止后 1s 内收尾（不等 5s 超时）", cost < 1.2, f"{cost:.2f}s")
    check("只发一次 aborted", len(c.terminal) == 1 and c.terminal[0][0] == "aborted",
          f"terminal={[t[0] for t in c.terminal]}")
    check("停止不上屏内容", c.text == "", f"{c.text!r}")


def test_winner_dies():
    """胜者在首字后异常中断：必须收尾，不能卡在「已有胜者」等一个不会来的事件。

    真实链路里 chat_stream 会把「有内容的中断」降级成 done(truncated)（FL-12），
    所以这条是防御性的——但主循环的结构一旦写回「无脑 continue」，这里就会挂死，
    用一个假流把它钉住。
    """
    print("\n[胜者中断]")

    def dying(provider, model_name, messages, stop=None, holder=None, first_timeout=20):
        yield {"type": "first", "ms": 10}
        yield {"type": "delta", "text": "半截"}
        yield {"type": "error", "code": "network", "reason": "断流", "status": None}

    setup_models([{"model_name": "die-model"}], default_name="die-model",
                 settings={"routing.hedgeMs": 0})
    llm.chat_stream = dying
    w = ai_core.StreamWorker([{"role": "user", "content": "hi"}])
    c = Collect(w)
    t0 = time.perf_counter()
    w.run()
    cost = time.perf_counter() - t0
    check("不会挂死", cost < 3, f"{cost:.2f}s")
    check("中断只报一次终态", len(c.terminal) == 1, f"terminal={[t[0] for t in c.terminal]}")


def test_trim():
    print("\n[上下文裁剪 FL-44]")
    rounds = [{"question": "问" * 100, "answer_md": "答" * 4900} for _ in range(6)]
    kept = llm.trim_history(rounds, 6, 12000)
    total = sum(len(r["question"]) + len(r["answer_md"]) for r in kept)
    check("总字数不超过上限", total <= 12000, f"total={total}")
    check("保留的是最近的轮次", len(kept) == 2 and kept[-1] is rounds[-1],
          f"kept={len(kept)}")
    check("轮次不足上限时不裁剪", len(llm.trim_history(rounds[:2], 6, 12000)) == 2)
    check("空历史不炸", llm.trim_history(None, 6, 12000) == [])


def test_router():
    print("\n[路由 MP-26 / MP-27]")
    # 首选「慢」实测 13s，另一个实测 0.5s → 应降级
    setup_models([{"model_name": "slow", "ttft_ms": 800, "live_ttft_ms": 13000, "live_n": 3},
                  {"model_name": "fast", "ttft_ms": 2000, "live_ttft_ms": 500, "live_n": 2}],
                 default_name="slow")
    pl = router.plan()
    check("实测优先：首选偏慢时降级", pl["picked"] == "fast" and pl["reason"] == "default_slow",
          f"picked={pl['picked']} reason={pl['reason']}")
    check("降级信息可追溯", pl["demoted"] == "slow", f"demoted={pl['demoted']}")

    store.save_settings({"routing.demoteSlowDefault": False})
    pl = router.plan()
    check("关掉开关则尊重首选", pl["picked"] == "slow" and pl["reason"] == "default",
          f"picked={pl['picked']}")

    store.save_settings({"routing.demoteSlowDefault": True, "routing.mode": "manual"})
    pl = router.plan()
    check("manual 模式不降级", pl["picked"] == "slow", f"picked={pl['picked']}")

    # 没有实测值 → 用探测值排序（不能拿探测值判「偏慢」）
    setup_models([{"model_name": "slow", "ttft_ms": 800},
                  {"model_name": "fast", "ttft_ms": 2000}], default_name="slow")
    pl = router.plan()
    check("无实测时不降级（只信实测）", pl["picked"] == "slow", f"picked={pl['picked']}")
    check("无实测时按探测值排候选", [c["model_name"] for c in pl["candidates"]][:2]
          == ["slow", "fast"], f"{[c['model_name'] for c in pl['candidates']]}")

    # 实测写回：EMA 与 probe 不互相覆盖
    setup_models([{"model_name": "m1", "ttft_ms": 1000}], default_name="m1")
    mid = store.get_models()[0]["id"]
    store.record_model_ttft(mid, 10000)
    store.record_model_ttft(mid, 20000)
    m = store.get_models()[0]
    check("实测首字按 EMA 累积", m["live_n"] == 2 and 10000 < m["live_ttft_ms"] < 20000,
          f"live={m.get('live_ttft_ms')} n={m.get('live_n')}")
    check("实测不覆盖探测值", m["ttft_ms"] == 1000, f"ttft={m.get('ttft_ms')}")


def main():
    QCoreApplication.instance() or QCoreApplication([])
    print("uTopilot 流式管线自检（离线，不需要 API Key）")
    test_hedge()
    test_budget()
    test_stop()
    test_winner_dies()
    test_trim()
    test_router()
    print(f"\n通过 {len(OKS)} 项，失败 {len(FAILS)} 项")
    for f in FAILS:
        print("  ✗ " + f)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
