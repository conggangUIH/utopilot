"""图片资产：截图与本地图片落成文件，Markdown 里只留相对路径引用（RD-11 / RD-12）。

为什么不 base64 内联：一张 1080p 截图 base64 后近 1MB，塞进 `QPlainTextEdit`
会让每次击键都重排整段文本（NS-11 的击键即同步直接卡死），而且笔记 JSON
会跟着膨胀到几十兆。落成文件还有个副作用是好的——按内容哈希命名，
同一张图粘两次只存一份，导出时也不会重名。

目录约定：`<数据目录>/media/img-<sha1前12位>.<ext>`，正文里写 `media/名字`
（相对数据目录），因此整个数据目录可以整体搬走而不失效。
"""
import hashlib
import re
import shutil
import time
from pathlib import Path

IMG_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}
REL_PREFIX = "media/"
MAX_EDGE = 1920                 # 超过这个边长先等比缩小再落盘（4K 截图单张能到 20MB）
BIG_FILE = 4 * 1024 * 1024      # 本地文件大于 4MB 才解码重压，小图原样保留

# `![说明](路径 "可选标题")`。路径里可能有空格（Windows 用户名），所以不用 \S+，
# 到右括号为止；行内编码的括号会截断，这种写法本来就少见。
IMG_RE = re.compile(r"!\[([^\]\n]*)\]\(([^)\n]*)\)")
_REMOTE = ("http://", "https://", "data:", "qrc:", "mdflow:", "mdimg:")


def split_target(raw: str) -> str:
    """`media/a.png "标题"` / `<media/a b.png>` → 纯路径。"""
    s = (raw or "").strip()
    if s.startswith("<") and ">" in s:
        return s[1:s.index(">")].strip()
    m = re.match(r'^(.*?)\s+["\'].*["\']$', s)
    return (m.group(1) if m else s).strip()


def strip_images(text: str) -> str:
    """抹掉图片语法（列表副行 / 预览摘要用，避免露出 `media/img-…png`）。"""
    return IMG_RE.sub(" ", text or "")


def root_of(data_dir) -> Path:
    """应用的图片目录（不存在则创建）。"""
    p = Path(data_dir) / "media"
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------- 落盘
def _load(path):
    from PyQt5.QtGui import QImage
    img = QImage(str(path))
    return None if img.isNull() else img


def _shrink(img):
    from PyQt5.QtCore import Qt
    if max(img.width(), img.height()) <= MAX_EDGE:
        return img
    return img.scaled(MAX_EDGE, MAX_EDGE, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def _encode(img) -> bytes:
    from PyQt5.QtCore import QBuffer, QByteArray
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.WriteOnly)
    ok = img.save(buf, "PNG")
    buf.close()
    if not ok:
        raise OSError("图片编码失败")
    return bytes(ba)


def save(payload, data_dir) -> str:
    """把剪贴板图片（QImage/QPixmap）或本地文件收进 `<data_dir>/media`，返回 `media/<名字>`。

    内容哈希命名：重复插入同一张图不会产生第二个文件。读不出像素的文件
    直接抛 `ValueError`，让页面提示「不是可读取的图片」，而不是存进去再画个空框。
    """
    root = root_of(data_dir)
    ext = ".png"
    if isinstance(payload, (str, Path)):
        src = Path(payload)
        if not src.is_file():
            raise ValueError(f"文件不存在：{src}")
        ext = src.suffix.lower() if src.suffix.lower() in IMG_EXTS else ".png"
        data = src.read_bytes()
        if not data:
            raise ValueError("文件是空的")
        if len(data) > BIG_FILE:
            img = _load(src)
            if img is None:
                raise ValueError("不是可读取的图片文件")
            data, ext = _encode(_shrink(img)), ".png"
        else:
            from PyQt5.QtGui import QImageReader
            if not QImageReader(str(src)).canRead():
                raise ValueError("不是可读取的图片文件")
    else:
        img = payload.toImage() if hasattr(payload, "toImage") else payload
        if img is None or img.isNull():
            raise ValueError("剪贴板里没有图片")
        data, ext = _encode(_shrink(img)), ".png"

    name = f"img-{hashlib.sha1(data).hexdigest()[:12]}{ext}"
    dest = root / name
    if not dest.is_file() or dest.stat().st_size != len(data):
        from .core.storage import atomic_write_bytes
        atomic_write_bytes(dest, data)
    return f"{REL_PREFIX}{name}"


# ---------------------------------------------------------------- 解析
def local_path(src: str, bases):
    """把正文里的图片地址解析成本地文件；外链 / 找不到 → None。"""
    s = split_target(src)
    if not s or s.lower().startswith(_REMOTE):
        return None
    p = Path(s)
    if p.is_absolute():
        return p if p.is_file() else None
    for base in bases:
        if not base:
            continue
        cand = Path(base) / s
        if cand.is_file():
            return cand
    return None


def referenced(texts, prefix=REL_PREFIX):
    """正文集合里引用到的 `media/` 文件名（清理孤儿用）。"""
    out = set()
    for text in texts:
        for m in IMG_RE.finditer(text or ""):
            src = split_target(m.group(2)).replace("\\", "/")
            while src.startswith("./"):
                src = src[2:]
            if src.startswith(prefix):
                out.add(src[len(prefix):])
    return out


def sweep(data_dir, texts, min_age=600):
    """删除没人引用的图片，返回删除数量。

    `min_age` 秒内的新文件一律保留：用户刚粘进来、正文还没落盘（800ms 防抖）
    或落在别处的条目里，这时候扫掉就是把图删了。
    """
    root = Path(data_dir) / REL_PREFIX.rstrip("/")
    if not root.is_dir():
        return 0
    keep = referenced(texts)
    now, removed = time.time(), 0
    for f in root.iterdir():
        if not f.is_file() or f.suffix.lower() not in IMG_EXTS or f.name in keep:
            continue
        try:
            if now - f.stat().st_mtime < min_age:
                continue
            f.unlink()
            removed += 1
        except OSError:
            continue
    return removed


# ---------------------------------------------------------------- 导入 / 导出
def export_assets(md, target, data_dir):
    """导出：把引用的图片复制到 `<目标名>.assets/` 并把链接改过去。

    不复制的话导出的 .md 里全是 `media/…`，一离开应用的目录就是一堆
    打不开的相对路径——导出看起来成功了，出去却是坏文件。
    """
    if not md:
        return md
    target = Path(target)
    folder = f"{target.stem}.assets"
    assets = target.parent / folder

    def repl(m):
        alt, src = m.group(1), split_target(m.group(2))
        p = local_path(src, [data_dir])
        if p is None:
            return m.group(0)
        dest = assets / p.name
        try:
            if not dest.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, dest)
        except OSError:
            return m.group(0)
        return f"![{alt}]({folder}/{p.name})"

    return IMG_RE.sub(repl, md)


def absorb(md, base_dir, data_dir):
    """导入：把正文引用的、真实存在的本地图片收进 `media/` 并改链接。

    与 `export_assets` 对称——导出时图片被搬到 `<笔记名>.assets/`，再导入回来
    仍然指向图片本身，而不是指向已经不在原处的路径。
    """
    if not md:
        return md
    base = Path(base_dir) if base_dir else None

    def repl(m):
        alt, src = m.group(1), split_target(m.group(2))
        if not src or src.lower().startswith(_REMOTE):
            return m.group(0)
        p = Path(src) if Path(src).is_absolute() else (base / src if base else None)
        if p is None or not p.is_file():
            return m.group(0)
        try:
            rel = save(p, data_dir)
        except (OSError, ValueError):
            return m.group(0)
        return f"![{alt}]({rel})"

    return IMG_RE.sub(repl, md)
