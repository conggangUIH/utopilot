"""Markdown ↔ QTextDocument 双向转换（v4.0 / APP-R22 / TA-28）。

v3.69 的做法是「文档里永远是 Markdown 源码，高亮器只加格式」，用户看到的是
淡化后的 `#` / `**`，仍然不是渲染结果。v4.0 反转：主视图里放真正的富文本
（`QTextDocument`），标记不出现，光标直接落在渲染后的文字上编辑。

本模块只做两件事，且都不依赖 `mdrender.py`（它仍是单向的）：

- `build_document(md)`：把标准 Markdown 解析成带块 / 字符格式的富文本；
- `to_markdown(doc)`：把富文本序列化回标准 Markdown。

关键决定：**语义写进格式对象的自定义属性，序列化时读属性，不猜展示样式**。
用户点工具带「B」、AI 写回 Markdown、源码视图改完再回来，三条路径产出的
文档都带同一套属性，因此落盘结果稳定，也不会因为换主题 / 换字体丢格式。

图片在主视图里用带属性的占位文字（例如 `[图: 说明]`），真实图片仍由
`MarkdownView` 在「对照」视图渲染 —— 不引入 qrc / 文档资源 / 图片加密链路。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import (
    QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor,
    QTextDocument, QTextDocumentFragment, QTextFormat, QTextListFormat,
)

from .. import theme

# ---------------------------------------------------------------- 语义属性

_PROP_KIND = QTextFormat.UserProperty + 1
_PROP_LEVEL = QTextFormat.UserProperty + 2
_PROP_LANG = QTextFormat.UserProperty + 3
_PROP_CHECKED = QTextFormat.UserProperty + 4
_PROP_LIST_INDEX = QTextFormat.UserProperty + 5
_PROP_MARKS = QTextFormat.UserProperty + 6
_PROP_LINK = QTextFormat.UserProperty + 7
_PROP_IMAGE = QTextFormat.UserProperty + 8
_PROP_ALT = QTextFormat.UserProperty + 9
_PROP_INDENT = QTextFormat.UserProperty + 10      # 列表嵌套层级（APP-R23）

KIND_PARA = 0
KIND_HEAD = 1
KIND_QUOTE = 2
KIND_LIST = 3
KIND_CODE = 4
KIND_HR = 5
KIND_TASK = 6

M_BOLD = 1
M_ITALIC = 2
M_CODE = 4
M_STRIKE = 8
M_LINK = 16
M_IMAGE = 32
M_CHECKBOX = 64

HEAD_SCALES = (1.70, 1.45, 1.25, 1.12, 1.0, 1.0)
CODE_FONT = "Consolas"

# ---------------------------------------------------------------- 正则

_RE_FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*([^\s`~]*)\s*$")
_RE_HEAD = re.compile(r"^(#{1,6})\s+(.*)$")
_RE_QUOTE = re.compile(r"^\s*>\s?(.*)$")
_RE_HR = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_RE_TASK = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+\[([ xX])\]\s+(.*)$")
_RE_ULIST = re.compile(r"^(\s*)([-*+])\s+(.*)$")
_RE_OLIST = re.compile(r"^(\s*)(\d+)[.)]\s+(.*)$")
_RE_SETEXT = re.compile(r"^(\s*)(={3,}|-{3,})\s*$")

# 行内规则从高到低只在「同一位置」比较，真正的优先级靠下面的顺序
_INLINE_PATTERNS = (
    ("image", re.compile(r"!\[([^\]\n]*)\]\(([^)\n]+)\)")),
    ("link", re.compile(r"\[([^\]\n]+)\]\(([^)\n]+)\)")),
    ("code", re.compile(r"`([^`\n]+)`")),
    ("bold", re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")),
    ("bold", re.compile(r"__(?=\S)(.+?)(?<=\S)__")),
    ("strike", re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")),
    ("italic", re.compile(r"(?<![\*_])\*(?!\*)(?=\S)(.+?)(?<=\S)\*(?!\*)")),
    ("italic", re.compile(r"(?<![\*_])_(?!_)(?=\S)(.+?)(?<=\S)_(?!_)")),
)
_MARK_BITS = {"bold": M_BOLD, "italic": M_ITALIC, "strike": M_STRIKE}


# ---------------------------------------------------------------- 样式

@dataclass(frozen=True)
class DocStyle:
    """富文本样式；颜色取主题 token，换主题时整篇重建即可。"""

    text: QColor
    sub: QColor
    primary: QColor
    code_bg: QColor
    code_text: QColor
    inline_bg: QColor
    base_pt: float

    @classmethod
    def from_theme(cls, font: QFont = None) -> "DocStyle":
        t = theme.tokens()
        f = font or QFont()
        pt = f.pointSizeF() if f.pointSizeF() > 0 else 10.0
        return cls(
            text=QColor(t.get("text", "#222222")),
            sub=QColor(t.get("sub", "#8a8a8a")),
            primary=QColor(t.get("primary", "#3b82f6")),
            code_bg=QColor(t.get("codebg", "#F2F2F2")),
            code_text=QColor(t.get("codetext", "#E2E8F0")),
            inline_bg=QColor(t.get("inlinecode", "#EEF1F8")),
            base_pt=pt,
        )


# ---------------------------------------------------------------- 行内解析

def _inline_tokens(text: str) -> List[Tuple[str, int, str, str]]:
    """返回 [(显示文本, 语义位, 链接, 图片路径)]；递归处理嵌套。"""
    out: List[Tuple[str, int, str, str]] = []
    pos = 0
    n = len(text or "")
    while pos < n:
        best = None
        for kind, rx in _INLINE_PATTERNS:
            m = rx.search(text, pos)
            if m is not None and (best is None or m.start() < best[1].start()):
                best = (kind, m)
        if best is None:
            out.append((text[pos:], 0, "", ""))
            break
        kind, m = best
        if m.start() > pos:
            out.append((text[pos:m.start()], 0, "", ""))
        if kind == "image":
            alt = m.group(1) or "图片"
            out.append((f"[图: {alt}]", M_IMAGE, "", m.group(2)))
        elif kind == "link":
            for piece, marks, _old, img in _inline_tokens(m.group(1)):
                out.append((piece, marks | M_LINK, m.group(2), img))
        elif kind == "code":
            out.append((m.group(1), M_CODE, "", ""))
        else:
            bit = _MARK_BITS[kind]
            inner = m.group(1) or (m.group(2) if m.lastindex and m.lastindex > 1 else "")
            for piece, marks, link, img in _inline_tokens(inner or m.group(0)):
                out.append((piece, marks | bit, link, img))
        pos = m.end()
    return out or [("", 0, "", "")]


def _char_format(marks: int, link: str, image: str, alt: str,
                 st: DocStyle) -> QTextCharFormat:
    fmt = QTextCharFormat()
    if marks & M_BOLD:
        fmt.setFontWeight(QFont.Bold)
    if marks & M_ITALIC:
        fmt.setFontItalic(True)
    if marks & M_STRIKE:
        fmt.setFontStrikeOut(True)
    if marks & M_CODE:
        fmt.setFontFamily(CODE_FONT)
        fmt.setBackground(st.inline_bg)
    if marks & M_LINK:
        fmt.setForeground(st.primary)
        fmt.setFontUnderline(True)
        fmt.setAnchor(True)
        fmt.setAnchorHref(link)
    if marks & M_IMAGE:
        fmt.setForeground(st.sub)
        fmt.setToolTip(image)
    if marks & M_CHECKBOX:
        fmt.setForeground(st.primary)
    fmt.setProperty(_PROP_MARKS, int(marks))
    if link:
        fmt.setProperty(_PROP_LINK, link)
    if image:
        fmt.setProperty(_PROP_IMAGE, image)
        fmt.setProperty(_PROP_ALT, alt)
    return fmt


def _insert_inline(cur: QTextCursor, text: str, st: DocStyle):
    for piece, marks, link, image in _inline_tokens(text):
        if not piece:
            continue
        alt = ""
        if marks & M_IMAGE:
            m = re.match(r"^\[图: (.*)\]$", piece)
            alt = m.group(1) if m else ""
        cur.insertText(piece, _char_format(marks, link, image, alt, st))


# ---------------------------------------------------------------- 块构建

def _base_char(st: DocStyle) -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setForeground(st.text)
    fmt.setProperty(_PROP_MARKS, 0)
    return fmt


def _next_block(cur: QTextCursor, first: bool, st: DocStyle,
                bf: QTextBlockFormat = None, keep_list: bool = False):
    if first:
        cur.movePosition(QTextCursor.Start)
    else:
        cur.movePosition(QTextCursor.End)
        cur.insertBlock(bf or QTextBlockFormat(), _base_char(st))
    # insertBlock 会继承上一个块的 QTextList；非列表块必须显式摘出来，
    # 否则正文会被画成项目符号，而序列化器只认语义属性，两边就对不上了。
    if not keep_list and cur.currentList() is not None:
        cur.currentList().remove(cur.block())
    if bf is not None:
        cur.setBlockFormat(bf)


def _set_kind(cur: QTextCursor, kind: int, **props):
    bf = cur.blockFormat()
    bf.setProperty(_PROP_KIND, int(kind))
    for key, value in props.items():
        bf.setProperty(globals()[f"_PROP_{key.upper()}"], value)
    cur.setBlockFormat(bf)


def _build_head(cur, m, first, st):
    level = min(6, len(m.group(1)))
    fmt = QTextBlockFormat()
    fmt.setTopMargin(10 if level <= 2 else 6)
    fmt.setBottomMargin(4)
    _next_block(cur, first, st, fmt)
    body_fmt = QTextCharFormat(_base_char(st))
    body_fmt.setFontWeight(QFont.Bold)
    body_fmt.setFontPointSize(st.base_pt * HEAD_SCALES[level - 1])
    # 标题的加粗是块语义带来的视觉样式，不写进行内标记，否则序列化会变成 `# **标题**`
    body_fmt.setProperty(_PROP_MARKS, 0)
    for piece, marks, link, image in _inline_tokens(m.group(2)):
        f = QTextCharFormat(body_fmt)
        if marks & M_ITALIC:
            f.setFontItalic(True)
        if marks & M_STRIKE:
            f.setFontStrikeOut(True)
        if marks & M_CODE:
            f.setFontFamily(CODE_FONT)
            f.setBackground(st.inline_bg)
        f.setProperty(_PROP_MARKS, marks)
        cur.insertText(piece, f)
    _set_kind(cur, KIND_HEAD, level=level)


def _build_code(cur, text, first, st, lang=""):
    fmt = QTextBlockFormat()
    fmt.setLeftMargin(14)
    fmt.setTopMargin(0)
    fmt.setBottomMargin(0)
    _next_block(cur, first, st, fmt)
    cf = QTextCharFormat(_base_char(st))
    cf.setFontFamily(CODE_FONT)
    cf.setBackground(st.code_bg)
    cf.setForeground(st.code_text)
    cf.setProperty(_PROP_MARKS, M_CODE)
    cur.insertText(text, cf)
    _set_kind(cur, KIND_CODE, lang=lang)


def _list_indent(ws: str) -> int:
    """前导空白 → 嵌套层级：每 2 空格（或一个 Tab）算一级（APP-R23）。"""
    return max(0, len((ws or "").expandtabs(4)) // 2)


def _build_list(cur, m, first, st, kind, ordered=False, index=1, indent=0):
    fmt = QTextBlockFormat()
    fmt.setTopMargin(2)
    fmt.setBottomMargin(2)
    _next_block(cur, first, st, fmt, keep_list=True)
    style = QTextListFormat.ListDecimal if ordered else QTextListFormat.ListDisc
    lf = QTextListFormat()
    lf.setStyle(style)
    lf.setIndent(1 + int(indent))
    # createList 就地转换当前块；insertList 会额外插一个空块并把光标移过去
    cur.createList(lf)
    _insert_inline(cur, m.group(3), st)
    _set_kind(cur, kind, list_index=int(index), indent=int(indent))


def _fold_setext(lines: List[str]) -> List[str]:
    """Setext 标题（v4.0 / APP-R23）：`文字` + 下一行 `===` / `---` → ATX 行。

    先前向规范化成 `#{1,2} 文字`，后面的主循环无需分叉；仅在围栏之外生效，
    且下划线行必须只有 `=` 或 `-`（含 3 个以上），段落文本本身不能是块语法。
    """
    out = []
    fence = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        mf = _RE_FENCE.match(line)
        if fence:
            if re.match(r"^\s*" + re.escape(fence) + r"{3,}\s*$", line):
                fence = ""
            out.append(line)
            i += 1
            continue
        if mf:
            fence = mf.group(1)[0]
            out.append(line)
            i += 1
            continue
        if i + 1 < len(lines):
            ms = _RE_SETEXT.match(lines[i + 1])
            if (ms and line.strip() and not _RE_HR.match(line)
                    and not _RE_HEAD.match(line) and not _RE_QUOTE.match(line)
                    and not _RE_ULIST.match(line) and not _RE_OLIST.match(line)
                    and not _RE_TASK.match(line)):
                level = 1 if ms.group(2)[0] == "=" else 2
                out.append("#" * level + " " + line.strip())
                i += 2
                continue
        out.append(line)
        i += 1
    return out


def build_document(md: str, style: DocStyle = None,
                   font: QFont = None) -> QTextDocument:
    """标准 Markdown → 可直接编辑的富文本文档（APP-R22）。"""
    doc = QTextDocument()
    st = style or DocStyle.from_theme(font)
    if font is not None:
        doc.setDefaultFont(font)
    root = doc.rootFrame().frameFormat()
    root.setTopMargin(4)
    root.setBottomMargin(4)
    root.setLeftMargin(2)
    root.setRightMargin(2)
    doc.rootFrame().setFrameFormat(root)

    cur = QTextCursor(doc)
    lines = _fold_setext((md or "").split("\n"))
    first = True
    fence = ""
    lang = ""
    for line in lines:
        if fence:
            if re.match(r"^\s*" + re.escape(fence) + r"{3,}\s*$", line):
                fence = ""
                lang = ""
            else:
                _build_code(cur, line, first, st, lang)
                first = False
            continue

        m = _RE_FENCE.match(line)
        if m:
            fence = m.group(1)[0]
            lang = m.group(2) or ""
            continue

        if not line.strip():
            _next_block(cur, first, st)
            _set_kind(cur, KIND_PARA)
            first = False
            continue

        if _RE_HR.match(line):
            fmt = QTextBlockFormat()
            fmt.setTopMargin(6)
            fmt.setBottomMargin(6)
            _next_block(cur, first, st, fmt)
            cf = QTextCharFormat(_base_char(st))
            cf.setForeground(st.sub)
            cur.insertText("─" * 24, cf)
            _set_kind(cur, KIND_HR)
            first = False
            continue

        m = _RE_HEAD.match(line)
        if m:
            _build_head(cur, m, first, st)
            first = False
            continue

        m = _RE_TASK.match(line)
        if m:
            checked = m.group(2).lower() == "x"
            fmt = QTextBlockFormat()
            fmt.setLeftMargin(16)
            _next_block(cur, first, st, fmt, keep_list=True)
            lf = QTextListFormat()
            lf.setStyle(QTextListFormat.ListDisc)
            lf.setIndent(1 + _list_indent(m.group(1)))
            cur.createList(lf)
            box = "☑ " if checked else "☐ "
            cur.insertText(box, _char_format(M_CHECKBOX, "", "", "", st))
            _insert_inline(cur, m.group(3), st)
            _set_kind(cur, KIND_TASK, checked=checked,
                      indent=_list_indent(m.group(1)))
            first = False
            continue

        m = _RE_QUOTE.match(line)
        if m:
            fmt = QTextBlockFormat()
            fmt.setLeftMargin(20)
            fmt.setTopMargin(2)
            fmt.setBottomMargin(2)
            _next_block(cur, first, st, fmt)
            cf = _base_char(st)
            cf.setForeground(st.sub)
            base = int(cf.property(_PROP_MARKS) or 0)
            for piece, marks, link, image in _inline_tokens(m.group(1)):
                f = QTextCharFormat(cf)
                f.setProperty(_PROP_MARKS, base | marks)
                cur.insertText(piece, f)
            _set_kind(cur, KIND_QUOTE)
            first = False
            continue

        m = _RE_ULIST.match(line)
        if m:
            _build_list(cur, m, first, st, KIND_LIST, False, 0,
                        _list_indent(m.group(1)))
            first = False
            continue

        m = _RE_OLIST.match(line)
        if m:
            _build_list(cur, m, first, st, KIND_LIST, True, int(m.group(2)),
                        _list_indent(m.group(1)))
            first = False
            continue

        fmt = QTextBlockFormat()
        fmt.setTopMargin(4)
        fmt.setBottomMargin(4)
        _next_block(cur, first, st, fmt)
        _insert_inline(cur, line, st)
        _set_kind(cur, KIND_PARA)
        first = False

    # 文档末尾本来就是一个块；每一行都 insertBlock 之后不会再多出空块。
    return doc


def markdown_fragment(md: str, style: DocStyle = None,
                      font: QFont = None) -> QTextDocumentFragment:
    """给 AI 写回 / 图片插入用的富文本片段（v4.0 / TA-28）。"""
    return QTextDocumentFragment(build_document(md, style=style, font=font))


def apply_markdown(cur: QTextCursor, md: str, style: DocStyle = None,
                   font: QFont = None) -> None:
    """把 Markdown 解析后插到光标处，整段一次可撤销。

    不用 `insertFragment`：它走 HTML 往返会丢自定义格式属性（列表 / 任务 /
    代码块语义），还会把首块粘进光标所在块。这里逐块复制块格式 + 字符格式 +
    列表语义，语义属性原样保留（v4.0 / TA-28）。
    """
    src = build_document(md, style=style, font=font)
    cur.beginEditBlock()
    try:
        # REPLACE 全选时先收掉选区：留在选区里 insertBlock 会多出一个空块
        if cur.hasSelection():
            cur.removeSelectedText()
        first = True
        b = src.firstBlock()
        while b.isValid():
            at_empty = cur.block().length() == 1
            if first and at_empty:
                # 光标落脚点本身是空块（文档首 / 全选删除后）：直接复用，不多插空行
                cur.setBlockFormat(QTextBlockFormat(b.blockFormat()))
            elif first and cur.position() == cur.block().position():
                # 光标在非空块开头（INSERT）：把新内容插到当前块之前 —— 先在本块
                # 前面插一个空块并把光标挪过去，原块留在后面，不粘字。
                cur.insertBlock(QTextBlockFormat(b.blockFormat()))
                cur.movePosition(QTextCursor.PreviousBlock)
                cur.setBlockFormat(QTextBlockFormat(b.blockFormat()))
            else:
                cur.insertBlock(QTextBlockFormat(b.blockFormat()))
            first = False
            # 列表语义（项目符号 / 编号 / 缩进）无法靠块格式复制，得重建 QTextList
            src_list = b.textList()
            if src_list is not None:
                if cur.currentList() is None:
                    lf = QTextListFormat(src_list.format())
                    cur.createList(lf)
            elif cur.currentList() is not None:
                cur.currentList().remove(cur.block())
            # 逐字符复制真实格式（自定义属性随 QTextCharFormat 一起带走）
            cc = QTextCursor(b)
            end = b.position() + b.length() - 1
            while cc.position() < end:
                ch = b.text()[cc.position() - b.position()]
                cur.insertText(ch, cc.charFormat())
                cc.movePosition(QTextCursor.Right)
            b = b.next()
    finally:
        cur.endEditBlock()


# ---------------------------------------------------------------- 序列化

def _char_marks(fmt) -> int:
    stored = fmt.property(_PROP_MARKS)
    if stored is not None:
        return int(stored)
    # 没有语义属性时（外部粘贴的富文本）保守回退一次，保证格式仍能落盘
    marks = 0
    if fmt.fontWeight() >= QFont.Bold:
        marks |= M_BOLD
    if fmt.fontItalic():
        marks |= M_ITALIC
    if fmt.fontStrikeOut():
        marks |= M_STRIKE
    if fmt.fontFamily() == CODE_FONT:
        marks |= M_CODE
    return marks


def _inline_to_md(block) -> str:
    """按字符格式分组序列化一个块，链接 / 图片取属性而不是显示文字。"""
    cur = QTextCursor(block)
    pieces = []
    buf = ""
    sig = None
    marks = 0
    link = ""
    image = ""
    alt = ""
    end = block.length()
    while cur.positionInBlock() < end - 1:
        # QTextCursor.charFormat() 取的是光标**左侧**那一个字符的格式；先向前选一格，
        # 让 charFormat() 落在选区上，否则整篇序列化会错位一格（v3.70 实测踩过）。
        pos = cur.position()
        cur.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor)
        fmt = cur.charFormat()
        ch = cur.selectedText()
        cur.setPosition(pos)
        m = _char_marks(fmt)
        lk = str(fmt.property(_PROP_LINK) or fmt.anchorHref() or "")
        img = str(fmt.property(_PROP_IMAGE) or "")
        al = str(fmt.property(_PROP_ALT) or "")
        key = (m, lk, img, al)
        if sig is None:
            sig, marks, link, image, alt = key, m, lk, img, al
        if key != sig:
            pieces.append(_emit_piece(buf, sig, marks, link, image, alt))
            buf = ""
            sig, marks, link, image, alt = key, m, lk, img, al
        buf += ch
        cur.movePosition(QTextCursor.Right)
    if buf:
        pieces.append(_emit_piece(buf, sig, marks, link, image, alt))
    return "".join(pieces)


def _emit_piece(text: str, sig, marks: int, link: str,
                image: str, alt: str) -> str:
    if not text:
        return ""
    if marks & M_CHECKBOX:
        return ""
    if marks & M_IMAGE:
        return f"![{alt}]({image})"
    s = text
    if marks & M_CODE:
        s = "`" + s + "`"
    if marks & M_BOLD:
        s = "**" + s + "**"
    if marks & M_ITALIC:
        s = "*" + s + "*"
    if marks & M_STRIKE:
        s = "~~" + s + "~~"
    if marks & M_LINK and link:
        s = f"[{s}]({link})"
    return s


def _kind(block) -> int:
    return int(block.blockFormat().property(_PROP_KIND) or 0)


def to_markdown(doc: QTextDocument) -> str:
    """富文本 → 标准 Markdown（APP-R22 / TA-28）。读属性，不猜样式。"""
    blocks = []
    b = doc.firstBlock()
    while b.isValid():
        blocks.append(b)
        b = b.next()

    out: List[str] = []
    i = 0
    ordered_n = 0
    while i < len(blocks):
        block = blocks[i]
        kind = _kind(block)
        if kind == KIND_CODE:
            lang = str(block.blockFormat().property(_PROP_LANG) or "")
            out.append("```" + lang)
            while i < len(blocks) and _kind(blocks[i]) == KIND_CODE:
                out.append(blocks[i].text())
                i += 1
            out.append("```")
            ordered_n = 0
            continue

        body = _inline_to_md(block)
        if kind == KIND_HEAD:
            level = int(block.blockFormat().property(_PROP_LEVEL) or 1)
            out.append("#" * max(1, min(6, level)) + " " + body)
        elif kind == KIND_QUOTE:
            out.append("> " + body)
        elif kind == KIND_HR:
            out.append("---")
        elif kind == KIND_TASK:
            checked = bool(block.blockFormat().property(_PROP_CHECKED))
            pad = "  " * int(block.blockFormat().property(_PROP_INDENT) or 0)
            out.append(f"{pad}- [{'x' if checked else ' '}] {body}")
        elif kind == KIND_LIST:
            idx = int(block.blockFormat().property(_PROP_LIST_INDEX) or 0)
            pad = "  " * int(block.blockFormat().property(_PROP_INDENT) or 0)
            if idx:
                ordered_n = idx
                out.append(f"{pad}{ordered_n}. {body}")
            else:
                ordered_n = 0
                out.append(f"{pad}- {body}")
        else:
            ordered_n = 0
            out.append(body)
        i += 1
    return "\n".join(out)


def block_markdown(block) -> str:
    """光标所在块的 Markdown 表达（AI `scope=paragraph` 用）。"""
    return to_markdown_block(block)


def _slice_to_document(doc: QTextDocument, start: int, end: int) -> QTextDocument:
    """把 [start, end) 的文档片段复制成独立文档，块 / 字符格式属性一并带过去。

    PyQt5 的 `QTextDocumentFragment` 没有 `fromSelection`（那是 Qt C++ 的签名），
    所以用 `QTextCursor` 逐字符复制 —— 直接 `setPlainText(selectedText())` 会丢
    全部语义属性，AI 选区取文就不再是 Markdown。
    """
    out = QTextDocument()
    src = QTextCursor(doc)
    src.setPosition(start)
    dst = QTextCursor(out)
    pos = start
    inline_fmt = None
    while pos < end and pos < doc.characterCount() - 1:
        src.setPosition(pos)
        src.setPosition(min(pos + 1, end), QTextCursor.KeepAnchor)
        fmt = src.charFormat()
        if inline_fmt is None:
            inline_fmt = QTextCharFormat(fmt)
        dst.insertText(src.selectedText(), fmt)
        src.setPosition(min(pos + 1, end))
        pos += 1
    # 块语义单独搬：目标块与源块按下标对齐（插入字符自然分块）
    s_block = doc.firstBlock()
    d_block = out.firstBlock()
    while s_block.isValid() and d_block.isValid():
        fmt = QTextBlockFormat(s_block.blockFormat())
        cur = QTextCursor(d_block)
        cur.setBlockFormat(fmt)
        s_block = s_block.next()
        d_block = d_block.next()
    return out


def to_markdown_block(block) -> str:
    doc = block.document()
    start = block.position()
    return to_markdown(_slice_to_document(doc, start, start + block.length() - 1)).rstrip("\n")


def selection_markdown(cursor: QTextCursor) -> str:
    """选区的 Markdown 表达（AI 选区取文用；保留块 / 行内语义）。"""
    doc = cursor.document()
    return to_markdown(_slice_to_document(
        doc, cursor.selectionStart(), cursor.selectionEnd())).rstrip("\n")
