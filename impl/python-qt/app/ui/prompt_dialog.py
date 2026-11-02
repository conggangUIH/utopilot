"""提示词表单（PRD §18.5 NS-6 / MM-4）。

只有一块表单，宿主与应用都复用它：

- 应用面板「提示词」分区（`ui/app_hub.py`）——主战场；
- 平台「应用」页打开同一面板。

动作类提示词（`kind="action"`）是页面上写死的按钮，只允许编辑与恢复默认——
既不能删也不能加，否则会留下点了没反应的死条目（ERR-R4 同源原则）。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget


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
