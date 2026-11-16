"""Markdown 排版高亮（v3.69 / APP-R22）：让编辑器自己长成 Markdown 该有的样子。

这不是富文本编辑器，也**不做反向序列化**：文档里永远是标准 Markdown 源码，
`toPlainText()` 与落盘内容逐字一致（APP-R22 / TA-28）。这里只给字符套格式 ——
`# 标题` 放大加粗、`**粗体**` 真加粗、代码块等宽带底色 —— 并把 `#` `**` 这些
标记本身**淡化**，读起来像排版，改起来仍是纯文本。

源码视图把 `set_styled(False)`，一个字都不动，只是不再上格式。
"""

from __future__ import annotations

import re

from PyQt5.QtGui import (QColor, QFont, QSyntaxHighlighter, QTextCharFormat)

from .. import theme

# 标题相对正文字号的倍数（H1~H6）；H5/H6 与正文同号，只加粗
HEAD_SCALES = (1.70, 1.45, 1.25, 1.12, 1.0, 1.0)

_RE_FENCE = re.compile(r"^\s*(```|~~~)")
_RE_HEAD = re.compile(r"^(#{1,6})(\s+)(.*)$")
_RE_QUOTE = re.compile(r"^(\s*(?:>\s?)+)")
_RE_HR = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_RE_TASK = re.compile(r"^(\s*(?:[-*+]|\d+[.)])\s+)(\[[ xX]\]\s+)")
_RE_LIST = re.compile(r"^(\s*(?:[-*+]|\d+[.)])\s+)")
_RE_CODE = re.compile(r"`([^`\n]+)`")
_RE_BOLD = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_RE_ITALIC = re.compile(r"(?<![\*_])([\*_])(?=\S)(.+?)(?<=\S)\1(?![\*_])")
_RE_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\n]+)\)")
_RE_STRIKE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")


class MarkdownHighlighter(QSyntaxHighlighter):
    """按 Markdown 语义给编辑器上格式（APP-R22）。

    只做「字符/块内格式」，不改文本、不进撤销栈、不触发 `textChanged` ——
    所以 `TextSurface.text()`、选区、`revision()`、落盘链路都不受影响。
    """

    CODE_FONT = "Consolas"

    def __init__(self, document):
        super().__init__(document)
        self._styled = True
        self._pal = {}
        self.retheme()

    # ---------------- 主题 / 开关 ----------------
    def retheme(self):
        t = theme.tokens()
        self._pal = {
            "text": QColor(t.get("text", "#222222")),
            "sub": QColor(t.get("sub", "#8a8a8a")),
            "primary": QColor(t.get("primary", "#3b82f6")),
            "code": QColor(t.get("inlinecode", "#EEF1F8")),
            "codebg": QColor(t.get("codebg", "#F2F2F2")),
            # 围栏代码块沿用 mdrender 的深底浅字风格；浅色主题下 codebg 是深色，
            # 前景必须显式给 codetext，否则深底配默认深字 = 看不见（v3.69 截图复核踩过）
            "codetext": QColor(t.get("codetext", "#E2E8F0")),
        }
        if self._styled:
            self.rehighlight()

    def set_styled(self, on):
        """源码视图关掉排版：文本一个字不动，只是不再上格式。"""
        self._styled = bool(on)
        self.rehighlight()

    def styled(self) -> bool:
        return self._styled

    # ---------------- 绘制 ----------------
    def highlightBlock(self, text):
        text = text or ""
        if not self._styled:
            self.setCurrentBlockState(0)
            return

        prev = self.previousBlockState()
        if _RE_FENCE.match(text):
            closing = prev == 1
            self._code_line(text)
            self.setCurrentBlockState(0 if closing else 1)
            return
        if prev == 1:
            self._code_line(text)
            self.setCurrentBlockState(1)
            return
        self.setCurrentBlockState(0)

        m = _RE_HEAD.match(text)
        if m:
            self._heading(text, m)
            return
        if _RE_HR.match(text):
            self._mark(0, len(text), color="sub")
            return

        q = _RE_QUOTE.match(text)
        if q:
            self._mark(0, len(q.group(1)), color="sub")
            self._inline(text, len(q.group(1)))
            return

        task = _RE_TASK.match(text)
        if task:
            self._mark(0, len(task.group(1)), color="sub")
            self._mark(len(task.group(1)),
                       len(task.group(1)) + len(task.group(2)),
                       color="sub")
            self._inline(text, len(task.group(1)) + len(task.group(2)))
            return

        lst = _RE_LIST.match(text)
        if lst:
            self._mark(0, len(lst.group(1)), color="sub")
            self._inline(text, len(lst.group(1)))
            return

        self._inline(text, 0)

    # ---------------- 块级 ----------------
    def _base_pt(self) -> float:
        ps = self.document().defaultFont().pointSizeF()
        return ps if ps > 0 else 10.0

    def _heading(self, text, m):
        level = len(m.group(1))
        fmt = QTextCharFormat()
        fmt.setFontWeight(QFont.Bold)
        fmt.setFontPointSize(self._base_pt() * HEAD_SCALES[level - 1])
        self.setFormat(0, len(text), fmt)
        # 标记淡化：`#` 与它后面那串空格。格式要**复制标题格式**再改色 ——
        # 单独新建一个只带颜色的格式会把字号丢掉，标记就缩回正文大小。
        mark = QTextCharFormat(fmt)
        mark.setForeground(self._pal["sub"])
        mark.setFontWeight(QFont.Normal)
        self.setFormat(0, len(m.group(1)) + len(m.group(2)), mark)

    def _code_line(self, text):
        fmt = QTextCharFormat()
        fmt.setFontFamily(self.CODE_FONT)
        fmt.setBackground(self._pal["codebg"])
        fmt.setForeground(self._pal["codetext"])
        self.setFormat(0, len(text), fmt)
        if _RE_FENCE.match(text):
            # 围栏标记淡化但仍要在深底上可读：用 codetext 压暗一档，不用 sub
            mark = QTextCharFormat(fmt)
            faded = QColor(self._pal["codetext"])
            faded.setAlpha(140)
            mark.setForeground(faded)
            self.setFormat(0, len(text), mark)

    # ---------------- 行内 ----------------
    def _inline(self, text, offset):
        n = len(text)
        taken = []          # 已处理的区间：后面用低优先级的规则跳过重叠部分

        def clash(a, b):
            return any(not (b <= x or a >= y) for x, y in taken)

        # 行内代码优先级最高，其次是粗体 / 斜体 / 链接 / 删除线
        for m in _RE_CODE.finditer(text):
            a, b = m.start(), m.end()
            if clash(a, b):
                continue
            fmt = QTextCharFormat()
            fmt.setFontFamily(self.CODE_FONT)
            fmt.setBackground(self._pal["code"])
            self.setFormat(offset + a + 1, b - a - 2, fmt)
            self._mark(a, a + 1, color="sub")
            self._mark(b - 1, b, color="sub")
            taken.append((a, b))

        for m in _RE_BOLD.finditer(text):
            a, b = m.start(), m.end()
            if clash(a, b):
                continue
            fmt = QTextCharFormat()
            fmt.setFontWeight(QFont.Bold)
            self.setFormat(offset + a + 2, b - a - 4, fmt)
            self._mark(a, a + 2, color="sub")
            self._mark(b - 2, b, color="sub")
            taken.append((a, b))

        for m in _RE_ITALIC.finditer(text):
            a, b = m.start(), m.end()
            if clash(a, b):
                continue
            fmt = QTextCharFormat()
            fmt.setFontItalic(True)
            self.setFormat(offset + a + 1, b - a - 2, fmt)
            self._mark(a, a + 1, color="sub")
            self._mark(b - 1, b, color="sub")
            taken.append((a, b))

        for m in _RE_STRIKE.finditer(text):
            a, b = m.start(), m.end()
            if clash(a, b):
                continue
            fmt = QTextCharFormat()
            fmt.setFontStrikeOut(True)
            self.setFormat(offset + a + 2, b - a - 4, fmt)
            self._mark(a, a + 2, color="sub")
            self._mark(b - 2, b, color="sub")
            taken.append((a, b))

        for m in _RE_LINK.finditer(text):
            a, b = m.start(), m.end()
            if clash(a, b):
                continue
            fmt = QTextCharFormat()
            fmt.setForeground(self._pal["primary"])
            fmt.setFontUnderline(True)
            self.setFormat(offset + a + 1, len(m.group(1)), fmt)
            self._mark(a, a + 1, color="sub")
            self._mark(a + 1 + len(m.group(1)),
                       b, color="sub")
            taken.append((a, b))

    # ---------------- 工具 ----------------
    def _mark(self, start, end, color="sub", bold=None):
        if end <= start:
            return
        fmt = QTextCharFormat()
        fmt.setForeground(self._pal.get(color, self._pal["sub"]))
        if bold is not None:
            fmt.setFontWeight(QFont.Bold if bold else QFont.Normal)
        self.setFormat(start, end - start, fmt)
