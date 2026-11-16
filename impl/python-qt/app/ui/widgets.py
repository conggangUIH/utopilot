"""通用 UI 组件：进度圈 / 阶段条 / 进度条 / 空态 / 结果卡片 / 会话记录视图。"""
from pathlib import Path

from PyQt5.QtCore import QEvent, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPalette, QPen
from PyQt5.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QPlainTextEdit, QPushButton, QProgressBar, QScrollArea, QSizePolicy, QStyle,
    QStyleOptionComboBox, QStylePainter, QStyledItemDelegate, QTextBrowser, QTextEdit,
    QVBoxLayout, QWidget,
)

from .. import media, mdrender, theme


class RowHeightDelegate(QStyledItemDelegate):
    """给列表项一个行高下限。

    QSS 里的 `::item { padding / min-height }` 不参与 QComboBox 弹出列表的
    sizeHint 计算（实测行高仍按字高 + 2px），所以只能由委托兜底，否则
    下拉项挤成一排小字。
    """

    def __init__(self, parent=None, min_h=34):
        super().__init__(parent)
        self.min_h = min_h

    def sizeHint(self, option, index):
        s = super().sizeHint(option, index)
        return QSize(s.width(), max(s.height(), self.min_h))


class ComboBox(QComboBox):
    """统一下拉框：弹出项行高舒适，避免密集小字（TH-13）。

    另外负责**当前项的省略**：Qt 非可编辑 QComboBox 用 drawItemText 画当前文本，
    不带 elide，名称一长就在文本框右缘被硬切——半个字留在那儿，也看不出后面还有
    内容（v3.32 实测 150px 宽的下拉里「长提示词名称…」被切成半截）。这里让样式
    只画背景/边框/箭头，文字自己按可用宽度画，超长以「…」收尾。
    下拉弹出列表不受影响（仍是完整名称）。
    """

    ROW_H = 34

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setItemDelegate(RowHeightDelegate(self, self.ROW_H))

    def paintEvent(self, _e):
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        text = opt.currentText
        has_icon = not opt.currentIcon.isNull()
        p = QStylePainter(self)
        if not has_icon:
            opt.currentText = ""        # 文字自己画，避免样式把它硬切
        p.drawComplexControl(QStyle.CC_ComboBox, opt)
        # 带图标的下拉本工程还没有：那种情况交回样式画（省略也没意义，
        # 自己画反而要重复算图标位置）
        if has_icon or not text or self.isEditable():
            return
        rect = self.style().subControlRect(QStyle.CC_ComboBox, opt,
                                           QStyle.SC_ComboBoxEditField, self)
        rect.adjust(0, 0, -2, 0)        # 右边留 2px，省略号不贴边
        elided = self.fontMetrics().elidedText(text, Qt.ElideRight, max(0, rect.width()))
        p.drawItemText(rect, Qt.AlignLeft | Qt.AlignVCenter, opt.palette,
                       self.isEnabled(), elided, QPalette.ButtonText)


class Spinner(QWidget):
    """16px 旋转进度圈：无确定时长任务的统一表达（PRD FB-2）。"""

    def __init__(self, size=16, parent=None):
        super().__init__(parent)
        self._size = size
        self._angle = 0
        self.setFixedSize(size, size)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self.hide()

    def _tick(self):
        self._angle = (self._angle + 12) % 360
        self.update()

    def start(self):
        self.show()
        if not self._timer.isActive():
            self._timer.start()

    def stop(self):
        self._timer.stop()
        self.hide()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = theme.tokens()
        rect = QRectF(1.5, 1.5, self._size - 3, self._size - 3)
        pen = QPen(QColor(t["border"]), 2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawEllipse(rect)
        pen.setColor(QColor(t["primary"]))
        p.setPen(pen)
        p.drawArc(rect, int((90 - self._angle) * 16), int(100 * 16))
        p.end()


class PhaseBar(QWidget):
    """固定 28px 阶段条：显示「在做什么」，不引起内容跳动（PRD W3-R6）。"""

    HEIGHT = 28

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        h = QHBoxLayout(self)
        h.setContentsMargins(2, 0, 2, 0)
        h.setSpacing(7)
        self.spinner = Spinner(14, self)
        self.label = QLabel("", self)
        self.label.setObjectName("Tiny")
        h.addWidget(self.spinner)
        h.addWidget(self.label, 1)
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick_elapsed)
        self._t0 = 0
        self._prefix = ""
        self._suffix = ""
        self._elapsed = False

    # ---------- 对外 ----------
    def busy(self, text, timed=False):
        """显示进行中：旋转圈 + 文案；timed=True 时追加已用秒数。"""
        import time
        self._elapsed = bool(timed)
        self._t0 = time.perf_counter()
        self._prefix, self._suffix = text, ""
        c = theme.tokens()["sub"]
        self.label.setStyleSheet(f"color:{c};")
        self.spinner.start()
        self.label.setText(self._compose())
        if timed:
            self._timer.start()
        else:
            self._timer.stop()

    def counter(self, text, suffix=""):
        """进行中但由调用方提供后缀（如字数），不显示计时。"""
        self._elapsed = False
        self._timer.stop()
        self.spinner.start()
        self.label.setStyleSheet(f"color:{theme.tokens()['sub']};")
        self.label.setText(text + suffix)

    def warn(self, text):
        self._timer.stop()
        self.spinner.stop()
        self.label.setStyleSheet(f"color:{theme.tokens()['warn']};")
        self.label.setText(text)

    def error(self, text):
        self._timer.stop()
        self.spinner.stop()
        self.label.setStyleSheet(f"color:{theme.tokens()['danger']};")
        self.label.setText(text)

    def ok(self, text):
        self._timer.stop()
        self.spinner.stop()
        self.label.setStyleSheet(f"color:{theme.tokens()['ok']};")
        self.label.setText(text)

    def clear(self):
        self._timer.stop()
        self.spinner.stop()
        self.label.setText("")

    def flash(self, text, ms=1600, kind="info"):
        """一次性轻提示，ms 后自动清空（不打断输入）。"""
        color = {
            "info": theme.tokens()["sub"],
            "ok": theme.tokens()["ok"],
            "warn": theme.tokens()["warn"],
            "error": theme.tokens()["danger"],
        }[kind]
        self._timer.stop()
        self.spinner.stop()
        self.label.setStyleSheet(f"color:{color};")
        self.label.setText(text)
        QTimer.singleShot(ms, self._clear_if_same(text))

    def _clear_if_same(self, text):
        def fn():
            if self.label.text() == text:
                self.label.setText("")
        return fn

    def _compose(self):
        if not self._elapsed:
            return self._prefix
        import time
        return f"{self._prefix} {time.perf_counter() - self._t0:.1f}s"

    def _tick_elapsed(self):
        self.label.setText(self._compose())


class ProgressLine(QWidget):
    """确定性进度条：n/N + 当前任务 + 取消（PRD L3）。"""

    canceled = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.label = QLabel("", self)
        self.label.setObjectName("Tiny")
        self.cancel_btn = QPushButton("取消", self, objectName="Link")
        self.cancel_btn.clicked.connect(self._on_cancel)
        row.addWidget(self.label, 1)
        row.addWidget(self.cancel_btn)
        v.addLayout(row)
        self.bar = QProgressBar(self)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        v.addWidget(self.bar)
        self.hide()

    def _on_cancel(self):
        self.cancel_btn.setEnabled(False)
        self.label.setText("正在取消…")
        self.canceled.emit()

    def start(self, total, text="准备中…"):
        self.show()
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(0)
        self.cancel_btn.setEnabled(True)
        self.label.setText(text)

    def update(self, done, total, text=""):
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(done)
        self.label.setText(text or f"已测 {done} / {total}")

    def finish(self, text=""):
        self.bar.setValue(self.bar.maximum())
        if text:
            self.label.setText(text)
        self.cancel_btn.hide()
        QTimer.singleShot(2200, self.hide)

    def fail(self, text):
        self.label.setText(text)
        self.cancel_btn.hide()

    def reset(self):
        self.cancel_btn.show()
        self.cancel_btn.setEnabled(True)
        self.hide()


class ElideLabel(QLabel):
    """单行标签：宽度不足时以「…」收尾，且不撑宽父布局（TH-1）。

    `mode` 选省略位置：标题用 `ElideRight`（保留开头），路径用 `ElideMiddle`
    （保留盘符与末级目录，中间省略）——路径从右往左硬切会把最有信息量的末段
    目录名切掉，只剩一长串没用的前缀。

    省略一旦发生就自动挂全文 tooltip（TH-20）：省略号只是「告诉你后面还有」，
    真的被省掉的内容必须能回看，否则就是把信息藏起来了。

    `natural=True` 用于「按文字自然宽、空间不够才省略」的场景（计数、状态行）。
    默认的 `Ignored` 策略在 `QHBoxLayout` 里 sizeHint 被无视，stretch=0 时会分到
    0 宽，文字直接消失——比硬切还糟。
    """

    def __init__(self, text="", parent=None, mode=Qt.ElideRight, natural=False, **kw):
        super().__init__(text, parent, **kw)
        self._full = text or ""
        self._mode = mode
        self._natural = natural
        if natural:
            self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        else:
            self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._apply()

    def sizeHint(self):
        # 省略后 text() 变短，默认 sizeHint 会跟着缩水 → 布局越给越少 → 永久锁死在
        # 「未完成 …」。sizeHint 必须按全文算，宽度变化只由布局决定。
        if self._natural and self._full:
            fm = self.fontMetrics()
            return QSize(fm.horizontalAdvance(self._full) + 2, super().sizeHint().height())
        return super().sizeHint()

    def minimumSizeHint(self):
        if self._natural:
            return QSize(0, super().minimumSizeHint().height())
        return super().minimumSizeHint()

    def setText(self, text):
        self._full = text or ""
        super().setText(self._full)
        self._apply()

    def full_text(self):
        return self._full

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply()

    def _apply(self):
        w = self.width() - 2
        if w <= 0 or not self._full:
            return
        out = self.fontMetrics().elidedText(self._full, self._mode, w)
        if out != super().text():
            super().setText(out)
        self.setToolTip(self._full if out != self._full else "")


class EmptyState(QWidget):
    """空态：说明「为什么空」+「下一步怎么做」（PRD 6 / INTERACTION 旧约）。"""

    def __init__(self, icon="💬", title="", desc="", parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 40, 20, 20)
        v.setSpacing(6)
        v.addStretch(1)
        ic = QLabel(icon, self)
        ic.setAlignment(Qt.AlignCenter)
        ic.setStyleSheet("font-size:26px;")
        v.addWidget(ic)
        self.title = QLabel(title, self)
        self.title.setAlignment(Qt.AlignCenter)
        self.title.setStyleSheet("font-size:14px;font-weight:600;")
        v.addWidget(self.title)
        self.desc = QLabel(desc, self)
        self.desc.setAlignment(Qt.AlignCenter)
        self.desc.setWordWrap(True)
        self.desc.setObjectName("Tiny")
        v.addWidget(self.desc)
        v.addStretch(2)

    def set_text(self, icon, title, desc):
        self.title.setText(title)
        self.desc.setText(desc)


class ResultCard(QFrame):
    """结构化结果卡片：键值网格 + 展开/收起 + 复制 JSON（PRD W3-R12）。"""

    MAX_COLLAPSED = 5

    def __init__(self, obj, parent=None):
        super().__init__(parent)
        self.setObjectName("ResultCard")
        self._obj = obj
        self._expanded = False
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("结构化结果", self)
        title.setStyleSheet(f"color:{theme.tokens()['primary']};font-weight:600;font-size:12px;")
        head.addWidget(title)
        head.addStretch(1)
        self.toggle_btn = QPushButton("展开", self, objectName="Link")
        self.toggle_btn.clicked.connect(self._toggle)
        head.addWidget(self.toggle_btn)
        copy_btn = QPushButton("复制 JSON", self, objectName="Link")
        copy_btn.clicked.connect(self._copy)
        head.addWidget(copy_btn)
        v.addLayout(head)

        self.grid = QVBoxLayout()
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(0)
        v.addLayout(self.grid)
        self._build()

    # ---------- 内部 ----------
    def _rows(self):
        import json as _json
        if isinstance(self._obj, dict):
            return [
                (str(k), v if not isinstance(v, (dict, list)) else _json.dumps(v, ensure_ascii=False))
                for k, v in self._obj.items()
            ]
        if isinstance(self._obj, list):
            return [
                (f"#{i + 1}", v if not isinstance(v, (dict, list)) else _json.dumps(v, ensure_ascii=False))
                for i, v in enumerate(self._obj)
            ]
        return []

    def _build(self):
        while self.grid.count():
            it = self.grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        rows = self._rows()
        show = rows if self._expanded else rows[: self.MAX_COLLAPSED]
        t = theme.tokens()
        for k, val in show:
            row = QWidget(self)
            row.setObjectName("ResultRow")
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 3, 0, 3)
            h.setSpacing(10)
            kl = QLabel(str(k), row, objectName="ResultKey")
            kl.setFixedWidth(104)
            kl.setWordWrap(True)
            vl = QLabel(str(val), row, objectName="ResultVal")
            vl.setWordWrap(True)
            vl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            h.addWidget(kl, 0, Qt.AlignTop)
            h.addWidget(vl, 1)
            # 必须带选择器：无选择器的 `border-bottom:…` 会连同虚线一起下传给两个
            # 标签（Qt 的样式继承规则，见 TH-25）。曾经这么写过，只是 `vl` 恰好比
            # 容器矮 1~2px、行貌没歪，虚线才「碰巧看不见」——换个字号或行距就会
            # 各自画出半截虚线。容器是裸 QWidget，QSS 默认不画边框，需一起放开。
            row.setAttribute(Qt.WA_StyledBackground, True)
            row.setStyleSheet(
                f"#ResultRow{{border-bottom:1px dashed {t['border']};}}")
            self.grid.addWidget(row)
        hidden = len(rows) - len(show)
        self.toggle_btn.setVisible(hidden > 0 or self._expanded)
        if not self._expanded and hidden > 0:
            self.toggle_btn.setText(f"展开 {hidden} 项")
        elif self._expanded:
            self.toggle_btn.setText("收起")

    def _toggle(self):
        self._expanded = not self._expanded
        self._build()

    def _copy(self):
        import json as _json
        QApplication.clipboard().setText(_json.dumps(self._obj, ensure_ascii=False, indent=2))


class CopyChip(QPushButton):
    """悬停才现形的复制角标（v3.48 / CP-1）。

    常驻按钮会让正文区到处是「复制」，而复制是**偶尔**动作、不是常驻选择：
    一段答案阅读时该是文字，要用的时候才冒出来。所以默认完全透明不可见，
    宿主容器 hover 时统一 `set_revealed(True)`。

    为什么不靠 QSS `:hover`：`QPushButton:hover` 只在该按钮自己被指到时触发，
    用户把鼠标移进正文却不在这 44px 的小方块上时，按钮仍然看不见——等于没入口。
    所以由容器统一广播。

    `tiny=True` 用于代码块角落的「复制代码」：更小、半透明、压在代码底上。
    """

    def __init__(self, text="复制", parent=None, tiny=False):
        super().__init__(text, parent)
        self.setObjectName("CopyChip")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)     # 不抢正文的焦点，不打断选中
        self.setProperty("tiny", "true" if tiny else "false")
        self._revealed = False
        self.setVisible(False)              # 必须直接藏：走 set_revealed 会被短路

    def set_revealed(self, on):
        on = bool(on)
        if on == self._revealed:
            return
        self._revealed = on
        self.setVisible(on)

    def revealed(self):
        return self._revealed


class HoverCopyBox(QWidget):
    """给任意子控件加「悬停显示复制角标」（CP-1）。

    - 子控件 `content` 铺满整个盒子，角标浮在它**右上角**，不参与布局、不占版面；
    - 鼠标进入 / 离开盒子时统一广播显隐（见 `CopyChip` 为何不用 QSS hover）；
    - 复制成功后角标文字临时变「✓ 已复制」，1.4s 复位，复用同一个按钮不新增控件。

    两种挂法：
    - `reserve=N`（默认 0，即「外侧」）：布局在 content 右边额外留出 N px，角标落在
      这段留白里，**不压字**。正文第一行是从左往右顶满排的，角标压右上角必然盖住
      那一行尾巴（实测「复制答案」正压在首行文字右侧）；宿主用 `margin_for()` 算 N。
    - `reserve=0` 且 `side="inside"`：角标浮在 content 内部右上角。只用于内容本身
      右侧有空白的情形（问题块是居左单行，右侧天然空着），不必预留边距。

    `on_reveal` / `on_resize` 是额外回调：答案区的代码块角标是**另一个**父控件下的
    子控件，显隐与重排得跟着这个盒子一起走，所以广播时一并通知。
    """

    RESET_MS = 1400

    def __init__(self, content, text="复制", parent=None, top=2, right=6, tiny=False,
                 side="inside", reserve=0):
        super().__init__(parent)
        self._content = content
        self._top = top
        self._right = right
        self._side = side
        self._reserve = max(0, int(reserve))
        self.chip = CopyChip(text, self, tiny=tiny)
        self.chip.clicked.connect(self._on_copy)
        self._copier = None
        self._label = text
        self.on_reveal = None
        self.on_resize = None
        self._reset = QTimer(self)
        self._reset.setSingleShot(True)
        self._reset.timeout.connect(self._restore)
        content.setParent(self)
        self.setMouseTracking(True)
        self._place()

    # ---------- 布局 ----------
    @staticmethod
    def chip_width(label, tiny=False):
        """角标真实宽度（px）：按 QSS 生效后的字号量文字，再补内边距与边框。

        不能靠估算：`#CopyChip` 的 padding / font-size 都在 QSS 里，改一行 CSS
        就会和写死的数字脱节，角标会压到文字或留出一段白（TH-25 同类问题）。
        """
        from PyQt5.QtGui import QFont, QFontMetrics
        from PyQt5.QtWidgets import QPushButton
        f = QFont(QPushButton().font())
        f.setPixelSize(11 if tiny else 12)
        pad = 7 if tiny else 9          # 与 #CopyChip / [tiny="true"] 的 padding 同步
        return QFontMetrics(f).horizontalAdvance(label) + 2 * pad + 2 + 2

    @classmethod
    def margin_for(cls, label, tiny=False, gap=8):
        """`side="outside"` 时要给布局预留的右边距（px）。"""
        return cls.chip_width(label, tiny) + gap

    def revealable(self):
        return self.chip

    # ---------- 接线 ----------
    def on_copy(self, fn):
        """`fn() -> bool | None`：True / None 视为成功，False 不提示。"""
        self._copier = fn

    def copy_text(self, fn):
        """`fn() -> str`：直接取要复制的文本。"""
        self._copier = lambda: self._put(fn())

    @staticmethod
    def _put(text):
        text = text or ""
        if not text.strip():
            return False
        QApplication.clipboard().setText(text)
        return True

    def _on_copy(self):
        if self._copier is None:
            return
        try:
            ok = self._copier()
        except Exception:                   # noqa: BLE001 - 复制失败不该炸界面
            ok = False
        if ok is False:
            return
        self.chip.setText("✓ 已复制")
        self._reset.start(self.RESET_MS)

    def _restore(self):
        self.chip.setText(self._label)

    # ---------- 布局 ----------
    def _place(self):
        # 用横向布局 + 一个固定宽的占位控件留白：`QVBoxLayout.addSpacing()` 只加
        # 纵向的 spacing，塞在 QVBoxLayout 里根本不会给 content 让出右边距
        # （实测 answer 仍然顶满 720，角标只能压字）。
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._content, 1)
        if self._reserve:
            lay.addSpacing(self._reserve)   # 给角标腾出的右侧留白
        self._lay = lay
        self.chip.adjustSize()
        self._relocate()

    def _relocate(self):
        """把角标摆到右上角：有预留就落在 content 右边，否则压在内部右上角。"""
        self.chip.adjustSize()
        if self._reserve:
            x = self._content.x() + self._content.width() + 6
            x = min(x, max(0, self.width() - self.chip.width()))
        else:
            x = max(0, self.width() - self.chip.width() - self._right)
        # 有预留时角标要顶在第一行上沿对齐正文（top 由调用方给）
        self.chip.move(int(x), int(self._top))
        self.chip.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relocate()
        if self.on_resize is not None:
            # 宽度变了，宿主那侧的浮层（代码块角标）要跟着重排。重排动作由宿主
            # 实现（见 RoundWidget._fit），这里只负责通知，不猜宿主的内部结构。
            self.on_resize()

    # ---------- 显隐 ----------
    def enterEvent(self, e):
        self._broadcast(True)
        super().enterEvent(e)

    def leaveEvent(self, e):
        # 角标本身也是本盒子的子控件：鼠标从正文移进角标不算离开，
        # Qt 会补一对「离开子控件」事件，不会把按钮立刻藏起来。
        self._broadcast(False)
        super().leaveEvent(e)

    def _broadcast(self, on):
        self.chip.set_revealed(on)
        if self.on_reveal is not None:
            self.on_reveal(on)

    def revealed(self):
        return self.chip.revealed()


class RoundWidget(QFrame):
    """一轮问答：问题块 + 答案正文 + 结构化结果卡片。"""

    def __init__(self, question, meta="", parent=None):
        super().__init__(parent)
        self.setObjectName("RoundBox")
        self._md = ""
        self._result = None
        self._question = question or ""
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(7)

        t = theme.tokens()
        self.q = QLabel(self)
        self.q.setTextFormat(Qt.RichText)
        self.q.setWordWrap(True)
        self.q.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.q.setStyleSheet(
            f"background:{t['qbg']};border-left:3px solid {t['qline']};"
            f"border-radius:7px;padding:8px 12px;color:{t['primary']};font-weight:600;"
        )
        self.q.setText(self._qhtml(question))
        # 问题块也挂一个角标：贴在上一条消息里、只想把问题本身抄出来（去别处
        # 重问 / 记笔记）是常见动作，而右键选中再复制要先拖一遍鼠标（CP-1）。
        # 放 `inside`：问题块是居左的单行短文，右侧天然空着，不必预留边距。
        qbox = HoverCopyBox(self.q, "复制问题", self, top=6, right=10, side="inside")
        qbox.copy_text(lambda: self._question)
        qbox.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.q_copy = qbox
        v.addWidget(qbox)

        self.meta = QLabel(meta, self, objectName="RoundMeta")
        self.meta.setVisible(bool(meta))
        v.addWidget(self.meta)

        self.answer = QTextBrowser(self)
        self.answer.setObjectName("AnswerView")
        self.answer.setOpenExternalLinks(True)
        self.answer.setFrameShape(QFrame.NoFrame)
        self.answer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.answer.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.answer.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # 角标的位置由 HoverCopyBox 的 `reserve` 在布局里留出来（见该类说明）。
        # 不能用 `answer.setContentsMargins()`：QAbstractScrollArea 的 contentsMargins
        # 不改 viewport 尺寸，实测右边距加了、viewport 宽度一点没变。
        # 也**不能**写内联样式。无选择器的声明块（`background:transparent;…`）
        # 按 Qt 规则会下传给所有子控件，而 `createStandardContextMenu()` 造出来的
        # 右键菜单正是它的子控件 —— 菜单于是继承 `background:transparent`，作为
        # 顶层弹窗渲染时退成纯黑：(0,0,0)。亮色主题下最刺眼（本该是白底），暗色
        # 主题下也与卡片色 #1E2330 对不上，正是「右键菜单配色和主题不匹配」的成因。
        # 透明底与去边框全局 QSS 已经给了（`QTextBrowser, QTextEdit#AnswerView`），
        # 删掉这行外观不变，只把菜单的配色还给主题（v3.48 / TH-25）。
        # 同理，下面这些浮层角标一律不用内联样式，外观全走全局 QSS 的 #CopyChip。

        # 答案区：悬停出「复制答案」，代码块各自出「复制代码」（CP-1 / CP-2）。
        # 代码块按钮是 answer 的子控件：QTextBrowser 的子控件画在文档之上，
        # 跟着 answer 的滚动一起走；代码块位置每次 set_answer 后重新量。
        self.answer_box = HoverCopyBox(self.answer, "复制答案", self, top=2,
                                       reserve=HoverCopyBox.margin_for("复制答案"))
        # 盒子本身别被纵向拉长：`RoundWidget` 是 QVBoxLayout，QWidget 默认
        # Preferred/Preferred，会被撑到比里面的正文高，角标那 2px 的位移和
        # 代码块的坐标就都对不上了（实测盒子 236px 而 answer 只有 108px）。
        self.answer_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.answer_box.copy_text(lambda: self._md)
        self.answer_box.on_reveal = self._reveal_code_chips
        self.answer_box.on_resize = self._schedule_code_chips
        self._code_chips = []
        v.addWidget(self.answer_box)

        self.placeholder = QLabel("◷ 等待首字…", self, objectName="Tiny")
        v.addWidget(self.placeholder)
        self.answer.hide()

        self.card_holder = QVBoxLayout()
        self.card_holder.setContentsMargins(0, 0, 0, 0)
        v.addLayout(self.card_holder)

    @staticmethod
    def _qhtml(text):
        from html import escape
        return escape(text).replace("\n", "<br>")

    # ---------- 代码块角标（CP-2） ----------
    def _code_ranges(self):
        """从已渲染的文档里找出代码块（连续若干块，同底色 + 等宽字体）。

        为什么要认文档而不是认 Markdown：` ``` ` 的围栏在 render 阶段就被吃掉了，
        留在这里的只有样式。靠「底色 === codebg 且字体是 Consolas」判定，
        与 `mdrender` 给 `<pre>` 写的那套样式一一对应，两边改一处必须同步改另一处。
        """
        doc = self.answer.document()
        t = theme.tokens()
        bg = QColor(t["codebg"]).name().lower()
        out, cur = [], None
        lay = doc.documentLayout()
        blk = doc.begin()
        while blk.isValid():
            cf = blk.charFormat()
            is_code = (
                cf.background().style() != Qt.NoBrush
                and QColor(cf.background().color()).name().lower() == bg
                and "consolas" in cf.fontFamily().lower()
            )
            r = lay.blockBoundingRect(blk)
            if is_code:
                end = blk.position() + blk.length() - 1
                if cur is None:
                    cur = {"start": blk.position(), "end": end, "top": r.top(), "bottom": r.bottom()}
                else:                       # 连续块并入同一段
                    cur["end"] = end
                    cur["bottom"] = r.bottom()
            elif cur is not None:
                out.append(cur)
                cur = None
            blk = blk.next()
        if cur is not None:
            out.append(cur)
        return out

    def _code_text(self, start, end):
        from PyQt5.QtGui import QTextCursor
        doc = self.answer.document()
        c = QTextCursor(doc)
        c.setPosition(start)
        c.setPosition(end, QTextCursor.KeepAnchor)
        # U+2029 是 Qt 的段落分隔符，落到剪贴板里会变成怪字符，换回真换行
        return c.selectedText().replace("\u2029", "\n").strip("\n")

    def sync_code_chips(self):
        """按当前文档重排代码块角标。空文档 / 无代码块时清空。"""
        for chip in self._code_chips:
            chip.setParent(None)
            chip.deleteLater()
        self._code_chips = []
        if self.answer.isHidden():
            return
        ranges = self._code_ranges()
        if not ranges:
            return
        off = self.answer.viewport().pos()      # 无边框 + 无滚动条：偏移恒为 0
        width = self.answer.viewport().width()
        for r in ranges:
            chip = CopyChip("复制代码", self.answer, tiny=True)
            text = self._code_text(r["start"], r["end"])
            chip.clicked.connect(lambda _=False, s=text, c=chip: self._copy_code(s, c))
            chip.adjustSize()
            # 贴在代码块右上角的内侧：与代码背景留 8px，不压到首行文字
            chip.move(max(0, width - chip.width() - 10),
                      int(off.y() + r["top"] + 8))
            chip.hide()
            chip.raise_()
            self._code_chips.append(chip)
        self._reveal_code_chips(self.answer_box.revealed())

    def _copy_code(self, text, chip):
        if not (text or "").strip():
            return
        QApplication.clipboard().setText(text)
        chip.setText("✓ 已复制")
        QTimer.singleShot(1400, lambda c=chip: c.setText("复制代码")
                          if c is not None else None)

    def _reveal_code_chips(self, on):
        for chip in self._code_chips:
            chip.setVisible(bool(on) and self.answer_box.isVisible())

    def _schedule_code_chips(self):
        """推迟一拍再重排代码块角标（CP-2）。

        不能在 `set_answer` 里同步算：那时 `RoundWidget` 还没被布局管理器摆进
        父布局，`answer.viewport().width()` 是 100（构造期默认值），按钮就贴在
        左边 30px 处。布局落定要等下一轮事件循环，所以统一排到 `QTimer(0)`。
        多次触发合并成一次，避免窗口拖动时每像素都重建一堆按钮。
        """
        if not self._code_chips and not self._md:
            return
        if getattr(self, "_chip_timer", None) is None:
            self._chip_timer = QTimer(self)
            self._chip_timer.setSingleShot(True)
            self._chip_timer.setInterval(0)
            self._chip_timer.timeout.connect(self.sync_code_chips)
        self._chip_timer.start()

    # ---------- 对外 ----------
    def set_answer(self, md, streaming=False):
        self._md = md or ""
        if md:
            self.placeholder.hide()
            self.answer.show()
            mdrender.apply_to(self.answer, self._md)
            self._fit()
            self._schedule_code_chips()
        if not streaming:
            self.attach_result(mdrender.extract_json(self._md))

    def set_error(self, text):
        t = theme.tokens()
        self.placeholder.hide()
        self.answer.show()
        self.answer.setHtml(
            f"<div style='color:{t['danger']};line-height:1.7'>"
            f"<b>请求失败</b><br>{text}</div>"
        )
        self._fit()
        self._schedule_code_chips()

    def set_note(self, text, kind="warn"):
        """在答案上方插入一条分隔提示（换模型重试等）。"""
        t = theme.tokens()
        color = t["warn"] if kind == "warn" else t["sub"]
        bg = t["warnbg"] if kind == "warn" else t["cardbg"]
        self.meta.setText(
            f"<span style='background:{bg};color:{color};border-radius:5px;"
            f"padding:1px 7px'>{text}</span>"
        )
        self.meta.setVisible(True)
        self.meta.setTextFormat(Qt.RichText)

    def set_meta(self, text):
        self.meta.setText(text)
        self.meta.setTextFormat(Qt.PlainText)
        self.meta.setVisible(bool(text))

    def attach_result(self, obj):
        if obj is None:
            return
        if self._result is not None:
            self._result.deleteLater()
            self._result = None
        self._result = ResultCard(obj, self)
        self.card_holder.addWidget(self._result)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _fit(self):
        w = self.answer.viewport().width()
        if w <= 10:
            return
        doc = self.answer.document()
        doc.setTextWidth(w)
        h = doc.size().height()
        self.answer.setFixedHeight(max(24, int(h) + 6))
        # 宽度变了，代码块在文档里会重新折行 → 每个块的 top/bottom 都变，
        # 角标必须跟着重排，否则窗口一拉宽按钮就漂到别的段落上。
        if self._code_chips:
            self._schedule_code_chips()


class TranscriptView(QScrollArea):
    """会话记录视图：轮次卡片纵向排列，自动跟随底部，可回跳最新。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self._body = QWidget()
        self.v = QVBoxLayout(self._body)
        self.v.setContentsMargins(4, 4, 8, 6)
        self.v.setSpacing(20)
        self.v.addStretch(1)
        self.setWidget(self._body)

        self.rounds = []
        self._follow = True
        self.auto_follow = True        # False：只读详情（收藏页），不被拉到底、不显示「回到最新」

        self.jump = QPushButton("↓ 回到最新", self)
        self.jump.setObjectName("JumpBtn")
        self.jump.clicked.connect(self.scroll_bottom)
        self.jump.hide()

        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.verticalScrollBar().rangeChanged.connect(self._on_range)

    # ---------- 对外 ----------
    def clear(self):
        for w in self.rounds:
            w.deleteLater()
        self.rounds = []
        self._follow = True
        self.jump.hide()

    def begin_round(self, question, meta=""):
        w = RoundWidget(question, meta, self._body)
        self.v.insertWidget(self.v.count() - 1, w)
        self.rounds.append(w)
        self._follow = True
        self.scroll_bottom()
        return w

    def load(self, rounds_data, source_label="", start="bottom"):
        """装载轮次。start="top" 用于只读详情：从头看，不自动跟随到底部。"""
        self.clear()
        self.auto_follow = start != "top"
        for r in rounds_data or []:
            meta_bits = []
            if r.get("model"):
                meta_bits.append(f"模型：{r['model']}")
            if r.get("latency_ms"):
                meta_bits.append(f"首字 {int(r['latency_ms'])}ms")
            w = self.begin_round(r.get("question", ""), " · ".join(meta_bits))
            if r.get("answer_md"):
                w.set_answer(r["answer_md"])
            else:
                w.placeholder.setText("（无内容）")
        self._follow = self.auto_follow
        if self.auto_follow:
            QTimer.singleShot(0, self.scroll_bottom)
        else:
            self.jump.hide()
            QTimer.singleShot(0, lambda: self.verticalScrollBar().setValue(0))

    def scroll_bottom(self):
        self._follow = True
        self.jump.hide()
        sb = self.verticalScrollBar()
        QTimer.singleShot(0, lambda: sb.setValue(sb.maximum()))

    def refresh_layout(self):
        for w in self.rounds:
            w._fit()

    # ---------- 内部 ----------
    def _at_bottom(self):
        sb = self.verticalScrollBar()
        return sb.maximum() - sb.value() <= 48

    def _on_scroll(self, _):
        if not self.auto_follow:
            return
        if self._at_bottom():
            if not self._follow:
                self._follow = True
                self.jump.hide()
        else:
            if self._follow:
                self._follow = False
            if not self.jump.isVisible() and self.rounds:
                self.jump.show()
                self.jump.raise_()
                self._place_jump()

    def _on_range(self, _min, _max):
        if self.auto_follow and self._follow:
            sb = self.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _place_jump(self):
        if not self.jump.isVisible():
            return
        self.jump.adjustSize()
        x = self.viewport().width() - self.jump.width() - 18
        y = self.height() - self.jump.height() - 14
        self.jump.move(max(0, x), max(0, y))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_jump()
        QTimer.singleShot(0, self.refresh_layout)


class TwoLineDelegate(QStyledItemDelegate):
    """两行列表项：图标块 + 标题 + 副行（支持关键词高亮 HTML）。

    高度按内容自适应（副行换行会撑高本行，不再溢出压到下一项）；
    绘制裁剪到本项矩形，任何长度文案都不会与相邻行重叠。

    数据角色：DisplayRole=标题，UserRole+1=副行 HTML，UserRole+2=业务 id，
    UserRole+3=图标字符（缺省取标题首字），UserRole+4=是否已收藏（星标态）。
    """

    PAD_X = 12        # 文本左右内缩（相对 item 矩形）
    PAD_TOP = 8
    PAD_BOT = 8
    TITLE_H = 22      # 标题行高
    GAP = 3           # 标题与副行间距
    MIN_H = 58        # 单行副行的最小行高（行间留白，避免密排拥挤）
    ICON = 24         # 左侧图标块边长
    ICON_GAP = 10     # 图标与文本间距
    STAR_W = 26       # 右侧星标占位宽
    STAR = 16         # 星标字形边长
    SUB_SLACK = 6     # sizeHint 量宽余量：paint 拿到的宽度可能比 sizeHint 时略窄，
                      # 差几像素就会多折一行、行高不足把文字裁掉（实测 276 vs 272）

    def __init__(self, parent=None, sub_size=11.5, show_icon=True, show_star=False):
        super().__init__(parent)
        self.sub_size = sub_size
        self.show_icon = show_icon
        self.show_star = show_star

    def _text_dx(self):
        return self.ICON + self.ICON_GAP if self.show_icon else 0

    def _star_w(self):
        return self.STAR_W if self.show_star else 0

    def star_rect(self, rect):
        """星标命中/绘制矩形（与 paint 同一套几何，供列表做点击判定）。"""
        r = QRect(rect).adjusted(4, 2, -4, -2)
        cx = r.right() - self.PAD_X - self.STAR // 2 + 2
        cy = r.center().y()
        return QRect(cx - self.STAR // 2, cy - self.STAR // 2, self.STAR, self.STAR)

    def _content_width(self, option):
        """副行可用文本宽度（与 paint 中一致）。"""
        w = option.rect.width()
        if w <= 0:
            view = self.parent()
            try:
                w = view.viewport().width()
            except Exception:
                w = 320
        # 外层 4px 左右内缩 + 文本左右 pad + 图标占位 + 星标占位
        return max(40, w - 2 * 4 - 2 * self.PAD_X - self._text_dx() - self._star_w())

    def _sub_doc(self, sub, width):
        from PyQt5.QtGui import QTextDocument
        t = theme.tokens()
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        # 注意：Qt 富文本对小数 px（如 11.5px）解析异常，会算出数倍行高，
        # 因此这里一律取整为整数 px，保证 sizeHint 与真实行高一致。
        fs = max(9, int(round(self.sub_size)))
        doc.setHtml(
            f"<div style='color:{t['sub']};font-size:{fs}px;line-height:1.35'>{sub}</div>"
        )
        doc.setTextWidth(max(20, width))
        return doc

    def sizeHint(self, option, index):
        from PyQt5.QtCore import QSize
        w = option.rect.width()
        sub = index.data(Qt.UserRole + 1) or ""
        h = self.PAD_TOP + self.TITLE_H + self.PAD_BOT
        if sub:
            doc = self._sub_doc(sub, self._content_width(option) - self.SUB_SLACK)
            h += self.GAP + int(round(doc.size().height()))
        width = w if w > 0 else self._content_width(option) + 2 * self.PAD_X
        return QSize(width, max(self.MIN_H, h))

    def paint(self, p, option, index):
        t = theme.tokens()
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = option.rect.adjusted(4, 2, -4, -2)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        if selected or hovered:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(t["activebg"] if selected else t["hover"]))
            p.drawRoundedRect(r, 7, 7)

        # 裁剪到本项矩形：即便文案过长也绝不溢出到相邻行
        p.setClipRect(option.rect)

        title = index.data(Qt.DisplayRole) or ""
        sub = index.data(Qt.UserRole + 1) or ""
        dx = self._text_dx()

        if self.show_icon:
            ch = index.data(Qt.UserRole + 3) or initial_of(title)
            # 用整数 QRect 重载绘制：QRectF 版 drawText 在部分 PyQt5 组合下会崩
            ic = QRect(int(r.x() + self.PAD_X),
                       int(r.y() + (r.height() - self.ICON) / 2),
                       self.ICON, self.ICON)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(t["card"] if selected else t["activebg"]))
            p.drawRoundedRect(ic, 7, 7)
            fi = QFont(option.font)
            fi.setPointSizeF(9)
            fi.setBold(True)
            p.setFont(fi)
            p.setPen(QColor(t["primary"]))
            p.drawText(ic, Qt.AlignCenter, ch)

        f = option.font
        f.setPointSizeF(10)
        f.setBold(selected)
        p.setFont(f)
        p.setPen(QColor(t["primary"] if selected else t["text"]))
        title_rect = QRectF(r.x() + self.PAD_X + dx, r.y() + self.PAD_TOP,
                            r.width() - 2 * self.PAD_X - dx - self._star_w(), self.TITLE_H)
        fm = p.fontMetrics()
        p.drawText(title_rect, Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(title, Qt.ElideRight, int(title_rect.width())))

        # 右侧星标：已收藏常显（金色实心）；未收藏只在 hover / 选中时露出来，
        # 避免每一行都挂一个空心星把列表弄花（W1-C12）
        if self.show_star:
            fav = bool(index.data(Qt.UserRole + 4))
            if fav or hovered or selected:
                fs = QFont(option.font)
                fs.setPointSizeF(11)
                p.setFont(fs)
                p.setPen(QColor(t["warn"] if fav else t["sub"]))
                p.drawText(self.star_rect(option.rect), Qt.AlignCenter, "★" if fav else "☆")

        if sub:
            doc = self._sub_doc(sub, self._content_width(option))
            p.translate(r.x() + self.PAD_X + dx,
                        r.y() + self.PAD_TOP + self.TITLE_H + self.GAP)
            doc.drawContents(p)
        p.restore()


class StarListWidget(QListWidget):
    """带行尾星标的列表：点星标 = 切换收藏，且不改变当前选中项（W1-C12）。

    命中判定复用委托的 `star_rect()`，保证「画在哪就能点在哪」；
    只有星标附近给手型光标，其余区域保持箭头，避免整行读成可点按钮。
    """

    star_clicked = pyqtSignal(object)      # QListWidgetItem

    HIT_PAD = 8        # 星标可点范围比字形略大，手感更稳

    def __init__(self, parent=None, **kw):
        super().__init__(parent, **kw)      # 允许 objectName 等 Qt 属性直传
        self.setMouseTracking(True)

    def _star_hit(self, pos):
        d = self.itemDelegate()
        if not getattr(d, "show_star", False):
            return False
        it = self.itemAt(pos)
        if it is None:
            return False
        rc = d.star_rect(self.visualItemRect(it))
        return rc.adjusted(-self.HIT_PAD, -self.HIT_PAD,
                           self.HIT_PAD, self.HIT_PAD).contains(pos)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self._star_hit(e.pos()):
            self.star_clicked.emit(self.itemAt(e.pos()))
            e.accept()
            return                     # 不交给基类：点星标不改当前选中项
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        self.viewport().setCursor(
            Qt.PointingHandCursor if self._star_hit(e.pos()) else Qt.ArrowCursor)
        super().mouseMoveEvent(e)


# ================= 列表/卡片图标块 =================
def initial_of(text, fallback="·"):
    """图标块里显示的字：首个字母（大写）或首个汉字；找不到可用字符时用 fallback。"""
    for ch in (text or "").strip():
        if ch.isalnum():
            return ch.upper() if ch.isascii() else ch
    return fallback


# ================= 模板卡片（PRD W1-T3） =================
def safe_icon(icon, name, blank=False):
    """图标字体缺字形时退回首字，避免卡片上出现方框（🩻 等新 emoji 常缺）。

    `blank=True` 时缺字形返回空串：用于「图标 + 名称」并排展示的纯文本场景
    （列表项、编辑区标题），那里退回首字会变成「医 医学影像」，宁可不显示图标。
    """
    from PyQt5.QtGui import QFont, QFontMetrics

    ch = (icon or "").strip()[:1]
    if ch:
        fm = QFontMetrics(QFont("Segoe UI Emoji"))
        if fm.inFontUcs4(ord(ch)):
            return icon.strip()
    if blank:
        return ""
    return (name or "模").strip()[:1]


def _elide_lines(text, font, width, max_lines):
    """按真实换行把文本裁到 max_lines 行，超出加省略号（中文按字断行）。"""
    from PyQt5.QtGui import QTextLayout, QTextOption

    text = (text or "").replace("\n", " ").strip()
    if not text or width <= 10:
        return text

    def ends(limit):
        lay = QTextLayout(text, font)
        opt = QTextOption()
        opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        lay.setTextOption(opt)
        lay.beginLayout()
        out = []
        while True:
            ln = lay.createLine()
            if not ln.isValid():
                break
            ln.setLineWidth(width)
            out.append(ln.textStart() + ln.textLength())
            if len(out) > limit:
                break
        lay.endLayout()
        return out

    lines = ends(max_lines)
    if len(lines) <= max_lines:
        return text
    cut = lines[max_lines - 1]
    return text[:max(1, cut - 1)].rstrip(" ，,、;；") + "…"


class TemplateCard(QFrame):
    """模板卡片：图标块 + 标题（+ 内置标记）+ 两行描述（高度按字体度量，TH-17）。"""

    clicked = pyqtSignal(str)
    activated = pyqtSignal(str)
    menu_requested = pyqtSignal(str, object)

    def __init__(self, item, parent=None):
        super().__init__(parent)
        self.setObjectName("TplCard")
        self.tid = item.get("id", "")
        self._desc = item.get("desc", "")
        self.setProperty("selected", "false")
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(240)

        h = QHBoxLayout(self)
        h.setContentsMargins(14, 12, 14, 12)
        h.setSpacing(12)

        ic = QLabel(safe_icon(item.get("icon"), item.get("name")), self, objectName="TplIcon")
        ic.setFixedSize(40, 40)
        ic.setAlignment(Qt.AlignCenter)
        h.addWidget(ic, 0, Qt.AlignTop)

        v = QVBoxLayout()
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        self._name_raw = item.get("name", "") or "未命名模板"
        self.name = QLabel(self._name_raw, self, objectName="TplName")
        self.name.setMinimumWidth(10)
        top.addWidget(self.name, 1)
        if item.get("default"):
            top.addWidget(QLabel("★ 默认", self, objectName="TplBadgeDefault"), 0, Qt.AlignVCenter)
        if item.get("changed"):
            # 用户改过出厂文案：比「内置」更值得标出来（可一键恢复默认）
            top.addWidget(QLabel("自定义", self, objectName="TplBadgeChanged"), 0, Qt.AlignVCenter)
        elif item.get("builtin"):
            badge = QLabel("内置", self, objectName="TplBadge")
            top.addWidget(badge, 0, Qt.AlignVCenter)
        v.addLayout(top)

        self.desc = QLabel("", self, objectName="TplDesc")
        self.desc.setWordWrap(True)
        self.desc.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        v.addWidget(self.desc)
        v.addStretch(1)
        h.addLayout(v, 1)

        # 两行描述高度按真实字体行距计算（TH-17）。构造期字体尚未被 QSS 覆盖、
        # 度量偏小，先给 2 行的保守值；QSS 生效后在 _fit(True) 里按真实行距校正
        self.desc.setFixedHeight(36)
        self.setFixedHeight(12 + 40 + 2 + 36 + 12 - 6)

    # ---------- 排版 ----------
    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, lambda: self._fit(fix_height=True))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _fit(self, fix_height=False):
        if fix_height:
            fm = self.desc.fontMetrics()
            need = 2 * fm.lineSpacing() + 2
            if need != self.desc.height():
                self.desc.setFixedHeight(need)
                self.setFixedHeight(12 + 40 + 2 + need + 12 - 6)
        # QTextLayout 的行宽估算与 QLabel 实际排版有几像素级偏差，按估算宽度
        # 省略可能出现第三行（TH-17）；这里用「省略 → 实测 → 收窄重试」闭环，
        # 直到实际渲染高度不超过分配高度
        w = max(60, self.desc.width())
        for _ in range(6):
            self.desc.setText(_elide_lines(self._desc, self.desc.font(), w, 2))
            real = self.desc.heightForWidth(self.desc.width())
            if real <= self.desc.height() or w <= 80:
                break
            w = max(80, w - 8)
        fm = self.name.fontMetrics()
        self.name.setText(fm.elidedText(self._name_raw, Qt.ElideRight, max(40, self.name.width())))

    def set_selected(self, on):
        if self.property("selected") == ("true" if on else "false"):
            return
        self.setProperty("selected", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    # ---------- 交互 ----------
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.tid)
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.activated.emit(self.tid)
        super().mouseDoubleClickEvent(e)

    def contextMenuEvent(self, e):
        self.menu_requested.emit(self.tid, e.globalPos())


class ModelCard(QFrame):
    """模型卡片：名称 +（默认标记）+ 状态徽章 + 元信息（延迟 · 上下文 · 能力）。

    与 TemplateCard 保持同一套接口，便于复用 CardGrid 的布局与选中逻辑。
    """

    clicked = pyqtSignal(str)
    activated = pyqtSignal(str)
    menu_requested = pyqtSignal(str, object)

    def __init__(self, item, parent=None):
        super().__init__(parent)
        self.setObjectName("ModelCard")
        self.tid = item.get("id", "")
        self._name_raw = item.get("name", "") or "未命名模型"
        self._meta_raw = item.get("meta", "")
        # _desc 只作为 CardGrid.filter 的搜索文本（含状态/能力词），不用于显示
        self._desc = item.get("search") or self._meta_raw
        self.is_default = bool(item.get("is_default"))
        self.setProperty("selected", "false")
        self.setProperty("state", item.get("state", "idle"))
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(260)
        self.setToolTip(self._name_raw)

        h = QHBoxLayout(self)
        h.setContentsMargins(12, 10, 12, 10)
        h.setSpacing(10)

        ic = QLabel(initial_of(self._name_raw), self, objectName="ModelIcon")
        ic.setFixedSize(24, 24)
        ic.setAlignment(Qt.AlignCenter)
        h.addWidget(ic, 0, Qt.AlignVCenter)

        v = QVBoxLayout()
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        self.name = QLabel(self._name_raw, self, objectName="ModelName")
        self.name.setMinimumWidth(10)
        top.addWidget(self.name, 1)
        if item.get("is_default"):
            top.addWidget(QLabel("★ 默认", self, objectName="ModelBadgeDefault"), 0, Qt.AlignVCenter)
        v.addLayout(top)

        meta = QHBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(6)
        self.meta = QLabel(item.get("meta", ""), self, objectName="ModelMeta")
        self.meta.setMinimumWidth(10)
        meta.addWidget(self.meta, 1)
        badge = QLabel(item.get("state_text", ""), self, objectName="ModelBadge")
        badge.setProperty("state", item.get("state", "idle"))
        meta.addWidget(badge, 0, Qt.AlignVCenter)
        v.addLayout(meta)
        h.addLayout(v, 1)

        self.setFixedHeight(62)

    # ---------- 排版 ----------
    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._fit)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _fit(self):
        fm = self.name.fontMetrics()
        self.name.setText(fm.elidedText(self._name_raw, Qt.ElideRight, max(40, self.name.width())))
        mm = self.meta.fontMetrics()
        self.meta.setText(mm.elidedText(self._meta_raw, Qt.ElideRight, max(40, self.meta.width())))

    # ---------- 交互 ----------
    def set_selected(self, on):
        if self.property("selected") == ("true" if on else "false"):
            return
        self.setProperty("selected", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.tid)
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.activated.emit(self.tid)
        super().mouseDoubleClickEvent(e)

    def contextMenuEvent(self, e):
        self.menu_requested.emit(self.tid, e.globalPos())


class CardGrid(QScrollArea):
    """卡片网格：按可用宽度自适应 1~3 列，点击选中、双击编辑、右键菜单。"""

    clicked = pyqtSignal(str)
    activated = pyqtSignal(str)
    menu_requested = pyqtSignal(str, object)

    GAP = 12
    MIN_COL = 300

    def __init__(self, parent=None, card_cls=None, min_col=None, empty_text="没有匹配的项"):
        super().__init__(parent)
        self._card_cls = card_cls or TemplateCard
        if min_col:
            self.MIN_COL = min_col
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.NoFrame)
        self._host = QWidget()
        self._grid = QGridLayout(self._host)
        self._grid.setContentsMargins(0, 0, 6, 0)
        self._grid.setHorizontalSpacing(self.GAP)
        self._grid.setVerticalSpacing(self.GAP)
        self._grid.setAlignment(Qt.AlignTop)
        self.setWidget(self._host)
        self._cards = []
        self._cur = ""
        self._cols = 0
        self._empty = QLabel(empty_text, self._host, objectName="Tiny")
        self._empty.setAlignment(Qt.AlignCenter)
        self._empty.hide()

    # ---------- 数据 ----------
    def set_items(self, items):
        for c in self._cards:
            c.setParent(None)
            c.deleteLater()
        self._cards = []
        self._cur = ""
        for it in items:
            card = self._card_cls(it, self._host)
            card.clicked.connect(self._on_click)
            card.activated.connect(self.activated.emit)
            card.menu_requested.connect(self.menu_requested.emit)
            card.show()
            self._cards.append(card)
        self._cols = 0
        self.relayout()

    def count(self):
        return len(self._cards)

    def current_id(self):
        return self._cur

    def select(self, tid):
        self._cur = tid or ""
        for c in self._cards:
            c.set_selected(c.tid == self._cur)

    def filter(self, tokens):
        shown = 0
        for c in self._cards:
            hay = (c.tid + " " + c._name_raw + " " + c._desc).lower()
            hit = all(k in hay for k in tokens) if tokens else True
            c.setVisible(hit)
            shown += 1 if hit else 0
        self._empty.setVisible(shown == 0)
        self.relayout()
        return shown

    def _on_click(self, tid):
        self.select(tid)
        self.clicked.emit(tid)

    # ---------- 布局 ----------
    def relayout(self):
        vis = [c for c in self._cards if not c.isHidden()]
        cols = max(1, min(3, self.viewport().width() // self.MIN_COL))
        self._cols = cols
        self._grid.removeWidget(self._empty)
        for c in self._cards:
            self._grid.removeWidget(c)
        for i, c in enumerate(vis):
            self._grid.addWidget(c, i // cols, i % cols)
        for col in range(3):
            self._grid.setColumnStretch(col, 1 if col < cols else 0)
        if self._empty.isVisible():
            self._grid.addWidget(self._empty, len(vis) // cols + (1 if vis else 0), 0, 1, cols)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        cols = max(1, min(3, self.viewport().width() // self.MIN_COL))
        if cols != self._cols:
            self.relayout()


class SearchField(QFrame):
    """单行 / 双行两种版式的输入控件（PRD v3.39 / IN-1~IN-4）。

    **单行**（`mode="single"`）：一行内解决 —— 文字从最左侧起，提示语就是
    placeholder（开始输入即消失），模板下拉贴在**框内最右侧**，只以一条 1px 竖线
    与正文相隔。用于紧凑场合：会话态底部追问条、顶栏搜索（`show_combo=False`
    时不放下拉）。

    **双行**（`mode="double"`）：第一行是纯编辑区，第二行左侧提示、右侧模板下拉。
    用于首页大输入 —— 模板选择不再单独占一行，也不必与输入框手工对齐（旧版把
    下拉放在输入框上方、右侧留一块 96px 的空占位去对齐，窗口一变就错位）。

    外壳画边框与圆角，内部的 line / combo 一律去边框透明底：焦点态是**整块**
    亮主色边框，而不是框里再套一个自己亮一下的小框。所以外壳必须自己盯焦点
    （子控件拿到 / 失去焦点都要重新算），否则点进输入框时外壳毫无反应。
    """

    textChanged = pyqtSignal(str)
    submitted = pyqtSignal(str)
    template_changed = pyqtSignal(int)

    H_SINGLE = 44
    ROW_H = 46          # 双行模式第一行（编辑区）固定高：编辑区是主角，不该被第二行挤扁
    FOOT_H = 33         # 双行模式第二行（提示 / 模板下拉）固定高
    H_DOUBLE = ROW_H + FOOT_H

    def __init__(self, parent=None, mode="single", show_combo=True, placeholder="",
                 hint="", line_cls=None, combo_width=168, combo_min_width=120, h=None,
                 flat=False):
        super().__init__(parent)
        self.setObjectName("SearchField")
        self.mode = mode
        self._focused = False
        self._flat = flat
        self.setProperty("mode", mode)
        self.setProperty("flat", flat)
        self.setProperty("focused", False)
        self.setFixedHeight(h or (self.H_SINGLE if mode == "single" else self.H_DOUBLE))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---------- 第一行：编辑区（单行时右侧挂下拉） ----------
        self._row = QWidget(self)
        er = QHBoxLayout(self._row)
        er.setContentsMargins(16, 0, 8 if (show_combo and mode == "single") else 14, 0)
        er.setSpacing(0)
        self.line = (line_cls or QLineEdit)(self._row)
        self.line.setPlaceholderText(placeholder)
        self.line.setFrame(False)
        # QLineEdit 默认垂直 Fixed：只按 sizeHint（约 16px）居中，点击区与视觉高度
        # 都只剩一条缝，双行模式下第一行更是空出大半。这里让它吃满行高。
        self.line.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.line.installEventFilter(self)
        self.line.textChanged.connect(self.textChanged)
        self.line.returnPressed.connect(self._emit_submit)
        er.addWidget(self.line, 1)

        self.combo = None
        self._sep = None
        if show_combo and mode == "single":
            self._sep = QFrame(self._row, objectName="FieldSep")
            self._sep.setFixedWidth(1)
            self._sep.setFixedHeight(18)
            er.addWidget(self._sep)
            self.combo = self._make_combo(self._row, combo_width, combo_min_width)
            er.addWidget(self.combo)
        if mode == "single":
            outer.addWidget(self._row, 1)
        else:
            # 双行时两行都参与拉伸会按 sizeHint 分配：QLineEdit 的 sizeHint 高只有
            # 20 出头，第二行反而吃掉大半 —— 编辑区被挤成一条缝，提示行倒很宽敞。
            # 第一行必须写死高度，剩下的归第二行。
            self._row.setFixedHeight(self.ROW_H)
            outer.addWidget(self._row, 0)

        # ---------- 双行：第二行（左提示 / 右下拉） ----------
        self.hint = None
        if mode == "double":
            # 两行之间不画分隔线（v3.42 / TH-21）：外壳已有一条完整边框，中间再来
            # 一条同色横线会把一个控件切成上下两格，读着像两个控件上下拼起来。
            # 同一控件的两行只靠留白与次级色的提示语区分。
            self._foot = QWidget(self)
            self._foot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            fr = QHBoxLayout(self._foot)
            fr.setContentsMargins(16, 0, 8, 0)
            fr.setSpacing(14)
            self.hint = ElideLabel(hint, self._foot, objectName="SearchHint")
            fr.addWidget(self.hint, 1)
            if show_combo:
                self.combo = self._make_combo(self._foot, combo_width, combo_min_width)
                fr.addWidget(self.combo, 0)
            else:
                # 无下拉时也保留右侧留白，hint 不会被压到最后 1px
                fr.addSpacing(4)
            outer.addWidget(self._foot, 1)

        self._watch_focus()

    # ---------- 构造辅助 ----------
    def _make_combo(self, parent, width, min_width):
        c = ComboBox(parent)
        c.setCursor(Qt.PointingHandCursor)
        c.setFixedHeight(28)
        c.setMinimumWidth(min_width)
        c.setFixedWidth(width)
        c.installEventFilter(self)
        c.currentIndexChanged.connect(self.template_changed)
        return c

    def _watch_focus(self):
        # 外壳不接收焦点（它只是个框），焦点落在内部控件上时靠事件过滤器感知
        for w in (self.line, self.combo):
            if w is not None:
                w.installEventFilter(self)
        for w in (self.hint,) if self.hint is not None else ():
            w.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    # ---------- 焦点态 ----------
    def eventFilter(self, obj, e):
        if e.type() in (QEvent.FocusIn, QEvent.FocusOut):
            # FocusOut 发生时新控件还没拿到焦点，同步判断必然误判成「已失焦」，
            # 于是框闪一下再亮回来；推迟到事件循环下一拍统一判定。
            QTimer.singleShot(0, self._sync_focus)
        return super().eventFilter(obj, e)

    def _sync_focus(self):
        w = QApplication.focusWidget()
        on = w is not None and (w is self.line or w is self.combo or self.isAncestorOf(w))
        if on == self._focused or self._flat:
            return          # flat（快速条整条是输入区）时外壳不画框，亮边框会变成框里套框
        self._focused = on
        self.setProperty("focused", on)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def mousePressEvent(self, e):
        # 点框内空白（左侧内边距、双行第二行的提示区）也把光标送进编辑区
        self.line.setFocus()
        super().mousePressEvent(e)

    # ---------- 对外转发：把它当 QLineEdit 用 ----------
    def _emit_submit(self):
        self.submitted.emit(self.line.text())

    def text(self):
        return self.line.text()

    def setText(self, t):
        self.line.setText(t)

    def clear(self):
        self.line.clear()

    def selectAll(self):
        self.line.selectAll()

    def setFocus(self, reason=Qt.OtherFocusReason):
        self.line.setFocus(reason)

    def placeholderText(self):
        return self.line.placeholderText()

    def setPlaceholderText(self, t):
        self.line.setPlaceholderText(t)

    def setClearButtonEnabled(self, on):
        self.line.setClearButtonEnabled(on)

    def setHint(self, text):
        """更新第二行左侧提示（单行模式无提示行，调用即忽略）。"""
        if self.hint is not None:
            self.hint.setText(text)


class MediaTextEdit(QTextEdit):
    """Markdown 编辑器：粘贴截图 / 拖入图片文件时收进 media/ 并插入引用（RD-12）。

    底子是 `QTextEdit` 而不是 `QPlainTextEdit`（v3.69 / APP-R22）：只有它能给
    不同块设不同字号 —— 排版视图靠这一点把 `# 标题` 真正放大。文档里仍只放纯
    Markdown，`setAcceptRichText(False)` 保证粘贴只取文本、样式绝不进正文。

    `QTextEdit` 默认只认文本——从截图工具复制的图片粘进来是**静默无反应**，
    用户会以为剪贴板空了，于是把截图存成文件再手敲路径（多半还敲错）。
    这里接管「剪贴板图片」「图片文件拖放」两条路径，右键还能主动选文件。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptRichText(False)   # 粘贴只取纯文本（APP-R22）
        self._image_sink = None
        self._markdown_inserter = None
        self._key_before = None
        self._key_after = None
        self._im_after = None
        self._ghost = ""
        self._ghost_hint = ""
        self._ghost_color = None
        self._ghost_hint_color = None

    def set_ghost(self, text, color=None, hint=""):
        """就地建议的**预览**（PRD §19 / TA-15）：只画，不写文档。

        绝不 `insertText`：那样预览会进 `toPlainText()`、进撤销栈、触发
        `textChanged` 并被页面当成用户改稿落盘。这里只把文本存下来，由
        `paintEvent` 在光标右侧画一行灰字。颜色由宿主按当前主题传入，
        主题切换后重新调用一次即可。
        """
        self._ghost = str(text or "")
        self._ghost_hint = str(hint or "")
        if color is not None:
            self._ghost_color = QColor(color)
            faded = QColor(color)
            faded.setAlpha(150)
            self._ghost_hint_color = faded
        else:
            self._ghost_color = None
            self._ghost_hint_color = None
        self.viewport().update()

    def ghost_text(self):
        """当前预览对应的**完整**建议文本（不是被省略后的单行）。"""
        return self._ghost

    def ghost_paintable(self) -> bool:
        """当前是否适合画预览（绘制条件只有这一处，自检也照它断言）。

        只在**行尾**画：光标在句中时右侧是用户已经写好的字，灰字会压上去；
        有选区时更是整片高亮都被盖住。
        """
        if not self._ghost or self.isReadOnly() or not self.isEnabled():
            return False
        cur = self.textCursor()
        if cur.hasSelection():
            return False
        return cur.positionInBlock() == cur.block().length() - 1

    def paintEvent(self, ev):
        super().paintEvent(ev)
        self._paint_ghost()

    def _paint_ghost(self):
        if not self.ghost_paintable():
            return
        vp = self.viewport()
        r = self.cursorRect()
        if r.bottom() < 0 or r.top() > vp.height():
            return
        x = r.right() + 3
        avail = vp.width() - x - 8
        if avail <= 12:
            return
        fm = QFontMetrics(self.font())
        lines = [ln for ln in self._ghost.splitlines() if ln.strip()]
        first = lines[0] if lines else self._ghost.strip()
        preview = first + (" …" if len(lines) > 1 else "")
        hint = self._ghost_hint
        hint_w = fm.horizontalAdvance(hint) + 10 if hint else 0
        if hint and avail > hint_w + 24:
            avail -= hint_w
        else:
            hint = ""
        # 宽度不够必须省略，不能裁半个字（TH-18）
        text = fm.elidedText(preview, Qt.ElideRight, max(12, avail))
        base = self._ghost_color or QColor(self.palette().windowText().color())
        painter = QPainter(vp)
        try:
            painter.setClipRect(vp.rect())
            painter.setFont(self.font())
            painter.setPen(base)
            y = r.top() + (r.height() - fm.height()) // 2 + fm.ascent()
            painter.drawText(x, y, text)
            if hint:
                painter.setPen(self._ghost_hint_color or base)
                painter.drawText(x + fm.horizontalAdvance(text) + 10, y, hint)
        finally:
            painter.end()

    def set_image_sink(self, fn):
        """`fn(QImage | QPixmap | Path) -> str`：返回要插入的 Markdown，空串表示放弃。"""
        self._image_sink = fn

    def set_markdown_inserter(self, fn):
        """v4.0：`fn(md)` 把 Markdown 片段解析成富文本插入（主视图图片 sink 用）。"""
        self._markdown_inserter = fn

    @staticmethod
    def _make_hook(fn):
        """弱引用持有宿主，避免控件 ↔ 宿主引用环在 Qt 析构时随机段错误。"""
        import weakref
        if fn is None:
            return None
        if getattr(fn, "__self__", None) is not None:
            return (weakref.ref(fn.__self__), fn.__func__)
        return (None, fn)

    def set_key_hooks(self, before=None, after=None):
        """v4.0（APP-R23）：打字即转换的两个窄钩子。

        `before(key_event) -> bool`：返回 True 表示已消费（如列表里的 Tab）；
        `after(key_event)`：在基类正常插入字符后调用，负责行首触发符检测。
        钩子只在宿主显式装入时生效，本控件自身不认识 Markdown 语义。
        """
        self._key_before = self._make_hook(before)
        self._key_after = self._make_hook(after)

    def set_input_method_hook(self, after=None):
        """v4.0：中文输入法整段上屏后也走一次触发符检测。

        中文输入法可能把 `# 标题` 当一次 commit 送来，此时根本没有独立的
        空格 keyPressEvent；只盯按键会让行首标记永远不转换。
        """
        self._im_after = self._make_hook(after)

    def _call_key_hook(self, hook, e):
        if hook is None:
            return False
        owner_ref, fn = hook
        if owner_ref is None:
            return fn(e)
        owner = owner_ref()
        if owner is None:
            return False
        return fn(owner, e)

    def keyPressEvent(self, e):
        if self._call_key_hook(self._key_before, e):
            return
        super().keyPressEvent(e)
        self._call_key_hook(self._key_after, e)

    def inputMethodEvent(self, e):
        super().inputMethodEvent(e)
        if e.commitString():
            self._call_key_hook(self._im_after, e)

    # ---------------- 插入 ----------------
    def insert_image_markdown(self, chunk: str):
        """把图片引用插到光标处，并保证它独占一行（夹在文字里会降级成行内【图】）。"""
        if not chunk:
            return
        cur = self.textCursor()
        block = cur.block().text()
        pos = cur.positionInBlock()
        head, tail = block[:pos].strip(), block[pos:].strip()
        text = chunk if not head else "\n" + chunk
        if tail:
            text += "\n"
        cur.insertText(text)
        self.setTextCursor(cur)

    def _insert_payload(self, payload) -> bool:
        if self._image_sink is None:
            return False
        try:
            chunk = self._image_sink(payload)
        except (OSError, ValueError):
            return False
        if not chunk:
            return False
        self.insert_image_markdown(chunk)
        return True

    # ---------------- 粘贴 / 拖放 ----------------
    @staticmethod
    def _image_files(source):
        if not source.hasUrls():
            return []
        return [
            u.toLocalFile() for u in source.urls()
            if u.isLocalFile() and Path(u.toLocalFile()).suffix.lower() in media.IMG_EXTS
        ]

    def canInsertFromMimeData(self, source):
        if self._image_sink is not None:
            if self._image_files(source):
                return True
            if source.hasImage() and not source.hasUrls():
                return True
        return super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if self._image_sink is not None:
            files = self._image_files(source)
            if files:
                # 从资源管理器拖进来：带 text/plain（路径），不能让它走文本分支
                if any([self._insert_payload(Path(f)) for f in files]):
                    return
            elif source.hasImage():
                # 截图工具 / 浏览器复制的是位图；它附带的文本通常只是图片地址
                if self._insert_payload(source.imageData()):
                    return
        super().insertFromMimeData(source)

    # ---------------- 右键 ----------------
    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu()
        act_pick = act_paste = None
        img = None
        if self._image_sink is not None:
            menu.addSeparator()
            act_pick = menu.addAction("插入图片…")
            act_paste = menu.addAction("粘贴剪贴板图片")
            img = QApplication.clipboard().image()
            act_paste.setEnabled(img is not None and not img.isNull())
        act = menu.exec_(event.globalPos())
        if act is act_pick:
            self._pick_image()
        elif act is act_paste and img is not None and not img.isNull():
            self._insert_payload(img)

    def _pick_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "插入图片", str(Path.home()),
            "图片 (*.png *.jpg *.jpeg *.gif *.bmp *.webp);;所有文件 (*.*)")
        if path:
            self._insert_payload(Path(path))
