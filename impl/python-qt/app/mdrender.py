"""轻量 Markdown -> HTML（适配 QTextBrowser），支持亮/暗主题与结构化提取。

支持的形式（PRD §13.5 MD-1~MD-5）：标题 / 段落 / 无序与有序列表 / 引用 / 分隔线 /
表格 / 代码块（json 代码块转键值卡片）/ **Mermaid 流程图**（渲染成位图，见 `flow.py`）。

流程图为什么不是内联 SVG：`QTextDocument` 不认内联 SVG，只能走图片资源
（`QTextDocument.ImageResource`），所以 `render()` 多一个 `images` 出参——调用方把
`{资源名: svg 文本}` 交给视图转位图挂上去。不传 `images` 时流程图降级为代码块，
宁可露出源码，也不静默少一张图。
"""
import json
import re
from html import escape

from . import flow, theme


def _t():
    return theme.tokens()


def _inline(s):
    s = escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<!\*)\*([^*\n]+?)\*(?!\*)", r"<i>\1</i>", s)
    s = re.sub(
        r"`([^`\n]+?)`",
        lambda m: "<code style='background:%s;padding:1px 4px;border-radius:4px'>%s</code>"
        % (_t()["inlinecode"], m.group(1)),
        s,
    )
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"<a href='\2' style='color:%s'>\1</a>" % _t()["primary"], s)
    return s


def parse_json_block(text):
    """容错解析模型输出的 json 代码块（允许前后有说明文字 / 尾随逗号）。"""
    if not text:
        return None
    s = text.strip()
    s = re.sub(r"^```(?:json)?|```$", "", s, flags=re.I | re.M).strip()
    try:
        return json.loads(s)
    except Exception:
        pass
    # 退化：截取首个 { 或 [ 到最后一个 } 或 ]
    for left, right in (("{", "}"), ("[", "]")):
        a, b = s.find(left), s.rfind(right)
        if a >= 0 and b > a:
            try:
                return json.loads(s[a:b + 1])
            except Exception:
                continue
    return None


def _struct_card(json_text):
    """json 文本 -> 键值卡片 HTML；解析失败返回 None。"""
    obj = parse_json_block(json_text)
    if obj is None:
        return None
    t = _t()
    rows = []

    def add(k, v, width=110):
        val = v if not isinstance(v, (dict, list)) else json.dumps(v, ensure_ascii=False)
        rows.append(
            "<tr>"
            f"<td style='color:{t['sub']};width:{width}px;padding:5px 8px 5px 0;"
            f"border-bottom:1px dashed {t['border']};vertical-align:top'>{_inline(str(k))}</td>"
            f"<td style='padding:5px 0;border-bottom:1px dashed {t['border']};color:{t['text']}'>"
            f"{_inline(str(val))}</td></tr>"
        )

    if isinstance(obj, dict):
        for k, v in obj.items():
            add(k, v)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            add(f"#{i + 1}", v, width=56)
    else:
        return None
    head = (
        f"<div style='color:{t['primary']};font-size:12px;font-weight:600;"
        f"margin:0 0 4px 0'>结构化结果</div>"
    )
    return (
        f"<table width='100%' cellspacing='0' cellpadding='0' style='margin:6px 0 2px 0'>"
        f"<tr><td>{head}</td></tr></table>"
        f"<table width='100%' cellspacing='0' cellpadding='0'>{''.join(rows)}</table>"
    )


def extract_json(md):
    """提取首个 ```json 代码块并解析；失败返回 None。"""
    if not md:
        return None
    for m in re.finditer(r"```json\s*(.*?)```", md, re.S | re.I):
        obj = parse_json_block(m.group(1))
        if obj is not None:
            return obj
    return None


def _flush_para(out, para):
    if not para:
        return
    t = _t()
    text = "<br>".join(_inline(x) for x in para)
    raw = " ".join(para).strip()
    if raw.startswith("⚠️") or raw.startswith("注意") or raw.startswith("**注意"):
        out.append(
            f"<div style='background:{t['warnbg']};border-left:4px solid {t['warn']};"
            f"padding:8px 10px;border-radius:6px;margin:7px 0;line-height:1.75'>"
            f"<span style='color:{t['text']}'>{text}</span></div>"
        )
    else:
        out.append(f"<p style='margin:5px 0;line-height:1.78;color:{t['text']}'>{text}</p>")
    para.clear()


def _is_sep(line):
    s = line.strip().replace("|", "").replace(" ", "")
    return bool(s) and all(c in "-:" for c in s)


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def render(md, images=None, max_w=680):
    """Markdown -> 内联样式 HTML（QTextBrowser 不加载 CSS 类，故全部内联）。

    `images` 传入 dict 时，Mermaid 流程图会以 SVG 文本存进该 dict、HTML 里用
    `<img src="mdflow:N">` 占位；调用方负责把 SVG 转位图挂到文档资源上
    （见 `apply_to`）。不传 `images` 时流程图降级为代码块。
    `max_w` 是流程图的最大显示宽度，超过按比例缩小，避免窄栏里出现横向滚动。
    """
    if not md:
        return ""
    t = _t()
    lines = md.replace("\r\n", "\n").split("\n")
    out, para = [], []
    i, n = 0, len(lines)

    while i < n:
        line = lines[i]
        m = line.strip()

        # 代码块
        if m.startswith("```"):
            _flush_para(out, para)
            lang = m[3:].strip().lower()
            i += 1
            buf = []
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1
            code = "\n".join(buf)
            if lang in ("mermaid", "mmd", "flow"):
                got = flow.svg(code)
                if got is not None:
                    svg_text, w, h = got
                    if images is not None:
                        key = f"mdflow:{len(images)}"
                        images[key] = svg_text
                        out.append(
                            f"<div style='margin:10px 0 4px 0'>"
                            f"<img src='{key}' width='{min(w, max_w)}'></div>"
                        )
                        continue
                    # 没有图片通道：露出源码，别让一张图凭空消失
            if lang == "json":
                card = _struct_card(code)
                if card:
                    out.append(
                        f"<div style='background:{t['cardbg']};border:1px solid {t['border']};"
                        f"border-radius:8px;padding:10px;margin:8px 0'>{card}</div>"
                    )
                    continue
            out.append(
                f"<pre style='background:{t['codebg']};color:{t['codetext']};padding:10px 12px;"
                f"border-radius:8px;font-family:Consolas,monospace;font-size:12px;"
                f"white-space:pre-wrap'>{escape(code)}</pre>"
            )
            continue

        # 表格
        if "|" in line and i + 1 < n and _is_sep(lines[i + 1]):
            _flush_para(out, para)
            head = _cells(line)
            i += 2
            body = []
            while i < n and "|" in lines[i]:
                body.append(_cells(lines[i]))
                i += 1
            th = "".join(
                f"<th style='border:1px solid {t['border']};background:{t['tablehead']};"
                f"padding:6px 9px;text-align:left;color:{t['text']}'>{_inline(c)}</th>"
                for c in head
            )
            trs = "".join(
                "<tr>"
                + "".join(
                    f"<td style='border:1px solid {t['border']};padding:6px 9px;"
                    f"color:{t['text']}'>{_inline(c)}</td>"
                    for c in r
                )
                + "</tr>"
                for r in body
            )
            out.append(
                f"<table width='100%' cellspacing='0' cellpadding='0' "
                f"style='border-collapse:collapse;margin:8px 0;font-size:13px'>"
                f"<tr>{th}</tr>{trs}</table>"
            )
            continue

        # 标题
        if m.startswith("#"):
            _flush_para(out, para)
            lvl = len(m) - len(m.lstrip("#"))
            txt = m[lvl:].strip()
            size = max(14, 21 - lvl * 2)
            out.append(
                f"<p style='font-size:{size}px;font-weight:600;margin:14px 0 8px;"
                f"color:{t['primary']};border-bottom:1px solid {t['border']};"
                f"padding-bottom:4px'>{_inline(txt)}</p>"
            )
            i += 1
            continue

        # 列表
        if re.match(r"^([-*+]|\d+\.)\s+", m):
            _flush_para(out, para)
            items = []
            ordered = bool(re.match(r"^\d+\.", m))
            while i < n:
                mm = re.match(r"^(\s*)([-*+]|\d+\.)\s+(.*)$", lines[i].strip())
                if not mm:
                    break
                indent = 1 if len(mm.group(1)) >= 2 else 0
                items.append((indent, mm.group(3)))
                i += 1
            lis = []
            for indent, txt in items:
                pad = 18 + indent * 18
                bullet = (
                    f"<span style='color:{t['primary']}'>{'•' if not ordered else '·'}</span>"
                )
                lis.append(
                    f"<div style='margin:3px 0 3px {pad}px;line-height:1.75;color:{t['text']}'>"
                    f"{bullet}&nbsp;{_inline(txt)}</div>"
                )
            out.append("".join(lis))
            continue

        # 分隔线
        if re.fullmatch(r"-{3,}|\*{3,}", m):
            _flush_para(out, para)
            out.append(f"<div style='height:1px;background:{t['border']};margin:10px 0'></div>")
            i += 1
            continue

        # 引用
        if m.startswith(">"):
            _flush_para(out, para)
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip()[1:].strip())
                i += 1
            out.append(
                f"<div style='border-left:3px solid {t['border']};padding:4px 10px;"
                f"margin:6px 0;color:{t['sub']}'>{'<br>'.join(_inline(x) for x in buf)}</div>"
            )
            continue

        if m == "":
            _flush_para(out, para)
            i += 1
            continue

        para.append(line.strip())
        i += 1

    _flush_para(out, para)
    return "".join(out)


def apply_to(browser, md, max_w=None):
    """把 Markdown 渲染进一个 QTextBrowser（含流程图位图资源）。

    顺序必须是「先挂资源、再 setHtml」：`setHtml` 解析到 `<img src=...>` 时才去
    查资源表，反过来挂会得到一张空白占位。`max_w` 默认跟随视口宽度，窄栏里
    流程图不会撑出横向滚动条。
    """
    from PyQt5.QtCore import QUrl
    from PyQt5.QtGui import QTextDocument

    width = 0
    try:
        width = int(browser.viewport().width())
    except Exception:                       # noqa: BLE001 - 拿不到宽度就用默认上限
        width = 0
    limit = max_w or (min(680, width - 24) if width > 240 else 680)

    images = {}
    html = render(md, images, max_w=limit)
    doc = browser.document()
    for key, svg_text in images.items():
        img = flow.to_image(svg_text)
        if img is not None:
            doc.addResource(QTextDocument.ImageResource, QUrl(key), img)
    browser.setHtml(html)
