"""无边框窗口基础设施（PRD 第 3.1 节 GT-1 ~ GT-15）。

- 所有顶层窗口使用 FramelessWindowHint，自绘 40px 标题栏；
- 窗体四周留 MARGIN 透明带用于拉边缩放；
- 自绘圆角 + 1px 描边，保证在无系统阴影时边界可辨；
- 拖动、双击最大化、最大化后拖动还原（按比例吸附光标）。
"""
from PyQt5.QtCore import QEvent, QObject, QPoint, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout, QWidget,
)

from .. import store, theme

MARGIN = 6
RADIUS = 12


class TitleBar(QWidget):
    """自绘标题栏：拖动 / 双击最大化 / 右侧窗口按钮 / 可选动作按钮。"""

    def __init__(self, win, title="uTopilot", subtitle="", controls=("min", "max", "close"), actions=None):
        super().__init__(win)
        self.setObjectName("TitleBar")
        self.setFixedHeight(40)
        self._win = win
        self._press = None
        self._win_pos = QPoint()
        self._max_btn = None
        self._top_btn = None

        h = QHBoxLayout(self)
        h.setContentsMargins(12, 0, 0, 0)
        h.setSpacing(8)
        h.setSpacing(8)

        badge = QLabel("U", objectName="TitleBadge")
        badge.setFixedSize(22, 22)
        badge.setAlignment(Qt.AlignCenter)
        h.addWidget(badge)

        self.t_title = QLabel(title, objectName="TitleText")
        h.addWidget(self.t_title)
        self.t_sub = QLabel(subtitle or "", objectName="TitleSub")
        h.addWidget(self.t_sub)
        h.addStretch(1)

        for text, cb, tip in (actions or []):
            b = QPushButton(text, objectName="GhostMini")
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(tip)
            b.clicked.connect(cb)
            h.addWidget(b)

        if "top" in controls:
            self._top_btn = self._btn("top", "📌", "切换置顶", win.toggle_topmost)
            self._top_btn.setCheckable(True)
            h.addWidget(self._top_btn)
        if "min" in controls:
            h.addWidget(self._btn("min", "—", "最小化", win.showMinimized))
        if "max" in controls:
            self._max_btn = self._btn("max", "□", "最大化", self.toggle_max)
            h.addWidget(self._max_btn)
        if "close" in controls:
            h.addWidget(self._btn("close", "✕", "关闭", win.close, close=True))

    def _btn(self, name, text, tip, slot, close=False):
        b = QPushButton(text, objectName="WinBtnClose" if close else "WinBtn")
        b.setFixedSize(44, 40)
        b.setCursor(Qt.ArrowCursor)
        b.setToolTip(tip)
        b.setProperty("winrole", name)
        b.clicked.connect(slot)
        return b

    # ---------- 对外 ----------
    def set_subtitle(self, text):
        self.t_sub.setText(("· " + text) if text else "")

    def set_title(self, text):
        self.t_title.setText(text)

    def set_topmost(self, on):
        if self._top_btn is not None:
            self._top_btn.setChecked(bool(on))

    def toggle_max(self):
        w = self._win
        if w.isMaximized():
            w.showNormal()
        else:
            w.showMaximized()
        self.sync_max_icon()

    def sync_max_icon(self):
        if self._max_btn is None:
            return
        maxed = self._win.isMaximized()
        self._max_btn.setText("❐" if maxed else "□")
        self._max_btn.setToolTip("还原" if maxed else "最大化")

    # ---------- 拖动 / 双击 ----------
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.globalPos()
            self._win_pos = self._win.pos()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._press is None or not (e.buttons() & Qt.LeftButton):
            return super().mouseMoveEvent(e)
        delta = e.globalPos() - self._press
        if abs(delta.x()) < 3 and abs(delta.y()) < 3:
            return
        if self._win.isMaximized():
            ratio = e.globalPos().x() / max(1, self._win.width())
            self._win.showNormal()
            self.sync_max_icon()
            new_x = int(e.globalPos().x() - self._win.width() * ratio)
            self._win.move(new_x, max(0, e.globalPos().y() - 20))
            self._press = e.globalPos()
            self._win_pos = self._win.pos()
            return
        self._win.move(self._win_pos + delta)

    def mouseReleaseEvent(self, e):
        self._press = None
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton and self._max_btn is not None:
            self.toggle_max()
        super().mouseDoubleClickEvent(e)


class WindowDrag(QObject):
    """把任意控件变成窗口拖动区（无标题栏的窗口用它拖动 / 双击最大化）。"""

    def __init__(self, widget, win):
        super().__init__(widget)
        self.w = win
        self._press = None
        self._win_pos = QPoint()
        widget.installEventFilter(self)

    def eventFilter(self, obj, ev):
        et = ev.type()
        if et == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
            self._press = ev.globalPos()
            self._win_pos = self.w.pos()
        elif et == QEvent.MouseMove:
            if self._press is None or not (ev.buttons() & Qt.LeftButton):
                return False
            delta = ev.globalPos() - self._press
            if abs(delta.x()) < 3 and abs(delta.y()) < 3:
                return False
            if self.w.isMaximized():
                ratio = ev.globalPos().x() / max(1, self.w.width())
                self.w.showNormal()
                new_x = int(ev.globalPos().x() - self.w.width() * ratio)
                self.w.move(new_x, max(0, ev.globalPos().y() - 20))
                self._press = ev.globalPos()
                self._win_pos = self.w.pos()
                return True
            self.w.move(self._win_pos + delta)
            return True
        elif et == QEvent.MouseButtonRelease:
            self._press = None
        elif et == QEvent.MouseButtonDblClick and ev.button() == Qt.LeftButton:
            if self.w.isMaximized():
                self.w.showNormal()
            else:
                self.w.showMaximized()
            return True
        return False


class WindowControls(QWidget):
    """无标题栏窗口的窗口按钮组（最小化 / 最大化 / 关闭）。"""

    def __init__(self, win, controls=("min", "max", "close"), size=(36, 26), parent=None):
        super().__init__(parent)
        self._win = win
        self._max_btn = None
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        for key in controls:
            text = {"min": "—", "max": "□", "close": "✕"}[key]
            tip = {"min": "最小化", "max": "最大化", "close": "关闭"}[key]
            b = QPushButton(text, objectName="WinBtnClose" if key == "close" else "WinBtn")
            b.setFixedSize(*size)
            b.setCursor(Qt.ArrowCursor)
            b.setToolTip(tip)
            b.setProperty("winrole", key)
            if key == "min":
                b.clicked.connect(win.showMinimized)
            elif key == "max":
                self._max_btn = b
                b.clicked.connect(self.toggle_max)
            else:
                b.clicked.connect(win.close)
            h.addWidget(b)
        win.installEventFilter(self)

    def toggle_max(self):
        w = self._win
        if w.isMaximized():
            w.showNormal()
        else:
            w.showMaximized()
        self.sync_max_icon()

    def sync_max_icon(self):
        if self._max_btn is None:
            return
        maxed = self._win.isMaximized()
        self._max_btn.setText("❐" if maxed else "□")
        self._max_btn.setToolTip("还原" if maxed else "最大化")

    def eventFilter(self, obj, ev):
        if obj is self._win and ev.type() == QEvent.WindowStateChange:
            self.sync_max_icon()
        return False


class EdgeResizer(QObject):
    """顶层窗口边缘缩放（6px 热区）。仅在内容外留出 MARGIN 透明带时生效。"""

    def __init__(self, win, margin=MARGIN, min_size=(560, 400)):
        super().__init__(win)
        self.w = win
        self.m = margin
        self.min_w, self.min_h = min_size
        self.mode = None
        self._start = None
        self._geo = None
        win.setMouseTracking(True)
        win.installEventFilter(self)

    def _edges(self, pos):
        r = self.w.rect()
        m = self.m
        return (pos.x() <= m, pos.x() >= r.width() - m, pos.y() <= m, pos.y() >= r.height() - m)

    def _cursor_for(self, pos):
        l, r, t, b = self._edges(pos)
        if (l and t) or (r and b):
            return Qt.SizeFDiagCursor
        if (r and t) or (l and b):
            return Qt.SizeBDiagCursor
        if l or r:
            return Qt.SizeHorCursor
        if t or b:
            return Qt.SizeVerCursor
        return None

    def _do_resize(self, gpos):
        l, r, t, b = self.mode
        d = gpos - self._start
        geo = self._geo
        x, y, w, h = geo.x(), geo.y(), geo.width(), geo.height()
        if l:
            nw = max(self.min_w, w - d.x())
            x = x + (w - nw)
            w = nw
        if r:
            w = max(self.min_w, w + d.x())
        if t:
            nh = max(self.min_h, h - d.y())
            y = y + (h - nh)
            h = nh
        if b:
            h = max(self.min_h, h + d.y())
        self.w.setGeometry(x, y, w, h)

    def eventFilter(self, obj, ev):
        if obj is not self.w:
            return False
        if self.w.isMaximized() or self.w.isFullScreen():
            return False
        et = ev.type()
        if et == QEvent.MouseMove:
            if self.mode:
                self._do_resize(ev.globalPos())
                return True
            cur = self._cursor_for(ev.pos())
            if cur is not None:
                self.w.setCursor(cur)
            else:
                self.w.unsetCursor()
        elif et == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
            edges = self._edges(ev.pos())
            if any(edges):
                self.mode = edges
                self._start = ev.globalPos()
                self._geo = self.w.geometry()
                return True
        elif et == QEvent.MouseButtonRelease:
            if self.mode:
                self.mode = None
                self.w.unsetCursor()
                return True
        elif et == QEvent.Leave:
            if not self.mode:
                self.w.unsetCursor()
        return False


class _FramelessBase:
    """FramelessWindow / FramelessDialog 的共用手法（混入）。"""

    RADIUS = RADIUS

    def _init_frame(self, controller, title, subtitle, controls, min_size, actions):
        self.c = controller
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMinimumSize(*min_size)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(MARGIN, MARGIN, MARGIN, MARGIN)
        outer.setSpacing(0)

        self.body = QFrame(self)
        self.body.setObjectName("WinBody")
        outer.addWidget(self.body)
        v = QVBoxLayout(self.body)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self.title_bar = None
        if controls is not None:
            self.title_bar = TitleBar(self, title, subtitle, controls, actions)
            v.addWidget(self.title_bar)

        self.content = QWidget(self.body)
        self.content.setObjectName("WinBody")
        v.addWidget(self.content, 1)

    def paintEvent(self, _):
        t = theme.tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, self.RADIUS, self.RADIUS)
        p.fillPath(path, QColor(t["bg"]))
        p.setPen(QPen(QColor(t["border"]), 1))
        p.drawPath(path)
        p.end()

    # ---------- 几何持久化 ----------
    def restore_geometry(self, key, default_size, center=True):
        s = store.get_settings().get(key) or {}
        w = int(s.get("w") or default_size[0])
        h = int(s.get("h") or default_size[1])
        self.resize(w, h)
        if s.get("x") is not None and s.get("y") is not None:
            rect = self.frameGeometry()
            rect.moveTopLeft(QPoint(int(s["x"]), int(s["y"])))
            if self._on_any_screen(rect):
                self.move(rect.topLeft())
                return
        if center:
            self._center()

    def save_geometry(self, key):
        if self.isMaximized() or self.isMinimized():
            return
        g = self.geometry()
        store.save_settings({key: {"x": g.x(), "y": g.y(), "w": g.width(), "h": g.height()}})

    def _on_any_screen(self, rect):
        for scr in QApplication.screens():
            if scr.availableGeometry().intersects(rect):
                return True
        return False

    def _center(self):
        scr = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        g = scr.availableGeometry()
        self.move(g.x() + (g.width() - self.width()) // 2,
                  g.y() + (g.height() - self.height()) // 2)


class FramelessWindow(_FramelessBase, QWidget):
    """无边框主窗口基类。"""

    def __init__(self, controller, title="uTopilot", subtitle="", controls=("min", "max", "close"),
                 min_size=(560, 400), resizable=True, always_on_top=False, show_in_taskbar=True,
                 actions=None, radius=RADIUS):
        flags = Qt.Window | Qt.FramelessWindowHint
        if always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        if not show_in_taskbar:
            flags |= Qt.Tool
        super().__init__(None, flags)
        self.RADIUS = radius
        self._resizable = resizable
        self._always_on_top = always_on_top
        self._init_frame(controller, title, subtitle, controls, min_size, actions)
        self._resizer = EdgeResizer(self, MARGIN, min_size) if resizable else None

    # ---------- 置顶 ----------
    def toggle_topmost(self):
        self._always_on_top = not self._always_on_top
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self._always_on_top)
        self.show()
        if self.title_bar is not None:
            self.title_bar.set_topmost(self._always_on_top)

    def is_topmost(self):
        return self._always_on_top

    def showEvent(self, e):
        super().showEvent(e)
        if self.title_bar is not None:
            QTimer.singleShot(0, self.title_bar.sync_max_icon)


class FramelessDialog(_FramelessBase, QDialog):
    """无边框模态对话框（Provider / 模板编辑）。"""

    def __init__(self, parent=None, title="", min_size=(420, 300)):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.RADIUS = RADIUS
        self._init_frame(None, title, "", ("close",), min_size, None)

    def closeEvent(self, e):
        self.reject()
        super().closeEvent(e)
