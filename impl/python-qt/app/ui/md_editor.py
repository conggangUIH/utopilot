"""Markdown 预览 / 编辑双态共享控件（PRD APP-R15 / APP-R16 / TA-23 / v3.64~v3.66）。

三个组件应用（笔记 / 备忘录 / 脚手架模板）的正文区曾经各写一份
`QStackedWidget` + `QButtonGroup` + `_set_mode()`，默认态、按钮文案、
双击行为、空态提示很容易三处分叉。v3.64 把显示收成一份；v3.66 又把
`TextSurface` 收成一份——取文、按范围回写、防误写版本号、✨ 菜单弹出位置
在这三个应用里原本逐字相同，真正属于应用的只有 `MarkdownAI` 的五项元数据。

边界（APP-R16 / TA-23）：
- 控件只经 `AppContext` 的 `text_ai` / `text_menu_for` / `toast` 窄接口工作，
  **不新开 AI 请求链路**：动作仍由 `AssistHost` / `TextAssistant` 执行；
- 控件**不碰落盘**：采纳写回只改 editor，末尾发 `aiApplied` 信号交页面 `_flush()`；
- 控件不认识 Controller、不拼 messages、不建面板、不读写 repo。

设计要点：
- 出厂默认**预览**（渲染后的 Markdown，只读），点模式按钮或双击正文才进编辑；
- 模式按钮与 ✨ AI 按钮都是内存绘制 / 主题取色，不落盘、不进 qrc；
- 空正文给可行动提示，但提示**不写进** `MarkdownView._md`，预览始终可见，
  这样 `AssistHost.visible_surfaces()` 不会把文本面判成不可见（TA-22）；
- `editor` / `preview` / `stack` 公开，应用与既有自检可以沿用既有引用。
"""
from dataclasses import dataclass, field
from typing import Any, Dict, Tuple

from PyQt5.QtCore import QPoint, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QTextCursor
from PyQt5.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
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


class MarkdownSurface(TextSurface):
    """`MarkdownPreviewEditor` 内建的唯一文本面（v3.66 / TA-23）。

    notes / memo / `_template` 曾各写一份逐字相同的子类；差异收敛到
    `MarkdownAI` 元数据后，这里就是全仓唯一的取文与回写实现。
    """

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
        self._sel = None          # 选区快照
        self._blk = None          # 段落快照
        self._scope = ""          # 最近一次取文实际用的范围

    # ---------- 取文 ----------
    def widget(self):
        # TA-22：预览态必须返回当前可见控件，否则 visible_surfaces() 把
        # 整个文本面判为不可见，命令面板 / 浮条 / AI 菜单会一起消失。
        return self.box.ai_widget()

    def text(self):
        self._scope = "document"
        return self.box.text()

    def selection(self):
        if self.box.is_preview():
            # 渲染文档回不到源码位置：预览态一律「无选中 → 整篇」（TA-21）。
            self._scope = "document"
            self._sel = None
            return ""
        cur = self.box.editor.textCursor()
        if not cur.hasSelection():
            self._sel = None
            return ""
        self._scope = "selection"
        self._sel = QTextCursor(cur)      # 快照：点浮条按钮时焦点会动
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

    # ---------- 语义 ----------
    def constraints(self):
        return dict(self.cfg.constraints or {})

    def revision(self):
        return self.box.revision()

    # ---------- 回写 ----------
    def apply(self, text, mode):
        return self.box.apply_text(text, mode, self)


class MarkdownPreviewEditor(QWidget):
    """只读渲染 / 源码编辑双态控件；默认预览，且自带 AI 文本面（APP-R15 / APP-R16）。

    对外接口：`text()` / `set_text()` / `set_document_key()` / `set_base()` /
    `set_image_sink()` / `is_preview()` / `set_mode()` / `apply_theme()` /
    `mode_button()` / `ai_button()` / `surface()` / `ai_widget()`，
    加 `modeChanged(bool)` / `textChanged()` / `aiApplied()` 三个信号。
    """

    modeChanged = pyqtSignal(bool)
    textChanged = pyqtSignal()
    aiApplied = pyqtSignal()          # 采纳写回完成；页面据此立即落盘

    def __init__(self, parent=None, base=None, default_preview=True,
                 empty_hint="还没有内容", object_name="MarkdownPreviewEditor",
                 ctx=None, ai=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self._ctx = ctx
        self._ai_cfg = ai if ai is not None else MarkdownAI()
        self._rev = 0                 # 内容版本：换条目 / 加载 / 改稿 / 采纳都会递增
        self._doc_key = ""            # 当前条目标识：空表示「没有可写回的正文」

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
        self.editor.textChanged.connect(self._bump_revision)
        self.stack.addWidget(self.editor)

        self.preview.edit_requested.connect(lambda: self.set_mode(False))

        # ---- 两枚按钮：交给应用嵌进自己的工具条（控件不改应用布局） ----
        self.mode_btn = QPushButton(self, objectName="GhostMini")
        self.mode_btn.setIconSize(QSize(16, 16))
        self.mode_btn.clicked.connect(lambda: self.set_mode(not self.is_preview()))
        self.ai_btn = QPushButton("✨ AI", self, objectName="GhostMini")
        self.ai_btn.setToolTip("对选中的文字或整篇做 AI 加工")
        self.ai_btn.clicked.connect(self._show_ai_menu)

        # ---- 内建文本面：只在有宿主上下文时注册 ----
        self._surface = MarkdownSurface(self, self._ai_cfg)
        if ctx is not None and getattr(ctx, "text_ai", None) is not None:
            ctx.text_ai.attach(self._surface)

        self.set_mode(bool(default_preview), notify=False)

    # ---------------- 对外接口 ----------------
    def mode_button(self):
        """返回模式按钮，由应用放进自己的动作行（控件不擅自改应用布局）。"""
        return self.mode_btn

    def ai_button(self):
        """返回 ✨ AI 按钮；菜单、surface、动作执行全在控件 / 宿主里。"""
        return self.ai_btn

    def surface(self):
        """本控件内建的文本面。应用可留别名，宿主与验收不必改。"""
        return self._surface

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
        self._rev += 1                    # 换条目 / 重新加载也算内容变了
        if self.is_preview():
            self.preview.set_markdown(md)
        self._sync_empty(md)

    def set_document_key(self, key):
        """切换条目时告诉控件当前是哪一条（revision 的一部分、空则拒写）。"""
        self._doc_key = str(key or "")
        self._rev += 1

    def revision(self):
        """TA-11：结果卡发起时记下它，采纳前比对，防止盖到别的条目上。"""
        return f"{self._doc_key}:{self._rev}"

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

    # ---------------- AI ----------------
    def _show_ai_menu(self):
        """工具栏 ✨：向宿主要一份动作菜单，在按钮下方弹出（TA-3 / TA-23）。

        控件不知道有哪些动作、也不知道点了之后怎么请求——那些都在宿主。
        它只回答一件事：哪个控件是当前正文（`MarkdownSurface`）。
        """
        if self._ctx is None:
            return
        menu = self._ctx.text_menu_for(self.ai_widget(), self)
        if menu is None:
            self._ctx.toast("文字助手不可用", "warn")
            return
        if not menu.actions():
            menu.deleteLater()
            return
        menu.exec_(self.ai_btn.mapToGlobal(QPoint(0, self.ai_btn.height() + 4)))
        menu.deleteLater()          # 每次点击都新建菜单，用完就回收

    def apply_text(self, text, mode, surface):
        """把 AI 结果写回 editor；三种模式都由动作声明决定（TA-19 / TA-23）。

        只发 `aiApplied`，不碰 repo / 不写磁盘：`textChanged` 会让页面按既有
        防抖标脏，页面连 `aiApplied` 后立即 `_flush()`。
        """
        if not self._doc_key:
            return False
        ed = self.editor
        if mode == MODE_REPLACE:
            # 按本次实际取文范围决定替换哪儿：整篇、选区、还是一段。
            # 只看 mode 不够——`polish` 在没选中时会走整篇，若这里当成
            # 局部替换，用户会看着整篇被改却只换了中间一句。
            if surface._scope == "selection" and surface._sel is not None:
                QTextCursor(surface._sel).insertText(text)
            elif surface._scope == "paragraph" and surface._blk is not None:
                QTextCursor(surface._blk).insertText(text)
            else:
                # 不用 setPlainText：它会清空撤销栈，让「采纳整篇重写」无法撤回，
                # 还会把光标弹回文档开头（TA-12 / TA-19）。
                cur = QTextCursor(ed.document())
                cur.select(QTextCursor.Document)
                cur.insertText(text)
        elif mode == MODE_INSERT:
            insert_block_text(ed, text)
        elif mode == MODE_APPEND:
            # 用光标追加，不用 setPlainText：后者会把光标重置到文档开头、
            # 清空撤销栈——就地建议按 Tab 采纳后用户会突然「跳回开头」，
            # 而且这一次采纳无法撤销（TA-15）。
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
        self.aiApplied.emit()
        return True

    # ---------------- 内部 ----------------
    def _bump_revision(self):
        """用户改稿 / AI 采纳都会让旧结果卡过期（TA-11）。"""
        self._rev += 1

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
