"""会话面板：主窗口问答页与会话窗共用的一整套「提问 → 流式 → 落盘」逻辑。

对外只暴露少量动作（ask / stop / retry / load / new），内部负责：
- 路由与换模型重试（ChatWorker）
- 80ms 节流渲染（FL-10）
- 阶段条文案（PRD 3.5.2 状态机）
- 队列（HQ-1 ~ HQ-7）
- 停止 / 失败后的输入回填与空会话清理（FL-22 ~ FL-23、FL-35）
"""
from PyQt5.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from .. import config, errors, llm, router, store, theme
from ..worker import ChatWorker
from .chat_surface import ChatAnswerSurface
from .widgets import PhaseBar, SearchField, TranscriptView

# 流式渲染节流阶梯（FL-10，v3.47）：整篇重排是 O(n) 且每次 setHtml 都要重新布局，
# 固定 80ms 时 3000 字一次 56ms（吃掉 70% 主线程）、6000 字 125ms（超过节流间隔，
# 主线程饱和，首字早到了界面却像卡住）。按缓冲长度放大间隔，把"看起来流畅"换成
# "真的不卡"——人眼对 150ms 与 80ms 的差别远小于对卡顿的敏感。
_RENDER_STEPS = ((1500, 80), (4000, 150), (None, 250))


class ChatPanel(QWidget):
    busy_changed = pyqtSignal(bool)
    session_changed = pyqtSignal(str)
    toast = pyqtSignal(str, str)          # (文本, 类别 info/ok/warn/error)
    queue_changed = pyqtSignal(int)
    need_error = pyqtSignal(dict)         # 需要 W6 的错误

    def __init__(self, controller, source="main", input_on_top=False,
                 show_meta=True, assist=None, parent=None):
        super().__init__(parent)
        self.c = controller
        self.source = source
        # 只读答案面只由主窗口装配：会话窗 / 快速提问窗没有 AssistHost，
        # 不给它们注册 surface，也不显示「✨ 加工答案」（TA-18）。
        self.assist = assist
        self.answer_surface = None
        if assist is not None and getattr(assist, "hub", None) is not None:
            self.answer_surface = ChatAnswerSurface(self)
            assist.hub.attach(self.answer_surface)
        self.session = None
        self.worker = None
        self._busy = False
        self.queue = []
        self._buf = ""
        self._rendered = 0            # 已上屏的字符数：内容没变就不重排（FL-10）
        self._round = None
        self._pending = False
        self._q_question = ""
        self._empty_session = False
        self._started_at = 0
        # 本次生成归属于哪个会话：切走 / 删掉后迟到的 done / aborted 回调按它判定
        self._run_ctx = {}

        self.setObjectName("ChatPanelRoot")
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # ---------- 输入条 ----------
        self.input_bar = QWidget(self)
        self.input_bar.setObjectName("InputBar")
        self.input_bar.setFixedHeight(52)          # W3-R4：顶部搜索条 52px
        ib = QHBoxLayout(self.input_bar)
        ib.setContentsMargins(12, 8, 12, 8)
        ib.setSpacing(8)
        # 单行版（IN-2）：提示在左、开始输入即消失，模板下拉贴在框内最右侧。
        # 旧版把下拉摆在输入框左边，读一眼像是「先选模板再提问」——顺序反了；
        # 而且下拉与输入框是两个各带边框的控件，52px 高的条里像两块拼图。
        self.field = SearchField(
            self.input_bar, mode="single", h=36, placeholder="继续追问…（Enter 发送）",
            combo_width=150, combo_min_width=110)
        self.field.submitted.connect(lambda _t: self._on_enter())
        ib.addWidget(self.field, 1)
        if assist is not None:
            # 只读答案不走浮条（那像在邀请用户改答案），入口是这颗按钮与命令面板。
            self.ai_answer_btn = QPushButton("✨ 加工答案", self.input_bar,
                                             objectName="GhostMini")
            self.ai_answer_btn.setToolTip("重写 / 提炼 / 翻译答案，结果只复制不写回")
            self.ai_answer_btn.setCursor(Qt.PointingHandCursor)
            self.ai_answer_btn.clicked.connect(self._open_answer_menu)
            ib.addWidget(self.ai_answer_btn)
        self.tpl = self.field.combo
        self.input = self.field.line
        self.send = QPushButton("发送", self.input_bar, objectName="Primary")
        self.send.setFixedWidth(84)
        self.send.clicked.connect(self._on_send_clicked)
        ib.addWidget(self.send)

        # 阶段条 + 队列胶囊
        self.phase_row = QWidget(self)
        pr = QHBoxLayout(self.phase_row)
        pr.setContentsMargins(14, 0, 12, 0)
        pr.setSpacing(6)
        self.phase = PhaseBar(self.phase_row)
        pr.addWidget(self.phase, 1)
        self.queue_btn = QPushButton("", self.phase_row, objectName="QueuePill")
        self.queue_btn.setCursor(Qt.PointingHandCursor)
        self.queue_btn.clicked.connect(self._toggle_queue)
        self.queue_btn.hide()
        pr.addWidget(self.queue_btn)
        self.phase_row.setFixedHeight(PhaseBar.HEIGHT)

        # 队列浮层
        self.queue_box = QFrame(self)
        self.queue_box.setObjectName("QueueBox")
        qb = QVBoxLayout(self.queue_box)
        qb.setContentsMargins(10, 8, 10, 8)
        qb.setSpacing(4)
        self.queue_list = QVBoxLayout()
        self.queue_list.setSpacing(2)
        qb.addLayout(self.queue_list)
        qrow = QHBoxLayout()
        qrow.addStretch(1)
        q_all = QPushButton("发送下一条", self.queue_box, objectName="Link")
        q_all.clicked.connect(self._send_queue_head)
        qrow.addWidget(q_all)
        qb.addLayout(qrow)
        self.queue_box.hide()

        # ---------- 内容区 ----------
        self.transcript = TranscriptView(self)
        self.empty = QWidget(self)
        ev = QVBoxLayout(self.empty)
        ev.setContentsMargins(24, 40, 24, 24)
        ev.setSpacing(8)
        ev.addStretch(1)
        ic = QLabel("💬", self.empty)
        ic.setAlignment(Qt.AlignCenter)
        ic.setStyleSheet("font-size:28px;")
        ev.addWidget(ic)
        self.empty_title = QLabel("开始一次新的问答", self.empty)
        self.empty_title.setAlignment(Qt.AlignCenter)
        self.empty_title.setStyleSheet("font-size:15px;font-weight:600;")
        ev.addWidget(self.empty_title)
        self.empty_desc = QLabel("Enter 发送 · Esc 停止 / 关闭 · Alt+Space 呼出快速提问", self.empty)
        self.empty_desc.setAlignment(Qt.AlignCenter)
        self.empty_desc.setObjectName("Tiny")
        ev.addWidget(self.empty_desc)
        ev.addStretch(2)

        # ---------- 底栏 ----------
        self.bottom = QWidget(self)
        self.bottom.setObjectName("SessionFoot")
        self.bottom.setFixedHeight(44)             # W3-R13：底栏 44px
        bl = QHBoxLayout(self.bottom)
        bl.setContentsMargins(14, 0, 12, 0)
        bl.setSpacing(6)
        self.meta = QLabel("", self.bottom, objectName="Tiny")
        bl.addWidget(self.meta, 1)
        for text, tip, slot in (
            # 两枚都是「复制」，必须一眼分清范围：都写成 4 字，前半「本轮 / 整段」
            # 对齐着读就不会拿错（原来叫「复制」，挨着「复制整段」极易点错）。
            ("复制本轮", "复制最后一轮答案（CP-1）", self.copy_answer),
            ("复制整段", "复制全部轮次：问题 + 答案（CP-3）", self.copy_all),
            ("★ 收藏", "收藏最后一轮答案", self.favorite),
            ("在主窗口打开", "在主窗口中查看该会话", self.open_in_main),
            ("＋", "开始新会话", self.new_session),
        ):
            b = QPushButton(text, self.bottom, objectName="GhostMini")
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(slot)
            bl.addWidget(b)

        if input_on_top:
            v.addWidget(self.input_bar)
            v.addWidget(self.phase_row)
            v.addWidget(self.queue_box)
            v.addWidget(self.empty, 1)
            v.addWidget(self.transcript, 1)
        else:
            v.addWidget(self.empty, 1)
            v.addWidget(self.transcript, 1)
            v.addWidget(self.queue_box)
            v.addWidget(self.phase_row)
            v.addWidget(self.input_bar)
        if show_meta:
            v.addWidget(self.bottom)
        else:
            self.bottom.hide()

        self.transcript.hide()
        self._apply_style()
        self.reload_templates()
        self.apply_default_template()
        self._sync_send()

    # ---------- 样式 ----------
    def _apply_style(self):
        t = theme.tokens()
        self.setStyleSheet(
            f"#ChatPanelRoot{{background:{t['bg']};}}"
            f"#InputBar{{background:{t['card']};border-top:1px solid {t['border']};}}"
            f"#SessionFoot{{background:{t['card']};border-top:1px solid {t['border']};}}"
            f"QPushButton#QueuePill{{background:{t['activebg']};color:{t['primary']};"
            f"border:none;border-radius:9px;padding:2px 8px;font-size:11px;}}"
            f"QPushButton#QueuePill:hover{{background:{t['hover']};}}"
            f"#QueueBox{{background:{t['card']};border:1px solid {t['border']};"
            f"border-radius:9px;margin:0px 10px;}}"
        )

    # ---------- 模板 ----------
    def reload_templates(self):
        cur = self.tpl.currentData()
        self.tpl.blockSignals(True)
        self.tpl.clear()
        for t in store.get_templates():
            star = "★ " if t.get("is_default") else ""
            self.tpl.addItem(f"{star}{t.get('icon', '💬')} {t.get('name', '')}", t.get("id"))
        i = self.tpl.findData(cur)
        self.tpl.setCurrentIndex(max(0, i))
        self.tpl.blockSignals(False)

    def apply_default_template(self):
        """新会话的模板初始值（W1-T5）：有默认用默认，否则回到下拉首项。"""
        d = store.get_default_template()
        i = self.tpl.findData(d["id"]) if d else 0
        if i < 0:
            i = 0
        if i != self.tpl.currentIndex():
            self.tpl.blockSignals(True)
            self.tpl.setCurrentIndex(i)
            self.tpl.blockSignals(False)

    def current_template(self):
        tid = self.tpl.currentData()
        return next((t for t in store.get_templates() if t.get("id") == tid), None)

    def _current_title(self):
        return (self.tpl.currentText() or "").split(" ", 1)[-1]

    # ---------- 会话装载 ----------
    def load(self, sid, silent=False):
        s = store.get_session(sid)
        if not s:
            self.new_session()
            return
        if self.is_busy():
            self.stop(silent=True)
        self.session = s
        self._empty_session = False
        self.transcript.load(s.get("rounds") or [], s.get("source", ""))
        self.transcript.show()
        self.empty.hide()
        tid = s.get("template_id")
        if tid:
            i = self.tpl.findData(tid)
            if i >= 0:
                self.tpl.setCurrentIndex(i)
        self._update_meta()
        if not silent:
            self.session_changed.emit(s["id"])

    def new_session(self):
        if self.is_busy():
            self.stop(silent=True)
        self.session = None
        self._empty_session = False
        self.queue.clear()
        self._sync_queue()
        self.transcript.clear()
        self.transcript.hide()
        self.empty.show()
        self.phase.clear()
        self._set_busy(False)
        self.meta.setText("")
        self.input.clear()
        self.input.setFocus()
        self.apply_default_template()   # W1-T5：新会话回到默认模板
        self.session_changed.emit("")

    def _detach_session(self):
        """脱离当前会话（W3-R17）：下一次提问将新建会话，不动输入框与队列。"""
        self.session = None
        self._empty_session = False
        self.transcript.clear()
        self.transcript.hide()
        self.empty.show()
        self.phase.clear()
        self.meta.setText("")
        self.session_changed.emit("")

    def is_busy(self):
        return bool(self._busy)

    def focus_input(self):
        self.input.setFocus()

    # ---------- 提问 ----------
    def ask(self, question=None, template_id=None, source=None, enqueue_if_busy=True,
            new_session=False):
        q = (question if question is not None else self.input.text()).strip()
        if not q:
            self._flash("请先输入问题", "warn")
            self.input.setFocus()
            return False
        if not router.has_usable_model():
            provs = store.get_providers()
            p0 = provs[0] if provs else {}
            err = errors.describe("no_model", provider=p0.get("name", ""),
                                  provider_id=p0.get("id", ""))
            self._inline_error(err)
            self.need_error.emit(err)
            return False
        if not router.has_usable_key():
            kp = store.keyless_provider() or {}
            err = errors.describe("no_key", provider=kp.get("name", ""),
                                  provider_id=kp.get("id", ""))   # FL-43：配置问题不伪装成 401
            self._inline_error(err)
            self.need_error.emit(err)
            return False

        if self.is_busy():
            if not enqueue_if_busy:
                return False
            if len(self.queue) >= 3:
                self._flash("队列已满（最多 3 个）", "warn")
                return False
            self.queue.append({"question": q, "template_id": template_id or self.tpl.currentData(),
                               "source": source or self.source, "new_session": new_session})
            self._sync_queue()
            self._flash(f"已加入队列（第 {len(self.queue)} 个）", "info")
            return True

        if new_session:
            self._detach_session()      # W3-R17：快速条每次触发都是新会话
        self._run(q, template_id or self.tpl.currentData(), source or self.source)
        return True

    def _run(self, question, template_id, source):
        if self.session is None:
            self.session = store.add_session({
                "title": question[:40],
                "source": source,
                "template_id": template_id,
            })
            self._empty_session = True
            self.transcript.clear()
            self.transcript.show()
            self.empty.hide()
        else:
            self._empty_session = False

        self._q_question = question
        self.input.clear()
        self._set_busy(True)
        self.phase.busy("正在选择模型…", timed=False)

        rounds = self.session.get("rounds") or []
        # 历史同时受「轮次上限」与「字数上限」约束（FL-44）。v3.47 之前这里只截轮次，
        # HISTORY_MAX_CHARS 从来没被调用过：6 轮 × 中位数 1699 字 ≈ 1 万字每轮重发，
        # 追问首字 23.4s、首轮 13.3s 的差就是这笔 prefill 的钱。
        history = llm.trim_history(rounds, config.HISTORY_MAX_ROUNDS, config.HISTORY_MAX_CHARS)

        self._buf = ""
        self._rendered = 0
        self._round = self.transcript.begin_round(question)
        self.transcript.show()
        self.empty.hide()

        tpl = next((t for t in store.get_templates() if t.get("id") == template_id), None)
        self._template_id = template_id
        self.worker = ChatWorker(question, tpl, history=history)
        self._run_ctx = {"sid": self.session["id"], "question": question,
                         "template_id": template_id}
        self.worker.phase.connect(self._on_phase)
        self.worker.delta.connect(self._on_delta)
        self.worker.reset.connect(self._on_reset)
        self.worker.succeeded.connect(self._on_done)
        self.worker.failed.connect(self._on_failed)
        self.worker.aborted.connect(self._on_aborted)
        self._render_timer = QTimer(self)
        self._render_timer.setInterval(config.STREAM_RENDER_MS)
        self._render_timer.timeout.connect(self._flush)
        self._render_timer.start()
        self.worker.finished.connect(lambda w=self.worker: self._cleanup_worker(w))
        self.worker.start()
        self.session_changed.emit(self.session["id"])

    # ---------- 流式 ----------
    def _owns_run(self):
        """面板是否还拥有这次生成（W1-C8 / W1-C4）。

        只判 `session is not None` 不够：切到别的会话后 session 换成新对象，
        旧会话被停止产生的半截答案会写进新会话（数据串味）。
        """
        return (self.session is not None
                and self._run_ctx.get("sid") == (self.session or {}).get("id"))

    def _on_done(self, text, meta):
        if self._owns_run():
            self._on_done_impl(text, meta)

    def _on_failed(self, err):
        if self._owns_run():
            self._on_failed_impl(err)

    def _on_aborted(self, text, meta):
        if self._owns_run():
            self._on_aborted_impl(text, meta)
            return
        self._keep_stale_partial(text, meta)

    def _keep_stale_partial(self, text, meta):
        """已切走 / 已删除的会话被停止：半截答案落回它自己的会话。

        不碰界面（当前显示的是别的会话），也不改忙碌态与渲染计时器——
        它们已经属于新会话的这次生成。
        """
        sid = self._run_ctx.get("sid")
        s = store.get_session(sid) if sid else None
        if s is None:
            return                            # 会话已删：无处可落，静默收尾
        part = (text or "").strip()
        if part:
            store.add_round(sid, {
                "question": self._run_ctx.get("question") or "",
                "answer_md": text,
                "template_id": self._run_ctx.get("template_id"),
                "model": meta.get("model"),
                "latency_ms": None,
                "stopped": True,
            })
        elif not s.get("rounds"):
            store.delete_session(sid)         # FL-23：只有空会话 + 无内容才清理
        self.session_changed.emit((self.session or {}).get("id") or "")

    def _on_phase(self, kind, info):
        if kind == "routing":
            self.phase.busy("正在选择模型…")
        elif kind == "waiting":
            self.phase.busy("等待首字", timed=True)
        elif kind == "streaming":
            self.phase.counter("生成中 · 0 字")
        elif kind == "hedging":
            # 对冲不是失败（FL-14）：前一个还没死，只是慢，所以文案不说「无响应」
            self.phase.warn(f"◷ {info.get('from')} 首字偏慢，已并行启动 {info.get('to')}")
        elif kind == "retrying":
            self.phase.warn(f"⚠ {info.get('from')} 无响应，切换到 {info.get('to')}"
                            f"（{info.get('attempt')}/{info.get('max')}）")

    def _on_delta(self, text):
        self._buf += text
        self.phase.counter(f"生成中 · {len(self._buf)} 字")

    def _flush(self):
        # 内容没变就别重排：定时器是固定节奏，模型吐字慢的时候（长答案的尾段），
        # 不判长度会拿同一段文字反复 setHtml，白烧主线程。
        if self._round is not None and self._buf and len(self._buf) != self._rendered:
            self._rendered = len(self._buf)
            self._round.set_answer(self._buf, streaming=True)
        self._sync_render_interval()

    def _sync_render_interval(self):
        """按当前缓冲长度调整渲染间隔（FL-10）。只升不降会在换模型/新会话时卡住，
        所以每次 flush 都按当前长度重算。"""
        t = getattr(self, "_render_timer", None)
        if t is None:
            return
        n = len(self._buf)
        want = config.STREAM_RENDER_MS
        for limit, ms in _RENDER_STEPS:
            if limit is None or n < limit:
                want = ms
                break
        if t.interval() != want:
            t.setInterval(want)

    def _on_reset(self, partial):
        self._buf = ""
        self._rendered = 0
        if self._round is not None:
            self._round.set_answer("", streaming=True)
            self._round.placeholder.setText("◷ 正在切换模型…")

    def _on_done_impl(self, text, meta):
        self._stop_timer()
        self._buf = text or self._buf
        if self._round is not None:
            self._round.set_answer(self._buf, streaming=False)
            bits = []
            if meta.get("model"):
                bits.append(f"模型：{meta['model']}")
            if meta.get("ttft_ms"):
                bits.append(f"首字 {int(meta['ttft_ms'])}ms")
            if meta.get("attempts", 1) > 1:
                bits.append(f"第 {meta['attempts']} 次尝试成功")
            # MP-27：本轮不是按用户的首选跑的，说清原因，别让人以为「默认模型失效了」
            if (meta.get("route") or {}).get("reason") == "default_slow":
                bits.append("首选模型实测偏慢，已跳过")
            self._round.set_meta(" · ".join(bits))
        rnd = {
            "question": self._q_question,
            "answer_md": self._buf,
            "template_id": getattr(self, "_template_id", None),
            "model": meta.get("model"),
            "latency_ms": meta.get("ttft_ms"),
            "route": meta.get("route"),
        }
        store.add_round(self.session["id"], rnd)
        self.session = store.get_session(self.session["id"]) or self.session
        self._empty_session = False
        self._last_meta = meta
        self._set_busy(False)
        if meta.get("attempts", 1) > 1:
            self.phase.ok(f"已切换到 {meta.get('model')} 并完成")
            QTimer.singleShot(1600, self.phase.clear)
        else:
            self.phase.clear()
        self._update_meta()
        self._after_round()

    def _on_failed_impl(self, err):
        self._stop_timer()
        self.phase.error(err.get("title", "请求失败"))
        if self._round is not None:
            self._round.set_error(errors.inline_text(err))
        self._set_busy(False)
        self.input.setText(self._q_question)
        self.need_error.emit(err)
        if self._empty_session and self.session:
            store.delete_session(self.session["id"])
            self.session = None
            self._empty_session = False
        self.session_changed.emit(self.session["id"] if self.session else "")
        self._after_round(delay=0)

    def _on_aborted_impl(self, text, meta):
        self._stop_timer()
        self._set_busy(False)
        if text and text.strip():
            if self._round is not None:
                self._round.set_answer(text, streaming=False)
            store.add_round(self.session["id"], {
                "question": self._q_question,
                "answer_md": text,
                "template_id": getattr(self, "_template_id", None),
                "model": meta.get("model"),
                "latency_ms": None,
                "stopped": True,
            })
            self.session = store.get_session(self.session["id"]) or self.session
            self._empty_session = False
            self.phase.flash("已停止生成，已保留部分内容", 1600, "info")
            self._update_meta()
        else:
            if self._round is not None:
                self._round.setParent(None)
                self._round.deleteLater()
                self._round = None
            if self._empty_session and self.session:
                store.delete_session(self.session["id"])
                self.session = None
                self._empty_session = False
                self.transcript.clear()
                self.transcript.hide()
                self.empty.show()
            self.input.setText(self._q_question)
            self.phase.flash("已停止生成，问题已放回输入框", 1600, "info")
            self.session_changed.emit(self.session["id"] if self.session else "")
        self._after_round(delay=0)

    def _stop_timer(self):
        t = getattr(self, "_render_timer", None)
        if t is not None:
            t.stop()

    # ---------- 队列 ----------
    def _after_round(self, delay=400):
        if self.queue and delay >= 0:
            QTimer.singleShot(delay, self._consume_queue)

    def _consume_queue(self):
        if self.is_busy() or not self.queue:
            return
        item = self.queue.pop(0)
        self._sync_queue()
        if item.get("new_session"):      # HQ-8：快速提问各自独立成会话
            self._detach_session()
        self._run(item["question"], item["template_id"], item["source"])

    def _send_queue_head(self):
        if not self.queue:
            return
        if self.is_busy():
            self.stop(silent=True)
        self.queue_box.hide()
        QTimer.singleShot(120, self._consume_queue)

    def _sync_queue(self):
        n = len(self.queue)
        self.queue_btn.setVisible(n > 0)
        self.queue_btn.setText(f"＋{n} 排队")
        self.queue_changed.emit(n)
        if n == 0:
            self.queue_box.hide()
        self._rebuild_queue_box()

    def _rebuild_queue_box(self):
        while self.queue_list.count():
            it = self.queue_list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for i, item in enumerate(self.queue):
            row = QWidget(self.queue_box)
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 2, 0, 2)
            h.setSpacing(6)
            lb = QLabel(f"{i + 1}. {item['question'][:38]}", row, objectName="Tiny")
            h.addWidget(lb, 1)
            rm = QPushButton("✕", row, objectName="GhostMini")
            rm.setFixedWidth(24)
            rm.setCursor(Qt.PointingHandCursor)
            rm.clicked.connect(lambda _, k=i: self._drop_queue(k))
            h.addWidget(rm)
            self.queue_list.addWidget(row)

    def _drop_queue(self, idx):
        if 0 <= idx < len(self.queue):
            self.queue.pop(idx)
            self._sync_queue()

    def _toggle_queue(self):
        if self.queue_box.isVisible():
            self.queue_box.hide()
            return
        if not self.queue:
            return
        self.queue_box.show()

    # ---------- 控件 ----------
    def _on_enter(self):
        if self.is_busy():
            self.stop()
        else:
            self.ask()

    def _on_send_clicked(self):
        self._on_enter()

    def _sync_send(self):
        busy = self.is_busy()
        self.send.setText("停止" if busy else "发送")
        self.send.setObjectName("Danger" if busy else "Primary")
        self.send.style().unpolish(self.send)
        self.send.style().polish(self.send)

    def _set_busy(self, busy):
        self._busy = bool(busy)
        self._sync_send()
        self.busy_changed.emit(busy)

    def _cleanup_worker(self, w):
        if self.worker is w:
            self.worker = None
        try:
            w.deleteLater()
        except Exception:
            pass

    def stop(self, silent=False):
        if self.worker is not None:
            self.phase.busy("正在停止…")
            self.worker.stop()
            if not silent:
                self.toast.emit("正在停止…", "info")
            self._stop_timer()
            return True
        return False

    def retry(self):
        q = self._q_question or self.input.text().strip()
        if q:
            self._run(q, self.tpl.currentData(), self.source)

    def _inline_error(self, err):
        self.phase.error(errors.inline_text(err))
        if self._round is not None:
            self._round.set_error(errors.inline_text(err))

    def _flash(self, text, kind="info"):
        self.phase.flash(text, 1600, kind)
        self.toast.emit(text, kind)

    def _open_answer_menu(self):
        """TA-18：菜单里的动作由宿主按 surface 现取，问答面板不认识动作目录。"""
        if self.assist is None or self.answer_surface is None:
            self.toast.emit("请在主窗口使用文字助手", "warn")
            return
        w = self.answer_surface.widget()
        if w is None:
            self.toast.emit("还没有可加工的答案", "warn")
            return
        menu = self.assist.menu_for(w, self)
        menu.exec_(self.ai_answer_btn.mapToGlobal(
            QPoint(0, self.ai_answer_btn.height())))

    # ---------- 底栏动作 ----------
    def last_answer(self):
        rounds = (self.session or {}).get("rounds") or []
        return (rounds[-1].get("answer_md") if rounds else "") or self._buf or ""

    def copy_answer(self):
        txt = self.last_answer()
        if not txt:
            self._flash("暂无可复制内容", "warn")
            return
        from PyQt5.QtWidgets import QApplication
        QApplication.clipboard().setText(txt)
        self.phase.flash("✓ 已复制", 1400, "ok")
        self.toast.emit("✓ 已复制", "ok")

    def session_text(self):
        """整段会话的可复制文本：标题 + 逐轮「Q：问题 / 答案」（CP-3）。

        与收藏用的 `MainWindow._session_text` 保持同一版式：用户在收藏里看到的
        样子，与他复制出去粘到别处的样子应该一致，否则同一段对话两副长相。
        """
        rounds = (self.session or {}).get("rounds") or []
        if not rounds and self._buf:
            rounds = [{"question": self._q_question, "answer_md": self._buf}]
        bits = []
        title = ((self.session or {}).get("title") or "").strip()
        if title:
            bits.append(title)
        for r in rounds:
            q = (r.get("question") or "").strip()
            a = (r.get("answer_md") or "").strip()
            if q:
                bits.append(f"Q：{q}")
            if a:
                bits.append(a)
        return "\n\n".join(b for b in bits if b)

    def copy_all(self):
        txt = self.session_text()
        if not txt:
            self._flash("暂无可复制内容", "warn")
            return
        from PyQt5.QtWidgets import QApplication
        QApplication.clipboard().setText(txt)
        self.phase.flash(f"✓ 已复制整段（{len((self.session or {}).get('rounds') or [])} 轮）",
                         1400, "ok")
        self.toast.emit("✓ 已复制整段会话", "ok")

    def favorite(self):
        txt = self.last_answer()
        if not txt:
            self._flash("暂无可收藏内容", "warn")
            return
        store.add_favorite({
            "note": txt[:4000],
            "scope": "round",                 # 单轮收藏：与列表里整段会话收藏区分（W1-C12）
            "session_id": self.session["id"] if self.session else None,
            "folder_id": "default",
            "title": (self.session or {}).get("title", ""),
        })
        self.phase.flash("✓ 已收藏", 1400, "ok")
        self.toast.emit("✓ 已收藏", "ok")

    def open_in_main(self):
        if self.session:
            self.c.show_main(page="chat", session_id=self.session["id"])

    def _update_meta(self):
        rounds = (self.session or {}).get("rounds") or []
        bits = []
        last = rounds[-1] if rounds else {}
        if last.get("model"):
            bits.append(f"模型：{last['model']}")
        if last.get("latency_ms"):
            bits.append(f"首字 {int(last['latency_ms'])}ms")
        if rounds:
            bits.append(f"共 {len(rounds)} 轮")
        self.meta.setText(" · ".join(bits))
