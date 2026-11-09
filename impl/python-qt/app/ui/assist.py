"""AI 文字助手的宿主壳（PRD §19 / TA-1~TA-12）。

内核 `core/text_ai.py` 不认 UI，应用只声明一个 `TextSurface`；本模块是唯一的桥：
**谁弹出、弹在哪、结果怎么让用户过目**。

三个部件职责不重叠：

- `AssistBar`    选中浮条：选中即出现，一点就走；
- `build_menu()` 动作菜单：工具栏 ✨ 按钮与右键菜单共用同一份动作声明；
- `AssistReview` 结果卡：流式显示，用户点「替换 / 插入 / 复制」才落回正文。

浮条与结果卡都是**主窗口的子控件**，不是独立窗口。为什么不用 `Qt.Tool`：
一旦成为独立顶层窗口，点按钮会激活它、编辑器随之失焦，选区高亮从画面上消失，
用户会以为「我刚选的字没了」；子控件跟着父窗口走，焦点留在编辑器里，也少一套
QSS 作用域（TH-25 的坑不必再踩一次）。代价是不能超出主窗口边界——对浮条来说
这反而是约束：弹不到窗口外面去。

局部内联样式一律不写，全部走 `theme.py` 里的 `#ObjectName` 规则：
无选择器的 `setStyleSheet` 会下传整棵子树，菜单会被渲染成纯黑（TH-25）。
"""
from PyQt5.QtCore import QEvent, QObject, QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QTextCursor
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QPlainTextEdit, QPushButton,
    QSizePolicy, QTextEdit, QVBoxLayout, QWidget,
)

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
    scope = SCOPE_NAMES.get(act.scope, act.scope)
    head = f"{act.label}（{scope}）"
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
        if self._plan.mode == text_ai.MODE_CLIPBOARD:
            self._copy()
            return
        self.accepted.emit(self._buf)

    def _copy(self):
        if not self._buf:
            return
        QApplication.clipboard().setText(self._buf)
        self.hint.setText("已复制")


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
        self.bar.activated.connect(self._run_action)
        self.review.accepted.connect(self._accept)
        self.review.dismissed.connect(lambda: None)
        self.review.configure.connect(self._open_models)

        self._plan = None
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
            self.review.close_card()
            self.bar.hide()
        except RuntimeError:
            pass

    # ---------- 外部入口 ----------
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
        try:
            plan = self.assistant.plan(surface, action)
        except text_ai.AssistError as e:
            self._say(f"{e.message}：{e.hint}" if e.hint else e.message, "warn")
            return None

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
        return task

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
    def _accept(self, text: str):
        plan = self._plan
        if plan is None:
            return
        result = self.assistant.adopt(plan, text)
        if result.get("ok"):
            self._say("已写回正文", "ok")
        elif result.get("stale"):
            # 卡片不关：内容还在，用户可以直接复制走，或关掉重新生成
            self._say("正文已变化，结果没写回，可复制后手动处理", "warn")
            self.review.hint.setText("正文已变化")
            return
        elif plan.mode == text_ai.MODE_CLIPBOARD:
            self._say("已复制到剪贴板", "ok")
        else:
            self._say(f"没有写回：{result.get('error') or '应用拒绝写入'}", "warn")
        self.review.close_card()

    # ---------- 事件 ----------
    def eventFilter(self, obj, ev):
        try:
            t = ev.type()
            if t == QEvent.MouseButtonRelease and ev.button() == Qt.LeftButton:
                if isinstance(obj, QWidget) and obj.window() is self.window:
                    QTimer.singleShot(0, lambda w=obj: self._maybe_show(w))
            elif t in (QEvent.MouseButtonPress, QEvent.Wheel):
                if self.bar.isVisible() and isinstance(obj, QWidget):
                    if not (obj is self.bar or self.bar.isAncestorOf(obj)):
                        self.bar.hide()
        except RuntimeError:                 # 控件已销毁（切页 / 关窗）
            return False
        return False

    def _maybe_show(self, widget):
        if self.hub is None:
            return
        try:
            if not widget.isVisible():
                return
        except RuntimeError:
            return
        surface = self.hub.owner_of(widget)
        if surface is None:
            return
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

    def _say(self, text, kind="info"):
        if self._toast is not None:
            self._toast(text, kind)

    def _open_models(self):
        self.review.close_card()
        goto = getattr(self.window, "goto", None)
        if callable(goto):
            goto("models")
