"""问答答案区的只读文本面（PRD §19 / TA-18）。

答案是模型生成的、已经落进会话记录的文字，不是用户正在写的东西。所以这里：

- `readonly=True`：所有动作自动降级 `clipboard`，`apply()` 恒为 False，
  答案区、`answer_md`、收藏夹一律不会被改写（TA-7 / TA-8）；
- 取文来自 `RoundWidget._md`（渲染前的 Markdown），不是 `QTextBrowser` 里
  被富文本化 / 折行后的可见文字；
- 选中哪一轮就加工哪一轮，没有选区时取最后一个可见轮次；
- 由问答面板注册到宿主的 `TextHub`，宿主不认识具体 surface 类。
"""
from dataclasses import replace

from ..core.text_ai import CATALOG, TextSurface


class ChatAnswerSurface(TextSurface):
    app_id = "chat"
    surface_id = "chat.answer"
    label = "问答答案"
    readonly = True
    ghost_action = ""
    # id 沿用内置目录（提示词与日志按 id 对齐），只把面向答案的名称与提示换掉。
    actions = (
        # 只读答案区不适用「无选中取整篇」兜底：取文范围由轮次决定（TA-18 / TA-19）。
        replace(CATALOG["rewrite"], label="重写答案",
                hint="只改表达与结构，事实与代码不动", fallback_scope=""),
        replace(CATALOG["summary"], label="提炼要点",
                hint="压缩成要点列表，不补充新信息"),
        replace(CATALOG["translate"], label="中英互译",
                hint="术语、代码与数字不翻译"),
    )

    def __init__(self, panel):
        self.panel = panel

    # ---------- 轮次定位 ----------
    def _rounds(self):
        try:
            return list(self.panel.transcript.rounds or [])
        except (RuntimeError, AttributeError):
            return []

    def _current(self):
        rounds = self._rounds()
        # 有选区的那轮优先：用户明确指向了它，不该偷偷换成最后一轮。
        for r in reversed(rounds):
            try:
                if r.answer.textCursor().hasSelection():
                    return r
            except RuntimeError:
                continue
        for r in reversed(rounds):
            try:
                if r.answer.isVisible():
                    return r
            except RuntimeError:
                continue
        return None

    def widget(self):
        r = self._current()
        if r is None:
            return None
        try:
            return r.answer
        except RuntimeError:
            return None

    def owns(self, widget):
        """所有轮次的答案控件都算本 surface（焦点归属 / 命令面板判定用）。"""
        for r in self._rounds():
            try:
                if r.answer is widget or r.answer.isAncestorOf(widget):
                    return True
            except RuntimeError:
                continue
        return False

    # ---------- 取文 ----------
    def text(self):
        r = self._current()
        if r is None:
            return ""
        try:
            return str(r._md or "")
        except RuntimeError:
            return ""

    def selection(self):
        w = self.widget()
        if w is None:
            return ""
        try:
            return str(w.textCursor().selectedText() or "")
        except RuntimeError:
            return ""

    def block(self):
        w = self.widget()
        if w is None:
            return ""
        try:
            return str(w.textCursor().block().text() or "")
        except RuntimeError:
            return ""

    def constraints(self):
        return {
            "language": "与原文一致",
            "format": "Markdown",
            "must_avoid": ["编造事实、引用或数据", "改动代码、专有名词与数字"],
        }

    # ---------- 回写 ----------
    def revision(self) -> str:
        return ""

    def apply(self, text: str, mode: str) -> bool:
        return False
