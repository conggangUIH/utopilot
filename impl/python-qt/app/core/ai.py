"""AI 网关：所有应用访问大模型的唯一入口（PRD APP-R1 / APP-R11）。

职责边界：
- **有**：路由择优、首字超时、失败换模型、停止、错误分类（errors.describe）；
- **没有**：提问历史、模板、渲染、UI —— 这些属于应用或宿主。

应用只消费三态：`delta`（增量）/ `done`（全文）/ `failed`（错误描述），
因此新应用不需要理解 SSE、重试预算与候选队列。
"""
import time

from PyQt5.QtCore import QObject, QThread, pyqtSignal

from .. import config, errors, llm, router, store


class StreamWorker(QThread):
    """通用流式请求线程：messages 进，事件出。

    与问答共用的重试语义（PRD 5.4 / MP-30/31）：
    同一 Provider 内换模型优先，跨 Provider 兜底；配置类错误只换一个模型用于分辨
    「整把 Key 错」与「单模型无权限」（ERR-R1）。
    """

    phase = pyqtSignal(str, dict)        # routing / waiting / streaming / retrying
    delta = pyqtSignal(str)
    reset = pyqtSignal(str)              # 换模型重试：已渲染内容作废
    succeeded = pyqtSignal(str, dict)    # 全文 + 元信息
    failed = pyqtSignal(dict)            # errors.describe 的结果
    aborted = pyqtSignal(str, dict)      # 用户停止 + 已产出内容

    def __init__(self, messages, provider_id=None, mode=None, timeout=None, parent=None):
        super().__init__(parent)
        self.messages = list(messages or [])
        self.provider_id = provider_id
        self.mode = mode
        self.timeout = timeout
        self.plan = None
        self._stop = False
        self._holder = {}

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
        except Exception as e:                     # 线程内异常不能抛出（会终止进程）
            import traceback
            self.failed.emit(errors.describe(
                "all_failed", n=1, reason=str(e)[:200],
                detail=traceback.format_exc()[-800:]))

    def _run(self):
        s = store.get_settings()
        retry_max = max(0, min(5, int(s.get("routing.retryMax", config.RETRY_MAX))))
        timeout = int(self.timeout or s.get("firstTokenTimeout", config.FIRST_TOKEN_TIMEOUT))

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
            for ev in llm.chat_stream(cand["provider"], model_name, self.messages,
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
                    err["body"] = f"已尝试 {attempt} 个模型仍失败。{err['body']}"
                else:
                    err["body"] = f"已尝试 {attempt} 个模型仍失败。最后原因：{last_err.get('reason') or '未知'}"
                    err["code"] = "all_failed"
                    err["title"] = "请求失败：所有模型均失败"
            self.failed.emit(err)
            return

        last = errors.describe("all_failed", n=attempt,
                               reason=(last_err or {}).get("reason") or "无可用响应",
                               detail=f"已尝试：{' / '.join(tried)}")
        self.failed.emit(last)


class AITask(QObject):
    """一次 AI 请求的句柄：页面连信号即可，不必关心线程与候选队列。

    终态一定只发一次：`done`（含用户停止，`aborted=True`）或 `failed`。
    应用收到 `done` 后无论是否中止都可以安全使用 `text`。
    """

    phase = pyqtSignal(str, dict)
    delta = pyqtSignal(str)
    done = pyqtSignal(str, dict)
    failed = pyqtSignal(dict)
    settled = pyqtSignal()

    def __init__(self, worker, app_id="", parent=None):
        super().__init__(parent)
        self.app_id = app_id
        self._worker = worker
        self._text = ""
        self._finished = False
        worker.phase.connect(self.phase)
        worker.delta.connect(self._on_delta)
        worker.succeeded.connect(self._on_done)
        worker.failed.connect(self._on_failed)
        worker.aborted.connect(self._on_aborted)

    # ---------- 控制 ----------
    def start(self):
        self._worker.start()

    def stop(self):
        if self._worker.isRunning():
            self._worker.stop()

    @property
    def is_running(self):
        return self._worker.isRunning() and not self._finished

    @property
    def text(self):
        return self._text

    # ---------- 内部 ----------
    def _on_delta(self, text):
        self._text += text
        self.delta.emit(text)

    def _close(self):
        if self._finished:
            return False
        self._finished = True
        return True

    def _on_done(self, text, meta):
        if not self._close():
            return
        self._text = text or self._text
        self.done.emit(self._text, dict(meta or {}))
        self.settled.emit()

    def _on_aborted(self, text, meta):
        if not self._close():
            return
        m = dict(meta or {})
        m["aborted"] = True
        self._text = text or self._text
        self.done.emit(self._text, m)
        self.settled.emit()

    def _on_failed(self, err):
        if not self._close():
            return
        self.failed.emit(dict(err or {}))
        self.settled.emit()


class AIGateway(QObject):
    """应用访问大模型的唯一入口。宿主只创建一次，按需注入 AppContext。"""

    def __init__(self, parent=None):
        # 宿主可能传 Controller（普通对象）进来：Qt 只接受 QObject 作 parent，
        # 传错会在启动时直接 TypeError，这里静默降级为无 parent（由调用方持有引用）。
        if parent is not None and not isinstance(parent, QObject):
            parent = None
        super().__init__(parent)
        self._tasks = []

    # ---------- 能力探测 ----------
    def available(self) -> bool:
        """是否具备发起请求的最低条件（有启用的 Key + 有模型）。"""
        return router.has_usable_key() and bool(store.get_models())

    def models(self):
        return list(store.get_models())

    # ---------- 请求 ----------
    def run(self, messages, app_id="", provider_id=None, mode=None, timeout=None) -> AITask:
        """发起一次流式请求。无模型时不抛异常，`start()` 后立刻 `failed(no_model)`。"""
        worker = StreamWorker(messages, provider_id=provider_id, mode=mode, timeout=timeout)
        task = AITask(worker, app_id=app_id, parent=self)
        self._tasks.append(task)
        task.settled.connect(lambda t=task: self._reap(t))
        return task

    def run_once(self, messages, app_id="", provider_id=None, mode=None, timeout=None) -> AITask:
        """语义别名：调用方只等最终全文时用它（同一实现，读起来更清楚）。"""
        return self.run(messages, app_id=app_id, provider_id=provider_id,
                        mode=mode, timeout=timeout)

    def _reap(self, task):
        try:
            self._tasks.remove(task)
        except ValueError:
            pass

    def stop_all(self):
        for t in list(self._tasks):
            try:
                t.stop()
            except Exception:
                pass


def elapsed_ms(start):
    """小工具：给应用做耗时提示用（不参与请求逻辑）。"""
    return int((time.time() - start) * 1000)
