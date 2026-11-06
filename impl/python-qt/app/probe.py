"""模型探测：一次拉列表 + 并发测首字延迟（PRD 6.2 MP-10 ~ MP-19）。

全程后台线程，UI 不冻结；结果写回 llm_models.json 并保留原默认模型。
"""
import time

from PyQt5.QtCore import QThread, pyqtSignal

from . import config, errors, llm, store

_MAX_WORKERS = 8


def save_results(provider_id, results):
    """把探测结果并入存储，保留 is_default（MP-18）。"""
    old = {m.get("id"): m for m in store.get_models()}
    rows = []
    for r in results:
        mid = f"{provider_id}:{r['model_name']}"
        prev = old.get(mid) or {}
        rows.append({
            "id": mid,
            "provider_id": provider_id,
            "model_name": r["model_name"],
            "context_window": r.get("context_window"),
            "vision": r.get("vision", False),
            "streaming": True,
            "function_call": False,
            "is_default": bool(prev.get("is_default")),
            "ok": bool(r.get("ok")),
            "ttft_ms": r.get("ttft_ms"),
            "total_ms": r.get("total_ms"),
            "error": r.get("error") or None,
            "probed_at": int(time.time() * 1000),
            # 实测首字（FL-15 / MP-26）原样保留：探测改的是「空载能力」，
            # 实测记的是「干活表现」，重新探测不该把真实水位抹成空。
            "live_ttft_ms": prev.get("live_ttft_ms"),
            "live_n": prev.get("live_n") or 0,
            "live_at": prev.get("live_at"),
        })
    rows.sort(key=lambda m: (not m["ok"], m["ttft_ms"] if m["ttft_ms"] else 10 ** 9, m["model_name"]))

    # 默认模型：原来有则保持；否则取延迟最低的可用模型
    if not any(m["is_default"] for m in rows):
        first_ok = next((m for m in rows if m["ok"]), None)
        if first_ok:
            first_ok["is_default"] = True

    store.replace_models_of(provider_id, rows)
    return rows


class ProbeWorker(QThread):
    """探测一个 Provider 的全部对话模型。"""

    progress = pyqtSignal(int, int, str)   # done, total, current_model
    one = pyqtSignal(dict)                 # 单个模型完成
    finished_ok = pyqtSignal(dict)         # {provider_id, models, ok, total, ms}
    failed = pyqtSignal(dict)              # 错误描述 dict
    canceled = pyqtSignal(dict)

    def __init__(self, provider, concurrency=4, timeout=15, only_models=None, parent=None):
        super().__init__(parent)
        self.provider = provider
        self.concurrency = max(1, min(_MAX_WORKERS, int(concurrency or 4)))
        self.timeout = max(3, int(timeout or 15))
        self.only_models = only_models
        self._cancel = False

    def cancel(self):
        self._cancel = True

    # ---------- 失败上报 ----------
    def _fail(self, code, **kw):
        """统一附带 Provider 定位与来源（MP-20 / W6-R17 / W6-R18）。"""
        kw.setdefault("provider", self.provider.get("name", ""))
        kw.setdefault("provider_id", self.provider.get("id", ""))
        self.failed.emit(errors.describe(code, origin="probe", **kw))

    @staticmethod
    def classify(exc):
        """把 GET /models 的失败归类（MP-20）。

        只有「配置类」才复用既有 code，因为它们的文案与「去配置」动作对探测同样成立；
        其余原因（网络、5xx、429…）一律归 probe_failed —— 那些文案描述的是「已切模型」，
        在探测语境下并不成立。
        """
        status = getattr(exc, "status", None)
        code = errors.http_code(status) if status else ""
        return code if code in errors.get_config_http_codes() else "probe_failed"

    # ---------- 主流程 ----------
    def run(self):
        try:
            self._run()
        except Exception as e:
            import traceback
            self._fail("probe_failed", reason=str(e)[:160],
                       detail=traceback.format_exc()[-800:])

    def _run(self):
        from concurrent.futures import ThreadPoolExecutor, as_completed

        t0 = time.perf_counter()
        try:
            listing = llm.list_models(self.provider, timeout=self.timeout + 5)
        except Exception as e:
            self._fail(self.classify(e), reason=str(e)[:160],
                       status=getattr(e, "status", None), detail=str(e))
            return

        names = [m["model_name"] for m in listing if llm.is_chat_model(m["model_name"])]
        if self.only_models:
            names = [n for n in names if n in set(self.only_models)]
        if not names:
            self._fail("probe_failed", reason="该服务商没有可用的对话模型")
            return

        ctx = {m["model_name"]: m.get("context_length") for m in listing}
        total = len(names)
        done, results = 0, []
        self.progress.emit(0, total, "")

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            futures = {pool.submit(self._probe, n, ctx.get(n)): n for n in names}
            for fut in as_completed(futures):
                if self._cancel:
                    for f in futures:
                        f.cancel()
                    break
                try:
                    row = fut.result()
                except Exception as e:                     # 单模型异常不影响整体
                    row = {"model_name": futures[fut], "ok": False, "ttft_ms": None,
                           "total_ms": None, "error": str(e)[:120], "vision": False,
                           "context_window": ctx.get(futures[fut])}
                results.append(row)
                done += 1
                self.one.emit(row)
                self.progress.emit(done, total, row["model_name"])

        if self._cancel:
            self.progress.emit(done, total, "")
            self.canceled.emit({"done": done, "total": total})
            if results:
                save_results(self.provider["id"], results)
            return

        rows = save_results(self.provider["id"], results)
        self.finished_ok.emit({
            "provider_id": self.provider["id"],
            "models": rows,
            "ok": sum(1 for r in results if r.get("ok")),
            "total": total,
            "ms": int((time.perf_counter() - t0) * 1000),
        })

    # ---------- 单模型 ----------
    def _probe(self, name, context_window):
        r = llm.probe_chat(self.provider, name, timeout=self.timeout)
        return {
            "model_name": name,
            "context_window": context_window,
            "vision": llm.guess_vision(name),
            "context_length": context_window,
            **r,
        }


def probe_sync(provider, concurrency=None, timeout=None):
    """同步探测（启动引导用，无界面进度）。"""
    s = store.get_settings()
    w = ProbeWorker(provider,
                    concurrency=concurrency or s.get("probe.concurrency", config.PROBE_CONCURRENCY),
                    timeout=timeout or s.get("probe.timeout", config.PROBE_TIMEOUT))
    out = {}
    w.finished_ok.connect(lambda d: out.update(d))
    w.failed.connect(lambda d: out.update({"error": d}))
    w.run()
    return out
