"""W4 悬浮球（PRD 3.6）：60×60 圆形异形窗，置顶、不占任务栏、不进 Alt+Tab。

单击 = 快速条（220ms 内等双击）；双击 = 主窗口；拖动 = 移动并吸附边缘；右键 = 菜单。
显隐与右键菜单都不在球里自己决定：状态由 Controller 读写 `settings.showBall`，
菜单由 `Controller.quick_menu()` 与托盘共用同一份构造（W4-R11 / W5-R8 / APP-R8）。
"""
from PyQt5.QtCore import QPoint, Qt, QTimer
from PyQt5.QtGui import QPainter
from PyQt5.QtWidgets import QApplication, QWidget

from .. import brand, store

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

    def restore_position(self):
        """重新显示前再校验一次位置（W4-R11）。

        只藏不销毁，`ballPos` 一直留着；但显示器拔掉 / 分辨率改了之后它可能已
        在屏幕外，直接 show() 用户看到的就是「点了显示却什么都没出现」。
        `_place()` 自带「不在任何屏幕可用区则回默认位」的判断（W4-R6）。
        """
        self._place()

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
        # 整枚 Logo 气泡剪影（PRD v3.19 W4-R1）：与托盘/徽标同一 SVG 真源，
        # 不再手绘渐变圆 + 裁切 U —— 悬浮球就是品牌本体。
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawPixmap(self.rect(), brand.ball_pixmap(SIZE))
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

    def _context_menu(self):
        """右键菜单委托给控制器：与托盘菜单是同一份构造，条目不可能分叉。

        保留这个方法名是为了自检能直接取菜单核对入口，不必真的弹窗阻塞。
        """
        return self.c.quick_menu(self)

    def contextMenuEvent(self, e):
        self._context_menu().exec_(e.globalPos())

    def enterEvent(self, e):
        super().enterEvent(e)

    def wheelEvent(self, e):
        e.ignore()          # W4-R10：不响应滚轮
