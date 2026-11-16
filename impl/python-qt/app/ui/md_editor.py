"""Markdown 通用编辑控件（PRD APP-R15~R23 / TA-22~TA-28 / v3.64~v4.0）。

三个组件应用（笔记 / 备忘录 / 脚手架模板）的正文区曾经各写一份
`QStackedWidget` + `QButtonGroup` + `_set_mode()`；v3.64 收成一份显示，
v3.66 又把 `TextSurface` 收成一份，v3.67 把它补成「一行接入通用件」。

v4.0（APP-R22 / APP-R23）把主视图反转成**真正的所见即所得**，并向 Typora
的 Markdown 支持层面对齐：编辑器里放的是 `QTextDocument` 富文本，`#` / `**`
等标记根本不出现，光标直接落在渲染结果上改字；行首敲触发符立即转换块类型。
标准 Markdown 只存在于「源码」视图与落盘格式。`md_document.py` 负责双向转换，
语义写进格式属性，所以工具带格式、AI 写回、源码往返都稳定。

边界（APP-R16 / APP-R19 / TA-23 / TA-25）：
- 控件只经 `AppContext` 的 `text_ai` / `text_menu_for` / `toast` 窄接口工作；
  **AI 工具栏不新开执行链**——按钮点击时向宿主要一张新菜单，按动作 id 找到
  对应 `QAction` 后 `emit` 菜单的 `triggered`，由菜单自己的回调走 `TextAssistant`；
- 控件**不碰落盘**：采纳写回只改文档，末尾发 `aiApplied` 交页面 `_flush()`；
- 控件不认识 Controller、不拼 messages、不建面板、不读写 repo。
"""
from dataclasses import dataclass, field
from typing import Any, Dict, Tuple

from PyQt5.QtCore import QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor, QFont, QIcon, QPainter, QPen, QPixmap, QTextCharFormat,
    QTextCursor, QTextDocument, QTextListFormat,
)
from PyQt5.QtWidgets import (
    QAction, QActionGroup, QApplication, QHBoxLayout, QLabel, QPushButton,
    QSplitter, QToolBar, QVBoxLayout, QWidget,
)

from .. import theme
from ..core.text_ai import MODE_APPEND, MODE_INSERT, MODE_REPLACE, TextSurface
from ..core.uikit import MarkdownView
from .md_document import (
    CODE_FONT, KIND_CODE, KIND_HEAD, KIND_HR, KIND_LIST, KIND_PARA, KIND_QUOTE,
    KIND_TASK, M_BOLD, M_CODE, M_ITALIC, M_LINK, M_STRIKE, _PROP_CHECKED,
    _PROP_INDENT, _PROP_KIND, _PROP_LEVEL, _PROP_LINK, _PROP_LIST_INDEX,
    _PROP_MARKS, DocStyle, apply_markdown, block_markdown, build_document,
    selection_markdown, to_markdown,
)
from .widgets import MediaTextEdit


def _mode_icon(kind, color):
    """画一枚 20px 模式图标：铅笔 = 去源码，左箭头 = 回主视图。"""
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


# 源码视图里常用格式仍是「插标记」；主视图里改成设置语义属性（见 _format_rich）。
FORMAT_SPECS = (
    ("bold", "B", "加粗：把选区变粗（源码视图插入 **…**）"),
    ("italic", "I", "斜体：把选区变斜（源码视图插入 *…*）"),
    ("heading", "H", "二级标题：把当前行设为标题"),
    ("ulist", "•", "无序列表：把当前行设为列表项"),
    ("olist", "1.", "有序列表：把当前行设为编号项"),
    ("quote", ">", "引用：把当前行设为引用"),
    ("code", "<>", "行内代码：把选区设为等宽代码"),
    ("link", "链", "链接：把选区设为链接文字"),
    ("para", "¶", "正文：清除当前行的标题 / 引用 / 列表格式"),
)
_WRAP = {
    "bold": ("**", "**"),
    "italic": ("*", "*"),
    "code": ("`", "`"),
    "link": ("[", "](https://)"),
}
_PREFIX = {"heading": "## ", "ulist": "- ", "olist": "1. ", "quote": "> "}
# 行首触发符（APP-R23）：按空格触发；键 = 输入的前缀，值 = (块类型, 额外属性)
_SPACE_TRIGGERS = (
    ("######", KIND_HEAD, {"level": 6}),
    ("#####", KIND_HEAD, {"level": 5}),
    ("####", KIND_HEAD, {"level": 4}),
    ("###", KIND_HEAD, {"level": 3}),
    ("##", KIND_HEAD, {"level": 2}),
    ("#", KIND_HEAD, {"level": 1}),
    ("1.", KIND_LIST, {"list_index": 1}),
    ("-", KIND_LIST, {"list_index": 0}),
    ("*", KIND_LIST, {"list_index": 0}),
    ("+", KIND_LIST, {"list_index": 0}),
    (">", KIND_QUOTE, {}),
)


@dataclass(frozen=True)
class MarkdownAI:
    """应用交给控件的 AI 元数据（APP-R16 / TA-23）。"""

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
        # 三视图共用同一个编辑器控件（只是换文档），恒可见。
        return self.box.ai_widget()

    def text(self):
        self._scope = "document"
        return self.box.text()

    def selection(self):
        cur = self.box.editor.textCursor()
        if not cur.hasSelection():
            self._sel = None
            return ""
        self._scope = "selection"
        self._sel = QTextCursor(cur)
        if self.box.is_source():
            return cur.selectedText()
        return selection_markdown(cur)

    def block(self):
        cur = self.box.editor.textCursor()
        self._scope = "paragraph"
        self._blk = QTextCursor(cur)
        self._blk.select(QTextCursor.BlockUnderCursor)
        if self.box.is_source():
            return cur.block().text()
        return block_markdown(cur.block())

    def constraints(self):
        return dict(self.cfg.constraints or {})

    def variables(self):
        return dict(self.box.variables())

    def auto_apply(self):
        """v3.68（TA-27）：可写回动作收完直接覆盖正文，走同一条 adopt() 链路。"""
        return True

    def revision(self):
        return self.box.revision()

    def apply(self, text, mode):
        return self.box.apply_text(text, mode, self)


class MarkdownPreviewEditor(QWidget):
    """平台级 Markdown 通用编辑控件（所见即所得 / 对照 / 源码 + AI + 工具带）。

    对外接口：`text()` / `set_text()` / `set_document_key()` / `set_base()` /
    `set_image_sink()` / `bind()` / `is_preview()` / `set_mode()` / `set_view()` /
    `set_live_preview()` / `set_ai_bar_visible()` / `apply_theme()` /
    `mode_button()` / `ai_button()` / `live_button()` / `toolbar()` /
    `surface()` / `ai_widget()`，加 `modeChanged(bool)` / `textChanged()` /
    `aiApplied()` / `viewChanged(str)` 信号。
    """

    modeChanged = pyqtSignal(bool)
    textChanged = pyqtSignal()
    aiApplied = pyqtSignal()
    viewChanged = pyqtSignal(str)

    VIEW_PREVIEW = "preview"
    VIEW_SPLIT = "split"
    VIEW_SOURCE = "source"
    LIVE_DELAY = 300
    NARROW_WIDTH = 620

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
        self._view = self.VIEW_PREVIEW if default_preview else self.VIEW_SOURCE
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

        self.editor.set_key_hooks(self._key_before, self._key_after)
        self.editor.set_input_method_hook(self._input_after)

        self._sync_view(emit=False)
        self._apply_live_visibility(render=False)
        self._sync_button()
        self._sync_edit_actions()

    # ---------------- 视图 ----------------
    def _build_views(self, root, base, empty_hint):
        self.body_host = QWidget(self)
        hv = QVBoxLayout(self.body_host)
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(6)

        self.empty_row = QWidget(self.body_host)
        eh = QHBoxLayout(self.empty_row)
        eh.setContentsMargins(0, 0, 0, 0)
        eh.setSpacing(8)
        eh.addStretch(1)
        self.empty_label = QLabel(empty_hint, self.empty_row, objectName="AppMeta")
        eh.addWidget(self.empty_label)
        self.empty_edit_btn = QPushButton("开始写", self.empty_row, objectName="GhostMini")
        self.empty_edit_btn.clicked.connect(lambda: self.editor.setFocus())
        eh.addWidget(self.empty_edit_btn)
        eh.addStretch(1)
        hv.addWidget(self.empty_row)

        self.splitter = QSplitter(Qt.Horizontal, self.body_host)
        self.splitter.setObjectName("MdSplitter")
        self.splitter.setChildrenCollapsible(False)

        self.editor = MediaTextEdit(self.splitter)
        self.editor.setObjectName("MdEditor")
        self.editor.setPlaceholderText("直接在这里改，格式会自动套用")

        # 两份文档各有自己的撤销栈：主视图是富文本，源码是纯 Markdown。
        # setParent(editor) 让 Qt 父子树持有文档，避免 Python GC 与 Qt 析构
        # 交错造成随机段错误（自检里几十个编辑器累积后稳定复现）。
        self._rich_doc = build_document("", font=self.font())
        self._source_doc = QTextDocument(self.editor)
        self._source_doc.setPlainText("")
        self._source_doc.clearUndoRedoStacks()
        self._rich_doc.setParent(self.editor)
        self.editor.setDocument(self._rich_doc)
        self.editor.set_markdown_inserter(self._insert_markdown_chunk)

        self.live = MarkdownView(self.splitter, base=base, object_name="MdLive")
        self.preview = self.live       # 兼容别名：真渲染视图（只在「对照」可见）
        self.splitter.addWidget(self.editor)
        self.splitter.addWidget(self.live)
        self.splitter.setSizes([1, 1])
        hv.addWidget(self.splitter, 1)
        root.addWidget(self.body_host, 1)

        self.editor.textChanged.connect(self.textChanged.emit)
        self.editor.textChanged.connect(self._on_editor_changed)
        self.editor.textChanged.connect(self._bump_revision)
        self.live.edit_requested.connect(lambda: self.editor.setFocus())

    # ---------------- 工具带 ----------------
    def _build_toolbar(self, root, show_ai_bar):
        self.mode_btn = QPushButton(self, objectName="GhostMini")
        self.mode_btn.setIconSize(QSize(16, 16))
        self.mode_btn.clicked.connect(lambda: self.set_view(
            self.VIEW_SOURCE if self.is_preview() else self.VIEW_PREVIEW))
        self.mode_btn.hide()
        self.live_btn = QPushButton("同屏", self, objectName="GhostMini")
        self.live_btn.setCheckable(True)
        self.live_btn.setChecked(True)
        self.live_btn.clicked.connect(lambda: self.set_live_preview(not self._live))
        self.live_btn.hide()

        self.ai_btn = QPushButton("✨ AI", self, objectName="GhostMini")
        self.ai_btn.setToolTip("对选中的文字或整篇做 AI 加工")
        self.ai_btn.clicked.connect(self._show_ai_menu)
        if not self._ai_ready:
            self.ai_btn.setEnabled(False)
            self.ai_btn.setToolTip("这个应用没有接入 AI 文字助手（缺少应用上下文）")

        self.ai_bar = QToolBar(self)
        self.ai_bar.setObjectName("MdAiBar")
        self.ai_bar.setMovable(False)
        self.ai_bar.setFloatable(False)
        self.ai_bar.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.ai_bar.setContentsMargins(0, 0, 0, 0)
        self.ai_bar.addWidget(self.ai_btn)
        self.ai_bar.addSeparator()
        self.ai_bar.setVisible(bool(show_ai_bar) and self._ai_ready)

        self.edit_bar = QToolBar(self)
        self.edit_bar.setObjectName("MdEditBar")
        self.edit_bar.setMovable(False)
        self.edit_bar.setFloatable(False)
        self.edit_bar.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.edit_bar.setContentsMargins(0, 0, 0, 0)

        self.view_group = QActionGroup(self)
        self.view_group.setExclusive(True)
        self._view_actions = {}
        for key, label, tip in (
            (self.VIEW_PREVIEW, "所见即所得", "渲染结果本身可直接编辑，看不到 Markdown 标记"),
            (self.VIEW_SPLIT, "对照", "左主视图、右真渲染：看图片 / 表格 / Mermaid 的实际效果"),
            (self.VIEW_SOURCE, "源码", "标准 Markdown 源文件：可查看、可精确修改"),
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
        self.revert_act.setToolTip("还原到打开这条时的原文（可再撤销回来）")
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
            act.setCheckable(key in ("bold", "italic", "code", "link"))
            act.setToolTip(tip)
            act.triggered.connect(lambda checked=False, k=key: self._format(k))
            self.edit_bar.addAction(act)
            self._format_actions[key] = act
        self.edit_bar.addSeparator()

        self.copy_source_act = QAction("复制源码", self.edit_bar)
        self.copy_source_act.setToolTip("把这篇的 Markdown 源文件原样复制到剪贴板")
        self.copy_source_act.triggered.connect(self.copy_source)
        self.edit_bar.addAction(self.copy_source_act)

        root.insertWidget(0, self.ai_bar)
        root.insertWidget(1, self.edit_bar)

    # ---------------- 一行接入 ----------------
    def bind(self, on_save=None, on_dirty=None, on_image=None, on_mode=None):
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
        return self.ai_bar

    def ai_button(self):
        return self.ai_btn

    def mode_button(self):
        return self.mode_btn

    def live_button(self):
        return self.live_btn

    def surface(self):
        return self._surface

    def ai_widget(self):
        return self.editor

    def is_preview(self):
        return self._view == self.VIEW_PREVIEW

    def is_source(self):
        return self._view == self.VIEW_SOURCE

    def view(self):
        return self._view

    # ---------------- 正文 ----------------
    def text(self):
        """唯一对外文本：永远是标准 Markdown，与当前视图无关。"""
        if self.is_source():
            return self._source_doc.toPlainText()
        return to_markdown(self._rich_doc)

    def set_text(self, md, key=None):
        if key is not None:
            self.set_document_key(key)
        md = md or ""
        self._snapshot = md
        self.editor.blockSignals(True)
        self._source_doc.setPlainText(md)
        self._source_doc.clearUndoRedoStacks()
        self._rich_doc = build_document(md, font=self.editor.font())
        self._rich_doc.setParent(self.editor)
        self._rich_doc.clearUndoRedoStacks()
        self.editor.setDocument(self._source_doc if self.is_source() else self._rich_doc)
        self.editor.blockSignals(False)
        self._rev += 1
        self._live_timer.stop()
        if self._view == self.VIEW_SPLIT:
            self.live.set_markdown(md)
        self._sync_empty(md)
        self._sync_edit_actions()
        self._sync_format_buttons()

    def set_document_key(self, key):
        self._doc_key = str(key or "")
        self._rev += 1

    def revision(self):
        return f"{self._doc_key}:{self._rev}"

    def set_base(self, path):
        self._base = path
        self.live.set_markdown(self.live.markdown(), base=path)

    def set_image_sink(self, fn):
        self.editor.set_image_sink(fn)

    def copy_source(self):
        QApplication.clipboard().setText(self.text())

    # ---------------- 模板参数（APP-R20 / TA-26） ----------------
    def variables(self):
        return dict(self._variables)

    def set_variables(self, data):
        self._variables = dict(data or {})
        return self

    def set_variable(self, key, value):
        self._variables[str(key)] = value
        return self

    # ---------------- 视图切换 ----------------
    def set_mode(self, preview, notify=True):
        self.set_view(self.VIEW_PREVIEW if preview else
                      (self.VIEW_SPLIT if self._live else self.VIEW_SOURCE),
                      notify=notify)

    def set_live_preview(self, on):
        on = bool(on)
        self._live = on
        self.live_btn.blockSignals(True)
        self.live_btn.setChecked(on)
        self.live_btn.blockSignals(False)
        act = getattr(self, "_view_actions", {}).get(self.VIEW_SPLIT)
        if act is not None:
            act.setVisible(on)
        if not on and self._view == self.VIEW_SPLIT:
            self.set_view(self.VIEW_PREVIEW)
            return
        self._apply_live_visibility()
        self._sync_view(emit=False)

    def live_preview(self):
        return self._live

    def set_view(self, view, notify=True):
        if view not in (self.VIEW_PREVIEW, self.VIEW_SPLIT, self.VIEW_SOURCE):
            return
        if view == self.VIEW_SPLIT and not self._live:
            view = self.VIEW_SOURCE
        changed = view != self._view
        old_block = self.editor.textCursor().blockNumber()

        # 换文档前先把当前视图同步成 Markdown，另一视图据此重建。
        md = self.text()
        if self.is_source():
            self._rich_doc = build_document(md, font=self.editor.font())
            self._rich_doc.setParent(self.editor)
        else:
            self._source_doc.setPlainText(md)
            self._source_doc.clearUndoRedoStacks()

        self._view = view
        doc = self._source_doc if view == self.VIEW_SOURCE else self._rich_doc
        self.editor.blockSignals(True)
        self.editor.setDocument(doc)
        cursor = QTextCursor(doc)
        block = doc.findBlockByNumber(min(old_block, doc.blockCount() - 1))
        if block.isValid():
            cursor.setPosition(block.position())
        self.editor.setTextCursor(cursor)
        self.editor.blockSignals(False)

        self._apply_live_visibility()
        self._sync_view(emit=False)
        self._sync_edit_actions()
        self._sync_button()
        self._sync_format_buttons()
        self.refresh_ai_actions()
        if changed and notify:
            self.viewChanged.emit(view)
            self.modeChanged.emit(view == self.VIEW_PREVIEW)

    def set_ai_bar_visible(self, on):
        self.ai_bar.setVisible(bool(on) and self._ai_ready)

    def ai_bar_visible(self):
        return self.ai_bar.isVisible()

    def apply_theme(self):
        self.live.apply_theme()
        md = self.text()
        self._rich_doc = build_document(md, font=self.editor.font())
        self._rich_doc.setParent(self.editor)
        if not self.is_source():
            self.editor.blockSignals(True)
            self.editor.setDocument(self._rich_doc)
            self.editor.blockSignals(False)
        self._sync_button()

    # ---------------- AI ----------------
    def _toast(self, text, level="warn"):
        fn = getattr(self._ctx, "toast", None) if self._ctx is not None else None
        if callable(fn):
            fn(text, level)

    def _show_ai_menu(self):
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
        self._sync_ai_bar(items)
        menu.exec_(self.ai_btn.mapToGlobal(QPoint(0, self.ai_btn.height() + 4)))
        menu.deleteLater()

    def refresh_ai_actions(self):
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
                    menu.triggered.emit(a)
                    return
            self._toast("这个动作当前不可用，请从 ✨ 菜单里重新选", "warn")
        finally:
            menu.deleteLater()

    def apply_text(self, text, mode, surface):
        """AI 结果（Markdown）按 mode 写回当前视图的文档（TA-28）。"""
        if not self._doc_key:
            return False
        doc = self._source_doc if self.is_source() else self._rich_doc
        cur = QTextCursor(doc)

        if mode == MODE_REPLACE:
            if surface._scope == "selection" and surface._sel is not None:
                a = max(0, min(surface._sel.selectionStart(), doc.characterCount() - 1))
                b = max(a, min(surface._sel.selectionEnd(), doc.characterCount() - 1))
                cur.setPosition(a)
                cur.setPosition(b, QTextCursor.KeepAnchor)
            elif surface._scope == "paragraph" and surface._blk is not None:
                a = max(0, min(surface._blk.selectionStart(), doc.characterCount() - 1))
                b = max(a, min(surface._blk.selectionEnd(), doc.characterCount() - 1))
                cur.setPosition(a)
                cur.setPosition(b, QTextCursor.KeepAnchor)
            else:
                cur.select(QTextCursor.Document)
            if self.is_source():
                cur.beginEditBlock()
                cur.insertText(text)
                cur.endEditBlock()
            else:
                self._insert_parsed(cur, text)
        elif mode == MODE_INSERT:
            if self.is_source():
                self._insert_source_block(cur, text)
            else:
                self._insert_parsed(cur, text)
        elif mode == MODE_APPEND:
            body = self.text()
            sep = "" if not body.strip() or body.endswith("\n") else "\n\n"
            cur.movePosition(QTextCursor.End)
            if self.is_source():
                cur.beginEditBlock()
                cur.insertText(sep + text.strip() + "\n")
                cur.endEditBlock()
            else:
                self._insert_parsed(cur, sep + text.strip() + "\n")
        else:
            return False

        # 写回用的是独立 QTextCursor，必须把结果位置同步回编辑器可见光标，
        # 否则采纳后光标留在原处（APPEND 尤其明显，TA-19）
        if self.editor.document() is doc:
            end = cur.position()
            visible = self.editor.textCursor()
            visible.setPosition(min(end, doc.characterCount() - 1))
            self.editor.setTextCursor(visible)

        surface._sel = None
        surface._blk = None
        if self._view == self.VIEW_SPLIT:
            self._live_timer.stop()
            self._render_live()
        self.aiApplied.emit()
        return True

    def _insert_parsed(self, cur, md):
        apply_markdown(cur, md, font=self.editor.font())

    def _insert_source_block(self, cur, text):
        cur.beginEditBlock()
        try:
            if cur.block().length() > 1:
                cur.insertText("\n")
            cur.insertText(text)
            if not text.endswith("\n"):
                cur.insertText("\n")
        finally:
            cur.endEditBlock()

    def _insert_markdown_chunk(self, chunk):
        """图片 sink 插入 Markdown：主视图解析成占位块，源码视图插原文。"""
        cur = self.editor.textCursor()
        if self.is_source():
            self._insert_source_block(cur, chunk)
        else:
            body = cur.block().text()
            pos = cur.positionInBlock()
            head, tail = body[:pos].strip(), body[pos:].strip()
            md = ("\n\n" if head else "") + chunk + ("\n\n" if tail else "\n")
            self._insert_parsed(cur, md)
        self.editor.setFocus()

    # ---------------- 编辑工具 / 回退 ----------------
    def _format(self, kind):
        if self.is_source():
            self._format_source(kind)
        else:
            self._format_rich(kind)
        self._sync_format_buttons()

    def _format_source(self, kind):
        """源码视图仍按老办法插 Markdown 标记（一次可撤）。"""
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
            elif kind == "para":
                self._prefix_lines(cur, "", strip=True)
        finally:
            cur.endEditBlock()
        ed.setFocus()

    def _format_rich(self, kind):
        """主视图直接改语义属性；序列化时才变成 Markdown 标记（APP-R22）。"""
        ed = self.editor
        cur = ed.textCursor()
        st = DocStyle.from_theme(ed.font())
        cur.beginEditBlock()
        try:
            if kind == "bold":
                self._toggle_char(cur, M_BOLD, bold=True)
            elif kind == "italic":
                self._toggle_char(cur, M_ITALIC, italic=True)
            elif kind == "code":
                self._toggle_char(cur, M_CODE, font=CODE_FONT, bg=st.inline_bg)
            elif kind == "link":
                self._toggle_char(cur, M_LINK, link="https://",
                                  fg=st.primary, underline=True)
            elif kind == "heading":
                self._set_block(cur, KIND_HEAD, level=2)
            elif kind == "quote":
                self._set_block(cur, KIND_QUOTE)
            elif kind in ("ulist", "olist"):
                lf = QTextListFormat()
                lf.setStyle(QTextListFormat.ListDecimal if kind == "olist"
                            else QTextListFormat.ListDisc)
                lf.setIndent(1)
                if cur.currentList() is None:
                    cur.createList(lf)
                self._set_block(cur, KIND_LIST,
                                list_index=1 if kind == "olist" else 0,
                                indent=0)
            elif kind == "para":
                self._clear_block(cur, st)
        finally:
            cur.endEditBlock()
        ed.setFocus()

    def _toggle_char(self, cur, bit, bold=False, italic=False,
                     font=None, bg=None, fg=None, underline=False, link=""):
        """行内格式开关：已带该位就去掉，未带就加上（APP-R23）。"""
        fmt = cur.charFormat() if cur.hasSelection() else QTextCharFormat()
        raw = fmt.property(_PROP_MARKS)
        marks = int(raw or 0) if raw is not None else 0
        on = not bool(marks & bit)
        marks = (marks | bit) if on else (marks & ~bit)
        new = QTextCharFormat(fmt)
        new.setProperty(_PROP_MARKS, marks)
        if bit & M_BOLD:
            new.setFontWeight(QFont.Bold if on else QFont.Normal)
        if bit & M_ITALIC:
            new.setFontItalic(on)
        if bit & M_STRIKE:
            new.setFontStrikeOut(on)
        if bit & M_CODE:
            if on:
                new.setFontFamily(font or CODE_FONT)
                if bg is not None:
                    new.setBackground(bg)
            else:
                new.clearBackground()
        if bit & M_LINK:
            new.setAnchor(on)
            new.setFontUnderline(underline and on)
            if on and link:
                new.setAnchorHref(link)
                new.setProperty(_PROP_LINK, link)
            else:
                new.setProperty(_PROP_LINK, "")
        if fg is not None:
            if on:
                new.setForeground(fg)
        if cur.hasSelection():
            cur.mergeCharFormat(new)
        else:
            cur.setCharFormat(new)

    def _set_block(self, cur, kind, **props):
        if cur.currentList() is not None and kind not in (KIND_LIST, KIND_TASK):
            cur.currentList().remove(cur.block())
        bf = cur.blockFormat()
        bf.setProperty(_PROP_KIND, int(kind))
        bf.setLeftMargin(20 if kind == KIND_QUOTE else 0)
        for key, value in props.items():
            bf.setProperty(globals()[f"_PROP_{key.upper()}"], value)
        cur.setBlockFormat(bf)
        self._apply_block_style(cur, kind, props)

    def _apply_block_style(self, cur, kind, props):
        """标题字号等可见样式；设在整块上，但不写进行内语义位。"""
        st = DocStyle.from_theme(self.editor.font())
        f = QTextCharFormat()
        if kind == KIND_HEAD:
            level = int(props.get("level", 1))
            scale = (1.70, 1.45, 1.25, 1.12, 1.0, 1.0)[max(0, min(5, level - 1))]
            f.setFontWeight(QFont.Bold)
            f.setFontPointSize(st.base_pt * scale)
            f.setForeground(st.text)
        elif kind == KIND_QUOTE:
            f.setForeground(st.sub)
        elif kind == KIND_CODE:
            f.setFontFamily(CODE_FONT)
            f.setBackground(st.code_bg)
            f.setForeground(st.code_text)
        else:
            f.setFontPointSize(st.base_pt)
            f.setFontWeight(QFont.Normal)
            f.setForeground(st.text)
        # 标题的视觉加粗 / 代码块的等宽字体都是块语义带来的样式，不是行内标记；
        # 显式写 0 防止序列化回退把它误写成 `# **标题**` 或 `` `code` ``。
        f.setProperty(_PROP_MARKS, 0)
        self._merge_block_char(cur, f)

    def _merge_block_char(self, cur, fmt):
        """给光标所在块整体套字符格式，并保留原光标位置。

        空块也要把格式留在光标上：触发符刚被删掉时块里还没有正文，
        若只 merge 已有字符，随后输入的文字会退回默认字号（标题看起来没转换）。
        """
        pos = cur.position()
        block = cur.block()
        start, end = block.position(), block.position() + block.length() - 1
        if end > start:
            cur.setPosition(start)
            cur.setPosition(end, QTextCursor.KeepAnchor)
            cur.mergeCharFormat(fmt)
            cur.clearSelection()
        target = min(pos, end)
        cur.setPosition(target)
        cur.setCharFormat(fmt)

    def _clear_block(self, cur, st):
        """「正文」动作：标题 / 引用 / 列表清回普通段落（APP-R23）。"""
        if cur.currentList() is not None:
            cur.currentList().remove(cur.block())
        bf = cur.blockFormat()
        bf.setProperty(_PROP_KIND, int(KIND_PARA))
        bf.setLeftMargin(0)
        for prop in (_PROP_LEVEL, _PROP_LIST_INDEX, _PROP_INDENT):
            bf.setProperty(prop, 0)
        cur.setBlockFormat(bf)
        f = QTextCharFormat()
        f.setFontPointSize(st.base_pt)
        f.setFontWeight(QFont.Normal)
        f.setForeground(st.text)
        self._merge_block_char(cur, f)

    def _prefix_lines(self, cur, prefix, strip=False):
        """给选区覆盖到的每一行加前缀 / 清前缀；从后往前插，避免位置偏移。"""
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
            c.select(QTextCursor.BlockUnderCursor)
            text = c.selectedText().rstrip("\n")
            if strip:
                for old in ("## ", "# ", "- ", "1. ", "> "):
                    if text.startswith(old):
                        text = text[len(old):]
                        break
                txt = text
            else:
                txt = prefix + text
            c.insertText(txt)

    def _revert(self):
        """还原到打开这条时的原文；用片段插入保留撤销栈，可再撤销回来。"""
        md = self.text()
        if md == self._snapshot:
            return
        doc = self._source_doc if self.is_source() else self._rich_doc
        cur = QTextCursor(doc)
        cur.select(QTextCursor.Document)
        if self.is_source():
            cur.insertText(self._snapshot)
        else:
            from .md_document import markdown_fragment
            cur.insertFragment(markdown_fragment(self._snapshot,
                                                 font=self.editor.font()))
        self.editor.setTextCursor(cur)
        self.editor.setFocus()

    def _sync_format_buttons(self):
        """光标处格式 → 行内按钮按下态（替代 Typora 的「标记显隐」，§13.3）。"""
        if self.is_source() or not hasattr(self, "_format_actions"):
            for key in ("bold", "italic", "code", "link"):
                act = self._format_actions.get(key)
                if act is not None:
                    act.setChecked(False)
            return
        cur = self.editor.textCursor()
        raw = cur.charFormat().property(_PROP_MARKS)
        marks = int(raw or 0) if raw is not None else 0
        for key, bit in (("bold", M_BOLD), ("italic", M_ITALIC),
                         ("code", M_CODE), ("link", M_LINK)):
            act = self._format_actions.get(key)
            if act is not None:
                act.setChecked(bool(marks & bit))

    # ---------------- 打字即排版（APP-R23 / §13.4） ----------------
    def _key_before(self, e):
        """Tab / Shift+Tab 在列表里升降级；返回 True 表示消费掉。"""
        if self.is_source() or e.key() not in (Qt.Key_Tab, Qt.Key_Backtab):
            return False
        cur = self.editor.textCursor()
        if cur.currentList() is None:
            return False
        bf = cur.blockFormat()
        raw = bf.property(_PROP_INDENT)
        cur_indent = int(raw or 0) if raw is not None else 0
        new_indent = max(0, cur_indent + (1 if e.key() == Qt.Key_Tab else -1))
        if new_indent == cur_indent:
            return True
        cur.beginEditBlock()
        bf.setProperty(_PROP_INDENT, new_indent)
        bf.setLeftMargin(16 + new_indent * 16)
        cur.setBlockFormat(bf)
        cur.endEditBlock()
        return True

    def _key_after(self, e):
        """字符已落盘后检查：行首触发符 → 块类型；列表回车 → 续接 / 退出。"""
        if self.is_source():
            return
        if e.key() in (Qt.Key_Space, Qt.Key_Enter, Qt.Key_Return):
            self._apply_trigger(space=(e.key() == Qt.Key_Space))

    def _input_after(self, e):
        """输入法整段上屏（如 `# 标题`）也按空格触发处理，并保留已上屏正文。"""
        if self.is_source():
            return
        self._apply_trigger(space=True)

    def _apply_trigger(self, space=False):
        cur = self.editor.textCursor()
        if cur.hasSelection():
            return
        block = cur.block()
        text = block.text()
        if not text.strip():
            return
        kind = int(block.blockFormat().property(_PROP_KIND) or 0)
        if space:
            # 只认块首「触发符 + 空格」，正文中间的 `#` 永不触发。
            # 用 startswith 而不是 == ：中文输入法可能把 `# 标题` 一次提交，
            # 这时触发符后面已经有正文了，不能把它一起吃掉。
            for prefix, target, props in _SPACE_TRIGGERS:
                token = prefix + " "
                if text.startswith(token):
                    self._convert_block(block, target, props,
                                        prefix_len=len(token))
                    return
            for token in ("- [ ] ", "- [x] "):
                if text.startswith(token):
                    self._convert_block(block, KIND_TASK,
                                        {"checked": token[3] == "x", "indent": 0},
                                        prefix_len=len(token))
                    return
        else:
            # 回车后基类已建新块、光标在新块：要看的是**上一个块**的内容。
            prev = block.previous()
            if not prev.isValid():
                return
            prev_text = prev.text().strip()
            prev_kind = int(prev.blockFormat().property(_PROP_KIND) or 0)
            if prev_text in ("```", "~~~") and prev_kind == KIND_PARA:
                self._convert_block(prev, KIND_CODE, {"lang": ""})
                return
            if prev_text in ("---", "***", "___") and prev_kind == KIND_PARA:
                self._convert_block(prev, KIND_HR, {})
                return
            # 列表续接（新块继承了列表格式，补语义属性；空项则退出）
            if prev_kind in (KIND_LIST, KIND_TASK) and cur.currentList() is not None:
                self._handle_list_enter(cur, prev_kind, prev.text())

    def _convert_block(self, block, kind, props, prefix_len=None):
        """把当前块换成目标块语义；只删触发符，一次可撤销。

        `prefix_len=None` 用于回车触发的围栏 / 分割线（整行就是标记，要清空）；
        传数字时只吃掉行首触发符，后面的正文原样保留（输入法整段上屏场景）。
        """
        doc = self.editor.document()
        cur = QTextCursor(doc)
        cur.setPosition(block.position())
        if prefix_len is None:
            cur.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
        else:
            cur.setPosition(block.position() + prefix_len,
                            QTextCursor.KeepAnchor)
        cur.beginEditBlock()
        cur.removeSelectedText()
        if kind in (KIND_LIST, KIND_TASK):
            # 触发符转列表必须真建 QTextList，否则只有语义位、看不到项目符号
            lf = QTextListFormat()
            ordered = int(props.get("list_index", 0) or 0) > 0
            lf.setStyle(QTextListFormat.ListDecimal if ordered
                        else QTextListFormat.ListDisc)
            lf.setIndent(1)
            cur.createList(lf)
        self._set_block(cur, kind, **props)
        if kind == KIND_TASK:
            st = DocStyle.from_theme(self.editor.font())
            cur.insertText("☐ ", _char_format_for_box(st))
        cur.endEditBlock()
        self.editor.setTextCursor(cur)

    def _handle_list_enter(self, cur, kind, text):
        """回车后 QTextEdit 已复制了块格式；空项退出列表，否则补语义与任务框。"""
        block = cur.block()
        if not block.text():
            # 空列表项再回车 = 退出列表（APP-R23）
            if cur.currentList() is not None:
                cur.currentList().remove(block)
            bf = block.blockFormat()
            bf.setProperty(_PROP_KIND, int(KIND_PARA))
            bf.setProperty(_PROP_LIST_INDEX, 0)
            bf.setProperty(_PROP_INDENT, 0)
            cur.setBlockFormat(bf)
            self._merge_block_char(cur, QTextCharFormat())
            return
        bf = block.blockFormat()
        raw = bf.property(_PROP_INDENT)
        indent = int(raw or 0) if raw is not None else 0
        bf.setProperty(_PROP_INDENT, indent)
        bf.setProperty(_PROP_KIND, int(kind))
        if kind == KIND_TASK:
            bf.setProperty(_PROP_CHECKED, False)
        else:
            idx = bf.property(_PROP_LIST_INDEX)
            bf.setProperty(_PROP_LIST_INDEX, int(idx or 1) + 1)
        cur.setBlockFormat(bf)
        if kind == KIND_TASK and text.lstrip().startswith("☐"):
            st = DocStyle.from_theme(self.editor.font())
            cur.insertText("☐ ", _char_format_for_box(st))

    # ---------------- 内部 ----------------
    def _sync_edit_actions(self):
        """三视图都可写：格式工具恒可用，撤销 / 重做看当前文档状态。"""
        for act in self._format_actions.values():
            act.setEnabled(True)
        self.undo_act.setEnabled(self.editor.document().isUndoAvailable())
        self.redo_act.setEnabled(self.editor.document().isRedoAvailable())
        self.revert_act.setEnabled(True)

    def _bump_revision(self):
        self._rev += 1

    def _on_editor_changed(self):
        md = self.text()
        if self._view == self.VIEW_SPLIT:
            if not self._live_timer.isActive():
                self._render_live()
            self._live_timer.start()
        self._sync_empty(md)
        self._sync_format_buttons()

    def _render_live(self):
        if self._view == self.VIEW_SPLIT:
            self.live.set_markdown(self.text())

    def _apply_live_visibility(self, render=True):
        show = self._view == self.VIEW_SPLIT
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
        for key, act in self._view_actions.items():
            act.blockSignals(True)
            act.setChecked(key == self._view)
            act.blockSignals(False)
        if emit:
            self.viewChanged.emit(self._view)

    def _sync_button(self):
        p = self.is_preview()
        self.mode_btn.setText("源码" if p else "排版")
        self.mode_btn.setToolTip(
            "查看 Markdown 源文件（主视图里也能直接写）" if p
            else "回到所见即所得主视图")
        color = theme.tokens().get("text", "#222222")
        self.mode_btn.setIcon(_mode_icon("edit" if p else "view", color))

    # ---------------- Qt 事件 ----------------
    def showEvent(self, e):
        super().showEvent(e)
        self._prime_timer.start(0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._sync_orientation()


def _char_format_for_box(st):
    f = QTextCharFormat()
    f.setForeground(st.primary)
    f.setProperty(_PROP_MARKS, 0)
    return f
