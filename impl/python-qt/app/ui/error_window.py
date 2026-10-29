"""W6 错误提示窗（PRD 3.9）。

设计要点：
- 420 宽、非模态、**不抢焦点**（WA_ShowWithoutActivating）；
- 顶部 36px 为拖动区，右侧只有「收起」「关闭」；
- 左侧 3px 竖条按级别着色；标题为「发生了什么：定性」，绝不出现原始 JSON；
- 正文必须包含可执行建议；详情可折叠、可复制；
- warn 5s / error 8s 自动消失，fatal 不消失；同错误 2s 内合并计数；
- 同一时刻最多 3 个，向上堆叠。
"""
from PyQt5.QtCore import QPoint, QPropertyAnimation, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QTextBrowser,
    QVBoxLayout, QWidget,
)

from .. import errors, theme

WIDTH = 420
MARGIN_OUT = 16
GAP = 10
MAX_STACK = 3

LEVEL_COLOR = {"warn": "warn", "error": "danger", "fatal": "dangerf", "info": "primary"}
AUTO_HIDE = {"warn": 5000, "error": 8000, "fatal": 0}


class ErrorWindow(QWidget):
    """单条错误提示。"""

    action = pyqtSignal(str)
    closed = pyqtSignal(object)

    def __init__(self, err, anchor=None):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.err = dict(err)
        self.anchor = anchor
        self.count = 1
        self._drag = None
        self._win_pos = QPoint()
        self._pinned = False
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedWidth(WIDTH)

        t = theme.tokens()
        level = self.err.get("level", "error")
        self._color = QColor(t[LEVEL_COLOR.get(level, "danger")])

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.body = QFrame(self)
        self.body.setObjectName("ErrBody")
        outer.addWidget(self.body)

        v = QVBoxLayout(self.body)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # ---- 顶栏 36px（拖动区）----
        head = QWidget(self.body)
        head.setFixedHeight(36)
        head.setObjectName("ErrHead")
        h = QHBoxLayout(head)
        h.setContentsMargins(12, 0, 0, 0)
        h.setSpacing(8)
        self.icon = QLabel("⚠", head)
        h.addWidget(self.icon)
        self.title = QLabel(self.err.get("title", "请求失败"), head)
        self.title.setObjectName("ErrTitle")
        h.addWidget(self.title, 1)
        self.badge = QLabel("", head, objectName="ErrCount")
        self.badge.hide()
        h.addWidget(self.badge)
        self.mini = QPushButton("—", head, objectName="ErrBtn")
        self.mini.setFixedSize(32, 28)
        self.mini.setToolTip("收起（5s 后自动关闭）")
        self.mini.clicked.connect(self._snooze)
        h.addWidget(self.mini)
        close = QPushButton("✕", head, objectName="ErrBtnClose")
        close.setFixedSize(32, 28)
        close.setToolTip("关闭")
        close.clicked.connect(self.dismiss)
        h.addWidget(close)
        head.mousePressEvent = self._head_press
        head.mouseMoveEvent = self._head_move
        head.mouseReleaseEvent = self._head_release
        v.addWidget(head)

        # ---- 正文 ----
        pad = QWidget(self.body)
        p = QVBoxLayout(pad)
        p.setContentsMargins(14, 2, 14, 12)
        p.setSpacing(8)
        self.desc = QLabel(self.err.get("body", ""), pad)
        self.desc.setWordWrap(True)
        self.desc.setObjectName("ErrBodyText")
        self.desc.setMaximumHeight(58)
        p.addWidget(self.desc)

        self.detail_btn = QPushButton("▸ 详情", pad, objectName="Link")
        self.detail_btn.setCursor(Qt.PointingHandCursor)
        self.detail_btn.clicked.connect(self._toggle_detail)
        p.addWidget(self.detail_btn, 0, Qt.AlignLeft)

        self.detail = QTextBrowser(pad)
        self.detail.setObjectName("ErrDetail")
        self.detail.setFixedHeight(96)
        self.detail.setVisible(False)
        p.addWidget(self.detail)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        copy = QPushButton("复制详情", pad, objectName="Ghost")
        copy.clicked.connect(self.copy_detail)
        row.addWidget(copy)
        act_text = self.err.get("action")
        if self.err.get("level") == "fatal" and act_text != "去配置":
            cfg = QPushButton("去配置", pad, objectName="Ghost")
            cfg.clicked.connect(lambda: self._fire("config"))
            row.addWidget(cfg)
        if act_text:
            main_btn = QPushButton(act_text, pad, objectName="Primary")
            main_btn.clicked.connect(lambda: self._fire("action"))
            row.addWidget(main_btn)
        p.addLayout(row)
        v.addWidget(pad)

        self._build_detail()
        self._apply_style()
        self.adjustSize()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)

        self._anim = QPropertyAnimation(self, b"windowOpacity", self)

    # ---------- 样式 ----------
    def _apply_style(self):
        t = theme.tokens()
        c = self._color.name()
        self.icon.setStyleSheet(f"color:{c};font-size:14px;")
        self.title.setStyleSheet(f"color:{t['text']};font-weight:600;font-size:13px;")
        self.body.setStyleSheet(
            f"#ErrBody{{background:{t['card']};border:1px solid {t['border']};"
            f"border-left:3px solid {c};border-radius:12px;}}"
            f"#ErrHead{{background:transparent;}}"
            f"QPushButton#ErrBtn{{background:transparent;border:none;color:{t['sub']};border-radius:5px;}}"
            f"QPushButton#ErrBtn:hover{{background:{t['hover']};color:{t['text']};}}"
            f"QPushButton#ErrBtnClose{{background:transparent;border:none;color:{t['sub']};border-radius:5px;}}"
            f"QPushButton#ErrBtnClose:hover{{background:{t['danger']};color:#ffffff;}}"
            f"#ErrCount{{background:{t['dangerbg']};color:{c};border-radius:8px;"
            f"padding:1px 6px;font-size:11px;}}"
            f"#ErrBodyText{{color:{t['text']};font-size:12.5px;}}"
        )

    def _build_detail(self):
        e = self.err
        lines = [
            ("时间", _now()),
            ("Provider", e.get("provider") or "—"),
            ("模型", e.get("model") or "—"),
            ("HTTP", str(e.get("status") or "—")),
        ]
        txt = "　".join(f"{k}：{v}" for k, v in lines)
        raw = (e.get("detail") or e.get("reason") or "无更多信息")[:500]
        self._plain_detail = txt + "\n" + raw
        t = theme.tokens()
        self.detail.setHtml(
            f"<div style='color:{t['sub']};font-size:11.5px;line-height:1.6'>{txt}</div>"
            f"<pre style='color:{t['text']};font-size:11.5px;white-space:pre-wrap;"
            f"font-family:Consolas,monospace'>{raw}</pre>"
        )

    def _toggle_detail(self):
        show = not self.detail.isVisible()
        self.detail.setVisible(show)
        self.detail_btn.setText("▾ 详情" if show else "▸ 详情")
        self.adjustSize()
        self.reposition()

    # ---------- 交互 ----------
    def _fire(self, which):
        try:
            self.action.emit(f"{which}:{self.err.get('code', '')}")
        finally:
            self.dismiss()

    def copy_detail(self):
        QApplication.clipboard().setText(
            f"{self.err.get('title')}\n{self.err.get('body')}\n\n{self._plain_detail}"
        )
        self.detail_btn.setText("✓ 已复制")
        QTimer.singleShot(1200, lambda: self.detail_btn.setText(
            "▾ 详情" if self.detail.isVisible() else "▸ 详情"))

    def _snooze(self):
        self._close_in(5000)

    def bump(self):
        """相同错误合并：计数 +1，重置计时。"""
        self.count += 1
        self.badge.setText(f"×{self.count}")
        self.badge.show()
        self._close_in(AUTO_HIDE.get(self.err.get("level", "error"), 8000))

    def _close_in(self, ms):
        self._timer.stop()
        if ms > 0:
            self._timer.start(ms)

    # ---------- 拖动 ----------
    def _head_press(self, e):
        if e.button() == Qt.LeftButton:
            self._pinned = True
            self._drag = e.globalPos()
            self._win_pos = self.pos()

    def _head_move(self, e):
        if self._drag is None:
            return
        d = e.globalPos() - self._drag
        if abs(d.x()) < 3 and abs(d.y()) < 3:
            return
        self.move(self._win_pos + d)

    def _head_release(self, e):
        self._drag = None

    def enterEvent(self, e):
        self._timer.stop()          # 悬停暂停计时（W6-R10）
        super().enterEvent(e)

    def leaveEvent(self, e):
        if self.count or True:
            self._close_in(AUTO_HIDE.get(self.err.get("level", "error"), 8000))
        super().leaveEvent(e)

    # ---------- 显示 / 关闭 ----------
    def popup(self):
        self.reposition()
        self.setWindowOpacity(0.0)
        self.show()
        self._anim.stop()
        self._anim.setDuration(160)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()
        self._close_in(AUTO_HIDE.get(self.err.get("level", "error"), 8000))

    def reposition(self):
        self.adjustSize()
        x, y = self._anchor_pos()
        self._target = QPoint(x, y)
        self.move(x, y + 8)
        a2 = QPropertyAnimation(self, b"pos", self)
        a2.setDuration(160)
        a2.setStartValue(self.pos())
        a2.setEndValue(self._target)
        a2.start()
        self._pos_anim = a2

    def _anchor_pos(self):
        scr = None
        w = self.anchor
        if w is not None:
            try:
                if w.isVisible() and not w.isMinimized():
                    g = w.frameGeometry()
                    return (g.right() - self.width() - MARGIN_OUT,
                            g.bottom() - self.height() - MARGIN_OUT)
            except Exception:
                pass
        scr = QApplication.screenAt(self.cursor().pos()) or QApplication.primaryScreen()
        g = scr.availableGeometry()
        return (g.right() - self.width() - MARGIN_OUT, g.bottom() - self.height() - MARGIN_OUT)

    def dismiss(self):
        self._timer.stop()
        self._anim.stop()
        self._anim.setDuration(120)
        self._anim.setStartValue(self.windowOpacity())
        self._anim.setEndValue(0.0)
        try:
            self._anim.finished.disconnect()
        except TypeError:
            pass
        self._anim.finished.connect(self._finish_close)
        self._anim.start()

    def _finish_close(self):
        try:
            self.closed.emit(self)
        finally:
            self.hide()
            self.deleteLater()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 12, 12)
        p.setPen(QPen(QColor(theme.tokens()["border"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.end()


class ErrorCenter:
    """错误窗管理器：堆叠、合并、锚点、动作分发（W6-R11/R12/R14）。"""

    def __init__(self, controller):
        self.c = controller
        self.stack = []

    def show(self, err, anchor=None):
        if not err:
            return None
        if isinstance(err, str):
            err = errors.describe(err)
        key = (err.get("code"), err.get("title"))
        for w in self.stack:
            if (w.err.get("code"), w.err.get("title")) == key and w.isVisible():
                w.bump()
                return w

        while len(self.stack) >= MAX_STACK:
            self.stack.pop(0).dismiss()

        w = ErrorWindow(err, anchor)
        w.action.connect(lambda act, e=err: self._on_action(act, e))
        w.closed.connect(self._drop)
        self.stack.append(w)
        self._restack(w)
        w.popup()
        return w

    def _restack(self, new_win):
        """已有窗口向上让位，新窗口占用锚点。"""
        others = [w for w in self.stack if w is not new_win and w.isVisible()]
        for i, w in enumerate(reversed(others)):
            w.reposition()
            w.move(w.x(), max(0, w.y() - (new_win.height() + GAP) * (i + 1)))

    def _drop(self, w):
        if w in self.stack:
            self.stack.remove(w)

    def _on_action(self, action, err=None):
        kind, _, code = action.partition(":")
        err = err or {}
        pid = err.get("provider_id") or None      # W6-R17：跳转须定位到具体 Provider
        origin = err.get("origin") or "chat"      # W6-R18：按来源分发主操作
        if kind == "config":
            self.c.show_main(page="models", provider_id=pid)
        elif kind == "action":
            if code in ("no_model", "no_key", "auth", "bad_url"):
                self.c.show_main(page="models", provider_id=pid)
            elif code == "probe_failed" or origin == "probe":
                self.c.retry_probe(pid)          # 探测失败重试探测，绝不重发上次提问
            elif code in ("all_failed", "network", "rate_limit", "model_busy",
                          "first_token_timeout", "first_failed"):
                self.c.retry_last()
            elif code == "data_corrupt":
                self.c.open_data_dir()

    def close_all(self):
        for w in list(self.stack):
            w.dismiss()
        self.stack = []


def _now():
    import time
    return time.strftime("%H:%M:%S")
