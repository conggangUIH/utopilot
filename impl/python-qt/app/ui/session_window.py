"""W3 单次会话窗（PRD 3.5 / 3.8）。

上：输入条 52px + 阶段条；中：会话内容；下：元信息与操作。
关闭 = 隐藏（会话继续在后台完成并落盘，W3-R2）。
"""
from PyQt5.QtCore import QEasingCurve, QPropertyAnimation, QRect, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from .. import config, store
from .chat_panel import ChatPanel
from .chrome import FramelessWindow


class SessionWindow(FramelessWindow):
    save_requested = pyqtSignal(str)      # "note" | "memo"（答案下方的“一键存”）
    def __init__(self, controller):
        topmost = bool(store.get_settings().get("sessionTopmost", True))
        super().__init__(
            controller,
            title="快速会话",
            subtitle="",
            controls=("top", "min", "max", "close"),
            min_size=config.SESSION_MIN,
            resizable=True,
            always_on_top=topmost,
            show_in_taskbar=False,
        )
        self.setObjectName("SessionWin")
        if self.title_bar is not None:
            self.title_bar.set_topmost(topmost)

        v = QVBoxLayout(self.content)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self.panel = ChatPanel(self.c, source="quick", input_on_top=True, show_meta=True)
        v.addWidget(self.panel, 1)

        self.suggest = QFrame(self.content, objectName="SuggestBar")
        sh = QHBoxLayout(self.suggest)
        sh.setContentsMargins(16, 8, 16, 8)
        sh.setSpacing(8)
        self.suggest_label = QLabel("要存下来吗？", self.suggest, objectName="SuggestText")
        sh.addWidget(self.suggest_label)
        sh.addStretch(1)
        self.btn_note = QPushButton("存为笔记", self.suggest, objectName="Ghost")
        self.btn_memo = QPushButton("存为备忘", self.suggest, objectName="Ghost")
        for b in (self.btn_note, self.btn_memo):
            b.setCursor(Qt.PointingHandCursor)
            sh.addWidget(b)
        self.btn_note.clicked.connect(lambda: self._request_save("note"))
        self.btn_memo.clicked.connect(lambda: self._request_save("memo"))
        self.suggest.hide()
        v.addWidget(self.suggest, 0)

        self.panel.toast.connect(lambda t, k: self.panel.phase.flash(t, 1400, k))
        self.panel.session_changed.connect(lambda sid: None)
        self.panel.tpl.currentIndexChanged.connect(self._sync_subtitle)
        self.panel.need_error.connect(self._on_error)

        self.restore_geometry("sessionWin", config.SESSION_SIZE)
        self._anim = None
        self._protect_until = 0

    # ---------- 标题 / 模板 ----------
    def _sync_subtitle(self):
        name = self.panel.tpl.currentText().split(" ", 1)[-1]
        if self.title_bar is not None:
            self.title_bar.set_subtitle(name)

    def set_subtitle(self, text):
        if self.title_bar is not None:
            self.title_bar.set_subtitle(text)

    # ---------- 一键存（分类器只给建议时） ----------
    def _request_save(self, kind):
        self.save_requested.emit(kind)

    def show_suggestions(self, kinds):
        kinds = set(kinds or ())
        self.btn_note.setVisible("note" in kinds)
        self.btn_memo.setVisible("memo" in kinds)
        self.suggest.show()

    def hide_suggestions(self):
        self.suggest.hide()

    def toast(self, text, kind="info"):
        self.panel.phase.flash(text, 1800, kind)

    # ---------- 展开动画（3.8.2 T+5~T+145）----------
    def expand_from(self, bar_rect, animate=True):
        x, y, w, h = bar_rect if bar_rect else (None, None, None, 0)
        target = self._target_rect(bar_rect)
        if not animate:
            self.setGeometry(target)
            return
        start = QRect(target.x(), target.y(), target.width(), 72)
        if y is not None:
            start.moveTop(y if y < target.y() + 200 else y)
        self.setMinimumSize(0, 0)
        self.setGeometry(start)
        self.setWindowOpacity(0.0)
        self.show()

        a = QPropertyAnimation(self, b"geometry", self)
        a.setDuration(140)
        a.setStartValue(start)
        a.setEndValue(target)
        a.setEasingCurve(QEasingCurve.OutCubic)
        a.finished.connect(self._after_expand)
        a.start()
        self._anim = a

        f = QPropertyAnimation(self, b"windowOpacity", self)
        f.setDuration(140)
        f.setStartValue(0.0)
        f.setEndValue(1.0)
        f.start()
        self._fade = f

    def _after_expand(self):
        self.setMinimumSize(*config.SESSION_MIN)
        self.panel.focus_input()

    def _target_rect(self, bar_rect):
        """按快速条位置决定展开方向（3.8.3）。"""
        from PyQt5.QtWidgets import QApplication

        w, h = config.SESSION_SIZE
        if bar_rect:
            bx, by, bw, bh = bar_rect
            scr = QApplication.screenAt(QRect(bx, by, bw, bh).center()) or QApplication.primaryScreen()
        else:
            scr = QApplication.screenAt(self.cursor().pos()) or QApplication.primaryScreen()
        g = scr.availableGeometry()
        h = min(h, max(config.SESSION_MIN[1], g.height() - 120))
        if not bar_rect:
            return QRect(g.x() + (g.width() - w) // 2, g.y() + (g.height() - h) // 2, w, h)

        cx = bx + bw // 2
        x = max(g.x() + 8, min(cx - w // 2, g.right() - w - 8))
        third = g.height() / 3.0
        rel = by - g.y()
        if rel < third:                       # 快速条在上 1/3：顶边对齐向下展开
            y = by
        elif rel > third * 2:                 # 下 1/3：底边对齐向上展开
            y = by + bh - h
        else:                                 # 中间：以快速条中心居中
            y = by + bh // 2 - h // 2
        y = max(g.y() + 8, min(y, g.bottom() - h - 8))
        return QRect(x, y, w, h)

    # ---------- 派发 ----------
    def dispatch(self, snapshot):
        """由控制器调用：定位 → 展开 → 立即插入问题块（T+5）。"""
        self.hide_suggestions()
        first = not self.isVisible() or self.panel.session is None
        if self.isVisible() and self.panel.session is not None and self._on_same_screen(snapshot["bar_rect"]):
            self.show()
            self.raise_()
            self.activateWindow()
        else:
            self.expand_from(snapshot.get("bar_rect"), animate=first)
            self.raise_()
            self.activateWindow()
        self.panel.ask(snapshot["question"], snapshot.get("template_id"), snapshot.get("source"),
                       new_session=True)     # W3-R17：快速条 / 划词每次触发都是一条新会话
        self._sync_subtitle()

    def _on_same_screen(self, bar_rect):
        from PyQt5.QtWidgets import QApplication
        if not bar_rect:
            return True
        scr = QApplication.screenAt(QRect(*bar_rect).center())
        return scr is None or scr is self.screen()

    def replay(self, sid=None):
        if sid:
            self.panel.load(sid)
        self.show()
        self.raise_()
        self.activateWindow()
        self.panel.focus_input()

    # ---------- 事件 ----------
    def _on_error(self, err):
        self.c.error_center.show(err, self)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            import time
            if time.time() * 1000 < self._protect_until:
                return
            if self.panel.is_busy():
                self.panel.stop()
            else:
                self.hide()
            return
        super().keyPressEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        self._sync_subtitle()

    def closeEvent(self, e):
        self.save_geometry("sessionWin")
        store.save_settings({"sessionTopmost": self.is_topmost()})
        e.ignore()
        self.hide()

    def hideEvent(self, e):
        super().hideEvent(e)
