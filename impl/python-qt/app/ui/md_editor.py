"""Markdown 预览 / 编辑双态共享控件（PRD APP-R15 / NS-15 / MM-12 / v3.64）。

三个组件应用（笔记 / 备忘录 / 脚手架模板）的正文区曾经各写一份
`QStackedWidget` + `QButtonGroup` + `_set_mode()`，默认态、按钮文案、
双击行为、空态提示很容易三处分叉。这里收成一份：应用只管数据，
控件只管「显示成什么样」——不碰落盘、不碰 AI、不认识 Controller。

设计要点：
- 出厂默认**预览**（渲染后的 Markdown，只读），点模式按钮或双击正文才进编辑；
- 模式按钮带内存绘制的图标（不落盘：本机加密系统按写入进程加密图片文件，
  而 QIcon 只需要 QPixmap），主题切换时按新文字色重画（APP-R7）；
- 空正文给可行动提示，但提示**不写进** `MarkdownView._md`，预览始终可见，
  这样 `AssistHost.visible_surfaces()` 不会把文本面判成不可见（TA-22）；
- `editor` / `preview` / `stack` 公开，应用与 `TextSurface` 可以沿用既有引用。
"""
from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from .. import theme
from ..core.uikit import MarkdownView
from .widgets import MediaTextEdit


def _mode_icon(kind, color):
    """画一枚 20px 模式图标：铅笔 = 去编辑，左箭头 = 回预览。

    纯内存 QPixmap，不写文件、不进 qrc；颜色取当前主题的文字色，
    `apply_theme()` 时重画一次即可。
    """
    pm = QPixmap(20, 20)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(1.6)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    if kind == "edit":
        # 斜放的铅笔：笔身轮廓 + 笔尖横线
        p.drawLine(4, 16, 4, 13)
        p.drawLine(4, 13, 14, 3)
        p.drawLine(14, 3, 17, 6)
        p.drawLine(17, 6, 7, 16)
        p.drawLine(7, 16, 4, 16)
        p.drawLine(6, 11, 9, 14)
    else:
        # 回预览：左箭头
        p.drawLine(17, 10, 4, 10)
        p.drawLine(9, 5, 4, 10)
        p.drawLine(4, 10, 9, 15)
    p.end()
    return QIcon(pm)


class MarkdownPreviewEditor(QWidget):
    """只读渲染 / 源码编辑双态控件；默认预览（APP-R15）。

    对外接口只有：`text()` / `set_text()` / `set_base()` / `set_image_sink()` /
    `is_preview()` / `set_mode()` / `apply_theme()` / `mode_button()`，
    加 `modeChanged(bool)`（True = 预览态）与 `textChanged()` 两个信号。
    """

    modeChanged = pyqtSignal(bool)
    textChanged = pyqtSignal()

    def __init__(self, parent=None, base=None, default_preview=True,
                 empty_hint="还没有内容", object_name="MarkdownPreviewEditor"):
        super().__init__(parent)
        self.setObjectName(object_name)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.stack = QStackedWidget(self)
        root.addWidget(self.stack, 1)

        # ---- 预览页：一行空态提示 + 始终可见的 MarkdownView ----
        self.preview_page = QWidget(self.stack)
        pv = QVBoxLayout(self.preview_page)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(6)
        self.empty_row = QWidget(self.preview_page)
        eh = QHBoxLayout(self.empty_row)
        eh.setContentsMargins(0, 0, 0, 0)
        eh.setSpacing(8)
        eh.addStretch(1)
        self.empty_label = QLabel(empty_hint, self.empty_row, objectName="AppMeta")
        eh.addWidget(self.empty_label)
        self.empty_edit_btn = QPushButton("开始编辑", self.empty_row, objectName="GhostMini")
        self.empty_edit_btn.clicked.connect(lambda: self.set_mode(False))
        eh.addWidget(self.empty_edit_btn)
        eh.addStretch(1)
        pv.addWidget(self.empty_row)

        self.preview = MarkdownView(self.preview_page, base=base)
        pv.addWidget(self.preview, 1)
        self.stack.addWidget(self.preview_page)

        # ---- 编辑页 ----
        self.editor = MediaTextEdit(self.stack)
        self.editor.setObjectName("MdEditor")
        self.editor.textChanged.connect(self.textChanged.emit)
        self.editor.textChanged.connect(self._on_editor_changed)
        self.stack.addWidget(self.editor)

        self.preview.edit_requested.connect(lambda: self.set_mode(False))

        # ---- 模式按钮：交给应用嵌进自己的工具条 ----
        self.mode_btn = QPushButton(self, objectName="GhostMini")
        self.mode_btn.setIconSize(QSize(16, 16))
        self.mode_btn.clicked.connect(lambda: self.set_mode(not self.is_preview()))
        self.set_mode(bool(default_preview), notify=False)

    # ---------------- 对外接口 ----------------
    def mode_button(self):
        """返回模式按钮，由应用放进自己的动作行（控件不擅自改应用布局）。"""
        return self.mode_btn

    def is_preview(self):
        return self.stack.currentWidget() is self.preview_page

    def ai_widget(self):
        """给 `TextSurface` / 动作菜单用的「当前正文控件」（TA-22）。

        预览态若仍返回隐藏的 editor，`AssistHost.visible_surfaces()` 会把整个
        文本面判为不可见，命令面板与 AI 菜单全空；返回 preview 则天然可见，
        而它又没有 `set_ghost`，就地建议会自动跳过。
        """
        return self.preview if self.is_preview() else self.editor

    def text(self):
        return self.editor.toPlainText()

    def set_text(self, md):
        """加载条目：不要触发 `textChanged`（那会被页面当成用户改稿落盘）。"""
        md = md or ""
        self.editor.blockSignals(True)
        self.editor.setPlainText(md)
        self.editor.blockSignals(False)
        if self.is_preview():
            self.preview.set_markdown(md)
        self._sync_empty(md)

    def set_base(self, path):
        self.preview.set_markdown(self.preview.markdown(), base=path)

    def set_image_sink(self, fn):
        self.editor.set_image_sink(fn)

    def set_mode(self, preview, notify=True):
        preview = bool(preview)
        if preview:
            self.preview.set_markdown(self.editor.toPlainText())
            self._sync_empty(self.editor.toPlainText())
            self.stack.setCurrentWidget(self.preview_page)
        else:
            self.stack.setCurrentWidget(self.editor)
            self.editor.setFocus()
        self._sync_button()
        if notify:
            self.modeChanged.emit(preview)

    def apply_theme(self):
        self.preview.apply_theme()
        self._sync_button()          # 图标按新主题的文字色重绘

    # ---------------- 内部 ----------------
    def _on_editor_changed(self):
        """预览态下 editor 仍会被 AI 采纳写回：渲染要跟着变，别等页面落盘。"""
        if self.is_preview():
            md = self.editor.toPlainText()
            self.preview.set_markdown(md)
            self._sync_empty(md)

    def _sync_empty(self, md):
        self.empty_row.setVisible(not bool((md or "").strip()))

    def _sync_button(self):
        p = self.is_preview()
        self.mode_btn.setText("编辑" if p else "预览")
        self.mode_btn.setToolTip(
            "编辑 Markdown 源码（也可双击预览正文）" if p else "返回 Markdown 渲染预览")
        color = theme.tokens().get("text", "#222222")
        self.mode_btn.setIcon(_mode_icon("edit" if p else "view", color))
