"""通用文本工具（不依赖 UI / 应用）。

`derive_title` 被统一输入（`core/dispatch.py`）与笔记 / 备忘页面共用：
标题只是列表标签，从原文首行抽取、去 Markdown 前导符、压成单行，**不改写正文**。
"""
import re

_MD_LEAD_RE = re.compile(
    r"^(?:(?:#{1,6}|>)\s+|[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+|\[[ xX]\]\s+)")


def derive_title(text: str, limit: int = 40) -> str:
    """从原文首行抽标题：去 Markdown 前导符、压成单行、截断，不改写内容。"""
    for line in str(text or "").splitlines():
        s = _MD_LEAD_RE.sub("", line.strip()).strip()
        if s:
            return " ".join(s.split())[:limit]
    return ""
