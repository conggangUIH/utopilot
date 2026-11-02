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
        self._fade = None
        self._shake = None
        self._source = "quick"
        self._placeholder = "输入问题，Enter 开始…"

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
        self._state = "shown"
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
        if not keep_text:
            self.input.clear()
        self._state = "hidden"
        self._fade_to(0.0, 90, then_hide=True)

    def finish_handoff(self):
        """交接：淡出并隐藏，输入已在派发时清空。"""
        self._state = "streaming"
        self._fade_to(0.0, 90, then_hide=True)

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

    def _fade_to(self, end, ms, then_hide=False):
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(ms)
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(end)
        if then_hide:
            self._fade.finished.connect(self._after_fade_out)
        self._fade.start()

    def _after_fade_out(self):
        try:
            self._fade.finished.disconnect()
        except TypeError:
            pass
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

    def _on_inline_link(self):
        target = self._inline_target
        self.hide_bar(keep_text=True)
        if target:
            target()

    # ---------- 交互 ----------
    def _sync_send(self):
        self.send.setEnabled(bool(self.input.text().strip()))

    def _do_submit(self):
        if self._state == "dispatching":
            return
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
            "bar_rect": [self.x(), self.y(), self.width(), self.height()],
        }
        self._state = "dispatching"
        self.input.clear()
        status = self.c.request_dispatch(snapshot) if hasattr(self.c, "request_dispatch") else "ok"
        if status == "ok":
            self.finish_handoff()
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
