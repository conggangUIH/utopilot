"""Provider / 模板编辑对话框（PRD MP-1 ~ MP-5、W1-T3）。

均为无边框窗体；校验失败就地提示，不关闭对话框。
密钥来源（MP-7~MP-9）：环境变量注入时 Key 字段只读，避免 env 值被写入磁盘。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import (
    QApplication, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from .. import config, theme
from .chrome import FramelessDialog
from .widgets import ComboBox


FIELD_LABEL_W = 76
FIELD_H = 32


def _label(text, parent):
    """对话框表单标签：与设置页同一套次级色样式。"""
    lb = QLabel(text, parent, objectName="FieldLabel")
    lb.setFixedWidth(FIELD_LABEL_W)
    lb.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    return lb


def _field(w, parent):
    """表单控件统一高度。"""
    w.setParent(parent)
    w.setFixedHeight(FIELD_H)
    return w


class _Base(FramelessDialog):
    def __init__(self, title, size, parent=None):
        super().__init__(parent, title, min_size=size)
        self.resize(*size)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        v = QVBoxLayout(self.content)
        v.setContentsMargins(18, 6, 18, 14)
        v.setSpacing(10)
        self.body = v

        self.hint = QLabel("", self.content, objectName="FormHint")
        self.hint.setStyleSheet(f"color:{theme.tokens()['danger']};font-size:12px;")
        self.hint.hide()

        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("取消", self.content, objectName="Ghost")
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton("保存", self.content, objectName="Primary")
        self.ok.clicked.connect(self._accept)
        row.addWidget(cancel)
        row.addWidget(self.ok)
        self.footer = row

    def _accept(self):
        msg = self.validate()
        if msg:
            self.hint.setText("⚠ " + msg)
            self.hint.show()
            return
        self.accept()

    def _row(self, text, widget, fixed=True):
        """一行表单：固定宽标签 + 控件（与设置页排版一致）。"""
        row = QWidget(self.content)
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(12)
        h.addWidget(_label(text, row))
        h.addWidget(_field(widget, row) if fixed else widget, 1)
        return row

    def validate(self):
        return ""


class ProviderDialog(_Base):
    def __init__(self, provider=None):
        super().__init__("Provider（OpenAI 兼容）", (500, 380))
        p = provider or {}
        self._editing = bool(p.get("id"))

        self.name = QLineEdit(p.get("name", ""))
        self.name.setPlaceholderText("如 United Imaging AI Gateway")
        self.url = QLineEdit(p.get("base_url", "https://api.openai.com/v1"))
        self.url.setPlaceholderText("https://host/v1")
        self.key = QLineEdit("")
        self.key.setEchoMode(QLineEdit.Password)
        self.key_source = p.get("key_source") or ("store" if p.get("api_key") else "none")
        if self.key_source == "env":
            # MP-9：环境变量注入的密钥不落盘，编辑框只读
            self.key.setEnabled(False)
            self.key.setPlaceholderText(f"来自环境变量 {config.ENV_API_KEY}（只读，不落盘）")
        else:
            self.key.setPlaceholderText("留空 = 不修改" if self._editing else "sk-...")
        self.proto = ComboBox()
        self.proto.addItems(["OpenAI 兼容", "Ollama"])
        self.proto.setCurrentIndex(0 if p.get("protocol", "openai") == "openai" else 1)
        src = QLabel(self._source_label(), self.content, objectName="Tiny")
        src.setWordWrap(True)
        for text, w in (("名称", self.name), ("Base URL", self.url), ("API Key", self.key),
                        ("协议", self.proto)):
            self.body.addWidget(self._row(text, w))
        self.body.addWidget(self._row("密钥来源", src, fixed=False))
        self.body.addStretch(1)
        self.body.addWidget(self.hint)
        self.body.addLayout(self.footer)

    def validate(self):
        if not self.name.text().strip():
            return "请填写名称"
        url = self.url.text().strip()
        if not url.lower().startswith(("http://", "https://")):
            return "Base URL 需以 http(s):// 开头"
        return ""

    def _source_label(self):
        return {
            "env": f"环境变量 {config.ENV_API_KEY}（最高优先级，不落盘）",
            "store": "本地加密存储（enc::）",
            "none": "未配置 —— 无 Key 时不会自动探测",
        }.get(self.key_source, "未配置")

    def data(self):
        url = self.url.text().strip().rstrip("/")
        if url and not url.rsplit("/", 1)[-1].startswith("v"):
            url += "/v1"
        d = {
            "name": self.name.text().strip(),
            "base_url": url,
            "protocol": "openai" if self.proto.currentIndex() == 0 else "ollama",
            "enabled": True,
        }
        key = self.key.text().strip()
        if key and self.key_source != "env":
            d["api_key"] = key
        return d


class TemplateDialog(_Base):
    def __init__(self, tpl=None):
        super().__init__("提示词模板", (620, 620))
        t = dict(tpl or {})
        self._tpl = t

        top = QHBoxLayout()
        top.setSpacing(12)
        self.name = QLineEdit(t.get("name", ""))
        self.name.setPlaceholderText("模板名称")
        self.icon = QLineEdit(t.get("icon", "✏️"))
        self.icon.setFixedWidth(64)
        top.addWidget(_label("名称", self.content))
        top.addWidget(_field(self.name, self.content), 1)
        top.addWidget(_label("图标", self.content))
        top.addWidget(_field(self.icon, self.content))
        self.body.addLayout(top)

        self.body.addWidget(QLabel("系统提示词", self.content, objectName="Tiny"))
        self.sys = QPlainTextEdit(t.get("system_prompt", ""))
        self.sys.setPlaceholderText("定义角色、领域边界、专业约束")
        self.body.addWidget(self.sys, 3)

        self.body.addWidget(QLabel(
            "用户输入模板（必须包含 {{input}}，可选 {{context}}）", self.content, objectName="Tiny"))
        self.user = QPlainTextEdit(t.get("user_template", "{{input}}"))
        self.body.addWidget(self.user, 2)

        self.body.addWidget(QLabel("输出规范提示（可选）", self.content, objectName="Tiny"))
        self.out = QPlainTextEdit(t.get("output_schema_hint", ""))
        self.out.setPlaceholderText("希望答案长什么样：结构、字段、表格列")
        self.body.addWidget(self.out, 2)

        self.body.addWidget(self.hint)
        self.body.addLayout(self.footer)

    def validate(self):
        if not self.name.text().strip():
            return "请填写模板名称"
        if "{{input}}" not in (self.user.toPlainText() or ""):
            self.user.setPlainText((self.user.toPlainText() or "").rstrip() + "\n{{input}}")
        return ""

    def data(self):
        d = {
            "name": self.name.text().strip(),
            "icon": self.icon.text().strip() or "✏️",
            "system_prompt": self.sys.toPlainText(),
            "user_template": self.user.toPlainText() or "{{input}}",
            "output_schema_hint": self.out.toPlainText(),
        }
        if self._tpl.get("id"):
            d["id"] = self._tpl["id"]
            d["isBuiltin"] = bool(self._tpl.get("isBuiltin"))
        return d


class ConfirmDialog(FramelessDialog):
    """L4 阻断确认（删除等破坏性操作）。"""

    def __init__(self, title, text, ok_text="删除", parent=None):
        super().__init__(parent, title, min_size=(380, 180))
        self.resize(400, 190)
        v = QVBoxLayout(self.content)
        v.setContentsMargins(18, 8, 18, 14)
        v.setSpacing(12)
        lb = QLabel(text, self.content)
        lb.setWordWrap(True)
        v.addWidget(lb, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("取消", self.content, objectName="Ghost")
        cancel.clicked.connect(self.reject)
        ok = QPushButton(ok_text, self.content, objectName="Danger")
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        v.addLayout(row)


class InputDialog(FramelessDialog):
    """单行输入（新建收藏夹）。"""

    def __init__(self, title, placeholder="", text="", parent=None):
        super().__init__(parent, title, min_size=(380, 170))
        self.resize(400, 180)
        v = QVBoxLayout(self.content)
        v.setContentsMargins(18, 8, 18, 14)
        v.setSpacing(12)
        self.edit = QLineEdit(text, self.content)
        self.edit.setPlaceholderText(placeholder)
        v.addWidget(self.edit, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("取消", self.content, objectName="Ghost")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("确定", self.content, objectName="Primary")
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        v.addLayout(row)
        self._w = QWidget(self)


class ImageViewer(FramelessDialog):
    """查看原图：**按图片原始尺寸**显示，超出就滚动（RD-13）。

    预览区里的图会按栏宽缩、长图还会只显示上段，缩过的截图字是看不清的。
    这里故意不再缩放：窗口按「图片尺寸与屏幕」取小，剩下的交给滚动条。
    """

    def __init__(self, image, parent=None, title="查看图片"):
        super().__init__(parent, title, min_size=(460, 340))
        v = QVBoxLayout(self.content)
        v.setContentsMargins(14, 4, 14, 14)
        v.setSpacing(10)

        self.scroll = QScrollArea(self.content)
        self.scroll.setWidgetResizable(False)      # 让标签撑到图片原始尺寸，才有滚动条
        self.scroll.setAlignment(Qt.AlignCenter)   # 图比窗口小时居中
        self.canvas = QLabel(self.scroll)
        self.canvas.setPixmap(QPixmap.fromImage(image))
        self.canvas.setAlignment(Qt.AlignCenter)
        self.scroll.setWidget(self.canvas)
        v.addWidget(self.scroll, 1)

        bar = QHBoxLayout()
        hint = QLabel(f"{image.width()} × {image.height()}", self.content,
                      objectName="FieldLabel")
        bar.addWidget(hint)
        bar.addStretch(1)
        close = QPushButton("关闭", self.content, objectName="Ghost")
        close.clicked.connect(self.reject)
        bar.addWidget(close)
        v.addLayout(bar)

        area = QApplication.desktop().availableGeometry(parent or self)
        self.resize(max(460, min(image.width() + 44, int(area.width() * 0.86))),
                    max(340, min(image.height() + 104, int(area.height() * 0.86))))
