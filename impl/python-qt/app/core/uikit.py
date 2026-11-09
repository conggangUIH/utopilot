"""跨应用复用控件（PRD APP-R1 / APP-R11）。

只放「每个应用都会用到」的东西，避免各写一套：

- `MarkdownView`  Markdown 预览（与问答答案同一套渲染与主题色）
- `AIPanel`       流式 AI 面板（停止 / 采用 / 复制 / 无模型引导）
- `ListDetailPage` 左列表 + 右详情的两栏骨架
- `FailurePage`   应用加载失败时的占位页
"""
from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QAbstractItemView, QApplication, QFrame, QHBoxLayout, QLabel, QListWidget,
    QPushButton, QSizePolicy, QTextBrowser, QVBoxLayout, QWidget,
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
    """只读 Markdown 视图：记住原文，主题切换后重新渲染（APP-R7）。"""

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


class AIPanel(QFrame):
    """流式 AI 结果面板。

    交互（NS-6 / MM-4）：**不自动改写**正文，用户点「采用」才回写，
    因此面板发出 `applied(text)`，由页面决定插入到光标还是替换。
    """

    applied = pyqtSignal(str)
    second_applied = pyqtSignal(str)
    closed = pyqtSignal()

    def __init__(self, ctx: AppContext, parent=None, title="AI 助手",
                 apply_text="采用", second_text=""):
        super().__init__(parent)
        self.setObjectName("AIPanel")
        self.ctx = ctx
        self._task = None
        self._buf = ""
        self._apply_text = apply_text

        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = QLabel(title, self, objectName="AIPanelTitle")
        head.addWidget(self.title)
        self.status = QLabel("", self, objectName="AppMeta")
        head.addWidget(self.status)
        head.addStretch(1)
        self.config_btn = QPushButton("去配置模型", self, objectName="GhostMini")
        self.config_btn.clicked.connect(lambda: self.ctx.open_page("models"))
        self.config_btn.hide()
        head.addWidget(self.config_btn)
        self.stop_btn = QPushButton("停止", self, objectName="GhostMini")
        self.stop_btn.clicked.connect(self.stop)
        self.stop_btn.hide()
        head.addWidget(self.stop_btn)
        close_btn = QPushButton("✕", self, objectName="GhostMini")
        close_btn.setToolTip("关闭 AI 面板")
        close_btn.clicked.connect(self.dismiss)
        head.addWidget(close_btn)
        v.addLayout(head)

        # 有些 AI 动作会把正文原样带回来（智能排版），正文里的 media/ 图片要能显示，
        # 所以面板也拿应用数据目录当基准；拿不到就退化成占位说明。
        self.view = MarkdownView(self, object_name="AIText",
                                 base=getattr(ctx, "data_dir", None))
        self.view.setMinimumHeight(84)
        self.view.setMaximumHeight(210)
        self.view.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        v.addWidget(self.view)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.apply_btn = QPushButton(apply_text, self, objectName="Primary")
        self.apply_btn.setFixedHeight(28)
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self._emit_apply)
        foot.addWidget(self.apply_btn)
        self.second_btn = QPushButton(second_text or "", self, objectName="GhostMini")
        self.second_btn.setEnabled(False)
        self.second_btn.clicked.connect(self._emit_second)
        self.second_btn.setVisible(bool(second_text))
        foot.addWidget(self.second_btn)
        self.copy_btn = QPushButton("复制", self, objectName="GhostMini")
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self._copy)
        foot.addWidget(self.copy_btn)
        foot.addStretch(1)
        self.hint = QLabel("", self, objectName="AppMeta")
        foot.addWidget(self.hint)
        v.addLayout(foot)

        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(120)
        self._flush_timer.timeout.connect(self._flush)
        self.hide()

    # ---------- 状态 ----------
    @property
    def is_busy(self) -> bool:
        return bool(self._task and self._task.is_running)

    def dismiss(self):
        self.stop()
        self.hide()
        self.closed.emit()

    # ---------- 请求 ----------
    def run(self, system: str, prompt: str, app_id=None):
        """发起一次 AI 加工。同一面板串行：新请求先停旧的（APP-R11）。"""
        self.stop()
        self._buf = ""
        self.show()
        self.raise_()
        self.view.setPlainText("等待模型响应…")
        self.status.setText("正在生成…")
        self.hint.setText("")
        self.apply_btn.setEnabled(False)
        self.copy_btn.setEnabled(False)
        self.second_btn.setEnabled(False)
        self.stop_btn.show()
        self.config_btn.hide()

        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        self._task = self.ctx.ai.run(messages, app_id=app_id or self.ctx.app_id)
        self._task.delta.connect(self._on_delta)
        self._task.done.connect(self._on_done)
        self._task.failed.connect(self._on_failed)
        self._task.start()

    def stop(self):
        if self._task and self._task.is_running:
            self._task.stop()

    # ---------- 内部 ----------
    def _on_delta(self, text):
        self._buf += text
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def _flush(self):
        self.view.setPlainText(self._buf)
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.status.setText(f"正在生成… {len(self._buf)} 字")

    def _on_done(self, text, meta):
        self._flush_timer.stop()
        self._buf = text or self._buf
        self.view.set_markdown(self._buf)
        aborted = bool(meta.get("aborted"))
        self.status.setText("已停止（内容保留）" if aborted else f"完成 · {len(self._buf)} 字")
        self.stop_btn.hide()
        ok = bool(self._buf.strip())
        self.apply_btn.setEnabled(ok)
        self.copy_btn.setEnabled(ok)
        if self.second_btn.isVisible():
            self.second_btn.setEnabled(ok)
        self.hint.setText("" if ok else "模型没有返回内容")
        if aborted:
            self.hint.setText("已停止，可复制或采用已生成部分")

    def _on_failed(self, err):
        self._flush_timer.stop()
        self.stop_btn.hide()
        code = (err or {}).get("code", "")
        self.view.setPlainText(f"{(err or {}).get('title', '请求失败')}\n\n"
                               f"{(err or {}).get('body', '')}")
        self.status.setText("")
        self.apply_btn.setEnabled(False)
        self.copy_btn.setEnabled(False)
        self.second_btn.setEnabled(False)
        self.config_btn.setVisible(code in AI_ACTIONS)
        self.hint.setText("点右上角「去配置模型」" if code in AI_ACTIONS else "可稍后重试")

    def _emit_apply(self):
        if self._buf.strip():
            self.applied.emit(self._buf)

    def _emit_second(self):
        if self._buf.strip():
            self.second_applied.emit(self._buf)

    def set_actions(self, apply_text=None, second_text=None):
        """按动作改写按钮文案（如「插入到光标」/「追加到末尾」/「替换正文」）。"""
        if apply_text is not None:
            self.apply_btn.setText(apply_text)
        if second_text is not None:
            self.second_btn.setText(second_text)
            self.second_btn.setVisible(bool(second_text))

    def _copy(self):
        if not self._buf:
            return
        QApplication.clipboard().setText(self._buf)
        self.ctx.toast("已复制到剪贴板", "ok")
        self.hint.setText("已复制")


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

    def add_ai_panel(self, panel: AIPanel):
        self.right_layout.addWidget(panel)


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
