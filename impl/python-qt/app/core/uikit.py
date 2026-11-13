"""跨应用复用控件（PRD APP-R1 / APP-R11）。

只放「每个应用都会用到」的东西，避免各写一套：

- `MarkdownView`  Markdown 预览（与问答答案同一套渲染与主题色）
- `ListDetailPage` 左列表 + 右详情的两栏骨架
- `FailurePage`   应用加载失败时的占位页
"""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QLabel, QListWidget,
    QTextBrowser, QVBoxLayout, QWidget,
)

from .. import mdrender
from .plugin import AppContext

AI_ACTIONS = {"no_model", "no_key", "auth", "bad_url"}

# 「点击预览里的图片看原图」由宿主装配（内核不 import app.ui，分层约束见 APP-R1）。
# 没装时不弹窗，图片仍然正常显示。
_image_viewer = None


def set_image_viewer(fn):
    """`fn(QImage, parent)`：装配图片查看器。由 ui 层在启动时调用一次。"""
    global _image_viewer
    _image_viewer = fn


def insert_block_text(edit, text: str):
    """把一段文本插到光标处，并保证它**独占一行**。

    裸 `cursor.insertText()` 会让「- 要点一」直接粘在原句前面（变成
    「- 要点一第一段」），用户还得手动补换行。AI 结果是整段内容，
    不是句中补字，所以前后需要时就补 `\\n`。
    """
    text = (text or "").strip()
    if not text:
        return
    cur = edit.textCursor()
    block = cur.block().text()
    pos = cur.positionInBlock()
    lead = "" if pos <= 0 else "\n"
    tail = "" if pos >= len(block) else "\n"
    cur.insertText(lead + text + tail)
    edit.setTextCursor(cur)


class MarkdownView(QTextBrowser):
    """只读 Markdown 视图：记住原文，主题切换后重新渲染（APP-R7）。

    v3.64 起额外发 `edit_requested`（双击普通正文）：应用正文默认就是这层
    只读渲染，想改得有个顺手的入口。只发信号、不吞事件，也不碰单击——
    预览里的选中复制、点开图片与外链必须原样保留。
    """

    edit_requested = pyqtSignal()

    def __init__(self, parent=None, object_name="DocView", base=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setOpenExternalLinks(True)
        self.setFrameShape(QFrame.NoFrame)
        self._md = ""
        # 正文里 `media/…` 图片的基准目录（应用数据目录）；放在构造期定死，
        # 页面各处 set_markdown 不用每次都记得传，theme 重渲染也不会忘记。
        self._base = base
        self._img_full = {}     # 资源名 → 原图（预览里缩过/裁过，点开看这张）

    def set_markdown(self, md: str, base=None):
        """`base` 用于解析正文里的 `media/…` 相对图片路径；不传则沿用构造期/上次的。"""
        self._md = md or ""
        if base is not None:
            self._base = base
        self._img_full = mdrender.apply_to(self, self._md, base=self._base) or {}

    def markdown(self) -> str:
        return self._md

    def apply_theme(self):
        if self._md:
            self._img_full = mdrender.apply_to(self, self._md, base=self._base) or {}

    # ---------------- 进入编辑（NS-15 / MM-12） ----------------
    def mouseDoubleClickEvent(self, e):
        """双击普通正文 → 请求切到编辑态；图片 / 外链那一下不算。

        不 `accept()`、不吃掉事件：QTextBrowser 的双击选词照旧，
        连没连信号由应用自己决定（问答答案区也用这个视图，但不会连）。
        """
        if e.button() == Qt.LeftButton and not self.anchorAt(e.pos()):
            self.edit_requested.emit()
        super().mouseDoubleClickEvent(e)

    # ---------------- 图片：点击看原图 ----------------
    def mouseReleaseEvent(self, e):
        """点在图片上就弹原图，不再交给 QTextBrowser（免得它当外链去打开）。"""
        if e.button() == Qt.LeftButton:
            href = self.anchorAt(e.pos())
            if href.startswith("mdimg:") and self.show_image(href):
                e.accept()
                return
        super().mouseReleaseEvent(e)

    def show_image(self, key) -> bool:
        img = self._img_full.get(key)
        if img is None or img.isNull() or _image_viewer is None:
            return False
        _image_viewer(img, self)
        return True


class ListDetailPage(QWidget):
    """左列表（300px，白底 + 一条分隔线）+ 右详情的共用骨架（NS-1 / MM-1）。"""

    LIST_WIDTH = 300

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        left = QWidget(self)
        left.setObjectName("AppPanel")
        left.setFixedWidth(self.LIST_WIDTH)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(12, 12, 12, 10)
        lv.setSpacing(8)
        self.left_layout = lv
        self.left_header = QHBoxLayout()
        self.left_header.setSpacing(6)
        lv.addLayout(self.left_header)
        self.list = QListWidget(left)
        self.list.setObjectName("SessList")
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        lv.addWidget(self.list, 1)
        self.left_footer = QHBoxLayout()
        self.left_footer.setSpacing(6)
        lv.addLayout(self.left_footer)
        root.addWidget(left)

        right = QWidget(self)
        self.right_layout = QVBoxLayout(right)
        self.right_layout.setContentsMargins(18, 14, 18, 12)
        self.right_layout.setSpacing(10)
        self.detail_header = QHBoxLayout()
        self.detail_header.setSpacing(8)
        self.right_layout.addLayout(self.detail_header)
        root.addWidget(right, 1)

    # 便捷方法：左右栏常用小部件
    def list_hint(self, text=""):
        lab = QLabel(text, self, objectName="AppMeta")
        self.left_footer.addWidget(lab)
        return lab


class FailurePage(QWidget):
    """应用页面构造失败时的占位页：说明原因 + 让用户能切走。"""

    def __init__(self, app_name, detail="", parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(32, 32, 32, 32)
        v.addStretch(1)
        title = QLabel(f"⚠️ 「{app_name}」加载失败", self)
        title.setObjectName("SectionTitle")
        title.setAlignment(Qt.AlignCenter)
        v.addWidget(title)
        desc = QLabel(detail or "插件抛出异常，其它应用不受影响。", self)
        desc.setObjectName("Muted")
        desc.setAlignment(Qt.AlignCenter)
        desc.setWordWrap(True)
        v.addWidget(desc)
        hint = QLabel("可从左侧导航切换到其它页面；详细堆栈见 app.log。", self)
        hint.setObjectName("Tiny")
        hint.setAlignment(Qt.AlignCenter)
        v.addWidget(hint)
        v.addStretch(1)
