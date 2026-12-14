"""W2 快速搜索条（PRD 3.4 / 3.8）。

只做「收问题 + 派发」，**不显示任何答案**，也不显示进度圈（W2-R14）。
窗口自身无标题栏：整条即输入区，按住非输入区域可拖动（W2-R2）。
"""
from PyQt5.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPainterPath
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from .. import brand, config, store, theme
from .widgets import SearchField

H = 72
RADIUS = 16


class QuickWindow(QWidget):
    submit = pyqtSignal(dict)          # 兜底信号（控制器亦可直接用 request_dispatch）

    def __init__(self, controller):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.c = controller
        self._drag = None
        self._win_pos = QPoint()
        self._state = "hidden"
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.finished.connect(self._after_fade_out)
        self._shake = None
        self._source = "quick"
        self._placeholder = "输入问题或要记的事，Enter 开始…"

        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(*config.QUICK_SIZE)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.bar = QFrame(self)
        self.bar.setObjectName("QuickBar")
        outer.addWidget(self.bar)

        h = QHBoxLayout(self.bar)
        h.setContentsMargins(14, 0, 12, 0)
        h.setSpacing(10)

        badge = brand.badge(30, self.bar)
        h.addWidget(badge)

        # 单行版（IN-2）：提示在左、输入即消失，模板下拉贴在框内最右侧。
        # 与主窗会话态追问条、顶栏搜索同一个控件 —— 三处「输入一条问题」的样子
        # 一模一样，用户不必每换个场景就重新认一次框。
        self.field = SearchField(
            self.bar, mode="single", h=44, placeholder=self._placeholder, flat=True,
            combo_width=150, combo_min_width=110)
        self.field.submitted.connect(lambda _t: self._do_submit())
        self.tpl = self.field.combo
        self.input = self.field.line
        self.input.textChanged.connect(self._sync_send)
        h.addWidget(self.field, 1)

        self.send = QPushButton("↵", self.bar, objectName="QuickSend")
        self.send.setFixedSize(40, 40)
        self.send.setCursor(Qt.PointingHandCursor)
        self.send.setToolTip("开始提问（Enter）")
        self.send.clicked.connect(self._do_submit)
        h.addWidget(self.send)

        # 内联错误条（不弹窗，W2-R1 / 3.9.4）
        self.inline = QFrame(self)
        self.inline.setObjectName("QuickInline")
        ih = QHBoxLayout(self.inline)
        ih.setContentsMargins(14, 6, 12, 6)
        ih.setSpacing(8)
        self.inline_label = QLabel("", self.inline, objectName="QuickInlineText")
        self.inline_label.setWordWrap(True)
        ih.addWidget(self.inline_label, 1)
        self.inline_link = QPushButton("", self.inline, objectName="Link")
        self.inline_link.clicked.connect(self._on_inline_link)
        ih.addWidget(self.inline_link)
        self.inline.hide()
        outer.addWidget(self.inline)
        self._inline_target = None

        # 分流回执（§20 W2-R18）：note / memo 落库后就地给结果，不转会话窗。
        self.receipt = QFrame(self)
        self.receipt.setObjectName("QuickReceipt")
        rh = QHBoxLayout(self.receipt)
        rh.setContentsMargins(14, 6, 12, 6)
        rh.setSpacing(8)
        self.receipt_label = QLabel("", self.receipt, objectName="QuickReceiptText")
        rh.addWidget(self.receipt_label, 1)
        self.receipt_open = QPushButton("打开", self.receipt, objectName="Link")
        self.receipt_open.clicked.connect(self._on_receipt_open)
        rh.addWidget(self.receipt_open)
        self.receipt_undo = QPushButton("撤销", self.receipt, objectName="Link")
        self.receipt_undo.clicked.connect(self._on_receipt_undo)
        rh.addWidget(self.receipt_undo)
        self.receipt.hide()
        outer.addWidget(self.receipt)
        self._receipt_open_cb = None
        self._receipt_undo_cb = None
        self._receipt_text = ""
        self._force_text = ""              # 撤销回填的原文：下一次提交按问答改判（CD-10）
        self._receipt_timer = QTimer(self)
        self._receipt_timer.setSingleShot(True)
        self._receipt_timer.timeout.connect(self._on_receipt_timeout)

        self.reload_templates()
        self.apply_default_template()   # W1-T5：快速条新会话采用默认模板
        self._sync_send()
        self._apply_style()

    # ---------- 主题 ----------
    def _apply_style(self):
        t = theme.tokens()
        self.setStyleSheet(
            f"#QuickBar{{background:{t['card']};border:1px solid {t['border']};border-radius:{RADIUS}px;}}"
            f"#QuickBadge{{background:transparent;}}"
            f"#QuickInput{{background:transparent;border:none;font-size:15px;color:{t['text']};}}"
            f"QPushButton#QuickSend{{background:{t['primary']};color:#ffffff;border:none;"
            f"border-radius:10px;font-size:15px;}}"
            f"QPushButton#QuickSend:hover{{background:{t['primaryh']};}}"
            f"QPushButton#QuickSend:disabled{{background:{t['border']};color:{t['sub']};}}"
            f"#QuickInline{{background:{t['warnbg']};border:none;"
            f"border-top-left-radius:0px;border-top-right-radius:0px;"
            f"border-bottom-left-radius:{RADIUS}px;border-bottom-right-radius:{RADIUS}px;}}"
            f"#QuickInlineText{{color:{t['warn']};font-size:12px;}}"
            f"#QuickReceipt{{background:{t['okbg']};border:none;"
            f"border-top-left-radius:0px;border-top-right-radius:0px;"
            f"border-bottom-left-radius:{RADIUS}px;border-bottom-right-radius:{RADIUS}px;}}"
            f"#QuickReceiptText{{color:{t['ok']};font-size:12px;}}"
        )

    def paintEvent(self, _):
        pass  # 圆角由 QSS 的 #QuickBar 负责

    # ---------- 模板 ----------
    def reload_templates(self):
        cur = self.tpl.currentData()
        self.tpl.blockSignals(True)
        self.tpl.clear()
        for t in store.get_templates():
            self.tpl.addItem(f"{t.get('icon', '💬')} {t.get('name', '')}", t.get("id"))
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

    # ---------- 显示 / 隐藏 ----------
    def open_with(self, text=None, source="quick"):
        self._source = source
        if self._state == "routing":
            if hasattr(self.c, "cancel_capture"):
                self.c.cancel_capture()
            self.end_routing()
        self._state = "shown"
        self._clear_receipt()
        self.hide_inline()
        if text:
            self.input.setText(text)
        self.reposition()
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()
        self.input.selectAll()
        self._fade_to(1.0, 120)

    def reposition(self):
        g = self._screen().availableGeometry()
        s = store.get_settings().get("quickBarPos") or {}
        if s.get("x") is not None and self._on_screen(QPoint(int(s["x"]), int(s["y"]))):
            self.move(int(s["x"]), int(s["y"]))
        else:
            self.move(g.x() + (g.width() - self.width()) // 2,
                      g.y() + max(64, int(g.height() * 0.10)))

    def _screen(self):
        return QApplication.screenAt(QPoint(self.geometry().center())) or QApplication.primaryScreen()

    def _on_screen(self, pt):
        for scr in QApplication.screens():
            if scr.availableGeometry().adjusted(-20, -20, 20, 20).contains(pt):
                return True
        return False

    def hide_bar(self, keep_text=True):
        self._clear_receipt()
        if not keep_text:
            self.input.clear()
        self._state = "hidden"
        self._fade_to(0.0, 90)

    def finish_handoff(self):
        """交接：淡出并隐藏，输入已在派发时清空。"""
        self._state = "streaming"
        self._fade_to(0.0, 90)

    def rollback(self, question):
        """派发异常回滚：重新显示并回填问题（3.8.5）。"""
        self._state = "shown"
        self.input.setText(question or "")
        self.setWindowOpacity(1.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()
        self.input.selectAll()

    def _fade_to(self, end, ms):
        """复用同一只动画：连续呼出 / 隐藏时不会两只动画抢 windowOpacity。"""
        self._fade.stop()
        self._fade.setDuration(ms)
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(end)
        self._fade.start()

    def _after_fade_out(self):
        # 淡入结束时 state=shown，不隐藏；隐藏由调用方先把 state 置 hidden/streaming
        if self._state in ("hidden", "streaming"):
            self.hide()

    # ---------- 内联错误 ----------
    def show_inline(self, text, link_text=None, target=None):
        self.inline_label.setText(text)
        self._inline_target = target
        self.inline_link.setText(link_text or "")
        self.inline_link.setVisible(bool(link_text))
        self.inline.show()
        self.setFixedHeight(H + 34)
        self.bar.setFixedHeight(H)
        self.raise_()

    def hide_inline(self):
        self.inline.hide()
        self.setFixedHeight(H)

    # ---------- 分流态与回执（§20 / W2-R17~W2-R20） ----------
    def enter_routing(self):
        """等待小模型判去向：条保持可见，输入只读（W2-R17）。"""
        self._state = "routing"
        self.input.setReadOnly(True)
        self.send.setEnabled(False)
        self.input.setPlaceholderText("正在判断去向…")

    def end_routing(self):
        self.input.setReadOnly(False)
        self.input.setPlaceholderText(self._placeholder)
        self._sync_send()

    def finish_after_routing(self):
        """判定为问答：清空输入并按既有交接流程转 W3。"""
        self._state = "dispatching"
        self.input.clear()
        self.finish_handoff()

    def routing_failed(self, status, text):
        """分类期间问答派发被拦截（无模型 / 队列满 / 异常）。"""
        self.end_routing()
        self._state = "shown"
        self.input.setText(text)
        if status == "no_model":
            self.show_inline("未探测到可用模型", "去配置 →",
                             lambda: self.c.show_main(page="models"))
        elif status == "queue_full":
            self.shake()
            self.show_inline("队列已满，请等当前回答完成", "查看队列 →",
                             lambda: self.c.open_queue())

    def show_capture_receipt(self, kind, title, on_open, on_undo, text=""):
        """笔记 / 备忘落库回执：不转场，就在条下方给结果（W2-R18）。"""
        self._force_text = ""               # 走到回执说明这次就是落库，改判标志到此为止
        self._receipt_open_cb = on_open
        self._receipt_undo_cb = on_undo
        self._receipt_text = text or ""
        self.hide_inline()
        self._state = "receipt"
        self.input.clear()
        self.end_routing()                  # 先清空再恢复可编辑：发送键按空文本禁用
        label = "已存为笔记" if kind == "note" else "已存为备忘"
        shown = title if len(title) <= 18 else title[:18] + "…"
        self.receipt_label.setText(f"{label}《{shown}》")
        self.receipt_label.setToolTip(f"{label}《{title}》")
        self.receipt.show()
        self.setFixedHeight(H + 34)
        self.bar.setFixedHeight(H)
        self._receipt_timer.start(6000)
        self.raise_()

    def hide_receipt(self):
        self._receipt_timer.stop()
        if self.receipt.isVisible():
            self.receipt.hide()
        if not self.inline.isVisible():
            self.setFixedHeight(H)

    def _clear_receipt(self):
        self._receipt_open_cb = None
        self._receipt_undo_cb = None
        self._receipt_text = ""
        self.hide_receipt()

    def _on_receipt_open(self):
        cb = self._receipt_open_cb
        self._clear_receipt()
        self.hide_bar(keep_text=False)
        if cb:
            cb()

    def _on_receipt_undo(self):
        cb = self._receipt_undo_cb
        text = self._receipt_text
        self._clear_receipt()
        ok = True
        if cb:
            res = cb()
            if isinstance(res, tuple):
                ok = bool(res[0])
                text = res[1] or text
        self._state = "shown"
        self.input.setText(text)
        self._force_text = (text or "").strip()
        self.setWindowOpacity(1.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()
        self.input.selectAll()
        if not ok:
            self.show_inline("这条已经不存在", None, None)

    def _on_receipt_timeout(self):
        if self._state != "receipt":
            return
        if self.input.text().strip():
            # 用户已经在打下一句：只收回报执，条与文字都留下（W2-R18 / §3.8 不丢输入）
            self._clear_receipt()
            self._state = "shown"
            self._sync_send()
            return
        self._clear_receipt()
        self.hide_bar(keep_text=False)

    def abandon_routing(self):
        """控制器取消分类后调用：解锁输入、保留原文，不隐藏条。"""
        if self._state == "routing":
            self.end_routing()
            self._state = "shown"

    def _on_inline_link(self):
        target = self._inline_target
        self.hide_bar(keep_text=True)
        if target:
            target()

    # ---------- 交互 ----------
    def _sync_send(self):
        self.send.setEnabled(bool(self.input.text().strip()))

    def _do_submit(self):
        if self._state in ("dispatching", "routing"):
            return
        if self._state == "receipt":
            self._clear_receipt()
        text = self.input.text().strip()
        if not text:
            self.shake()
            self.input.setPlaceholderText("请先输入问题")
            QTimer.singleShot(1200, lambda: self.input.setPlaceholderText(self._placeholder))
            return
        snapshot = {
            "question": text,
            "template_id": self.tpl.currentData(),
            "source": self._source,
            "force_ask": bool(self._force_text) and text == self._force_text,
            "bar_rect": [self.x(), self.y(), self.width(), self.height()],
        }
        self._state = "dispatching"
        submit = getattr(self.c, "submit_input", None)
        if callable(submit):
            status = submit(snapshot)
        elif hasattr(self.c, "request_dispatch"):
            status = self.c.request_dispatch(snapshot)
        else:
            status = "ok"
        if status == "ok":
            self._force_text = ""
            self.input.clear()
            self.finish_handoff()
        elif status == "routing":
            if self._state == "dispatching":
                # 分类若同步给出回执，控制器已把状态置为 receipt，不能再覆盖成 routing
                self.enter_routing()
        elif status == "captured":
            self._force_text = ""
        elif status == "no_model":
            self._state = "shown"
            self.input.setText(text)
            self.show_inline("未探测到可用模型", "去配置 →",
                             lambda: self.c.show_main(page="models"))
        elif status == "queue_full":
            self._state = "shown"
            self.input.setText(text)
            self.shake()
            self.show_inline("队列已满，请等当前回答完成", "查看队列 →",
                             lambda: self.c.open_queue())
        else:
            self._state = "shown"
            self.input.setText(text)

    def shake(self):
        x0 = self.x()
        self._shake = QPropertyAnimation(self, b"pos", self)
        self._shake.setDuration(160)
        self._shake.setEasingCurve(QEasingCurve.OutQuad)
        for i, dx in ((0.0, 0), (0.2, -7), (0.4, 6), (0.6, -4), (0.8, 3), (1.0, 0)):
            self._shake.setKeyValueAt(i, QPoint(x0 + dx, self.y()))
        self._shake.start()

    # ---------- 键盘 ----------
    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            if self.inline.isVisible():
                self.hide_inline()
                return
            if self._state == "routing":
                if hasattr(self.c, "cancel_capture"):
                    self.c.cancel_capture()
                self.end_routing()
                self._state = "shown"      # 保留原文，便于改发问答（W2-R17）
                return
            if self._state == "receipt":
                has_text = bool(self.input.text().strip())
                self._clear_receipt()
                self.hide_bar(keep_text=has_text)
                return
            self.hide_bar(keep_text=True)     # W2-R11：内容保留
            if getattr(self.c, "last_focus", None):
                pass
            return
        super().keyPressEvent(e)

    # ---------- 拖动 / 双击复位 ----------
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self._draggable(e.pos()):
            self._drag = e.globalPos()
            self._win_pos = self.pos()

    def mouseMoveEvent(self, e):
        if self._drag is None:
            return
        d = e.globalPos() - self._drag
        if abs(d.x()) < 3 and abs(d.y()) < 3:
            return
        self.move(self._win_pos + d)

    def mouseReleaseEvent(self, e):
        if self._drag is not None:
            self._drag = None
            store.save_settings({"quickBarPos": {"x": self.x(), "y": self.y()}})

    def mouseDoubleClickEvent(self, e):
        if self._draggable(e.pos()):
            store.save_settings({"quickBarPos": {}})
            self.reposition()

    def _draggable(self, pos):
        """输入框与下拉之外都可拖动（W2-R2）。"""
        w = self.childAt(pos)
        while w is not None and w is not self:
            if w in (self.input, self.tpl, self.send):
                return False
            w = w.parentWidget()
        return True

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        if self._state == "shown":
            QTimer.singleShot(300, self._maybe_autohide)

    def _maybe_autohide(self):
        if self._state != "shown":
            return
        if QApplication.activeWindow() is self or self.isActiveWindow():
            return
        if self.input.hasFocus():
            return
        fw = QApplication.activeWindow()
        # 焦点落到弹出的下拉列表时不隐藏
        if fw is not None and fw is not self:
            self.hide_bar(keep_text=True)
