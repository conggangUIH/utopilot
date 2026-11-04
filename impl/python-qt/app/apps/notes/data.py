"""笔记数据模型与 Markdown 导入导出（PRD NS-5 / NS-7 / NS-8）。"""
import json
import re
from datetime import datetime
from pathlib import Path

from ... import media
from ...core.storage import new_id, now_ms

DEFAULT_TITLE = "未命名笔记"
_TAG_SPLIT = re.compile(r"[,，;；]")


def _ms(v, fallback=None):
    try:
        n = int(v)
        return n if n > 0 else (fallback if fallback is not None else now_ms())
    except (TypeError, ValueError):
        return fallback if fallback is not None else now_ms()


def normalize(raw):
    """旧数据 / 导入数据 → 完整结构（DT-7：缺字段按默认值，不报错）。"""
    raw = raw if isinstance(raw, dict) else {}
    tags = raw.get("tags") or []
    if isinstance(tags, str):
        tags = [t for t in _TAG_SPLIT.split(tags)]
    return {
        "id": str(raw.get("id") or new_id()),
        "title": str(raw.get("title") or "").strip(),
        "body": str(raw.get("body") or ""),
        "tags": [str(t).strip() for t in tags if str(t).strip()],
        "created_at": _ms(raw.get("created_at")),
        "updated_at": _ms(raw.get("updated_at")),
        "pinned": bool(raw.get("pinned", False)),
    }


def heading_title(body):
    """正文首个一级标题（NS-5 的标题回退）。"""
    m = re.search(r"^#\s+(.+?)\s*$", body or "", re.M)
    return m.group(1).strip()[:60] if m else ""


def display_title(note):
    t = (note.get("title") or "").strip()
    return t or heading_title(note.get("body", "")) or DEFAULT_TITLE


def plain_preview(body, limit=60):
    """列表副行用：抹掉 Markdown 记号后截断。"""
    s = media.strip_images(body or "")          # 图片引用不参与副行摘要
    s = re.sub(r"```.*?```", " ", s, flags=re.S)
    s = re.sub(r"^#{1,6}\s*", "", s, flags=re.M)
    s = re.sub(r"[*_`>#\-\[\]()!|]", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def sub_line(note):
    """副行：更新时间 · 字数。

    刻意不放正文摘要：300px 列表里「时间 + 字数 + 摘要」必然换到 3 行，
    行高再准也会让列表变成大段文字墙；摘要改为 item tooltip 呈现。
    """
    dt = datetime.fromtimestamp(note.get("updated_at", 0) / 1000)
    n = len(note.get("body") or "")
    return f"{dt:%m-%d %H:%M} · {n} 字" if n else f"{dt:%m-%d %H:%M} · 空白笔记"


def make_note(title="", body="", tags=None):
    ts = now_ms()
    return {
        "id": new_id(), "title": (title or "").strip(), "body": body or "",
        "tags": list(tags or []), "created_at": ts, "updated_at": ts, "pinned": False,
    }


def _iso(ms):
    return datetime.fromtimestamp(_ms(ms) / 1000).strftime("%Y-%m-%dT%H:%M:%S")


def to_markdown(note, front_matter=True):
    """导出为 Markdown。

    `front_matter=False` 时只输出正文（设置项「导出带元信息」关掉的情况），
    适合直接贴到别处；带 front-matter 的版本可被本应用完整再导入。
    """
    body = (note.get("body") or "").rstrip() + "\n"
    if not front_matter:
        title = display_title(note).replace("\n", " ").strip()
        head = f"# {title}\n\n" if title and not body.lstrip().startswith("# ") else ""
        return head + body
    title = display_title(note).replace("\n", " ").strip()
    meta = [
        "---",
        f"title: {title}",
        f"created: {_iso(note.get('created_at'))}",
        f"updated: {_iso(note.get('updated_at'))}",
    ]
    tags = note.get("tags") or []
    if tags:
        meta.append("tags: " + ", ".join(tags))
    meta.append("---")
    return "\n".join(meta) + "\n\n" + body


def from_markdown(text, filename=""):
    """解析 Markdown（NS-7）：front-matter → 一级标题 → 文件名。"""
    text = (text or "").replace("\r\n", "\n")
    title, tags, body = "", [], text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            head = text[3:end].strip().splitlines()
            body = text[end + 4:].lstrip("\n")
            for line in head:
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                k, v = k.strip().lower(), v.strip()
                if k == "title":
                    title = v
                elif k == "tags":
                    tags = [x.strip() for x in _TAG_SPLIT.split(v) if x.strip()]
    if not title:
        title = heading_title(body)
    if not title and filename:
        title = Path(filename).stem
    note = make_note(title=title, body=body, tags=tags)
    return note


def from_json(text):
    """解析 JSON：数组 / {"notes": [...]} / 单个对象。"""
    data = json.loads(text)
    if isinstance(data, dict):
        data = data.get("notes") or [data]
    if not isinstance(data, list):
        raise ValueError("JSON 结构不支持（需要数组或 {\"notes\": [...]}）")
    return [normalize(x) for x in data if isinstance(x, dict)]


def safe_filename(name, fallback="笔记"):
    """去掉 Windows 非法字符，并避开保留名。"""
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (name or "").strip()) or fallback
    s = s.strip(". ")[:60] or fallback
    if s.upper() in {"CON", "PRN", "AUX", "NUL"} or re.fullmatch(r"(COM|LPT)\d", s.upper()):
        s += "_"
    return s


def unique_name(base, used):
    """同目录重名时追加 -2、-3（NS-8）。"""
    name = base
    i = 2
    while name.lower() in used:
        name = f"{base}-{i}"
        i += 1
    used.add(name.lower())
    return name


class NoteRepo:
    """笔记仓库：整表读-改-写，落盘走 `JsonDoc`（原子 + 损坏备份）。"""

    def __init__(self, ctx):
        self.doc = ctx.doc("notes", [])
        self._items = None

    # ---------- 读 ----------
    def all(self):
        if self._items is None:
            raw = self.doc.load()
            self._items = [normalize(x) for x in raw if isinstance(x, dict)] \
                if isinstance(raw, list) else []
        return self._items

    def get(self, nid):
        return next((n for n in self.all() if n["id"] == nid), None)

    def ordered(self):
        """置顶优先，其余按更新时间倒序。"""
        return sorted(self.all(), key=lambda n: (not n.get("pinned"), -n.get("updated_at", 0)))

    def index(self, nid):
        return next((i for i, n in enumerate(self.all()) if n["id"] == nid), -1)

    # ---------- 写 ----------
    def save(self):
        self.doc.save(self.all())

    def create(self, title="", body="", tags=None):
        note = make_note(title, body, tags)
        self.all().insert(0, note)
        self.save()
        return note

    def append_many(self, notes):
        self.all().extend(notes)
        self.save()
        return len(notes)

    def update(self, nid, **patch):
        n = self.get(nid)
        if n is None:
            return None
        for k in ("title", "body", "tags", "pinned"):
            if k in patch:
                n[k] = patch[k]
        n["updated_at"] = now_ms()
        self.save()
        return n

    def delete(self, nid):
        items = self.all()
        keep = [n for n in items if n["id"] != nid]
        if len(keep) == len(items):
            return False
        self._items = keep
        self.save()
        return True

    def corrupt_backup(self):
        """数据文件损坏时的备份路径（供状态栏提示）。"""
        err = getattr(self.doc, "last_error", "")
        return self.doc.path.with_name(self.doc.path.name + ".corrupt") if err else None
