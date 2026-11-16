"""Markdown 通用编辑控件（PRD APP-R15~R20 / TA-22~TA-25 / v3.64~v3.67）。

三个组件应用（笔记 / 备忘录 / 脚手架模板）的正文区曾经各写一份
`QStackedWidget` + `QButtonGroup` + `_set_mode()`；v3.64 收成一份显示，
v3.66 又把 `TextSurface` 收成一份。v3.67 把它补成**真正的一行接入通用件**：

- 三视图：全幅只读渲染（预览）/ 源码与渲染同屏（同屏）/ 全幅 Markdown 源文件（源码）；
- 控件自带 AI 工具栏、常用编辑工具、撤销重做与还原，应用不再摆任何按钮；
- 接入只需「构造 + `bind()`」，工具条、文本面注册、图片回调、采纳落盘信号全在控件里。

边界（APP-R16 / APP-R19 / TA-23 / TA-25）：
- 控件只经 `AppContext` 的 `text_ai` / `text_menu_for` / `toast` 窄接口工作；
  **AI 工具栏不新开执行链**——按钮点击时向宿主要一张新菜单，按动作 id 找到
  对应 `QAction` 后 `emit` 菜单的 `triggered`，由菜单自己的回调走 `TextAssistant`；
- 控件**不碰落盘**：采纳写回只改 editor，末尾发 `aiApplied` 交页面 `_flush()`；
- 控件不认识 Controller、不拼 messages、不建面板、不读写 repo；
- **Markdown 源码永远是唯一真源**（`editor.toPlainText()`），渲染只是它的一种呈现，
  不需要 HTML→Markdown 反向序列化。

设计要点：
- 编辑态是 `QSplitter`（源码 + 只读 `MarkdownView`），击键短防抖刷新；窄栏自动改上下分栏；
- 预览态 `TextSurface.widget()` 返回可见的只读视图（TA-22），编辑态返回可见的源码编辑器（TA-24）；
- 空正文给可行动提示，但提示**不写进** `MarkdownView._md`；
- 格式化与还原都用 `QTextCursor` + `beginEditBlock`，保留撤销栈、不清空文档（TA-12）；
- `editor` / `preview` / `live` / `stack` 公开，既有自检与应用别名可沿用。
"""
from dataclasses import dataclass, field
from typing import Any, Dict, Tuple

from PyQt5.QtCore import QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QTextCursor
from PyQt5.QtWidgets import (
    QAction, QActionGroup, QApplication, QHBoxLayout, QLabel, QPushButton,
    QSplitter, QStackedWidget, QToolBar, QVBoxLayout, QWidget,
)

from .. import theme
from ..core.text_ai import MODE_APPEND, MODE_INSERT, MODE_REPLACE, TextSurface
from ..core.uikit import MarkdownView, insert_block_text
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
        p.drawLine(4, 16, 4, 13)
        p.drawLine(4, 13, 14, 3)
        p.drawLine(14, 3, 17, 6)
        p.drawLine(17, 6, 7, 16)
        p.drawLine(7, 16, 4, 16)
        p.drawLine(6, 11, 9, 14)
    else:
        p.drawLine(17, 10, 4, 10)
        p.drawLine(9, 5, 4, 10)
        p.drawLine(4, 10, 9, 15)
    p.end()
    return QIcon(pm)


# 常用编辑工具：单字/符号标签 + 中文 tooltip，宽度小又不依赖图标资源（TH-18）。
FORMAT_SPECS = (
    ("bold", "B", "加粗：把选区包进 **…**"),
    ("italic", "I", "斜体：把选区包进 *…*"),
    ("heading", "H", "二级标题：给所选行加 ## "),
    ("ulist", "•", "无序列表：给所选行加 - "),
    ("olist", "1.", "有序列表：给所选行加 1. "),
    ("quote", ">", "引用：给所选行加 > "),
    ("code", "<>", "行内代码：把选区包进 `…`"),
    ("link", "链", "链接：把选区包进 [文字](https://)"),
)
_WRAP = {
    "bold": ("**", "**"),
    "italic": ("*", "*"),
    "code": ("`", "`"),
    "link": ("[", "](https://)"),
}
_PREFIX = {
    "heading": "## ",
    "ulist": "- ",
    "olist": "1. ",
    "quote": "> ",
}


@dataclass(frozen=True)
class MarkdownAI:
    """应用交给控件的 AI 元数据（APP-R16 / TA-23）。

    只有这五项真的属于应用：其余取文 / 回写 / 防误写 / 菜单定位全在
    `MarkdownSurface` 里实现一份。`actions` 为空表示取内置目录全部，
    由 `AssistHost.actions_for()` 再与「该应用真有提示词」做交集（TA-13）。
    """

    surface_id: str = ""                 # 空 = f"{ctx.app_id}.body"
    label: str = "正文"
    constraints: Dict[str, Any] = field(default_factory=lambda: {"format": "Markdown"})
    actions: Tuple[Any, ...] = ()
    ghost_action: str = ""
    variables: Dict[str, Any] = field(default_factory=dict)   # 模板参数（TA-26 / APP-R20）


class MarkdownSurface(TextSurface):
    """`MarkdownPreviewEditor` 内建的唯一文本面（v3.66 / TA-23）。"""

    readonly = False

    def __init__(self, box, cfg):
        self.box = box
        self.cfg = cfg
        ctx = box._ctx
        self.app_id = getattr(ctx, "app_id", "") if ctx is not None else ""
        self.surface_id = cfg.surface_id or (
            f"{self.app_id}.body" if self.app_id else "markdown.body")
        self.label = cfg.label
        self.actions = tuple(cfg.actions or ())
        self.ghost_action = cfg.ghost_action
        self._sel = None
        self._blk = None
        self._scope = ""

    def widget(self):
        # TA-22 / TA-24：始终返回当前可见控件。预览态是只读视图，编辑态是
        # splitter 里可见的源码编辑器；hidden 的 editor 会让 AI 入口整体消失。
        return self.box.ai_widget()

    def text(self):
        self._scope = "document"
        return self.box.text()

    def selection(self):
        if self.box.is_preview():
            self._scope = "document"
            self._sel = None
            return ""
        cur = self.box.editor.textCursor()
        if not cur.hasSelection():
            self._sel = None
            return ""
        self._scope = "selection"
        self._sel = QTextCursor(cur)
        return cur.selectedText()

    def block(self):
        if self.box.is_preview():
            self._scope = "document"
            self._blk = None
            return ""
        cur = self.box.editor.textCursor()
        self._scope = "paragraph"
        self._blk = QTextCursor(cur)
        self._blk.select(QTextCursor.BlockUnderCursor)
        return cur.block().text()

    def constraints(self):
        return dict(self.cfg.constraints or {})

    def variables(self):
        """模板参数交给内核（TA-26）；运行时注入由控件 `set_variables()` 覆盖。"""
        return dict(self.box.variables())

    def auto_apply(self):
        """v3.68（TA-27）：可写回动作收完直接覆盖正文，不再点「替换」。

        回退交给既有两档：`Ctrl+Z` 撤销本次写回，工具条「还原」回到
        打开这条时的原文。写回仍走 `AssistHost._accept() → adopt()` 同一条
        链路，revision 防误写（生成期间打字了就不覆盖）逐条保留。
        """
        return True

    def revision(self):
        return self.box.revision()

    def apply(self, text, mode):
        return self.box.apply_text(text, mode, self)


class MarkdownPreviewEditor(QWidget):
    """平台级 Markdown 通用编辑控件（预览 / 同屏 / 源码三视图 + 内建 AI 与工具带）。

    对外接口：`text()` / `set_text()` / `set_document_key()` / `set_base()` /
    `set_image_sink()` / `bind()` / `is_preview()` / `set_mode()` / `set_view()` /
    `set_live_preview()` / `set_ai_bar_visible()` / `apply_theme()` /
    `mode_button()` / `ai_button()` / `live_button()` / `toolbar()` /
    `surface()` / `ai_widget()`，
    加 `modeChanged(bool)` / `textChanged()` / `aiApplied()` / `viewChanged(str)` 信号。
    """

    modeChanged = pyqtSignal(bool)
    textChanged = pyqtSignal()
    aiApplied = pyqtSignal()          # 采纳写回完成；页面据此立即落盘
    viewChanged = pyqtSignal(str)

    VIEW_PREVIEW = "preview"
    VIEW_SPLIT = "split"
    VIEW_SOURCE = "source"
    LIVE_DELAY = 300                   # 击键后重渲染的短防抖（毫秒）
    NARROW_WIDTH = 620                # 小于它就把左右同屏改成上下同屏

    def __init__(self, parent=None, base=None, default_preview=True,
                 empty_hint="还没有内容", object_name="MarkdownPreviewEditor",
                 ctx=None, ai=None, show_ai_bar=True):
        super().__init__(parent)
        self.setObjectName(object_name)
        self._ctx = ctx
        self._ai_cfg = ai if ai is not None else MarkdownAI()
        self._rev = 0
        self._doc_key = ""
        self._live = True
        self._snapshot = ""
        self._base = base
        self._view = self.VIEW_PREVIEW if default_preview else self.VIEW_SPLIT
        self._ai_dynamic = []
        self._variables = dict(self._ai_cfg.variables or {})
        self._ai_ready = bool(
            ctx is not None
            and getattr(ctx, "text_ai", None) is not None
            and callable(getattr(ctx, "text_menu_for", None))
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        self._build_views(root, base, empty_hint)
        self._build_toolbar(root, show_ai_bar)

        # 内建文本面：只在有宿主上下文时注册
        self._surface = MarkdownSurface(self, self._ai_cfg)
        if self._ai_ready:
            ctx.text_ai.attach(self._surface)

        self._prime_timer = QTimer(self)
        self._prime_timer.setSingleShot(True)
        self._prime_timer.timeout.connect(self.refresh_ai_actions)

        self._live_timer = QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.setInterval(self.LIVE_DELAY)
        self._live_timer.timeout.connect(self._render_live)

        self.set_mode(bool(default_preview), notify=False)
        self._sync_view(emit=False)
        self._sync_edit_actions()

    # ---------------- 视图 ----------------
    def _build_views(self, root, base, empty_hint):
        self.stack = QStackedWidget(self)
        root.addWidget(self.stack, 1)

        # 预览页：一行空态提示 + 始终可见的 MarkdownView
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
        self.empty_edit_btn.clicked.connect(lambda: self.set_view(self.VIEW_SPLIT))
        eh.addWidget(self.empty_edit_btn)
        eh.addStretch(1)
        pv.addWidget(self.empty_row)
        self.preview = MarkdownView(self.preview_page, base=base,
                                    object_name="MdPreview")
        pv.addWidget(self.preview, 1)
        self.stack.addWidget(self.preview_page)

        # 编辑页：源码 + 同屏只读渲染（APP-R18）。同屏关掉时 live 隐藏，
        # 编辑区自然变成全幅 Markdown 源文件视图（APP-R20）。
        self.edit_page = QWidget(self.stack)
        ev = QVBoxLayout(self.edit_page)
        ev.setContentsMargins(0, 0, 0, 0)
        ev.setSpacing(0)
        self.splitter = QSplitter(Qt.Horizontal, self.edit_page)
        self.splitter.setObjectName("MdSplitter")
        self.splitter.setChildrenCollapsible(False)
        self.editor = MediaTextEdit(self.splitter)
        self.editor.setObjectName("MdEditor")
        self.live = MarkdownView(self.splitter, base=base, object_name="MdLive")
        self.splitter.addWidget(self.editor)
        self.splitter.addWidget(self.live)
        self.splitter.setSizes([1, 1])
        ev.addWidget(self.splitter, 1)
        self.stack.addWidget(self.edit_page)

        self.editor.textChanged.connect(self.textChanged.emit)
        self.editor.textChanged.connect(self._on_editor_changed)
        self.editor.textChanged.connect(self._bump_revision)
        self.preview.edit_requested.connect(
            lambda: self.set_view(self.VIEW_SPLIT))
        self.live.edit_requested.connect(lambda: self.editor.setFocus())

    # ---------------- 工具带 ----------------
    def _build_toolbar(self, root, show_ai_bar):
        # 影子按钮：既有自检 / 应用别名仍按 QPushButton 调用（APP-R15 不回退）。
        # 视图切换改由工具条里的三枚互斥按钮承担，影子按钮不进布局但信号照旧。
        self.mode_btn = QPushButton(self, objectName="GhostMini")
        self.mode_btn.setIconSize(QSize(16, 16))
        self.mode_btn.clicked.connect(lambda: self.set_mode(not self.is_preview()))
        self.mode_btn.hide()
        self.live_btn = QPushButton("同屏", self, objectName="GhostMini")
        self.live_btn.setCheckable(True)
        self.live_btn.setChecked(True)
        self.live_btn.clicked.connect(lambda: self.set_live_preview(
            not self._live))
        self.live_btn.hide()

        self.ai_btn = QPushButton("✨ AI", self, objectName="GhostMini")
        self.ai_btn.setToolTip("对选中的文字或整篇做 AI 加工")
        self.ai_btn.clicked.connect(self._show_ai_menu)
        if not self._ai_ready:
            self.ai_btn.setEnabled(False)
            self.ai_btn.setToolTip("这个应用没有接入 AI 文字助手（缺少应用上下文）")

        # AI 工具栏：主按钮弹完整菜单，后面的快捷按钮由同一张菜单的动作生成。
        # QToolBar 在窄栏会把放不下的动作收进扩展菜单，不会裁半个字（TH-18）。
        self.ai_bar = QToolBar(self)
        self.ai_bar.setObjectName("MdAiBar")
        self.ai_bar.setMovable(False)
        self.ai_bar.setFloatable(False)
        self.ai_bar.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.ai_bar.setContentsMargins(0, 0, 0, 0)
        self.ai_bar.addWidget(self.ai_btn)
        self.ai_bar.addSeparator()
        self.ai_bar.setVisible(bool(show_ai_bar) and self._ai_ready)

        # 编辑工具带：常用 Markdown 格式 / 撤销重做还原 / 三视图 / 复制源码
        self.edit_bar = QToolBar(self)
        self.edit_bar.setObjectName("MdEditBar")
        self.edit_bar.setMovable(False)
        self.edit_bar.setFloatable(False)
        self.edit_bar.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.edit_bar.setContentsMargins(0, 0, 0, 0)

        # 三视图是最常用的入口，放在最前，窄栏也不会被收进扩展菜单
        self.view_group = QActionGroup(self)
        self.view_group.setExclusive(True)
        self._view_actions = {}
        for key, label, tip in (
            (self.VIEW_PREVIEW, "预览", "全幅只读渲染，进入编辑请点「同屏」或「源码」"),
            (self.VIEW_SPLIT, "同屏", "Markdown 源码 + 实时渲染，边写边看排版"),
            (self.VIEW_SOURCE, "源码", "全幅 Markdown 源文件，可查看与编辑原始文本"),
        ):
            act = QAction(label, self.edit_bar)
            act.setCheckable(True)
            act.setToolTip(tip)
            act.triggered.connect(lambda checked=False, k=key: self.set_view(k))
            self.view_group.addAction(act)
            self.edit_bar.addAction(act)
            self._view_actions[key] = act
        self.edit_bar.addSeparator()

        self.undo_act = QAction("撤销", self.edit_bar)
        self.undo_act.setToolTip("撤销上一次编辑（Ctrl+Z）")
        self.undo_act.triggered.connect(self.editor.undo)
        self.redo_act = QAction("重做", self.edit_bar)
        self.redo_act.setToolTip("重做（Ctrl+Y）")
        self.redo_act.triggered.connect(self.editor.redo)
        self.revert_act = QAction("还原", self.edit_bar)
        self.revert_act.setToolTip("还原到打开这条时的 Markdown 原文（可再撤销回来）")
        self.revert_act.triggered.connect(self._revert)
        self.editor.undoAvailable.connect(self.undo_act.setEnabled)
        self.editor.redoAvailable.connect(self.redo_act.setEnabled)
        self.undo_act.setEnabled(False)
        self.redo_act.setEnabled(False)
        for act in (self.undo_act, self.redo_act, self.revert_act):
            self.edit_bar.addAction(act)
        self.edit_bar.addSeparator()

        self._format_actions = {}
        for key, label, tip in FORMAT_SPECS:
            act = QAction(label, self.edit_bar)
            act.setToolTip(tip)
            act.triggered.connect(
                lambda checked=False, k=key: self._format(k))
            self.edit_bar.addAction(act)
            self._format_actions[key] = act
        self.edit_bar.addSeparator()

        self.copy_source_act = QAction("复制源码", self.edit_bar)
        self.copy_source_act.setToolTip("把这篇的 Markdown 源文件原样复制到剪贴板")
        self.copy_source_act.triggered.connect(self.copy_source)
        self.edit_bar.addAction(self.copy_source_act)

        # 两条工具带插到视图之上（_build_views 已经把 stack 放进 root）
        root.insertWidget(0, self.ai_bar)
        root.insertWidget(1, self.edit_bar)

    # ---------------- 一行接入 ----------------
    def bind(self, on_save=None, on_dirty=None, on_image=None, on_mode=None):
        """一次接好页面侧的全部回调；控件仍不碰落盘（APP-R17）。

        `on_save`  ← `aiApplied`（采纳后立即落盘）
        `on_dirty` ← `textChanged`（击键标脏 / 起防抖）
        `on_image` ← 图片落盘回调
        `on_mode`  ← `modeChanged`（切回预览时收掉未保存改动）
        """
        if on_save is not None:
            self.aiApplied.connect(on_save)
        if on_dirty is not None:
            self.textChanged.connect(on_dirty)
        if on_image is not None:
            self.set_image_sink(on_image)
        if on_mode is not None:
            self.modeChanged.connect(on_mode)
        return self

    def toolbar(self):
        """主工具带；控件已内建并挂好，特殊布局可再取用一次。"""
        return self.ai_bar

    def ai_button(self):
        return self.ai_btn

    def mode_button(self):
        """兼容既有验收的两态影子按钮；界面上的切换由三视图按钮承担。"""
        return self.mode_btn

    def live_button(self):
        return self.live_btn

    def surface(self):
        return self._surface

    def ai_widget(self):
        """给 `TextSurface` / 动作菜单用的「当前正文控件」（TA-22 / TA-24）。"""
        return self.preview if self.is_preview() else self.editor

    def is_preview(self):
        return self.stack.currentWidget() is self.preview_page

    def view(self):
        return self._view

    # ---------------- 正文 ----------------
    def text(self):
        return self.editor.toPlainText()

    def set_text(self, md, key=None):
        """加载条目；`key` 一并完成换条目与版本号递增（APP-R17）。"""
        if key is not None:
            self.set_document_key(key)
        md = md or ""
        self._snapshot = md
        self.editor.blockSignals(True)
        self.editor.setPlainText(md)
        self.editor.blockSignals(False)
        self._rev += 1
        self._live_timer.stop()
        if self.is_preview():
            self.preview.set_markdown(md)
        if self._live:
            self.live.set_markdown(md)
        self._sync_empty(md)
        self._sync_edit_actions()

    def set_document_key(self, key):
        self._doc_key = str(key or "")
        self._rev += 1

    def revision(self):
        return f"{self._doc_key}:{self._rev}"

    def set_base(self, path):
        self._base = path
        self.preview.set_markdown(self.preview.markdown(), base=path)
        self.live.set_markdown(self.live.markdown(), base=path)

    def set_image_sink(self, fn):
        self.editor.set_image_sink(fn)

    def copy_source(self):
        QApplication.clipboard().setText(self.editor.toPlainText())

    # ---------------- 模板参数（APP-R20 / TA-26） ----------------
    def variables(self):
        return dict(self._variables)

    def set_variables(self, data):
        """整批替换模板参数；应用可在切条目 / 换场景时注入不同的一组。"""
        self._variables = dict(data or {})
        return self

    def set_variable(self, key, value):
        self._variables[str(key)] = value
        return self

    # ---------------- 视图切换 ----------------
    def set_mode(self, preview, notify=True):
        preview = bool(preview)
        if preview:
            self._live_timer.stop()
            md = self.editor.toPlainText()
            self.preview.set_markdown(md)
            self._sync_empty(md)
            self.stack.setCurrentWidget(self.preview_page)
        else:
            self.stack.setCurrentWidget(self.edit_page)
            self._apply_live_visibility(render=False)
            self.editor.setFocus()
        self._sync_button()
        self._sync_edit_actions()
        self._sync_view()
        if not preview:
            self.refresh_ai_actions()     # 进编辑态时按当前应用动作摆好 AI 工具栏
        if notify:
            self.modeChanged.emit(preview)

    def set_live_preview(self, on):
        on = bool(on)
        self._live = on
        self.live_btn.blockSignals(True)
        self.live_btn.setChecked(on)
        self.live_btn.blockSignals(False)
        self._apply_live_visibility()
        self._sync_view()

    def live_preview(self):
        return self._live

    def set_view(self, view):
        """三视图：预览 / 同屏 / 源码（APP-R18 / APP-R20）。"""
        if view == self.VIEW_PREVIEW:
            self.set_mode(True)
        elif view == self.VIEW_SPLIT:
            self._live = True
            self.set_live_preview(True)
            self.set_mode(False)
        elif view == self.VIEW_SOURCE:
            self._live = False
            self.set_live_preview(False)
            self.set_mode(False)
        else:
            return
        self._sync_view()

    def set_ai_bar_visible(self, on):
        self.ai_bar.setVisible(bool(on) and self._ai_ready)

    def ai_bar_visible(self):
        return self.ai_bar.isVisible()

    def apply_theme(self):
        self.preview.apply_theme()
        self.live.apply_theme()
        self._sync_button()

    # ---------------- AI ----------------
    def _toast(self, text, level="warn"):
        fn = getattr(self._ctx, "toast", None) if self._ctx is not None else None
        if callable(fn):
            fn(text, level)

    def _show_ai_menu(self):
        """✨ 主按钮：向宿主要动作菜单并在按钮下方弹出（TA-3 / TA-23）。"""
        if not self._ai_ready:
            self._toast("文字助手不可用", "warn")
            return
        menu = self._ctx.text_menu_for(self.ai_widget(), self)
        if menu is None:
            self._toast("文字助手不可用", "warn")
            return
        acts = menu.actions()
        if not acts:
            self._toast("这个应用还没有可用的 AI 动作", "warn")
            menu.deleteLater()
            return
        items = [(a.text(), a.data(), a.toolTip() or a.text())
                for a in acts if isinstance(a, QAction)
                and not a.isSeparator() and a.menu() is None]
        self._sync_ai_bar(items)      # 顺手把同一份动作摆上 AI 工具栏（TA-25）
        menu.exec_(self.ai_btn.mapToGlobal(QPoint(0, self.ai_btn.height() + 4)))
        menu.deleteLater()

    def refresh_ai_actions(self):
        """按当前文本面重建 AI 工具栏（首屏 / 切视图 / 改设置时调用）。

        只经 `ctx.text_actions_for()` **查询**动作，不造菜单、不发起请求；
        宿主没注入这个窄接口时保留已有按钮，等用户点 ✨ 由 `_show_ai_menu()`
        按菜单生成。这样首屏就有工具带，又不会让菜单工厂被调用两次。
        """
        if not self._ai_ready or not self.isVisible():
            return
        getter = getattr(self._ctx, "text_actions_for", None)
        if not callable(getter):
            return
        acts = list(getter(self._surface) or [])
        if not acts:
            return
        self._sync_ai_bar([
            (str(getattr(a, "label", "") or ""), getattr(a, "id", ""),
             str(getattr(a, "label", "") or ""))
            for a in acts
        ])

    def _sync_ai_bar(self, items):
        """items = [(label, action_id, tooltip)]；按钮只存 id，不持有菜单 QAction。

        菜单用完即回收，按钮点击时再向宿主要一张新菜单，按 id 找到对应动作后
        `emit` 它的 `triggered`，走菜单自己的 `on_pick → AssistHost.run`。
        取文与选区因此始终发生在点击那一刻，不会用到建栏时的旧快照（TA-25）。
        """
        for act in self._ai_dynamic:
            self.ai_bar.removeAction(act)
            act.deleteLater()
        self._ai_dynamic = []
        for label, aid, tip in items:
            if not label:
                continue
            proxy = QAction(label, self.ai_bar)
            proxy.setToolTip(tip or label)
            proxy.setData(aid)
            proxy.triggered.connect(
                lambda checked=False, k=aid: self._pick_ai_action(k))
            self.ai_bar.addAction(proxy)
            self._ai_dynamic.append(proxy)

    def _pick_ai_action(self, aid):
        if not self._ai_ready:
            return
        menu = self._ctx.text_menu_for(self.ai_widget(), self)
        if menu is None:
            self._toast("文字助手不可用", "warn")
            return
        try:
            for a in menu.actions():
                if isinstance(a, QAction) and a.data() == aid:
                    menu.triggered.emit(a)   # on_pick → AssistHost.run(surface, id)
                    return
            self._toast("这个动作当前不可用，请从 ✨ 菜单里重新选", "warn")
        finally:
            menu.deleteLater()

    def apply_text(self, text, mode, surface):
        """把 AI 结果写回 editor；三种模式都由动作声明决定（TA-19 / TA-23）。"""
        if not self._doc_key:
            return False
        ed = self.editor
        if mode == MODE_REPLACE:
            if surface._scope == "selection" and surface._sel is not None:
                QTextCursor(surface._sel).insertText(text)
            elif surface._scope == "paragraph" and surface._blk is not None:
                QTextCursor(surface._blk).insertText(text)
            else:
                cur = QTextCursor(ed.document())
                cur.select(QTextCursor.Document)
                cur.insertText(text)
        elif mode == MODE_INSERT:
            insert_block_text(ed, text)
        elif mode == MODE_APPEND:
            body = ed.toPlainText()
            sep = "" if not body.strip() or body.endswith("\n") else "\n\n"
            cur = QTextCursor(ed.document())
            cur.movePosition(QTextCursor.End)
            cur.insertText(sep + text.strip() + "\n")
            ed.setTextCursor(cur)
        else:
            return False

        surface._sel = None
        surface._blk = None
        # 采纳是「用户点了确认」，两处渲染都要立刻跟上，不等击键防抖（TA-24）
        if not self.is_preview() and self._live:
            self._live_timer.stop()
            self._render_live()
        self.aiApplied.emit()
        return True

    # ---------------- 编辑工具 / 回退 ----------------
    def _format(self, kind):
        """用 QTextCursor 改源码：一次成形、一次可撤销、不清空文档（TA-12）。"""
        if self.is_preview():
            self.set_view(self.VIEW_SPLIT if self._live else self.VIEW_SOURCE)
        ed = self.editor
        cur = ed.textCursor()
        cur.beginEditBlock()
        try:
            if kind in _WRAP:
                before, after = _WRAP[kind]
                sel = cur.selectedText()
                if sel:
                    cur.insertText(before + sel + after)
                else:
                    pos = cur.position()
                    cur.insertText(before + after)
                    cur.setPosition(pos + len(before))
                    ed.setTextCursor(cur)
            elif kind in _PREFIX:
                self._prefix_lines(cur, _PREFIX[kind])
        finally:
            cur.endEditBlock()
        ed.setFocus()

    def _prefix_lines(self, cur, prefix):
        """给选区覆盖到的每一行加前缀；从后往前插，避免位置偏移。"""
        doc = self.editor.document()
        first = doc.findBlock(cur.selectionStart())
        last = doc.findBlock(cur.selectionEnd())
        blocks = []
        b = first
        while b.isValid():
            blocks.append(QTextCursor(b))
            if b == last:
                break
            b = b.next()
        for c in reversed(blocks):
            c.insertText(prefix)

    def _revert(self):
        """还原到打开这条时的原文；用 insertText 保留撤销栈，可再撤销回来。"""
        md = self.editor.toPlainText()
        if md == self._snapshot:
            return
        cur = QTextCursor(self.editor.document())
        cur.select(QTextCursor.Document)
        cur.insertText(self._snapshot)
        self.editor.setTextCursor(cur)
        self.editor.setFocus()

    def _sync_edit_actions(self):
        """只读预览态禁用「改写类」工具，AI 与视图按钮始终可用（TA-22）。"""
        editing = not self.is_preview()
        for act in self._format_actions.values():
            act.setEnabled(editing)
        self.undo_act.setEnabled(editing and self.editor.document().isUndoAvailable())
        self.redo_act.setEnabled(editing and self.editor.document().isRedoAvailable())
        self.revert_act.setEnabled(editing)

    # ---------------- 内部 ----------------
    def _bump_revision(self):
        self._rev += 1

    def _on_editor_changed(self):
        md = self.editor.toPlainText()
        if self.is_preview():
            self.preview.set_markdown(md)
        elif self._live:
            # 首击立即给一次反馈，连续击键由 timer 收尾（每 300ms 最多一次重渲染）
            if not self._live_timer.isActive():
                self._render_live()
            self._live_timer.start()
        self._sync_empty(md)

    def _render_live(self):
        if self._live and not self.is_preview():
            self.live.set_markdown(self.editor.toPlainText())

    def _apply_live_visibility(self, render=True):
        show = bool(self._live and not self.is_preview())
        self.live.setVisible(show)
        if show and render:
            self._live_timer.stop()
            self._render_live()
        self._sync_orientation()

    def _sync_orientation(self):
        want = Qt.Vertical if self.width() < self.NARROW_WIDTH else Qt.Horizontal
        if self.splitter.orientation() != want:
            self.splitter.setOrientation(want)
            self.splitter.setSizes([1, 1])

    def _sync_empty(self, md):
        self.empty_row.setVisible(not bool((md or "").strip()))

    def _sync_view(self, emit=True):
        view = (self.VIEW_PREVIEW if self.is_preview()
                else (self.VIEW_SPLIT if self._live else self.VIEW_SOURCE))
        changed = view != self._view
        self._view = view
        for key, act in self._view_actions.items():
            act.blockSignals(True)
            act.setChecked(key == view)
            act.blockSignals(False)
        if changed and emit:
            self.viewChanged.emit(view)

    def _sync_button(self):
        p = self.is_preview()
        self.mode_btn.setText("编辑" if p else "预览")
        self.mode_btn.setToolTip(
            "编辑 Markdown 源码（也可双击预览正文）" if p else "返回 Markdown 渲染预览")
        color = theme.tokens().get("text", "#222222")
        self.mode_btn.setIcon(_mode_icon("edit" if p else "view", color))

    # ---------------- Qt 事件 ----------------
    def showEvent(self, e):
        super().showEvent(e)
        self._prime_timer.start(0)   # 首屏就按应用动作摆好 AI 工具栏

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._sync_orientation()
