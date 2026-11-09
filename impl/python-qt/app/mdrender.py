"""轻量 Markdown -> HTML（适配 QTextBrowser），支持亮/暗主题与结构化提取。

支持的形式（PRD §13.5 MD-1~MD-6）：标题 / 段落 / 无序与有序列表 / 引用 / 分隔线 /
表格 / 代码块（json 代码块转键值卡片）/ **Mermaid 流程图**（渲染成位图，见 `flow.py`）/
**图片块 `![说明](路径)`**（本地文件，等比缩到栏宽）。

流程图与图片为什么不是内联 SVG / `<img src="file://…">`：`QTextDocument` 不认内联
SVG，用文件 URL 又不受控（中文路径、透明加密、缩放宽高都要自己管），所以统一走
`QTextDocument.ImageResource`——`render()` 多一个 `images` 出参，调用方把
`{资源名: ("svg", 文本) | ("file", 路径)}` 挂成文档资源。不传 `images` 时流程图
降级为代码块、图片降级为占位说明，宁可露出原文，也不静默少一张图。
"""
import json
import re
from html import escape
from pathlib import Path

from . import flow, media, theme


def _t():
    return theme.tokens()


def _inline(s):
    s = escape(s)
    # 行内（表格单元格 / 段落中间）的图片没法当块级排版，降级成「【说明】」，
    # 至少让人看出这里本该有张图，而不是露出一串 media/img-…png。
    s = media.IMG_RE.sub(lambda m: "【%s】" % (m.group(1).strip() or "图片"), s)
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


def fit(w, h, max_w, max_h, crop=True):
    """图片在预览区里的显示尺寸 → `(宽, 高, 是否裁切)`（RD-13）。

    先按宽度铺满（**绝不放大小图**，糊图比小图难受）；高度放不下时分两种：

    - **轻微超出**（≤ 1.6 倍）：整体缩到高度上限，整张图仍然看得见，只是小一号；
    - **超出太多**：按原宽度显示上段。因为继续缩下去宽度会掉到四分之一，
      4000px 高的长截图缩成 140px 宽，字全糊了，还不如保持宽度可读 + 明确标注。
    """
    if w <= 0 or h <= 0:
        return max(w, 0), max(h, 0), False
    dw = min(w, max_w) if max_w else w
    dh = max(1, round(h * dw / w))
    if not max_h or dh <= max_h:
        return dw, dh, False
    if crop and dh > max_h * 1.6:
        return dw, max_h, True
    return max(1, round(dw * max_h / dh)), max_h, False


def _image_block(alt, raw_src, images, base, t, resolve=None):
    """`![说明](路径)` → 一段图片块；拿不到图就给能看懂的占位。

    三种拿不到：外链（Qt 不抓网络）、文件不在（移动 / 删除 / 换了机器）、
    调用方没给图片通道（例如问答气泡这类不该加载外部文件的场景）。

    `resolve` 由调用方给（见 `apply_to`）：它负责读文件、按预览区尺寸缩放/裁切，
    返回 `{img, orig, w, h, note}`。没有它就不写宽高，沿用图片原始尺寸。
    """
    src = media.split_target(raw_src)
    alt = (alt or "").strip()
    if src.lower().startswith(("http://", "https://")):
        return (
            f"<p style='margin:6px 0;color:{t['sub']};font-size:12px'>"
            f"外链图片不会自动加载：<a href='{escape(src)}' style='color:{t['primary']}'>"
            f"{escape(alt or src)}</a></p>"
        )
    got = media.local_path(src, [base] if base else []) if images is not None else None
    if got is None:
        kind = "图片未加载" if images is None else "图片缺失"
        # 用单格表格而不是 div：Qt 富文本不实现 div 的边框（实测只剩文字），
        # 表格的边框要写在 td 上才画（`<table style=border>` 同样不生效）。
        return (
            f"<table width='100%' cellspacing='0' cellpadding='0' "
            f"style='border-collapse:collapse;margin:8px 0'>"
            f"<tr><td style='border:1px dashed {t['border']};background:{t['cardbg']};"
            f"padding:10px 12px;color:{t['sub']};font-size:12px'>"
            f"{kind}：{escape(alt or Path(src).name or src)}"
            f"<br><span style='font-size:11px'>{escape(src)}</span>"
            f"</td></tr></table>"
        )
    key = f"mdimg:{len(images)}"
    info = resolve(got) if resolve else None
    if not info:
        images[key] = ("file", got)
        return f"<p style='margin:8px 0'><img src='{key}'></p>"
    images[key] = ("img", info)
    orig = info["orig"]
    tip = f"{alt + ' · ' if alt else ''}{orig.width()}×{orig.height()} · 点击查看原图"
    tag = (f"<img src='{key}' width='{info['w']}' height='{info['h']}'>")
    # 包一层链接：预览里图片被缩过（甚至只显示上段），得留一条看原图的路。
    # href 用资源名本身（scheme 是 `mdimg`），由 MarkdownView 拦下来弹窗，不走外部浏览器。
    block = (f"<p style='margin:8px 0'>"
             f"<a href='{key}' title='{escape(tip)}'>{tag}</a></p>")
    if info.get("note"):
        block += (f"<p style='margin:0 0 6px 0;color:{t['sub']};font-size:12px'>"
                  f"{escape(info['note'])}</p>")
    return block


def render(md, images=None, max_w=680, base=None, resolve=None, max_h=None):
    """Markdown -> 内联样式 HTML（QTextBrowser 不加载 CSS 类，故全部内联）。

    `images` 传入 dict 时，流程图与本地图片会以 `{"svg"|"file"|"img": 内容}` 存进该
    dict、HTML 里用 `<img src="mdflow:N">` / `<img src="mdimg:N">` 占位；调用方负责
    把它们转成位图挂到文档资源上（见 `apply_to`）。不传 `images` 时流程图降级为
    代码块、图片降级为占位说明。
    `max_w` / `max_h` 是流程图与截图在预览区里的**最大显示尺寸**，超过按比例缩小
    （见 `fit`），避免窄栏里出现横向滚动、也避免一张长截图占满整屏。
    `base` 是相对图片路径的基准目录（应用数据目录），图片按它解析。
    `resolve` 用于在渲染阶段就把图片读进来并定好显示尺寸（见 `_image_block`）。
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
                        images[key] = ("svg", svg_text)
                        fw, fh, _ = fit(w, h, max_w, max_h, crop=False)
                        out.append(
                            f"<div style='margin:10px 0 4px 0'>"
                            f"<img src='{key}' width='{fw}' height='{fh}'></div>"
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

        # 图片块：一行里只有 `![说明](路径)`（允许多张并排写在一行）
        if "![" in m and not media.IMG_RE.sub("", m).strip():
            _flush_para(out, para)
            for mi in media.IMG_RE.finditer(m):
                out.append(_image_block(mi.group(1), mi.group(2), images, base, t, resolve))
            i += 1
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
            # 有序列表必须把序号画出来：一律画成「·」的话，「1. 2. 3.」和
            # 并列要点长得一模一样，而「智能排版」最常产出的正是有序步骤。
            counters = {}
            for indent, txt in items:
                pad = 18 + indent * 18
                if ordered:
                    counters[indent] = counters.get(indent, 0) + 1
                    bullet = (
                        f"<span style='color:{t['primary']}'>"
                        f"{counters[indent]}.</span>"
                    )
                else:
                    bullet = f"<span style='color:{t['primary']}'>•</span>"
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


def apply_to(browser, md, max_w=None, max_h=None, base=None):
    """把 Markdown 渲染进一个 QTextBrowser（含流程图 / 图片位图资源）。

    返回 `{资源名: 原图 QImage}`——预览里的图被缩过、长图还被裁过，视图靠它
    把「点击查看原图」接上（`MarkdownView._show_image`）。

    顺序必须是「先挂资源、再 setHtml」：`setHtml` 解析到 `<img src=...>` 时才去
    查资源表，反过来挂会得到一张空白占位。`max_w` / `max_h` 默认跟随视口，
    流程图与截图都不会撑出横向滚动条、也不会一张长图占满整屏；图片在这里先缩
    到位，比只靠 `<img width>` 省内存（4K 截图不必整张留在文档里）。
    """
    from PyQt5.QtCore import Qt, QUrl
    from PyQt5.QtGui import QImage, QTextDocument

    width, height = 0, 0
    try:
        width = int(browser.viewport().width())
        height = int(browser.viewport().height())
    except Exception:                       # noqa: BLE001 - 拿不到尺寸就用默认上限
        width, height = 0, 0
    limit = max_w or (min(680, width - 24) if width > 240 else 680)
    # 高度上限：留给正文一点空间（六成左右），并夹在一个合理区间里。
    # 视图还没布局好（构造期 set_markdown）时按常见窗口高度估，别把图压成小条。
    base_h = height if height > 320 else 760
    cap_h = max_h or min(560, max(240, int(base_h * 0.68)))

    images, full = {}, {}

    def resolve(path):
        """读图片 → 定显示尺寸 → 需要时裁上段。读不出来返回 None（走缺图占位）。"""
        src = QImage(str(path))
        if src.isNull():
            return None
        dw, dh, cropped = fit(src.width(), src.height(), limit, cap_h)
        # 一律按宽度等比缩放，再决定要不要裁：若先缩到 (dw, cap_h) 再裁，
        # 等于把整张长图压扁（字变矮胖），裁出来的是被压过的图。
        keep_h = max(1, round(src.height() * dw / src.width()))
        out = src
        if (dw, keep_h) != (src.width(), src.height()):
            out = src.scaled(dw, keep_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        note = ""
        if cropped:
            out = out.copy(0, 0, out.width(), min(out.height(), cap_h))
            note = f"长图仅显示上段 · 原图 {src.width()}×{src.height()} · 点击图片看完整内容"
        return {"img": out, "orig": src, "w": out.width(), "h": out.height(),
                "note": note}

    html = render(md, images, max_w=limit, base=base, resolve=resolve, max_h=cap_h)
    doc = browser.document()
    for key, val in images.items():
        img = None
        if isinstance(val, str):            # 兼容旧的纯 SVG 文本
            img = flow.to_image(val)
        else:
            kind, payload = val
            if kind == "svg":
                img = flow.to_image(payload)
            elif kind == "img":             # resolve 已缩放/裁切好，原图另存给查看器
                img = payload["img"]
                full[key] = payload["orig"]
            else:                           # ("file", 路径)：没有 resolve，自己缩
                orig = QImage(str(payload))
                img = orig
                if not img.isNull() and limit and img.width() > limit:
                    img = img.scaledToWidth(limit, Qt.SmoothTransformation)
                if not orig.isNull():
                    full[key] = orig
        if img is not None and not img.isNull():
            doc.addResource(QTextDocument.ImageResource, QUrl(key), img)
    browser.setHtml(html)
    return full
