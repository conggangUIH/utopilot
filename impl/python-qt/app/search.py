"""关键字检索共用规则（PRD §10.1 HS-10 ~ HS-19）。

会话记录与收藏夹共用同一套匹配与摘要逻辑，保证「同一个词两处结果一致」。
"""
import re

_CACHE_LIMIT = 24


def tokens(query):
    """空格分词，全部小写；空查询返回 []。"""
    return [t for t in re.split(r"\s+", (query or "").strip().lower()) if t]


def match_all(text, toks):
    """全部关键词命中才算命中（AND）；中文为子串匹配。"""
    if not toks:
        return True
    low = (text or "").lower()
    return all(t in low for t in toks)


def match_fields(fields, query):
    """多字段任一字段包含**全部**关键词即命中。

    返回 (命中, 首个命中字段)；用于「标题命中优先」的摘要选择。
    """
    toks = tokens(query)
    if not toks:
        return True, ""
    for f in fields:
        if f and match_all(f, toks):
            return True, f
    return False, ""


def snippet(text, query, width=40, lead=12):
    """截取命中位置附近的一段纯文本（默认 ≤40 字）。"""
    raw = re.sub(r"\s+", " ", (text or "")).strip()
    if not raw:
        return ""
    toks = tokens(query)
    pos = -1
    low = raw.lower()
    for t in toks:
        i = low.find(t)
        if i >= 0 and (pos < 0 or i < pos):
            pos = i
    if pos < 0:
        return raw[:width] + ("…" if len(raw) > width else "")
    start = max(0, pos - lead)
    piece = raw[start:start + width]
    if start > 0:
        piece = "…" + piece
    if start + width < len(raw):
        piece = piece + "…"
    return piece


def highlight(text, query, color="#4F6BFF"):
    """转义 + 关键词着色（列表项第二行用，QListWidget 走富文本不够稳，这里给 QLabel）。"""
    from html import escape

    out = escape(text or "")
    toks = sorted(tokens(query), key=len, reverse=True)
    for t in toks:
        if not t:
            continue
        out = re.sub(re.escape(escape(t)), lambda m: f"<b style='color:{color}'>{m.group(0)}</b>",
                     out, flags=re.I)
    return out


def session_text(s):
    """会话的可检索全文（标题 + 所有轮次问答）。"""
    parts = [s.get("title") or ""]
    for r in s.get("rounds") or []:
        parts.append(r.get("question") or "")
        parts.append(r.get("answer_md") or "")
    return "\n".join(parts)


def session_hit(s, query):
    """会话命中判定，返回摘要文本（标题优先，其次轮次内容）。"""
    toks = tokens(query)
    if not toks:
        return True, ""
    title = s.get("title") or ""
    if title and match_all(title, toks):
        return True, snippet(title, query)
    for r in s.get("rounds") or []:
        for field in (r.get("question"), r.get("answer_md")):
            if field and match_all(field, toks):
                return True, snippet(field, query)
    return False, ""


def favorite_hit(f, query, session_title="", folder_name=""):
    """收藏命中判定：内容 → 会话标题 → 收藏夹名。"""
    toks = tokens(query)
    if not toks:
        return True, ""
    for field in (f.get("note"), session_title, folder_name):
        if field and match_all(field, toks):
            return True, snippet(field, query)
    return False, ""
