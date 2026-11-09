"""AI 文字助手使用统计卡（PRD §19 / TA-16，P3-2）。

**只读**：本模块不认识 `TextSurface`、不注册任何动作入口、不发起 AI 请求。
数字全部来自内核 `TextAssistant.stats()` 的返回值，日志是唯一真源；这里既不
`json.load` 也不缓存第二份统计。设置页因此不违反 TA-9 的准入判据——「不出现
浮条」说的是不把配置项当创作对象，而不是不能展示只读度量。

条形同时编码两件事：条长 = 该动作被用了多少次（按最大值归一化），条内蓝段 =
其中被采纳的比例。只看采纳率会被「用过一次、恰好采纳」的动作误导成 100%，
那不是「值得继续打磨」的信号。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from .. import theme
from .dialogs import ConfirmDialog
from .widgets import ElideLabel

MAX_ROWS = 6          # 超过的动作合成「其它」，设置页不该被统计撑成一屏
NAME_W = 92
VALUE_W = 160          # "500 次 · 100%" 实测约 140px；日志上限 500 条，留足余量（TH-18）


def _pct(rate):
    return "—" if rate is None else f"{int(round(rate * 100))}%"


class AssistBarChart(QWidget):
    """一根横条：底槽 / 总次数段 / 采纳段，颜色在 paint 时按当前 token 取。

    不写内联 QSS（无选择器的样式会下传整棵子树，TH-25），也不把颜色缓存成
    构造期的常量——切到暗色主题后必须立刻换色。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(10)
        self.setMinimumWidth(60)
        self._total = 0
        self._adopted = 0
        self._max = 0

    def set_values(self, total, adopted, max_total):
        self._total = max(0, int(total or 0))
        self._adopted = max(0, min(self._total, int(adopted or 0)))
        self._max = max(0, int(max_total or 0))
        self.update()

    def paintEvent(self, ev):
        tok = theme.tokens()
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        radius = h / 2.0

        p.setBrush(QColor(tok["border"]))
        p.drawRoundedRect(0, 0, w, h, radius, radius)

        if not self._total or not self._max:
            return
        full = max(6, int(w * self._total / self._max))
        muted = QColor(tok["sub"])
        muted.setAlpha(90)
        p.setBrush(muted)
        p.drawRoundedRect(0, 0, full, h, radius, radius)

        got = int(full * self._adopted / self._total)
        if got > 0:
            p.setBrush(QColor(tok["primary"]))
            p.drawRoundedRect(0, 0, got, h, radius, radius)


class AssistStatsCard(QFrame):
    """设置页的一张卡：进页刷新、手动刷新、清空需二次确认。"""

    def __init__(self, assistant, parent=None, confirm=None, toast=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self._assistant = assistant
        self._confirm = confirm
        self._toast = toast
        self._data = None

        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(QLabel("AI 文字助手 · 使用统计", self, objectName="SectionTitle"))
        head.addStretch(1)
        self.btn_refresh = QPushButton("刷新", self, objectName="GhostMini")
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.clicked.connect(self.refresh)
        head.addWidget(self.btn_refresh)
        v.addLayout(head)

        # 四个概要数字：宽度随父容器均分，窄窗口也不会把字裁掉（TH-18）。
        nums = QHBoxLayout()
        nums.setSpacing(8)
        self._values = {}
        for key, title in (("total", "总请求"), ("rate", "采纳率"),
                           ("adopted", "已采纳"), ("dismissed", "已放弃")):
            box = QVBoxLayout()
            box.setSpacing(2)
            val = QLabel("—", self, objectName="StatValue")
            val.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
            val.setMinimumWidth(72)
            lab = QLabel(title, self, objectName="StatLabel")
            lab.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
            box.addWidget(val)
            box.addWidget(lab)
            nums.addLayout(box, 1)
            self._values[key] = val
        v.addLayout(nums)

        self.conclusion = QLabel("", self, objectName="Tiny")
        self.conclusion.setWordWrap(True)
        v.addWidget(self.conclusion)

        line = QFrame(self, objectName="NavDivider")
        line.setFixedHeight(1)
        v.addWidget(line)

        # 行控件一次建好，refresh 只改数值与显隐：既不会累积 deleteLater 的
        # 幽灵控件，也不会在「全量扫描文字是否超框」里留下隐藏但可见的旧行。
        self._rows = []
        for _ in range(MAX_ROWS):
            row = QWidget(self)
            r = QHBoxLayout(row)
            r.setContentsMargins(0, 0, 0, 0)
            r.setSpacing(8)
            name = ElideLabel("", row, objectName="Tiny", mode=Qt.ElideRight)
            # ElideLabel 默认是 Ignored 策略：在 QHBoxLayout 里会被分到 0 宽，
            # 即使 setFixedWidth 让它实际画 92px，也会从 x=0 溢出盖到条形上。
            # 固定宽的行首列必须显式声明 Fixed，布局才真的给它留位置。
            name.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
            name.setFixedWidth(NAME_W)
            bar = AssistBarChart(row)
            val = QLabel("", row, objectName="Tiny")
            val.setFixedWidth(VALUE_W)
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            r.addWidget(name)
            r.addWidget(bar, 1)
            r.addWidget(val)
            v.addWidget(row)
            self._rows.append((row, name, bar, val))

        note = QLabel(
            "只读取本地日志的元数据（动作 / 字符数 / 耗时 / 是否采纳），不含任何正文，"
            "也不会上传；最多保留最近 500 条。", self, objectName="Tiny")
        note.setWordWrap(True)
        v.addWidget(note)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        foot.addStretch(1)
        self.btn_clear = QPushButton("清空记录", self, objectName="GhostMini")
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.clicked.connect(self._on_clear)
        foot.addWidget(self.btn_clear)
        v.addLayout(foot)

        self.refresh()

    # ---------- 对外接口 ----------
    def refresh(self):
        data = self._assistant.stats()
        self._data = data
        total = int(data.get("total") or 0)
        self._values["total"].setText(str(total))
        self._values["rate"].setText(_pct(data.get("rate")))
        self._values["adopted"].setText(str(data.get("adopted") or 0))
        self._values["dismissed"].setText(str(data.get("dismissed") or 0))
        self.btn_clear.setEnabled(total > 0)

        if not total:
            self.conclusion.setText(
                "还没有使用记录。用过文字助手之后，这里会显示哪个动作最常被采纳。")
        else:
            acts = data.get("by_action") or []
            top = acts[0] if acts else None
            lead = (f"最常用：{top['label']}（{top['total']} 次 · {_pct(top['rate'])} 采纳）"
                    if top else "—")
            stamp = str(data.get("last_ts") or "").replace("T", " ")[:16]
            self.conclusion.setText(
                f"{lead} · 覆盖 {data.get('apps') or 0} 个应用 · "
                f"平均 {data.get('avg_ms') or 0} ms · 最近 {stamp}")

        rows = list(data.get("by_action") or [])
        shown = rows[:MAX_ROWS]
        if len(rows) > MAX_ROWS:
            rest = rows[MAX_ROWS:]
            shown = shown + [{
                "label": f"其它 {len(rest)} 个动作",
                "total": sum(x["total"] for x in rest),
                "adopted": sum(x["adopted"] for x in rest),
                "rate": None,
            }]
            n = sum(x["total"] for x in rest)
            y = sum(x["adopted"] for x in rest)
            shown[-1] = dict(shown[-1], rate=(y / n if n else None))
        top_total = max((x["total"] for x in rows), default=0)

        for i, (row, name, bar, val) in enumerate(self._rows):
            if i >= len(shown):
                row.setVisible(False)
                continue
            item = shown[i]
            row.setVisible(True)
            name.setText(str(item.get("label") or item.get("id") or ""))
            bar.set_values(item["total"], item["adopted"], top_total)
            val.setText(f"{item['total']} 次 · {_pct(item['rate'])}")

    def apply_theme(self):
        """切主题后强制重画自绘条形（颜色在 paint 时才读 token）。"""
        for _row, _name, bar, _val in self._rows:
            bar.update()
        self.update()

    # ---------- 清空 ----------
    def _confirm_clear(self, title, text, ok_text):
        dlg = ConfirmDialog(title, text, ok_text=ok_text, parent=self.window())
        return dlg.exec_() == 1

    def _on_clear(self):
        if not self._data or not self._data.get("total"):
            return                       # 空态点清空不该弹一个没有意义的确认框
        ask = self._confirm or self._confirm_clear
        if not ask("清空使用统计",
                   "将删除本地记录的动作次数、耗时与采纳情况，且不可恢复。"
                   "正文、会话与应用数据不受影响。", "清空"):
            return
        ok = self._assistant.clear_journal()
        if ok:
            self.refresh()
            if self._toast:
                self._toast("使用统计已清空", "ok")
        elif self._toast:
            self._toast("清空失败，请稍后重试", "error")
