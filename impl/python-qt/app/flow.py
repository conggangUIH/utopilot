"""Mermaid flowchart 子集 -> SVG（PRD MD-3 / v3.44）。

为什么自己画：预览是 `QTextBrowser`，它只认有限 HTML，不认 Mermaid，也不认
内联 SVG。渲染成位图交给文档资源（`QTextDocument.ImageResource`）是唯一能让
「流程图」在预览里真的长成一张图的路子。

支持范围（够 AI 输出用，超出即降级为代码块，绝不假装渲染成功）：

    flowchart TD / LR / TB / BT / RL
    A[矩形]  B(圆角)  C{判断}  D((圆))  E([跑道])  F[[子过程]]
    A --> B        A -->|标签| B        A -.-> B        A ==> B        A --- B

不支持 sequenceDiagram / classDiagram / gantt 等其它图种——解析不出来就返回
None，由调用方原样显示代码块；**宁可露出源码，也不画一张错图**。
"""
import re

from . import theme

_ID = r"[A-Za-z_][\w]*|\d+|[\u4e00-\u9fff][\w\u4e00-\u9fff]*"
_NODE_RE = re.compile(rf"({_ID})\s*(\(\(|\(\[|\[\[|\[|\(|\{{|>)?")
_ARROW_RE = re.compile(r"(-\.->|==>|-->|---)")
_HEAD_RE = re.compile(r"^(?:flowchart|graph)\s+(TD|TB|BT|LR|RL)\b", re.I)

_CLOSERS = {"((": "))", "([": "])", "[[": "]]", "[": "]", "(": ")", "{": "}", ">": "]"}
_KINDS = {"((": "circle", "([": "stadium", "[[": "sub", "[": "rect",
          "(": "round", "{": "diamond", ">": "asym"}

FONT = 13
LINE_H = 19
PAD_Y = 11
GAP_X = 30          # 同层节点水平间距
GAP_Y = 54          # 层间竖直间距
MAX_NODE_W = 236


# ---------------------------------------------------------------- 解析
def _text_w(s, size=FONT):
    """粗略字宽：CJK 按 1 个字宽、ASCII 按 0.56 字宽（比 fontMetrics 快，且不依赖 Qt）。"""
    return sum(size if ord(c) > 0x2E80 else size * 0.56 for c in s or "")


def _wrap(text, max_w, size=FONT):
    """按估算宽度折行，最多两行；第二行仍放不下就省略尾巴。"""
    text = (text or "").strip()
    if not text:
        return [""]
    lines, cur = [], ""
    for ch in text:
        if _text_w(cur + ch, size) > max_w and cur:
            lines.append(cur)
            cur = ch
            if len(lines) == 2:
                break
        else:
            cur += ch
    if cur and len(lines) < 2:
        lines.append(cur)
    if len(lines) == 2 and _text_w("".join(lines), size) < _text_w(text, size):
        last = lines[1]
        while last and _text_w(last + "…", size) > max_w:
            last = last[:-1]
        lines[1] = last + "…"
    return lines or [""]


def _scan_node(s, i):
    """从 i 起读一个节点：ID + 可选形状。返回 (id, shape, text, next_i) 或 None。"""
    while i < len(s) and s[i].isspace():     # 箭头后面的空格：不跳过就读不到下一个节点
        i += 1
    m = _NODE_RE.match(s, i)
    if not m:
        return None
    nid = m.group(1)
    opener = m.group(2)
    i = m.end()
    if not opener:
        return nid, "rect", "", i
    closer = _CLOSERS.get(opener)
    if closer is None:
        return nid, "rect", "", i
    start = i
    depth = 1
    while i < len(s):
        if s.startswith(closer, i):
            depth -= 1
            if depth == 0:
                break
            i += len(closer)
            continue
        i += 1
    if i >= len(s):
        return nid, "rect", "", start
    text = s[start:i].strip().strip('"').strip("'")
    return nid, _KINDS.get(opener, "rect"), text, i + len(closer)


def _add_node(nodes, order, nid, shape, text):
    if nid not in nodes:
        nodes[nid] = {"id": nid, "shape": shape, "text": text or nid}
        order.append(nid)
    elif text:                      # 后出现的文本更完整（常见：先 A --> B，再 B[具体名]）
        nodes[nid]["text"] = text
        nodes[nid]["shape"] = shape


def parse(code):
    """解析 flowchart 源码。不认识时返回 None（调用方降级为代码块）。"""
    if not code:
        return None
    text = code.replace("\r\n", "\n")
    direction = "TD"
    nodes, order, edges = {}, [], []
    seen_head = False

    for raw in text.split("\n"):
        line = raw.split("%%")[0].strip().rstrip(";")
        if not line:
            continue
        m = _HEAD_RE.match(line)
        if m:
            d = m.group(1).upper()
            direction = "LR" if d == "LR" else ("BT" if d == "BT" else "TD")
            if d == "RL":
                direction = "LR"
            seen_head = True
            line = line[m.end():].strip()
            if not line:
                continue
        elif not seen_head:
            return None                       # 不是 flowchart，交给别的渲染器/降级
        if re.match(r"^(subgraph|end|style|classDef|class|linkStyle|click)\b", line, re.I):
            continue

        i, guard = 0, 0
        node = _scan_node(line, i)
        if node is None:
            continue
        nid, shape, label, i = node
        _add_node(nodes, order, nid, shape, label)
        # 链式推进：A --> B --> C 必须在同一轮里把 A→B、B→C 都连上，
        # 每轮重新读节点会漏掉「上一轮的末节点 → 本轮首节点」那条边。
        while guard < 64:
            guard += 1
            rest = line[i:].lstrip()
            am = _ARROW_RE.match(rest)
            if not am:
                break
            i += (len(line[i:]) - len(rest)) + len(am.group(1))
            arrow = am.group(1)
            elabel = ""
            if line[i:i + 1] == "|":
                end = line.find("|", i + 1)
                if end > 0:
                    elabel = line[i + 1:end].strip()
                    i = end + 1
            style = "dashed" if arrow == "-.->" else ("bold" if arrow == "==>" else "solid")
            if arrow == "---":
                style = "plain"
            nxt = _scan_node(line, i)
            if nxt is None:
                break
            nid2, shape2, label2, i = nxt
            _add_node(nodes, order, nid2, shape2, label2)
            edges.append((nid, nid2, elabel, style))
            nid = nid2

    if not nodes:
        return None
    if not edges and len(nodes) == 1 and not seen_head:
        return None
    return {"direction": direction, "nodes": nodes, "order": order, "edges": edges}


# ---------------------------------------------------------------- 布局
def _break_cycles(order, edges):
    """找出回边（DFS 里的 back edge）并标记，用于分层时忽略。

    不处理环的后果很直观：`D --> A` 这种「打回重来」的流程会把 A 的层级一路往上推，
    最后图里「提交代码」跑到最底下，「CI 通过?」跑到最上面——顺序整个反过来。
    """
    adj = {n: [] for n in order}
    for idx, (u, v, _l, _s) in enumerate(edges):
        if u in adj:
            adj[u].append((v, idx))
    state = {n: 0 for n in order}          # 0 未访问 / 1 在栈上 / 2 已完成
    keep = [True] * len(edges)

    for root in order:
        if state[root]:
            continue
        stack = [(root, 0)]
        state[root] = 1
        while stack:
            u, pos = stack[-1]
            if pos >= len(adj[u]):
                state[u] = 2
                stack.pop()
                continue
            v, idx = adj[u][pos]
            stack[-1] = (u, pos + 1)
            if state.get(v, 0) == 1:        # 指回栈上的节点 = 回边
                keep[idx] = False
            elif state.get(v, 0) == 0:
                state[v] = 1
                stack.append((v, 0))
    return [e for i, e in enumerate(edges) if keep[i]], \
        [e for i, e in enumerate(edges) if not keep[i]]


def layout(parsed):
    nodes, order, edges = parsed["nodes"], parsed["order"], parsed["edges"]
    acyclic, backups = _break_cycles(order, edges)
    level = {n: 0 for n in order}
    indeg = {n: 0 for n in order}
    for u, v, _l, _s in acyclic:
        if u != v:
            indeg[v] += 1
    queue = [n for n in order if indeg[n] == 0]
    while queue:
        u = queue.pop(0)
        for a, v, _l, _s in acyclic:
            if a != u:
                continue
            level[v] = max(level[v], level[u] + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    parsed["backups"] = backups
    # 同层按出现顺序
    rows = {}
    for nid in order:
        rows.setdefault(level[nid], []).append(nid)

    for nid in order:
        n = nodes[nid]
        lines = _wrap(n["text"], MAX_NODE_W - 30)
        n["lines"] = lines
        n["w"] = max(96, min(MAX_NODE_W, _text_w(max(lines, key=len)) + 30))
        n["h"] = (len(lines) - 1) * LINE_H + PAD_Y * 2 + 18
        if n["shape"] in ("diamond", "circle"):
            n["h"] = max(n["h"], 52)
        if n["shape"] == "diamond":          # 菱形四边内缩，文字按矩形宽排会顶到斜边
            n["w"] = min(MAX_NODE_W, n["w"] * 1.28)

    horizontal = parsed["direction"] == "LR"
    # 每层的厚度 / 层内长度
    if horizontal:
        row_len = {k: sum(nodes[n]["h"] for n in v) + GAP_X * (len(v) - 1) for k, v in rows.items()}
        cross = {k: max(nodes[n]["w"] for n in v) for k, v in rows.items()}
    else:
        row_len = {k: sum(nodes[n]["w"] for n in v) + GAP_X * (len(v) - 1) for k, v in rows.items()}
        cross = {k: max(nodes[n]["h"] for n in v) for k, v in rows.items()}

    total_cross = sum(cross[k] for k in sorted(cross)) + GAP_Y * (len(cross) - 1)
    total_len = max(row_len.values()) if row_len else 0
    pad = 14
    if horizontal:
        width, height = total_cross + pad * 2, total_len + pad * 2
    else:
        width, height = total_len + pad * 2, total_cross + pad * 2
    if parsed.get("backups"):            # 回边要绕到外侧走，先给它留一条通道
        if horizontal:
            height += 26
        else:
            width += 26

    cross_pos, acc = {}, pad
    for k in sorted(cross):
        cross_pos[k] = acc
        acc += cross[k] + GAP_Y

    for k, ids in rows.items():
        offset = (total_len - row_len[k]) / 2 + pad
        for nid in ids:
            n = nodes[nid]
            if horizontal:
                n["x"] = cross_pos[k] + (cross[k] - n["w"]) / 2
                n["y"] = offset
                offset += n["h"] + GAP_X
            else:
                n["x"] = offset
                n["y"] = cross_pos[k] + (cross[k] - n["h"]) / 2
                offset += n["w"] + GAP_X
    parsed["size"] = (round(width), round(height))
    parsed["right"] = width - 7
    parsed["bottom"] = height - 7
    return parsed


# ---------------------------------------------------------------- SVG
def _esc(s):
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") \
        .replace('"', "&quot;")


def _shape_svg(n, t):
    x, y, w, h = n["x"], n["y"], n["w"], n["h"]
    fill, stroke, dash = t["cardbg"], t["primary"], ""
    kind = n["shape"]
    if kind == "diamond":
        pts = f"{x + w / 2},{y} {x + w},{y + h / 2} {x + w / 2},{y + h} {x},{y + h / 2}"
        body = f"<polygon points='{pts}' fill='{fill}' stroke='{stroke}' stroke-width='1.4'/>"
    elif kind == "circle":
        body = (f"<ellipse cx='{x + w / 2}' cy='{y + h / 2}' rx='{w / 2}' ry='{h / 2}' "
                f"fill='{fill}' stroke='{stroke}' stroke-width='1.4'/>")
    elif kind in ("round", "stadium"):
        body = (f"<rect x='{x}' y='{y}' width='{w}' height='{h}' rx='{h / 2}' "
                f"fill='{fill}' stroke='{stroke}' stroke-width='1.4'/>")
    else:
        body = (f"<rect x='{x}' y='{y}' width='{w}' height='{h}' rx='9' "
                f"fill='{fill}' stroke='{stroke}' stroke-width='1.4'/>")
        if kind == "sub":
            body += (f"<rect x='{x + 6}' y='{y + 7}' width='{w - 12}' height='{h - 14}' rx='5' "
                     f"fill='none' stroke='{stroke}' stroke-width='1'/>")
    parts = [body]
    n_lines = len(n["lines"])
    base = y + h / 2 - (n_lines - 1) * LINE_H / 2 + FONT * 0.36
    for i, ln in enumerate(n["lines"]):
        parts.append(
            f"<text x='{x + w / 2}' y='{base + i * LINE_H}' font-family='Microsoft YaHei,Segoe UI' "
            f"font-size='{FONT}' fill='{t['text']}' text-anchor='middle'>{_esc(ln)}</text>")
    return "".join(parts)


def _head(x, y, dx, dy, color, size=8.0):
    """在 (x,y) 画一个指向 (dx,dy) 的实心箭头。

    不用 `<marker>`：`QSvgRenderer` 对 marker 支持不完整，实测箭头尖直接不画——
    线条看着像「连过去但没说方向」，流程图就失去了一半语义，所以手画三角形。
    """
    import math
    norm = math.hypot(dx, dy) or 1
    ux, uy = dx / norm, dy / norm
    px, py = -uy, ux
    bx, by = x - ux * size, y - uy * size
    ax, ay = bx + px * size * 0.52, by + py * size * 0.52
    cx, cy = bx - px * size * 0.52, by - py * size * 0.52
    return (f"<polygon points='{x:.1f},{y:.1f} {ax:.1f},{ay:.1f} {cx:.1f},{cy:.1f}' "
            f"fill='{color}'/>")


def _edge_svg(a, b, label, style, t, horizontal, right=None, bottom=None):
    stroke = t["sub"] if style == "plain" else t["primary"]
    dash = " stroke-dasharray='5 4'" if style == "dashed" else ""
    width = 2.2 if style == "bold" else 1.6
    arrow = style != "plain"
    parts = []

    if horizontal:
        forward = b["x"] >= a["x"] + a["w"] - 1
    else:
        forward = b["y"] >= a["y"] + a["h"] - 1

    if horizontal and forward:
        x1, y1 = a["x"] + a["w"], a["y"] + a["h"] / 2
        x2, y2 = b["x"], b["y"] + b["h"] / 2
        if abs(y2 - y1) < 1.5:
            d = f"M{x1:.1f},{y1:.1f} L{x2:.1f},{y2:.1f}"
        else:
            mid = (x1 + x2) / 2
            d = (f"M{x1:.1f},{y1:.1f} L{mid:.1f},{y1:.1f} "
                 f"L{mid:.1f},{y2:.1f} L{x2:.1f},{y2:.1f}")
        if arrow:
            parts.append(_head(x2, y2, 1, 0, stroke))
    elif not horizontal and forward:
        x1, y1 = a["x"] + a["w"] / 2, a["y"] + a["h"]
        x2, y2 = b["x"] + b["w"] / 2, b["y"]
        if abs(x2 - x1) < 1.5:
            d = f"M{x1:.1f},{y1:.1f} L{x2:.1f},{y2:.1f}"
        else:
            mid = (y1 + y2) / 2
            d = (f"M{x1:.1f},{y1:.1f} L{x1:.1f},{mid:.1f} "
                 f"L{x2:.1f},{mid:.1f} L{x2:.1f},{y2:.1f}")
        if arrow:
            parts.append(_head(x2, y2, 0, 1, stroke))
    elif horizontal:
        # 回边（往前面的步骤打回）：绕到下方通道，从底部回来
        x1, y1 = a["x"] + a["w"] / 2, a["y"] + a["h"]
        x2, y2 = b["x"] + b["w"] / 2, b["y"] + b["h"]
        lane = bottom or max(y1, y2) + 14
        d = (f"M{x1:.1f},{y1:.1f} L{x1:.1f},{lane:.1f} "
             f"L{x2:.1f},{lane:.1f} L{x2:.1f},{y2:.1f}")
        if arrow:
            parts.append(_head(x2, y2, 0, -1, stroke))
    else:
        x1, y1 = a["x"] + a["w"], a["y"] + a["h"] / 2
        x2, y2 = b["x"] + b["w"], b["y"] + b["h"] / 2
        lane = right or max(x1, x2) + 14
        d = (f"M{x1:.1f},{y1:.1f} L{lane:.1f},{y1:.1f} "
             f"L{lane:.1f},{y2:.1f} L{x2:.1f},{y2:.1f}")
        if arrow:
            parts.append(_head(x2, y2, -1, 0, stroke))

    out = (f"<path d='{d}' fill='none' stroke='{stroke}' stroke-width='{width}'{dash}/>")
    out += "".join(parts)
    if label:
        lx = (x1 + x2) / 2
        ly = (y1 + y2) / 2
        lw = _text_w(label, 11) + 12
        out += (f"<rect x='{lx - lw / 2:.1f}' y='{ly - 9:.1f}' width='{lw:.1f}' height='18' rx='4' "
                f"fill='{t['card']}' stroke='{t['border']}'/>"
                f"<text x='{lx:.1f}' y='{ly + 4:.1f}' font-family='Microsoft YaHei,Segoe UI' "
                f"font-size='11' fill='{t['sub']}' text-anchor='middle'>{_esc(label)}</text>")
    return out


def svg(code, tokens=None):
    """源码 -> (svg_text, 逻辑宽, 逻辑高)；不支持时返回 None。"""
    parsed = parse(code)
    if parsed is None:
        return None
    t = dict(tokens or theme.tokens())
    layout(parsed)
    w, h = parsed["size"]
    horizontal = parsed["direction"] == "LR"
    nodes = parsed["nodes"]
    body = []
    right, bottom = parsed.get("right"), parsed.get("bottom")
    for u, v, label, style in parsed["edges"]:
        if u in nodes and v in nodes:
            body.append(_edge_svg(nodes[u], nodes[v], label, style, t, horizontal,
                                  right=right, bottom=bottom))
    for nid in parsed["order"]:
        body.append(_shape_svg(nodes[nid], t))
    head = (
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{w}' height='{h}' "
        f"viewBox='0 0 {w} {h}'>"
    )
    return head + "".join(body) + "</svg>", w, h


def to_image(svg_text, scale=2):
    """SVG 文本 -> QImage（视图侧挂到 QTextDocument.ImageResource）。

    位图而非内联 SVG：QTextDocument 不支持内联 SVG，只能靠图片资源。
    2 倍渲染再按逻辑尺寸显示，避免高分屏下发虚。
    """
    from PyQt5.QtCore import QByteArray, Qt
    from PyQt5.QtGui import QImage, QPainter
    from PyQt5.QtSvg import QSvgRenderer

    r = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
    if not r.isValid():
        return None
    size = r.defaultSize()
    img = QImage(max(1, size.width() * scale), max(1, size.height() * scale),
                 QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    r.render(p)
    p.end()
    return img
