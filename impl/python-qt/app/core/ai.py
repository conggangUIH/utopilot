"""AI 网关：所有应用访问大模型的唯一入口（PRD APP-R1 / APP-R11）。

职责边界：
- **有**：路由择优、首字对冲、失败换模型、停止、错误分类（errors.describe）、
  实测首字回写（FL-15）；
- **没有**：提问历史、模板、渲染、UI —— 这些属于应用或宿主。

应用只消费三态：`delta`（增量）/ `done`（全文）/ `failed`（错误描述），
因此新应用不需要理解 SSE、重试预算与候选队列。

v3.47：从「串行等一个模型」改成「首字对冲」。原来的实现只有两种结局——
要么首字到了，要么 20s 超时算失败；「模型慢但没死」这段时间没有任何动作，
实测首字中位数 13.3s 就是这么等出来的。现在首字超过 `hedgeMs` 没来，就**并行**
再发一个候选，先出首字者胜，另一路静默取消（FL-14）。
"""
import queue
import threading
import time

from PyQt5.QtCore import QObject, QThread, pyqtSignal

from .. import config, errors, llm, router, store


class StreamWorker(QThread):
    """通用流式请求线程：messages 进，事件出。

    重试语义（PRD 5.4 / MP-30/31，v3.47 起与对冲共用同一预算）：
    同一 Provider 内换模型优先，跨 Provider 兜底；配置类错误只多试一个模型，
    用于分辨「整把 Key 错」与「单模型无权限」（ERR-R1）。

    并发模型：每次尝试都在自己的 daemon 线程里阻塞读流，事件统一塞进一个
    `queue.Queue`，由本线程按「谁是胜者」分发信号。**只有胜者的增量会上屏**，
    所以不存在「两条流的字混在一起」，也不需要 UI 关心并发。
    """

    phase = pyqtSignal(str, dict)        # routing / waiting / hedging / streaming / retrying
    delta = pyqtSignal(str)
    reset = pyqtSignal(str)              # 兼容保留：胜者一旦决定就不再回滚内容
    succeeded = pyqtSignal(str, dict)    # 全文 + 元信息
    failed = pyqtSignal(dict)            # errors.describe 的结果
    aborted = pyqtSignal(str, dict)      # 用户停止 + 已产出内容

    def __init__(self, messages, provider_id=None, mode=None, timeout=None,
                 temperature=None, parent=None):
        super().__init__(parent)
        self.messages = list(messages or [])
        self.provider_id = provider_id
        self.mode = mode
        self.timeout = timeout
        self.temperature = 0.7 if temperature is None else float(temperature)
        self.plan = None
        self._stop = False
        self._boxes = []                 # 已启动的尝试（含各自的响应句柄）
        self._holder = {}                # 兼容旧字段：v3.47 起每个尝试自带 holder

    # ---------- 控制 ----------
    def stop(self):
        """置停止标志 + 关闭**所有**底层响应，立即打断阻塞读取（FL-21）。

        对冲之后可能有两条流同时挂着，只关一条会让另一条继续读到超时，
        用户按了停止却还在后台跑——所以这里遍历全部尝试。
        """
        self._stop = True
        for box in list(self._boxes):
            box["stop"] = True
            self._close_resp(box)

    @staticmethod
    def _close_resp(box):
        resp = (box or {}).get("holder", {}).get("resp")
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass

    def _cancel_all(self, keep=None):
        """取消除 `keep` 之外的尝试：置停止标志并关响应，让阻塞的读立刻返回。"""
        for box in list(self._boxes):
            if box is keep or box.get("stop"):
                continue
            box["stop"] = True
            box["alive"] = False
            self._close_resp(box)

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
        hedge_ms = max(0, int(s.get("routing.hedgeMs", config.HEDGE_MS)))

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

        cands = pl["candidates"]
        budget = 1 + retry_max                   # 候选启动次数上限（对冲也计入）
        q = queue.Queue()
        state = {"winner": None, "launched": 0, "nxt": 0, "text": ""}
        last_err = None                          # (box, event)

        def launch():
            cand = cands[state["nxt"]]
            state["nxt"] += 1
            state["launched"] += 1
            box = {"idx": state["nxt"] - 1, "cand": cand, "stop": False,
                   "holder": {}, "alive": True}
            self._boxes.append(box)
            n = state["launched"]
            self.phase.emit("waiting", {
                "model": cand["model_name"],
                "provider": cand.get("provider_name", ""),
                "attempt": n,
                "index": box["idx"] + 1,
            })

            def body(b=box, c=cand):
                def should_stop():
                    return b["stop"] or self._stop
                try:
                    for ev in llm.chat_stream(c["provider"], c["model_name"], self.messages,
                                              stop=should_stop, holder=b["holder"],
                                              first_timeout=timeout,
                                              temperature=self.temperature):
                        ev = dict(ev)
                        ev["_box"] = b
                        q.put(ev)
                except Exception as e:           # 关响应 / 线程被中断都会走这里
                    q.put({"type": "error", "code": "network",
                           "reason": str(e)[:200], "_box": b})

            threading.Thread(target=body, daemon=True, name=f"llm-try-{n}").start()
            return box

        launch()
        wait = hedge_ms / 1000.0                 # 当前这一跳的等待阈值（逐次放宽）
        deadline = time.monotonic() + wait

        while True:
            if self._stop:
                self._cancel_all()
                self.aborted.emit(state["text"], {
                    "model": self._model_of(state["winner"]),
                    "attempts": state["launched"]})
                return

            try:
                ev = q.get(timeout=0.02)         # 短超时：既要收事件，也要盯对冲时钟
            except queue.Empty:
                ev = None

            if ev is not None:
                box = ev.get("_box")
                kind = ev.get("type")
                # 已取消的尝试：迟到的事件一律丢弃（否则败者的字会漏到界面上）
                if box is not None and box.get("stop") and kind != "stopped":
                    pass
                elif kind == "first":
                    if state["winner"] is None:
                        state["winner"] = box
                        self._cancel_all(keep=box)
                        self.phase.emit("streaming", {
                            "model": box["cand"]["model_name"],
                            "ttft_ms": ev.get("ms", 0),
                            "attempt": state["launched"],
                            "hedged": state["launched"] > 1,
                        })
                elif kind == "delta":
                    if box is state["winner"]:
                        state["text"] += ev["text"]
                        self.delta.emit(ev["text"])
                elif kind == "done":
                    box["alive"] = False
                    if box is state["winner"]:
                        self._finish_ok(box, ev, state, pl)
                        return
                elif kind == "stopped":
                    box["alive"] = False
                    if box is state["winner"]:
                        self.aborted.emit(ev.get("text") or state["text"], {
                            "model": box["cand"]["model_name"],
                            "attempts": state["launched"]})
                        return
                elif kind == "error":
                    box["alive"] = False
                    last_err = (box, ev)
                    if box is state["winner"]:
                        # 胜者本人在首字前就挂了（例如刚连上就被网关掐断）：
                        # 这里必须收尾，否则「已有胜者」分支会一直等一个不会来的事件。
                        self._finish_fail(last_err, state, timeout)
                        return

            # 用户停止优先于任何「再发一个」的判断：停在这里，别把已经停下的回合
            # 报成「所有模型均失败」。放在调度之前，是因为某个尝试收到停止后
            # alive 会变空，调度器会把它误判成「尝试耗尽」。
            if self._stop:
                self._cancel_all()
                self.aborted.emit(state["text"], {
                    "model": self._model_of(state["winner"]),
                    "attempts": state["launched"]})
                return

            if state["winner"] is not None:
                continue                          # 已有胜者：只等它自己的结局

            alive = [b for b in self._boxes if b.get("alive")]
            more = state["nxt"] < len(cands)

            if not alive:
                # 全部尝试都已收尾且没有胜者：还能再发就再发，否则报错
                if more and self._may_start(last_err, state, budget):
                    launch()
                    deadline = time.monotonic() + wait
                    wait = min(wait * config.HEDGE_GROWTH, 10.0) if wait else 0.0
                else:
                    self._finish_fail(last_err, state, timeout)
                    return
            elif more and hedge_ms > 0 and time.monotonic() >= deadline and \
                    self._may_start(last_err, state, budget, hedge=True):
                # 对冲：不等它失败，先把下一个发出去（FL-14）
                nxt = cands[state["nxt"]]
                launch()                          # 先 launch（会发 waiting），再覆盖成 hedging 文案
                self.phase.emit("hedging", {
                    "from": self._first_alive_model(),
                    "to": nxt["model_name"],
                    "to_provider": nxt.get("provider_name", ""),
                    "attempt": state["launched"],
                    "max": retry_max,
                })
                wait = min(wait * config.HEDGE_GROWTH, 10.0)
                deadline = time.monotonic() + wait

    # ---------- 收尾 ----------
    @staticmethod
    def _model_of(box):
        return (box or {}).get("cand", {}).get("model_name", "")

    def _first_alive_model(self):
        for b in self._boxes:
            if b.get("alive") and not b.get("stop"):
                return self._model_of(b)
        return ""

    def _may_start(self, last_err, state, budget, hedge=False):
        """还能不能再启动一个候选（FL-31 预算 + ERR-R1 配置类规则）。"""
        if state["launched"] >= budget:
            return False
        if hedge:
            return True                           # 对冲不看错误：此时本来就没有错误
        if last_err is None:
            return False
        ev = last_err[1]
        code = ev.get("code") or "network"
        if errors.is_config(code) and state["launched"] >= 2:
            return False                          # 配置类只多试一个，用于分辨整把 Key / 单模型
        return errors.is_retryable(code)

    def _finish_ok(self, box, ev, state, pl):
        cand = box["cand"]
        ttft = int(ev.get("ttft_ms") or 0)
        text = ev.get("text") or state["text"]
        # 实测首字写回（FL-15）：这是唯一能反映「真实提问有多慢」的数据源，
        # 探测值（max_tokens:1 + hi）量不出长提示词与排队的代价。
        try:
            store.record_model_ttft(cand.get("model_id"), ttft)
        except Exception:
            pass
        self.succeeded.emit(text, {
            "model": cand["model_name"],
            "provider": cand.get("provider_name", ""),
            "provider_id": cand.get("provider_id"),
            "ttft_ms": ttft,
            "total_ms": int(ev.get("total_ms") or 0),
            "attempts": state["launched"],
            "tried": [b["cand"]["model_name"] for b in self._boxes],
            "truncated": bool(ev.get("truncated")),
            "hedged": state["launched"] > 1,
            "route": router.route_record(pl, cand["model_name"], state["launched"]),
        })

    def _finish_fail(self, last_err, state, timeout):
        tried = [b["cand"]["model_name"] for b in self._boxes]
        if last_err is None:
            self.failed.emit(errors.describe(
                "all_failed", n=state["launched"], reason="无可用响应",
                detail=f"已尝试：{' / '.join(tried)}"))
            return
        box, ev = last_err
        cand = box["cand"]
        attempt = state["launched"]
        err = errors.describe(
            ev.get("code") or "all_failed",
            status=ev.get("status"),
            reason=ev.get("reason") or "未知原因",
            model=cand["model_name"],
            provider=cand.get("provider_name", ""),
            provider_id=cand.get("provider_id", ""),
            timeout=timeout,
            n=attempt,
            detail=(f"已尝试：{' / '.join(tried)}\n"
                    f"最后错误：{ev.get('reason') or ''}\n"
                    f"HTTP：{ev.get('status') or '—'}"),
        )
        if attempt > 1 and err["code"] != "all_failed":
            if errors.is_config(err["code"]):
                err["body"] = f"已尝试 {attempt} 个模型仍失败。{err['body']}"
            else:
                err["body"] = f"已尝试 {attempt} 个模型仍失败。最后原因：{ev.get('reason') or '未知'}"
                err["code"] = "all_failed"
                err["title"] = "请求失败：所有模型均失败"
        self.failed.emit(err)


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
    def run(self, messages, app_id="", provider_id=None, mode=None, timeout=None,
            temperature=None) -> AITask:
        """发起一次流式请求。无模型时不抛异常，`start()` 后立刻 `failed(no_model)`。"""
        worker = StreamWorker(messages, provider_id=provider_id, mode=mode,
                              timeout=timeout, temperature=temperature)
        task = AITask(worker, app_id=app_id, parent=self)
        self._tasks.append(task)
        task.settled.connect(lambda t=task: self._reap(t))
        return task

    def run_once(self, messages, app_id="", provider_id=None, mode=None, timeout=None,
                 temperature=None) -> AITask:
        """语义别名：调用方只等最终全文时用它（同一实现，读起来更清楚）。"""
        return self.run(messages, app_id=app_id, provider_id=provider_id,
                        mode=mode, timeout=timeout, temperature=temperature)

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
