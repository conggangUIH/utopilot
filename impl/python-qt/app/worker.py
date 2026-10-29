"""会话工作线程：路由 → 请求 → 失败换模型（最多 3 次）→ 完成/停止。

UI 只消费信号，不关心线程内部；所有「阶段」都通过 phase 信号上报，
阶段条文案由 PRD 3.5.2 状态机决定。
"""
from PyQt5.QtCore import QThread, pyqtSignal

from . import config, errors, llm, router, store


class ChatWorker(QThread):
    phase = pyqtSignal(str, dict)      # routing / waiting / streaming / retrying
    delta = pyqtSignal(str)            # 增量文本
    reset = pyqtSignal(str)            # 换模型重试：清空该轮已渲染内容
    succeeded = pyqtSignal(str, dict)  # 全文 + 元信息（不要用 finished，会覆盖 QThread 内置信号）
    failed = pyqtSignal(dict)          # 错误描述（errors.describe）
    aborted = pyqtSignal(str, dict)    # 用户停止 + 已生成内容

    def __init__(self, question, template, history=None, context=None,
                 provider_id=None, mode=None, parent=None):
        super().__init__(parent)
        self.question = question
        self.template = template or {}
        self.history = history or []
        self.context = context
        self.provider_id = provider_id
        self.mode = mode
        self._stop = False
        self._holder = {}
        self.plan = None

    # ---------- 控制 ----------
    def stop(self):
        """置停止标志 + 关闭底层响应，立即打断阻塞读取（FL-21）。"""
        self._stop = True
        resp = self._holder.get("resp")
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass

    @property
    def stopped(self):
        return self._stop

    # ---------- 线程体 ----------
    def run(self):
        try:
            self._run()
        except Exception as e:                      # 线程内异常不能直接抛出（会终止进程）
            import traceback
            self.failed.emit(errors.describe(
                "all_failed", n=1, reason=str(e)[:200],
                detail=traceback.format_exc()[-800:]))

    def _run(self):
        s = store.get_settings()
        retry_max = max(0, min(5, int(s.get("routing.retryMax", config.RETRY_MAX))))
        timeout = int(s.get("firstTokenTimeout", config.FIRST_TOKEN_TIMEOUT))

        self.phase.emit("routing", {})
        pl = router.plan(self.provider_id, self.mode)
        self.plan = pl
        if not pl["candidates"]:
            p0 = (store.get_providers() or [{}])[0]
            self.failed.emit(errors.describe("no_model", detail="llm_models.json 为空",
                                             provider=p0.get("name", ""),
                                             provider_id=p0.get("id", "")))
            return
        if self._stop:
            self.aborted.emit("", {"model": "", "attempts": 0})
            return

        msgs = llm.build_messages(self.template, self.question, self.history, self.context)
        tried, last_err, attempt = [], None, 0
        budget = 1 + retry_max

        for idx, cand in enumerate(pl["candidates"]):
            if self._stop:
                self.aborted.emit("", {"model": "", "attempts": attempt})
                return
            attempt += 1
            model_name = cand["model_name"]
            tried.append(model_name)
            self.phase.emit("waiting", {
                "model": model_name,
                "provider": cand.get("provider_name", ""),
                "attempt": attempt,
                "index": idx + 1,
            })

            got_text, last_err = "", None
            for ev in llm.chat_stream(cand["provider"], model_name, msgs,
                                      stop=lambda: self._stop, holder=self._holder,
                                      first_timeout=timeout):
                kind = ev.get("type")
                if kind == "first":
                    self.phase.emit("streaming", {
                        "model": model_name, "ttft_ms": ev.get("ms", 0),
                        "attempt": attempt,
                    })
                elif kind == "delta":
                    got_text += ev["text"]
                    self.delta.emit(ev["text"])
                elif kind == "done":
                    self.succeeded.emit(ev.get("text") or got_text, {
                        "model": model_name,
                        "provider": cand.get("provider_name", ""),
                        "provider_id": cand.get("provider_id"),
                        "ttft_ms": ev.get("ttft_ms") or 0,
                        "total_ms": ev.get("total_ms") or 0,
                        "attempts": attempt,
                        "tried": list(tried),
                        "truncated": bool(ev.get("truncated")),
                        "route": router.route_record(pl, model_name, attempt),
                    })
                    return
                elif kind == "stopped":
                    self.aborted.emit(ev.get("text") or got_text,
                                      {"model": model_name, "attempts": attempt})
                    return
                elif kind == "error":
                    last_err = ev
                    break

            if self._stop:
                self.aborted.emit(got_text, {"model": model_name, "attempts": attempt})
                return

            last_err = last_err or {"code": "model_busy", "reason": "未知原因", "status": None}
            code = last_err.get("code") or "all_failed"
            # ERR-R1：配置类不反复重试（auth/bad_url 只换 1 个模型，用于分辨整把 Key 错与单模型无权限）
            cfg = errors.is_config(code)
            allowed = errors.is_retryable(code) and (attempt < 2 if cfg else True)
            has_next = idx + 1 < len(pl["candidates"]) and attempt < budget

            if has_next and allowed:
                nxt = pl["candidates"][idx + 1]
                self.reset.emit(got_text)
                self.phase.emit("retrying", {
                    "from": model_name,
                    "to": nxt["model_name"],
                    "to_provider": nxt.get("provider_name", ""),
                    "attempt": attempt,
                    "max": retry_max,
                    "error": last_err,
                })
                continue

            err = errors.describe(
                last_err.get("code") or "all_failed",
                status=last_err.get("status"),
                reason=last_err.get("reason") or "未知原因",
                model=model_name,
                provider=cand.get("provider_name", ""),
                provider_id=cand.get("provider_id", ""),
                timeout=timeout,
                n=attempt,
                detail=(f"已尝试：{' / '.join(tried)}\n"
                        f"最后错误：{last_err.get('reason') or ''}\n"
                        f"HTTP：{last_err.get('status') or '—'}"),
            )
            if attempt > 1 and err["code"] != "all_failed":
                if errors.is_config(err["code"]):
                    # ERR-R2：配置类保留真实 code，只补充尝试次数；否则主操作会变成「重试」而陷入 401 循环
                    err["body"] = f"已尝试 {attempt} 个模型仍失败。{err['body']}"
                else:
                    err["body"] = f"已尝试 {attempt} 个模型仍失败。最后原因：{last_err.get('reason') or '未知'}"
                    err["code"] = "all_failed"
                    err["title"] = "请求失败：所有模型均失败"
            self.failed.emit(err)
            return

        last = errors.describe("all_failed", n=attempt, reason=(last_err or {}).get("reason") or "无可用响应",
                               detail=f"已尝试：{' / '.join(tried)}")
        self.failed.emit(last)
