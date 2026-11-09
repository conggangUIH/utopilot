"""提示词表单（PRD §18.5 NS-6 / MM-4）。

只有一块表单，宿主与应用都复用它：

- 应用面板「提示词」分区（`ui/app_hub.py`）——主战场；
- 平台「应用」页打开同一面板。

**出厂**动作类提示词（`kind="action"`）是页面上写死的按钮，只允许编辑与恢复默认。
v3.54 起用户可在组件应用里自建动作（TA-17）：本文件的 `CustomActionDialog` 负责
收齐名称 / 作用范围 / 结果处理 / 动作要求，写入后才由内核解析成真正的动作。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QVBoxLayout, QWidget,
)

from .chrome import FramelessDialog
from .widgets import ComboBox


class PromptForm(QWidget):
    """提示词表单：名称 / 图标 / 系统提示词 / 用户模板 / 输出规范。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        v.addWidget(self._caption("名称 / 图标"), 0)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.name = QLineEdit(self)
        self.name.setPlaceholderText("提示词名称（按钮与列表上显示的文字）")
        self.name.setFixedHeight(32)
        self.icon = QLineEdit(self)
        self.icon.setFixedWidth(64)
        self.icon.setFixedHeight(32)
        self.icon.setAlignment(Qt.AlignCenter)
        self.icon.setPlaceholderText("✨")
        top.addWidget(self.name, 1)
        top.addWidget(self.icon)
        v.addLayout(top)

        self.sys = QPlainTextEdit(self)
        self.sys.setPlaceholderText("角色、领域边界、输出约束：这条提示词要模型「是谁、做什么、不做什么」")
        v.addWidget(self._caption("系统提示词"), 0)
        v.addWidget(self.sys, 4)

        self.user = QPlainTextEdit(self)
        self.user.setPlaceholderText("必须包含 {{input}}；正文会被替换到该位置")
        v.addWidget(self._caption("用户模板（{{input}} 处填入正文）"), 0)
        v.addWidget(self.user, 3)

        self.out = QPlainTextEdit(self)
        self.out.setPlaceholderText("可选：希望的输出形态（结构、字段、禁止事项），会拼在用户消息末尾")
        v.addWidget(self._caption("输出规范（可选）"), 0)
        v.addWidget(self.out, 2)

    def _caption(self, text):
        lb = QLabel(text, self, objectName="Tiny")
        return lb

    def load(self, item):
        item = item or {}
        self.name.setText(item.get("name") or "")
        self.icon.setText(item.get("icon") or "✨")
        self.sys.setPlainText(item.get("system_prompt") or "")
        self.user.setPlainText(item.get("user_template") or "{{input}}")
        self.out.setPlainText(item.get("output_schema_hint") or "")

    def collect(self, base=None):
        d = dict(base or {})
        d["name"] = self.name.text().strip() or (base or {}).get("name") or "未命名提示词"
        d["icon"] = self.icon.text().strip() or (base or {}).get("icon") or "✨"
        d["system_prompt"] = self.sys.toPlainText().rstrip()
        user = self.user.toPlainText().rstrip()
        if "{{input}}" not in user:
            # 用户手改时很容易删掉占位符；补回去，否则正文会无处安放
            user = (user + "\n\n{{input}}").strip()
        d["user_template"] = user
        d["output_schema_hint"] = self.out.toPlainText().rstrip()
        return d


# ---------------------------------------------------------------- 自建动作
class CustomActionDialog(FramelessDialog):
    """新增一条用户自建动作（PRD §19 TA-17 / DT-14）。

    这里只收「声明」，不收提示词五段式：创建后落到应用面板原有的提示词编辑区，
    用户想继续精修 system / user / 输出规范都在那一处，不另造第二套编辑器。
    """

    SCOPES = (
        ("selection", "选中的文字（没有选中时退到光标段落）"),
        ("paragraph", "光标所在段落"),
        ("document", "整篇文本"),
    )
    MODES = (
        ("replace", "替换取到的文字"),
        ("insert", "插入到光标处"),
        ("append", "追加到末尾"),
        ("clipboard", "只复制结果，不写回"),
        ("report", "输出审查报告，只复制不写回"),
    )

    def __init__(self, parent=None):
        super().__init__(parent, "新增自定义动作", min_size=(440, 320))
        self.resize(470, 350)
        v = QVBoxLayout(self.content)
        v.setContentsMargins(18, 8, 18, 14)
        v.setSpacing(9)

        def field(caption, widget):
            row = QHBoxLayout()
            row.setSpacing(8)
            lb = QLabel(caption, self.content, objectName="FieldLabel")
            lb.setFixedWidth(76)
            row.addWidget(lb)
            row.addWidget(widget, 1)
            v.addLayout(row)

        self.name = QLineEdit(self.content)
        self.name.setPlaceholderText("例如：改成表格")
        self.name.setFixedHeight(32)
        field("动作名称", self.name)

        self.scope = ComboBox(self.content)
        self.scope.setFixedHeight(32)
        for key, label in self.SCOPES:
            self.scope.addItem(label, key)
        field("作用范围", self.scope)

        self.mode = ComboBox(self.content)
        self.mode.setFixedHeight(32)
        for key, label in self.MODES:
            self.mode.addItem(label, key)
        field("结果处理", self.mode)

        tip = QLabel("动作要求（创建后可在右侧继续精修提示词）", self.content,
                     objectName="Tiny")
        tip.setWordWrap(True)
        v.addWidget(tip)
        self.req = QPlainTextEdit(self.content)
        self.req.setPlaceholderText("告诉模型要做什么，例如：把文本整理成 Markdown 表格，保留全部条目")
        v.addWidget(self.req, 1)

        self.warn = QLabel("", self.content, objectName="Tiny")
        self.warn.setWordWrap(True)
        v.addWidget(self.warn)

        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("取消", self.content, objectName="Ghost")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("创建", self.content, objectName="Primary")
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        v.addLayout(row)

    def accept(self):
        if not self.name.text().strip():
            self.warn.setText("请填动作名称（它会显示在菜单与命令面板里）")
            return
        if not self.req.toPlainText().strip():
            self.warn.setText("请写一句动作要求，否则这条动作与内置动作没有区别")
            return
        super().accept()

    def values(self) -> dict:
        return {
            "name": self.name.text().strip(),
            "scope": str(self.scope.currentData() or ""),
            "mode": str(self.mode.currentData() or ""),
            "system": self.req.toPlainText().strip(),
        }
