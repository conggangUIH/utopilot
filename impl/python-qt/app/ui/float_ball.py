"""W4 悬浮球（PRD 3.6）：60×60 圆形异形窗，置顶、不占任务栏、不进 Alt+Tab。

单击 = 快速条（220ms 内等双击）；双击 = 主窗口；拖动 = 移动并吸附边缘；右键 = 菜单。
"""
from PyQt5.QtCore import QPoint, QRectF, Qt, QTimer
from PyQt5.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen
from PyQt5.QtWidgets import QApplication, QMenu, QWidget

from .. import config, store

SIZE = 60


class FloatBall(QWidget):
    def __init__(self, controller):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.c = controller
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(SIZE, SIZE)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("uTopilot · 单击快速提问，双击主窗口")

        self._press = None
        self._moved = False
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(220)
        self._click_timer.timeout.connect(self._single_click)

        self._place()

    # ---------- 位置 ----------
    def _place(self):
        s = store.get_settings().get("ballPos") or {}
        x, y = s.get("x"), s.get("y")
        if x is None or y is None or not self._on_screen(QPoint(int(x), int(y))):
            g = QApplication.primaryScreen().availableGeometry()
            x = g.right() - SIZE - 80
            y = g.y() + int(g.height() * 0.38)
        self.move(int(x), int(y))

    def _on_screen(self, pt):
        for scr in QApplication.screens():
            if scr.availableGeometry().adjusted(-6, -6, 6, 6).contains(pt):
                return True
        return False

    def _snap(self):
        scr = QApplication.screenAt(self.geometry().center()) or QApplication.primaryScreen()
        g = scr.availableGeometry()
        x, y = self.x(), self.y()
        if abs(x - g.left()) < 24:
            x = g.left() + 6
        elif abs(g.right() - (x + SIZE)) < 24:
            x = g.right() - SIZE - 6
        y = max(g.top() + 6, min(y, g.bottom() - SIZE - 6))
        self.move(x, y)

    # ---------- 绘制 ----------
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(2, 2, SIZE - 4, SIZE - 4)
        g = QLinearGradient(0, 0, SIZE, SIZE)
        g.setColorAt(0, QColor(config.PRIMARY))
        g.setColorAt(1, QColor(config.ACCENT))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(r)
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(r)
        p.setPen(QColor("#FFFFFF"))
        f = p.font()
        f.setBold(True)
        f.setPointSize(20)
        p.setFont(f)
        p.drawText(self.rect(), Qt.AlignCenter, "U")
        p.end()

    # ---------- 鼠标 ----------
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.globalPos()
            self._moved = False

    def mouseMoveEvent(self, e):
        if self._press is None:
            return
        d = e.globalPos() - self._press
        if abs(d.x()) < 3 and abs(d.y()) < 3:
            return
        self._moved = True
        self.move(e.globalPos() - QPoint(SIZE // 2, SIZE // 2))

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        if self._moved:
            self._snap()
            store.save_settings({"ballPos": {"x": self.x(), "y": self.y()}})
            self.setToolTip("uTopilot · 单击快速提问，双击主窗口")
        else:
            self._click_timer.start()
        self._press = None

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._click_timer.stop()
            self.c.show_main()

    def _single_click(self):
        self.c.show_quick()

    def contextMenuEvent(self, e):
        hk = store.get_settings().get("hotkeys") or config.DEFAULT_HOTKEYS
        m = QMenu(self)
        m.addAction(f"💬 快速提问 ({hk.get('quick', 'Alt+Space')})").triggered.connect(self.c.show_quick)
        m.addAction(f"✂ 划词提问 ({hk.get('selection', 'Alt+Q')})").triggered.connect(self.c.capture_and_quick)
        m.addAction("🗂 打开主窗口").triggered.connect(self.c.show_main)
        m.addSeparator()
        m.addAction("⏻ 退出 uTopilot").triggered.connect(self.c.quit)
        m.exec_(e.globalPos())

    def enterEvent(self, e):
        super().enterEvent(e)

    def wheelEvent(self, e):
        e.ignore()          # W4-R10：不响应滚轮
