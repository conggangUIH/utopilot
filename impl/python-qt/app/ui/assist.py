"""AI 文字助手的宿主壳（PRD §19 / TA-1~TA-15）。

内核 `core/text_ai.py` 不认 UI，应用只声明一个 `TextSurface`；本模块是唯一的桥：
**谁弹出、弹在哪、结果怎么让用户过目**。

四个部件职责不重叠：

- `AssistBar`    选中浮条：选中即出现，一点就走；
- `build_menu()` 动作菜单：工具栏 ✨ 按钮与右键菜单共用同一份动作声明；
- `AssistReview` 结果卡：流式显示，用户点「替换 / 插入 / 复制 / 复制清单」才落地；
- `GhostSuggestion` 就地建议：一行灰字，Tab 采纳 / Esc 放弃（TA-15）。

浮条与结果卡都是**主窗口的子控件**，不是独立窗口。为什么不用 `Qt.Tool`：
一旦成为独立顶层窗口，点按钮会激活它、编辑器随之失焦，选区高亮从画面上消失，
用户会以为「我刚选的字没了」；子控件跟着父窗口走，焦点留在编辑器里，也少一套
QSS 作用域（TH-25 的坑不必再踩一次）。代价是不能超出主窗口边界——对浮条来说
这反而是约束：弹不到窗口外面去。

局部内联样式一律不写，全部走 `theme.py` 里的 `#ObjectName` 规则：
无选择器的 `setStyleSheet` 会下传整棵子树，菜单会被渲染成纯黑（TH-25）。
"""
from PyQt5.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QKeySequence, QTextCursor
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QPlainTextEdit, QPushButton, QShortcut, QSizePolicy,
    QStyle, QStyledItemDelegate, QTextEdit, QVBoxLayout, QWidget,
)

from .. import theme
from ..core import text_ai
from ..core.uikit import AI_ACTIONS, MarkdownView
from .widgets import ElideLabel

# 范围的中文说法：浮条的 tooltip 要说清「点了会动多大一片」。
# 不讲清楚，用户会以为「润色」只改选中那句、却看到整段被换掉。
SCOPE_NAMES = {
    text_ai.SCOPE_SELECTION: "选中文本",
    text_ai.SCOPE_PARAGRAPH: "当前段落",
    text_ai.SCOPE_DOCUMENT: "整篇",
}


def scope_name(act) -> str:
    """动作实际会动多大一片（TA-5 / TA-21）。

    `selection` 类动作的默认范围是「有选中改选中、没选中改整篇」，两档都要说出来 ——
    只写「选中文本」会让用户以为没选中时什么都不会发生，只写「整篇」又掩盖了
    选中时的局部修改。
    """
    if getattr(act, "scope", "") == text_ai.SCOPE_SELECTION:
        return "选中文本 / 未选中则整篇"
    return SCOPE_NAMES.get(act.scope, act.scope)

# 浮条内联显示的动作数；再多就进「更多」菜单（窄窗口下六个按钮会撑出边界）
BAR_INLINE = 4
BAR_GAP = 8
EDGE = 8


def _place_near(widget: QWidget, anchor: QPoint, gap: int = 6):
    """把 `widget` 摆在全局坐标 `anchor` 附近，并夹在父窗口内。

    下方放不下就翻到上方；两侧永远留 `EDGE`，避免贴边被圆角裁掉。
    """
    parent = widget.parentWidget()
    if parent is None:
        return
    widget.adjustSize()
    hint = widget.sizeHint()
    w, h = max(hint.width(), widget.minimumWidth()), max(hint.height(), widget.minimumHeight())
    pt = parent.mapFromGlobal(anchor)
    pw, ph = parent.width(), parent.height()

    x = pt.x() - w // 2
    x = max(EDGE, min(x, pw - w - EDGE))
    y = pt.y() + gap
    if y + h > ph - EDGE:
        y = pt.y() - h - gap
    y = max(EDGE, min(y, max(EDGE, ph - h - EDGE)))
    widget.setGeometry(x, y, w, h)


def _anchor_of(widget) -> QPoint:
    """选区位置：文本控件取光标矩形，其它控件取底部中点。"""
    if isinstance(widget, (QPlainTextEdit, QTextEdit)):
        r = widget.cursorRect()
        return widget.mapToGlobal(r.bottomLeft() + QPoint(0, 4))
    return widget.mapToGlobal(QPoint(widget.width() // 2, widget.height()))


def action_tip(act) -> str:
    """动作按钮的 tooltip：必须写清「动多大一片」。

    用户点「润色」以为只改选中那句，结果整段被换掉，是这类功能最典型的误会；
    范围写在 tooltip 里比事后解释便宜。
    """
    head = f"{act.label}（{scope_name(act)}）"
    return f"{head}：{act.hint}" if act.hint else head


# ---------------------------------------------------------------- 选中浮条
class AssistBar(QFrame):
    """选中一段文字后浮现的动作条。

    `activated` 发的是动作 id 而不是按钮对象：动作是数据（TA-3），
    同一份声明在浮条、菜单、快捷键里必须指向同一个执行入口。
    """

    activated = pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("AssistBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(6, 4, 6, 4)
        self._row.setSpacing(2)
        self.surface = None
        self.hide()

    # ---------- 展示 ----------
    def show_for(self, surface, actions, anchor: QPoint):
        """`actions` 由宿主给：它已经按「该应用真有提示词」过滤过（TA-4）。

        浮条自己不去读提示词——那会让 UI 层重新认识存储，而且每选中一次就读盘。
        """
        self.surface = surface
        self._clear()
        acts = list(actions or [])
        inline = acts[:BAR_INLINE]
        rest = acts[BAR_INLINE:]

        for act in inline:
            btn = QPushButton(act.label, self, objectName="AssistBtn")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(action_tip(act))
            btn.clicked.connect(lambda _=False, aid=act.id: self._pick(aid))
            self._row.addWidget(btn)

        if rest:
            more = QPushButton("更多", self, objectName="AssistBtn")
            more.setCursor(Qt.PointingHandCursor)
            menu = QMenu(more)
            for act in rest:
                a = menu.addAction(act.label)
                a.setToolTip(action_tip(act))
                a.triggered.connect(lambda _=False, aid=act.id: self._pick(aid))
            more.setMenu(menu)
            self._row.addWidget(more)

        self.show()
        self.raise_()
        _place_near(self, anchor, BAR_GAP)

    def _pick(self, action_id: str):
        surface = self.surface
        self.hide()
        if surface is not None:
            self.activated.emit(action_id)

    def _clear(self):
        while self._row.count():
            item = self._row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()


# ---------------------------------------------------------------- 动作菜单
def build_menu(surface, actions, parent=None, on_pick=None) -> QMenu:
    """把可用的动作渲染成一个菜单。

    工具栏的 ✨ 按钮、编辑器右键菜单都调它——按钮文案、顺序、可用范围
    只有一处真源，不会出现「菜单里有、浮条里没有」。

    `on_pick` 收到的是动作 id：`QAction.data()` 里存着它，不用闭包捕获，
    菜单对象可以反复复用、也能被自检直接遍历。
    """
    menu = QMenu(parent)
    for act in actions or ():
        qa = menu.addAction(act.label)
        qa.setToolTip(action_tip(act))
        qa.setData(act.id)
    if on_pick is not None:
        menu.triggered.connect(lambda a: on_pick(a.data() or ""))
    return menu


# ---------------------------------------------------------------- 命令面板
class _PaletteDelegate(QStyledItemDelegate):
    """两行条目：动作名 + 「作用范围 · 提示」。

    不用 `QListWidgetItem` 的 `\n` 文本，是因为默认 delegate 的行高与换行行为
    在不同 Qt 版本上不一致；自己画才能把「名字」和「点了会动多大一片」分成
    两级信息（TH-18：宽度不够靠省略，不能裁半个字）。
    """

    ROW_H = 46

    def __init__(self, parent):
        super().__init__(parent)
        self._palette = parent

    def sizeHint(self, option, index):
        return QSize(max(200, self._palette.width() - 24), self.ROW_H)

    def paint(self, painter, option, index):
        t = theme.tokens()
        painter.save()
        painter.setClipRect(option.rect)         # 不裁就会画到相邻行上
        r = option.rect.adjusted(10, 3, -10, -3)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        if selected or hovered:
            painter.fillRect(option.rect.adjusted(3, 1, -3, -1),
                             QColor(t["hover"] if hovered else t["activebg"]))

        main = str(index.data(Qt.UserRole + 1) or "")
        sub = str(index.data(Qt.UserRole + 2) or "")
        f = QFont(painter.font())
        f.setPixelSize(13)
        f.setBold(True)
        painter.setFont(f)
        painter.setPen(QColor(t["primary"] if selected else t["text"]))
        painter.drawText(r.adjusted(0, 0, 0, -18), Qt.AlignLeft | Qt.AlignVCenter, main)

        if sub:
            f.setPixelSize(11)
            f.setBold(False)
            painter.setFont(f)
            painter.setPen(QColor(t["sub"]))
            painter.drawText(r.adjusted(0, 22, 0, 0), Qt.AlignLeft | Qt.AlignVCenter,
                             painter.fontMetrics().elidedText(sub, Qt.ElideRight, r.width()))
        painter.restore()


class AssistPalette(QFrame):
    """命令面板（TA-14）：`Ctrl+Shift+J`，无选区也能发起动作。

    浮条只放得下 4 个动作、而且必须有选中才出现；排版 / 摘要 / 续写这类整篇
    动作反而没有入口。面板补的是**「无选区」这个缺口**，不是把浮条换个地方
    再列一遍——所以它会显示当前取文状态，让用户知道「润色」会动哪一段。

    打开后面板拿走焦点，因此「当前文本面」必须由宿主在打开**之前**判定并
    传进来；面板自己不反查焦点（那时焦点已经在搜索框里了）。
    """

    picked = pyqtSignal(str)                  # 动作 id，surface 从 .surface 读
    surface_changed = pyqtSignal(object)

    WIDTH = 440

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("AssistPalette")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(self.WIDTH)
        self.surface = None
        self._surfaces = []
        self._acts = {}

        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(7)

        self.search = QLineEdit(self, objectName="AssistSearch")
        self.search.setPlaceholderText("搜索动作：润色 / 排版 / polish …")
        self.search.setFixedHeight(34)
        self.search.textChanged.connect(self._filter)
        self.search.installEventFilter(self)
        v.addWidget(self.search)

        info = QHBoxLayout()
        info.setSpacing(8)
        self.target = ElideLabel("", self, objectName="AssistTarget")
        info.addWidget(self.target, 1)
        self.switch_btn = QPushButton("切换", self, objectName="AssistGhost")
        self.switch_btn.setToolTip("切换到另一个可编辑文本区")
        self.switch_btn.clicked.connect(self._switch)
        self.switch_btn.hide()
        info.addWidget(self.switch_btn)
        v.addLayout(info)

        self.status = ElideLabel("", self, objectName="AssistMeta")
        v.addWidget(self.status)

        self.list = QListWidget(self, objectName="AssistList")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideRight)
        self.list.setItemDelegate(_PaletteDelegate(self))
        self.list.setFixedHeight(7 * _PaletteDelegate.ROW_H + 16)
        self.list.itemActivated.connect(self._activate)
        self.list.installEventFilter(self)
        v.addWidget(self.list)

        foot = QLabel("↑↓ 选择  ·  Enter 执行  ·  Esc 关闭", self,
                      objectName="AssistMeta")
        v.addWidget(foot)
        self.hide()

    # ---------- 展示 ----------
    def show_for(self, surface, surfaces, actions):
        self.surface = surface
        self._surfaces = list(surfaces or ([surface] if surface else []))
        self.set_actions(actions)
        self.switch_btn.setVisible(len(self._surfaces) > 1)
        self.search.clear()
        self._refresh_target()

        parent = self.parentWidget()
        self.adjustSize()
        h = max(160, self.sizeHint().height())
        w = self.WIDTH
        x = max(EDGE, (parent.width() - w) // 2)
        y = max(24, min(parent.height() // 5, parent.height() - h - EDGE))
        self.setGeometry(x, y, w, h)
        self.show()
        self.raise_()
        self.search.setFocus()

    def set_actions(self, actions):
        """宿主按 TA-13 过滤后传进来；面板不认识提示词存储。"""
        self.list.clear()
        acts = list(actions or ())
        self._acts = {a.id: a for a in acts}
        for act in acts:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, act.id)
            item.setData(Qt.UserRole + 1, act.label)
            item.setData(Qt.UserRole + 2, self._sub_of(act))
            item.setSizeHint(QSize(self.WIDTH - 24, _PaletteDelegate.ROW_H))
            item.setToolTip(action_tip(act))
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)
        self._resize_to(self.list.count())

    def _resize_to(self, count: int):
        """列表高度跟着**可见条目数**变。

        只在初始化时算一次会出现两个毛病：过滤到 1 项后留一大片空白；
        条目数到上限时差几像素触发滚动条，滚动条又吃掉副行宽度（TH-18 的省略提前）。
        +16 是给 QListWidget 的 frame / viewport 边距留的余量。
        上限 7 覆盖 v3.56 起的七条内置动作；再多（用户自建动作）才允许滚动。
        """
        rows = min(7, max(1, count))
        self.list.setFixedHeight(rows * _PaletteDelegate.ROW_H + 16)
        self.adjustSize()
        self.resize(self.WIDTH, self.sizeHint().height())

    def update_surface(self, surface, actions):
        """切换文本面时只换数据，不重置搜索词（用户在翻找时不该被清空）。"""
        self.surface = surface
        self.set_actions(actions)
        self._filter(self.search.text())
        self._refresh_target()

    # ---------- 交互 ----------
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.KeyPress:
            k = ev.key()
            if k == Qt.Key_Escape:
                self.hide()
                return True
            if k in (Qt.Key_Up, Qt.Key_Down):
                self._move(1 if k == Qt.Key_Down else -1)
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                self._activate(self.list.currentItem())
                return True
        return super().eventFilter(obj, ev)

    def hide(self):
        super().hide()
        self.search.clearFocus()

    def _sub_of(self, act) -> str:
        # 副行写两档范围（选区 / 未选中则整篇），别让用户以为只改一行（TA-21）
        scope = scope_name(act)
        return f"{scope} · {act.hint}" if act.hint else scope

    def _refresh_target(self):
        s = self.surface
        self.target.setText(getattr(s, "label", "") or "未识别的文本区")
        sel = (s.selection() or "").strip() if s is not None else ""
        blk = (s.block() or "").strip() if s is not None else ""
        if sel:
            note = f"已选中 {len(sel)} 字 · 选区类动作只作用于选中内容"
        elif blk:
            note = "未选中 · 选区类动作将作用于整篇（先选中可只改选中的部分）"
        else:
            note = "未选中 · 文档为空，请先写点内容"
        self.status.setText(note)

    def _filter(self, word):
        w = (word or "").strip()
        first = -1
        for i in range(self.list.count()):
            item = self.list.item(i)
            aid = str(item.data(Qt.UserRole) or "")
            act = self._acts.get(aid)
            hit = not w or (act.matches(w) if act is not None else w.lower() in aid.lower())
            item.setHidden(not hit)
            if hit and first < 0:
                first = i
        if first >= 0:
            self.list.setCurrentRow(first)
        self._resize_to(sum(1 for i in range(self.list.count())
                            if not self.list.item(i).isHidden()))

    def _move(self, delta):
        rows = [i for i in range(self.list.count()) if not self.list.item(i).isHidden()]
        if not rows:
            return
        cur = self.list.currentRow()
        pos = rows.index(cur) if cur in rows else (-1 if delta > 0 else len(rows) - 1)
        self.list.setCurrentRow(rows[max(0, min(len(rows) - 1, pos + delta))])

    def _activate(self, item):
        if item is None or item.isHidden():
            return
        aid = str(item.data(Qt.UserRole) or "")
        self.hide()
        if aid:
            self.picked.emit(aid)

    def _switch(self):
        if len(self._surfaces) < 2:
            return
        try:
            i = self._surfaces.index(self.surface)
        except ValueError:
            i = -1
        nxt = self._surfaces[(i + 1) % len(self._surfaces)]
        self.surface_changed.emit(nxt)


# ---------------------------------------------------------------- 结果卡
class AssistReview(QFrame):
    """流式结果卡：先给看，再问要不要。

    绝不在结果回来时直接改正文——「AI 把整篇笔记写坏了」是不可撤销的事故，
    而多按一次「替换」只多一秒（TA-7）。
    """

    accepted = pyqtSignal(str)
    dismissed = pyqtSignal()
    configure = pyqtSignal()

    MAX_W = 460
    BODY_H = 200

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("AssistReview")
        self.setAttribute(Qt.WA_StyledBackground, True)

        self._plan = None
        self._task = None
        self._buf = ""
        self._busy = False

        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = ElideLabel("AI 文字助手", self, objectName="AssistTitle", natural=True)
        head.addWidget(self.title, 1)
        self.status = QLabel("", self, objectName="AssistMeta")
        head.addWidget(self.status)
        # 无模型 / 无密钥时唯一的出路（ERR-R3：主操作必须有落点）。
        # 不给这个按钮，用户看到的只是「请求失败」，不知道下一步该去哪。
        self.config_btn = QPushButton("去配置模型", self, objectName="AssistGhost")
        self.config_btn.clicked.connect(self.configure.emit)
        self.config_btn.hide()
        head.addWidget(self.config_btn)
        self.stop_btn = QPushButton("停止", self, objectName="AssistGhost")
        self.stop_btn.clicked.connect(self.stop)
        self.stop_btn.hide()
        head.addWidget(self.stop_btn)
        close = QPushButton("关闭", self, objectName="AssistGhost")
        close.clicked.connect(self.close_card)
        head.addWidget(close)
        v.addLayout(head)

        self.body = MarkdownView(self, object_name="AssistText")
        self.body.setFixedHeight(self.BODY_H)
        v.addWidget(self.body)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.apply_btn = QPushButton("替换", self, objectName="Primary")
        self.apply_btn.setFixedHeight(28)
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self._emit_accept)
        foot.addWidget(self.apply_btn)
        self.copy_btn = QPushButton("复制", self, objectName="AssistGhost")
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self._copy)
        foot.addWidget(self.copy_btn)
        foot.addStretch(1)
        self.hint = QLabel("", self, objectName="AssistMeta")
        foot.addWidget(self.hint)
        v.addLayout(foot)

        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(120)
        self._flush_timer.timeout.connect(self._flush)
        self.hide()

    # ---------- 生命周期 ----------
    def begin(self, plan, anchor: QPoint):
        self._stop_task()
        self._plan = plan
        self._buf = ""
        self._busy = True

        scope = SCOPE_NAMES.get(plan.scope_used, plan.scope_used)
        self.title.setText(f"{plan.action.label} · {scope}")
        self.status.setText("正在生成…")
        self.body.setPlainText("等待模型响应…")
        self.hint.setText("")
        self.apply_btn.setText(self._apply_text(plan))
        self.apply_btn.setEnabled(False)
        self.copy_btn.setEnabled(False)
        # 只读 / 报告模式主按钮已经是「复制结果 / 复制清单」，再摆一个「复制」
        # 只会让人分不清哪个才算采纳（TA-18 / TA-20）。
        self.copy_btn.setVisible(not text_ai.is_readonly_result(plan.mode))
        self.stop_btn.show()
        self.config_btn.hide()

        parent = self.parentWidget()
        avail = (parent.width() - 2 * EDGE) if parent is not None else self.MAX_W
        self.setFixedWidth(min(self.MAX_W, max(280, avail)))
        self.show()
        self.raise_()
        _place_near(self, anchor)

    def attached(self, task):
        self._task = task
        task.delta.connect(self._on_delta)
        task.done.connect(self._on_done)
        task.failed.connect(self._on_failed)

    def append(self, text: str):
        self._buf += text or ""
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def finish(self, text: str, meta: dict):
        self._flush_timer.stop()
        self._busy = False
        self._buf = text or self._buf
        self.stop_btn.hide()
        aborted = bool((meta or {}).get("aborted"))
        if self._buf.strip():
            self.body.set_markdown(self._buf)
            self.status.setText("已停止（内容保留）" if aborted else f"完成 · {len(self._buf)} 字")
            self.apply_btn.setEnabled(True)
            self.copy_btn.setEnabled(True)
            self.hint.setText("可复制已生成部分" if aborted else "")
        else:
            self.body.setPlainText("模型没有返回内容")
            self.status.setText("")
            self.hint.setText("可稍后重试")

    def fail(self, err: dict):
        self._flush_timer.stop()
        self._busy = False
        self.stop_btn.hide()
        err = err or {}
        code = str(err.get("code") or "")
        self.body.setPlainText(f"{err.get('title', '请求失败')}\n\n{err.get('body', '')}")
        self.status.setText("")
        self.apply_btn.setEnabled(False)
        self.copy_btn.setEnabled(False)
        needs_config = code in AI_ACTIONS
        self.config_btn.setVisible(needs_config)
        self.hint.setText("点上方「去配置模型」" if needs_config else "可稍后重试")

    def stop(self):
        self._stop_task()

    def close_card(self):
        self._stop_task()
        self.hide()
        self._plan = None
        self.dismissed.emit()

    # ---------- 内部 ----------
    @staticmethod
    def _apply_text(plan) -> str:
        if plan.mode == text_ai.MODE_REPORT:
            return "复制清单"
        if plan.mode == text_ai.MODE_CLIPBOARD:
            return "复制结果"
        return {
            text_ai.MODE_REPLACE: "替换",
            text_ai.MODE_INSERT: "插入到光标",
            text_ai.MODE_APPEND: "追加到末尾",
        }.get(plan.mode, "采用")

    def _stop_task(self):
        task, self._task = self._task, None
        if task is not None and task.is_running:
            try:
                task.stop()
            except RuntimeError:            # 底层线程已结束，句柄可能已失效
                pass

    def _on_delta(self, text):
        self.append(text)

    def _flush(self):
        self.body.setPlainText(self._buf)
        bar = self.body.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.status.setText(f"正在生成… {len(self._buf)} 字")

    def _on_done(self, text, meta):
        self.finish(text, meta or {})

    def _on_failed(self, err):
        self.fail(dict(err or {}))

    def _emit_accept(self):
        if not self._buf.strip() or self._plan is None:
            return
        # clipboard 也要发 accepted：由宿主统一复制 + 记账，不能在这里静默
        # 复制完就算完，否则只读动作在采纳率里永远不出现（TA-18）。
        self.accepted.emit(self._buf)

    def _copy(self):
        if not self._buf:
            return
        QApplication.clipboard().setText(self._buf)
        self.hint.setText("已复制")


# ---------------------------------------------------------------- 就地建议
class GhostSuggestion(QObject):
    """就地建议（TA-15）：一次请求 → 一行灰字 → Tab / Esc。

    它不是 QWidget，也没有自己的焦点：预览画在编辑器自己的 `paintEvent` 里
    （`MediaTextEdit.set_ghost`），所以不抢焦点、不进文档、不进撤销栈。
    这里只负责「什么时候显示、按了键之后走哪条既有链路」——取文、拼装、
    请求、采纳全部复用 `TextAssistant`，不存在第四条 AI 链路。
    """

    HINT = "Tab 采纳 · Esc 放弃"

    def __init__(self, assistant, toast=None):
        super().__init__()
        self.assistant = assistant
        self._toast = toast
        self.surface = None
        self.editor = None
        self.plan = None
        self.text = ""
        self.busy = False
        self.task = None

    # ---------- 状态 ----------
    def active(self):
        """请求中或已显示：用于防连发与入口互斥。"""
        return self.editor is not None and (self.busy or bool(self.text))

    def ready(self):
        """已经显示出可采纳的建议（键盘分流只看这个状态）。"""
        return self.editor is not None and bool(self.text) and not self.busy

    def retheme(self):
        if self.ready():
            self._paint()

    # ---------- 请求 ----------
    def begin(self, surface, action_id, editor):
        self.dismiss()
        plan = self.assistant.plan(surface, action_id)
        self.surface, self.editor, self.plan = surface, editor, plan
        self.text = ""
        self.busy = True
        self._say("正在生成续写建议…", "info")
        # 不接 delta：一行预览跟着 token 反复重绘会抖，且用户没要求看打字机。
        # done 会带完整文本（与 AssistReview 一致）。
        task = self.assistant.start(plan)
        self.task = task
        task.done.connect(self._on_done)
        task.failed.connect(self._on_failed)
        return plan

    def _on_done(self, text, meta):
        self.busy = False
        self.text = (text or "").strip()
        if not self.text:
            self._say("模型没有返回内容", "warn")
            self.dismiss()
            return
        self._paint()

    def _on_failed(self, err):
        self.busy = False
        err = dict(err or {})
        self._say(f"续写建议：{err.get('title') or err.get('body') or '请求失败'}", "warn")
        self.dismiss()

    def _paint(self):
        if self.editor is None:
            return
        try:
            self.editor.set_ghost(self.text, theme.tokens()["sub"], self.HINT)
        except RuntimeError:                # 控件已销毁（切页 / 关窗）
            self.dismiss()

    # ---------- 用户决定 ----------
    def accept(self):
        """Tab：走 `adopt()`（含 revision 校验），不是自己 `insertText`。"""
        plan, text = self.plan, self.text
        if plan is None or not text:
            self.dismiss()
            return None
        result = self.assistant.adopt(plan, text)
        self._clear()                       # adopt 已记账，别再记一条放弃
        if result.get("ok"):
            self._say("已写入续写", "ok")
        elif result.get("stale"):
            self._say("正文已变化，建议没有写入", "warn")
        else:
            self._say(f"没有写入：{result.get('error') or '应用拒绝写入'}", "warn")
        return result

    def dismiss(self):
        """Esc / 继续输入 / 点别处：清干净，并记一条 `adopted=false`。

        只有「用户真的看到过建议」才记账；请求途中被打断没有可采纳的东西，
        不该污染采纳率的分母。
        """
        plan, seen = self.plan, bool(self.text)
        self._clear()
        if plan is not None and seen:
            self.assistant.dismiss(plan)

    def _clear(self):
        self._stop_task()
        if self.editor is not None:
            try:
                self.editor.set_ghost("")
            except RuntimeError:
                pass
        self.surface = self.editor = self.plan = None
        self.text = ""
        self.busy = False

    def _stop_task(self):
        task, self.task = self.task, None
        if task is None:
            return
        # 同一个网关可能复用 task 对象：不摘连接的话，下一次请求回来会
        # 把上一次的 _on_done 也唤醒一遍。
        try:
            task.done.disconnect(self._on_done)
            task.failed.disconnect(self._on_failed)
        except (TypeError, RuntimeError):
            pass
        if getattr(task, "is_running", False):
            try:
                task.stop()
            except RuntimeError:
                pass

    def _say(self, text, kind="info"):
        if self._toast is not None:
            self._toast(text, kind)


# ---------------------------------------------------------------- 编排
class AssistHost(QObject):
    """把「选中 → 动作 → 结果 → 采纳」串起来，宿主只建一个。

    它是唯一知道浮条何时该出现的地方：应用不必自己监听选区，也不该知道
    浮条长什么样（TA-2）。应用只回答「这个控件是不是我的文本面」。
    """

    def __init__(self, window, hub=None, assistant=None, toast=None):
        super().__init__(window)
        self.window = window
        self.hub = hub if hub is not None else getattr(window, "text_hub", None)
        self.assistant = assistant or text_ai.TextAssistant(
            gateway=getattr(window, "ai", None))
        self._toast = toast or getattr(window, "toast", None)

        self.bar = AssistBar(window)
        self.review = AssistReview(window)
        self.palette = AssistPalette(window)
        self.bar.activated.connect(self._run_action)
        self.review.accepted.connect(self._accept)
        self.review.dismissed.connect(self._on_dismiss)
        self.review.configure.connect(self._open_models)
        self.palette.picked.connect(self._on_palette_pick)
        self.palette.surface_changed.connect(self._on_palette_switch)

        # 全局唯一入口。`WindowShortcut` 保证焦点在编辑器里也能触发；
        # 不用主窗口 keyPressEvent，是因为焦点在子控件时它收不到键。
        self.shortcut = QShortcut(QKeySequence("Ctrl+Shift+J"), window)
        self.shortcut.setContext(Qt.WindowShortcut)
        self.shortcut.activated.connect(self.open_palette)

        # 就地建议（TA-15）：显式触发，不在停笔时自动发请求。
        self.ghost = GhostSuggestion(self.assistant, toast=self._toast)
        self.ghost_shortcut = QShortcut(QKeySequence("Ctrl+Shift+G"), window)
        self.ghost_shortcut.setContext(Qt.WindowShortcut)
        self.ghost_shortcut.activated.connect(self.request_ghost)

        self._plan = None
        self._last_surface = None
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    # ---------- 生命周期 ----------
    def detach(self):
        """摘掉全局事件过滤器。

        `installEventFilter` 在 `QApplication` 上，比 host 活得久；不退订的话
        窗口销毁后仍有事件派发到这个对象，PyQt 会抛 `RuntimeError` 或直接崩。
        """
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except RuntimeError:
                pass
        try:
            self.shortcut.setEnabled(False)
            self.ghost_shortcut.setEnabled(False)
            self.ghost.dismiss()
            self.palette.hide()
            self.review.close_card()
            self.bar.hide()
        except RuntimeError:
            pass

    # ---------- 外部入口 ----------
    def visible_surfaces(self):
        """当前真正看得见的文本面。

        `QStackedWidget` 里非当前页的 `isVisible()` 是 False，所以「已构造但
        被切走」的应用不会混进命令面板——否则用户会在笔记里看到备忘录的动作。
        """
        if self.hub is None:
            return []
        out = []
        for s in self.hub.all():
            try:
                w = s.widget()
                if w is not None and w.isVisible():
                    out.append(s)
            except (RuntimeError, AttributeError):
                continue
        return out

    def active_surface(self):
        """打开面板**之前**判定「当前文本面」（TA-14）。

        焦点命中优先；焦点在列表 / 工具栏 / 搜索框时退到最近交互过的文本面；
        再不行才用第一个可见的。绝不在面板打开后反查焦点——那时焦点已经在
        搜索框里，`owner_of()` 必然返回 None，面板会是空的。
        """
        hit = self.hub.owner_of(QApplication.focusWidget()) if self.hub is not None else None
        visible = self.visible_surfaces()
        if hit is not None and hit in visible:
            return hit, visible
        if self._last_surface is not None and self._last_surface in visible:
            return self._last_surface, visible
        return (visible[0] if visible else None), visible

    def open_palette(self):
        """`Ctrl+Shift+J`：无选区时也能发起整篇类动作。"""
        surface, visible = self.active_surface()
        if surface is None:
            self._say("当前页面没有可加工的文字", "warn")
            return
        self.bar.hide()
        self._last_surface = surface
        self.palette.show_for(surface, visible, self.actions_for(surface))

    def request_ghost(self):
        """`Ctrl+Shift+G`：在光标行尾请求一条就地续写建议（TA-15）。

        四道门都过才发请求：焦点真的在已注册的文本面上、应用声明了
        `ghost_action` 且该动作真有提示词、编辑器可写可见、光标在行尾且没有选中。
        任何一道不过都给一句能照做的话，而不是静默无反应。
        """
        if self.ghost.active():
            self._say("已有一条建议：Tab 采纳，Esc 放弃", "info")
            return
        surface = self.hub.owner_of(QApplication.focusWidget()) if self.hub is not None else None
        if surface is None:
            self._say("先点进正文，把光标放到行尾再请求建议", "warn")
            return
        act = self.assistant.ghost_action_for(surface) if self.assistant is not None else None
        if act is None:
            self._say("这个文本面不提供就地续写建议", "warn")
            return
        ed = surface.widget()
        if ed is None or not hasattr(ed, "set_ghost") or not ed.isVisible() or not ed.isEnabled():
            self._say("把光标放到正在编辑的正文末尾再试", "warn")
            return
        try:
            cur = ed.textCursor()
            if cur.hasSelection() or cur.positionInBlock() != cur.block().length() - 1:
                self._say("把光标放到行尾（不要选中文字）再请求建议", "warn")
                return
        except RuntimeError:
            return
        self.bar.hide()
        self.palette.hide()
        try:
            self.ghost.begin(surface, act.id, ed)
        except text_ai.AssistError as e:
            self._say(f"{e.message}：{e.hint}" if e.hint else e.message, "warn")
        except Exception as e:                       # noqa: BLE001 - 起请求失败要有落点
            self._say(f"无法发起请求：{e}", "warn")

    def surface_for(self, widget) -> object:
        return self.hub.owner_of(widget) if self.hub is not None else None

    def actions_for(self, surface):
        """本次可用动作（声明 ∩ 真有提示词）。助手不在时退回声明本身。"""
        if surface is None:
            return []
        if self.assistant is not None:
            try:
                return self.assistant.actions_for(surface)
            except Exception:                  # noqa: BLE001 - 过滤失败不该让浮条整个不出
                pass
        return surface.available_actions()

    def menu_for(self, widget, parent=None) -> QMenu:
        """工具栏 ✨ 按钮用：按控件找 surface，再把动作渲染成菜单。

        注意菜单必须由 `build_menu` 造出来返回，不能自己先建一个再去
        `build_menu(parent=menu)`——那样动作加在新菜单上，返回的那个是空的，
        点开就是一片空白。
        """
        surface = self.surface_for(widget)
        if surface is None:
            menu = QMenu(parent or self.bar)
            menu.setEnabled(False)
            menu.addAction("这里没有可加工的文字")
            return menu
        return build_menu(surface, self.actions_for(surface),
                          parent=parent or self.bar,
                          on_pick=lambda aid: self.run(surface, aid))

    def run(self, surface, action, anchor: QPoint = None):
        """执行一次动作。`action` 可以是 id、中文名或 TextAction（TA-3）。"""
        if self.assistant is None:
            self._say("文字助手不可用：缺少 AI 网关", "error")
            return None
        self.ghost.dismiss()                # 换用别的动作 = 放弃当前建议（TA-15）
        try:
            plan = self.assistant.plan(surface, action)
        except text_ai.AssistError as e:
            self._say(f"{e.message}：{e.hint}" if e.hint else e.message, "warn")
            return None

        if self._plan is not None:
            # 上一张结果卡被新请求覆盖：用户没有采纳，按放弃记一条，
            # 否则「看了一眼又换个动作」的请求会全部从分母里消失。
            self.assistant.dismiss(self._plan)
        self._plan = plan
        if anchor is None:
            anchor = self.anchor_of(surface)
        self.review.begin(plan, anchor)
        try:
            task = self.assistant.start(plan)
        except Exception as e:                       # noqa: BLE001 - 起请求失败要有落点
            self.review.fail({"title": "无法发起请求", "body": str(e)})
            return None
        self.review.attached(task)
        if self._auto_write(plan):
            # v3.68（TA-27）：控件声明直接写回 + 动作可写回 → 流式收完自动
            # 走 `_accept()`，与手动点「替换」同一条 `adopt()` 链路。闭包
            # 捕获 plan：被新请求覆盖或用户已停止时在 `_auto_accept` 拦下。
            task.done.connect(
                lambda t, m, pl=plan: self._auto_accept(pl, t, m))
        return task

    def _auto_write(self, plan) -> bool:
        """surface 声明直接写回（TA-27）且动作可写回时返回 True。"""
        getter = getattr(plan.surface, "auto_apply", None)
        if not callable(getter) or not getter():
            return False
        return not text_ai.is_readonly_result(plan.mode)

    def _auto_accept(self, plan, text, meta):
        """流式完成即写回（TA-27 / v3.68）。三条守卫缺一不可。"""
        if self._plan is not plan:
            return                      # 被新请求覆盖 / 用户已手动处理
        if (meta or {}).get("aborted"):
            return                      # 点了「停止」：卡片保留，可手动采纳
        if not (text or "").strip():
            return
        self._accept(text, auto=True)

    def anchor_of(self, surface) -> QPoint:
        """surface 的浮层锚点：优先用它的主控件，取不到就落在窗口中部。"""
        w = surface.widget() if surface is not None else None
        if w is None:
            w = QApplication.focusWidget()
        if w is not None:
            try:
                return _anchor_of(w)
            except RuntimeError:                 # 控件已销毁
                pass
        win = self.window
        return win.mapToGlobal(QPoint(win.width() // 2, win.height() // 3))

    # ---------- 采纳 ----------
    def _accept(self, text: str, auto: bool = False):
        # 先摘走 plan：close_card() 会发 dismissed，不能让它再记一条放弃。
        plan, self._plan = self._plan, None
        if plan is None:
            return
        if text_ai.is_readonly_result(plan.mode):
            QApplication.clipboard().setText(text or "")
            self.assistant.adopt_clipboard(plan, text)
            self._say("清单已复制到剪贴板" if plan.mode == text_ai.MODE_REPORT
                      else "已复制到剪贴板", "ok")
            self.review.close_card()
            return
        result = self.assistant.adopt(plan, text)
        if result.get("ok"):
            self._say("已写回正文：Ctrl+Z 撤销，或点工具条「还原」回到原文" if auto
                      else "已写回正文", "ok")
        elif result.get("stale"):
            # 卡片不关：内容还在，用户可以直接复制走，或关掉重新生成。
            # plan 已摘走，这里把它放回去，否则关闭时不会记放弃。
            self._plan = plan
            self._say("正文已变化，结果没写回，可复制后手动处理", "warn")
            self.review.hint.setText("正文已变化")
            return
        else:
            self._say(f"没有写回：{result.get('error') or '应用拒绝写入'}", "warn")
        self.review.close_card()

    def _on_dismiss(self):
        """关闭结果卡 = 放弃：给采纳率一个真实分母（TA-15 / TA-16 / TA-18）。"""
        plan, self._plan = self._plan, None
        if plan is not None:
            self.assistant.dismiss(plan)

    # ---------- 事件 ----------
    def eventFilter(self, obj, ev):
        try:
            t = ev.type()
            if t == QEvent.MouseButtonRelease and ev.button() == Qt.LeftButton:
                if isinstance(obj, QWidget) and obj.window() is self.window:
                    QTimer.singleShot(0, lambda w=obj: self._maybe_show(w))
            elif t == QEvent.KeyPress:
                if self.ghost.ready():
                    key = ev.key()
                    if key in (Qt.Key_Tab, Qt.Key_Backtab):
                        self.ghost.accept()
                        return True
                    if key == Qt.Key_Escape:
                        self.ghost.dismiss()
                        return True
                    # 快捷键组合（Ctrl+C 之类）不打断；自己继续写字才视为放弃。
                    if ev.modifiers() in (Qt.NoModifier, Qt.ShiftModifier) and (
                            ev.text() or key in (
                                Qt.Key_Return, Qt.Key_Enter, Qt.Key_Backspace,
                                Qt.Key_Delete, Qt.Key_Left, Qt.Key_Right,
                                Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End)):
                        self.ghost.dismiss()
            elif t == QEvent.MouseButtonPress:
                if isinstance(obj, QWidget):
                    if self.ghost.ready():
                        self.ghost.dismiss()
                    if self.palette.isVisible() and not (
                            obj is self.palette or self.palette.isAncestorOf(obj)):
                        self.palette.hide()
                    if self.bar.isVisible() and not (
                            obj is self.bar or self.bar.isAncestorOf(obj)):
                        self.bar.hide()
            elif t == QEvent.Wheel:
                if isinstance(obj, QWidget):
                    if self.ghost.ready():
                        self.ghost.dismiss()
                    if self.bar.isVisible() and not (
                            obj is self.bar or self.bar.isAncestorOf(obj)):
                        self.bar.hide()
        except RuntimeError:                 # 控件已销毁（切页 / 关窗）
            return False
        return False

    def _maybe_show(self, widget):
        if self.hub is None or self.palette.isVisible() or self.ghost.active():
            return
        try:
            if not widget.isVisible():
                return
        except RuntimeError:
            return
        surface = self.hub.owner_of(widget)
        if surface is None:
            return
        if getattr(surface, "readonly", False):
            # TA-18：只读答案区选中只用于确定加工范围，不弹像在邀请改答案的浮条。
            self.bar.hide()
            return
        self._last_surface = surface
        if not (surface.selection() or "").strip():
            # TA-5：没有选中就不弹。浮条是「对选中的东西做点什么」，
            # 让它常驻会变成一块挡正文的按钮板。
            self.bar.hide()
            return
        actions = self.actions_for(surface)
        if not actions:
            self.bar.hide()
            return
        self.bar.show_for(surface, actions, _anchor_of(widget))

    # ---------- 内部 ----------
    def _run_action(self, action_id: str):
        surface = self.bar.surface
        if surface is None:
            return
        self.run(surface, action_id, self.anchor_of(surface))

    def _on_palette_pick(self, action_id: str):
        """面板关掉后把焦点还给编辑器，**绝不动光标**。

        `QTextEdit` 失焦时选区仍在 `textCursor` 里，但高亮会灰掉；`setFocus`
        只恢复焦点与高亮，不改光标位置，所以 `resolve_body()` 还能取到那一段。
        """
        surface = self.palette.surface
        if surface is None:
            return
        self._last_surface = surface
        w = surface.widget()
        if w is not None:
            try:
                w.setFocus(Qt.OtherFocusReason)
            except RuntimeError:
                pass
        self.run(surface, action_id, self.anchor_of(surface))

    def _on_palette_switch(self, surface):
        self._last_surface = surface
        self.palette.update_surface(surface, self.actions_for(surface))

    def _say(self, text, kind="info"):
        if self._toast is not None:
            self._toast(text, kind)

    def _open_models(self):
        self.review.close_card()
        goto = getattr(self.window, "goto", None)
        if callable(goto):
            goto("models")
