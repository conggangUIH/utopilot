"""应用设置表单（PRD §18.6 AS-3）。

按应用声明的 schema 渲染 —— 宿主不认识任何具体设置项：新增一项设置只要在
`app/apps/<id>/settings.py` 里加一条，界面自动多一行，不用改本文件。
窗口外壳由 `ui/app_hub.py` 提供（设置只是其中一个分区）。

样式与平台设置页一致：标签固定列宽、控件统一高 32、说明文字次级色。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QLineEdit, QSpinBox, QVBoxLayout, QWidget,
)

from .dialogs import FIELD_LABEL_W
from .widgets import ComboBox

FIELD_H = 32


class SettingsForm(QWidget):
    """schema → 表单。`values()` 返回可直接写盘的字典型。"""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self._fields = settings.schema()
        self._widgets = {}
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        for f in self._fields:
            v.addWidget(self._build(f))
        v.addStretch(1)
        self.load(settings.values())

    def _build(self, f):
        box = QWidget(self)
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        lb = QLabel(f.get("label") or f["key"], box, objectName="FieldLabel")
        lb.setFixedWidth(FIELD_LABEL_W)
        lb.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        row.addWidget(lb)

        kind = f.get("type")
        if kind == "bool":
            w = QCheckBox("启用", box)
            row.addWidget(w, 0, Qt.AlignVCenter)
            row.addStretch(1)
        elif kind == "int":
            w = QSpinBox(box)
            w.setRange(int(f.get("min", 0)), int(f.get("max", 999999)))
            w.setSingleStep(int(f.get("step", 1)))
            w.setFixedSize(120, FIELD_H)
            row.addWidget(w, 0, Qt.AlignVCenter)
            if f.get("unit"):
                row.addWidget(QLabel(f["unit"], box, objectName="Tiny"), 0, Qt.AlignVCenter)
            row.addStretch(1)
        elif kind == "choice":
            w = ComboBox(box)
            for key, label in f.get("choices") or []:
                w.addItem(str(label), str(key))
            w.setFixedHeight(FIELD_H)
            w.setMinimumWidth(180)
            row.addWidget(w, 0, Qt.AlignVCenter)
            row.addStretch(1)
        else:
            w = QLineEdit(box)
            w.setFixedHeight(FIELD_H)
            row.addWidget(w, 1)
        v.addLayout(row)

        if f.get("hint"):
            hint = QLabel(f["hint"], box, objectName="Tiny")
            hint.setWordWrap(True)
            hint.setContentsMargins(FIELD_LABEL_W + 12, 0, 0, 0)
            v.addWidget(hint)
        self._widgets[f["key"]] = (f, w)
        return box

    # ---------- 数据 ----------
    def load(self, values):
        for key, (f, w) in self._widgets.items():
            val = values.get(key, f.get("default"))
            if f["type"] == "bool":
                w.setChecked(bool(val))
            elif f["type"] == "int":
                w.setValue(int(val))
            elif f["type"] == "choice":
                w.setCurrentIndex(max(0, w.findData(str(val))))
            else:
                w.setText("" if val is None else str(val))

    def values(self):
        out = {}
        for key, (f, w) in self._widgets.items():
            if f["type"] == "bool":
                out[key] = w.isChecked()
            elif f["type"] == "int":
                out[key] = w.value()
            elif f["type"] == "choice":
                out[key] = w.currentData()
            else:
                out[key] = w.text().strip()
        return out
