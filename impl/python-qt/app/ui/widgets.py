"""通用 UI 组件：进度圈 / 阶段条 / 进度条 / 空态 / 结果卡片 / 会话记录视图。"""
from PyQt5.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QProgressBar,
    QScrollArea, QSizePolicy, QStyle, QStyledItemDelegate, QTextBrowser,
    QVBoxLayout, QWidget,
)

from .. import mdrender, theme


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
            row.setStyleSheet(f"border-bottom:1px dashed {t['border']};")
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


class RoundWidget(QFrame):
    """一轮问答：问题块 + 答案正文 + 结构化结果卡片。"""

    def __init__(self, question, meta="", parent=None):
        super().__init__(parent)
        self.setObjectName("RoundBox")
        self._md = ""
        self._result = None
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
        v.addWidget(self.q)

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
        self.answer.setStyleSheet("background:transparent;border:none;")
        v.addWidget(self.answer)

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

    # ---------- 对外 ----------
    def set_answer(self, md, streaming=False):
        self._md = md or ""
        if md:
            self.placeholder.hide()
            self.answer.show()
            self.answer.setHtml(mdrender.render(md))
            self._fit()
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


class TranscriptView(QScrollArea):
    """会话记录视图：轮次卡片纵向排列，自动跟随底部，可回跳最新。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("QScrollArea{background:transparent;border:none;}")

        self._body = QWidget()
        self._body.setStyleSheet("background:transparent;")
        self.v = QVBoxLayout(self._body)
        self.v.setContentsMargins(4, 4, 8, 6)
        self.v.setSpacing(20)
        self.v.addStretch(1)
        self.setWidget(self._body)

        self.rounds = []
        self._follow = True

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

    def load(self, rounds_data, source_label=""):
        self.clear()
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
        self._follow = True
        QTimer.singleShot(0, self.scroll_bottom)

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
        if self._follow:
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
    """两行列表项：标题 + 副行（支持关键词高亮 HTML）。

    高度按内容自适应（副行换行会撑高本行，不再溢出压到下一项）；
    绘制裁剪到本项矩形，任何长度文案都不会与相邻行重叠。

    数据角色：DisplayRole=标题，UserRole+1=副行 HTML，UserRole+2=业务 id。
    """

    PAD_X = 12        # 文本左右内缩（相对 item 矩形）
    PAD_TOP = 6
    PAD_BOT = 6
    TITLE_H = 20      # 标题行高
    GAP = 2           # 标题与副行间距
    MIN_H = 52        # 单行副行的最小行高（保持原视觉）

    def __init__(self, parent=None, sub_size=11.5):
        super().__init__(parent)
        self.sub_size = sub_size

    def _content_width(self, option):
        """副行可用文本宽度（与 paint 中一致）。"""
        w = option.rect.width()
        if w <= 0:
            view = self.parent()
            try:
                w = view.viewport().width()
            except Exception:
                w = 320
        # 外层 4px 左右内缩 + 文本左右 pad
        return max(40, w - 2 * 4 - 2 * self.PAD_X)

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
            doc = self._sub_doc(sub, self._content_width(option))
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

        f = option.font
        f.setPointSizeF(10)
        f.setBold(selected)
        p.setFont(f)
        p.setPen(QColor(t["primary"] if selected else t["text"]))
        title_rect = QRectF(r.x() + self.PAD_X, r.y() + self.PAD_TOP,
                            r.width() - 2 * self.PAD_X, self.TITLE_H)
        fm = p.fontMetrics()
        p.drawText(title_rect, Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(title, Qt.ElideRight, int(title_rect.width())))

        if sub:
            doc = self._sub_doc(sub, self._content_width(option))
            p.translate(r.x() + self.PAD_X, r.y() + self.PAD_TOP + self.TITLE_H + self.GAP)
            doc.drawContents(p)
        p.restore()
