"""备忘录数据模型与 checklist 导入导出（PRD MM-3 / MM-6）。"""
import re
from datetime import datetime
from pathlib import Path

from ... import media
from ...core.storage import new_id, now_ms

DEFAULT_TITLE = "未命名备忘"
_CHECK = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s*(.*)$")
_STAR = re.compile(r"^[⭐★]\s*")


def _ms(v, fallback=None):
    try:
        n = int(v)
        return n if n > 0 else (fallback if fallback is not None else now_ms())
    except (TypeError, ValueError):
        return fallback if fallback is not None else now_ms()


def normalize(raw):
    raw = raw if isinstance(raw, dict) else {}
    prio = str(raw.get("priority") or "normal").lower()
    return {
        "id": str(raw.get("id") or new_id()),
        "title": str(raw.get("title") or "").strip(),
        "body": str(raw.get("body") or ""),
        "done": bool(raw.get("done", False)),
        "priority": "high" if prio == "high" else "normal",
        "created_at": _ms(raw.get("created_at")),
        "updated_at": _ms(raw.get("updated_at")),
    }


def make_memo(title="", body="", done=False, priority="normal"):
    ts = now_ms()
    return {
        "id": new_id(), "title": (title or "").strip(), "body": body or "",
        "done": bool(done), "priority": "high" if priority == "high" else "normal",
        "created_at": ts, "updated_at": ts,
    }


def display_title(memo):
    t = (memo.get("title") or "").strip()
    if t:
        return t
    body = media.strip_images(memo.get("body") or "")
    first = body.splitlines()[0].strip() if body else ""
    return first.lstrip("# ").strip()[:60] or DEFAULT_TITLE


def plain_preview(body, limit=48):
    s = re.sub(r"[*_`>#\[\]()!|-]", "", media.strip_images(body or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def sub_line(memo):
    """副行：重要标记 + 更新时间（正文摘要改由行 tooltip 呈现，避免行高被撑爆）。"""
    dt = datetime.fromtimestamp(memo.get("updated_at", 0) / 1000)
    bits = []
    if memo.get("priority") == "high":
        bits.append("⭐ 重要")
    bits.append(f"{dt:%m-%d %H:%M}")
    return " · ".join(bits)


def to_checklist(memos):
    """导出为 checklist Markdown（MM-6）。"""
    head = f"# 备忘录 · {datetime.now():%Y-%m-%d}"
    lines = [head, ""]
    for m in memos:
        mark = "x" if m.get("done") else " "
        star = "⭐ " if m.get("priority") == "high" else ""
        lines.append(f"- [{mark}] {star}{display_title(m)}")
        for ln in (m.get("body") or "").splitlines():
            if ln.strip():
                lines.append("    " + ln.rstrip())
    return "\n".join(lines).rstrip() + "\n"


def from_checklist(text, filename=""):
    """解析 checklist；没有 checklist 行时整篇作为一条导入（MM-6）。"""
    text = (text or "").replace("\r\n", "\n")
    memos, cur = [], None
    for line in text.splitlines():
        m = _CHECK.match(line)
        if m:
            done = m.group(1).lower() == "x"
            title = _STAR.sub("", m.group(2).strip())
            cur = make_memo(title=title, done=done,
                            priority="high" if line.count("⭐") or line.count("★") else "normal")
            memos.append(cur)
            continue
        if cur is None:
            continue
        if line.strip():
            cur["body"] = (cur["body"] + line.strip() + "\n")
    for m in memos:
        m["body"] = m["body"].strip()
    if not memos:
        body = text.strip()
        if body:
            first = body.splitlines()[0].strip().lstrip("# ").strip()[:60]
            memos = [make_memo(title=first, body=body)]
    return memos


def safe_filename(name, fallback="备忘录"):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (name or "").strip()) or fallback
    return s.strip(". ")[:60] or fallback


class MemoRepo:
    def __init__(self, ctx):
        self.doc = ctx.doc("memos", [])
        self._items = None

    # ---------- 读 ----------
    def all(self):
        if self._items is None:
            raw = self.doc.load()
            self._items = [normalize(x) for x in raw if isinstance(x, dict)] \
                if isinstance(raw, list) else []
        return self._items

    def get(self, mid):
        return next((m for m in self.all() if m["id"] == mid), None)

    def ordered(self):
        """未完成优先、重要优先、最近更新优先（MM-2）。"""
        return sorted(self.all(), key=lambda m: (bool(m.get("done")),
                                                 m.get("priority") != "high",
                                                 -m.get("updated_at", 0)))

    def open_count(self):
        return sum(1 for m in self.all() if not m.get("done"))

    # ---------- 写 ----------
    def save(self):
        self.doc.save(self.all())

    def create(self, title="", body="", priority="normal"):
        memo = make_memo(title, body, priority=priority)
        self.all().insert(0, memo)
        self.save()
        return memo

    def append_many(self, memos):
        self.all().extend(memos)
        self.save()
        return len(memos)

    def update(self, mid, **patch):
        m = self.get(mid)
        if m is None:
            return None
        for k in ("title", "body", "done", "priority"):
            if k in patch:
                m[k] = patch[k]
        m["updated_at"] = now_ms()
        self.save()
        return m

    def delete(self, mid):
        items = self.all()
        keep = [m for m in items if m["id"] != mid]
        if len(keep) == len(items):
            return False
        self._items = keep
        self.save()
        return True

    def corrupt_backup(self):
        err = getattr(self.doc, "last_error", "")
        return self.doc.path.with_name(self.doc.path.name + ".corrupt") if err else None
