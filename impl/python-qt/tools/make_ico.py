"""从 Logo SVG 生成多尺寸 Windows 图标（PRD W5-R7：单一真源，不手绘、不用 PNG 近似）。

生成物 `app/assets/uTopilot.ico` 用于两处：
- 打包 exe 时 `PyInstaller --icon`，资源管理器 / 任务栏里显示我们的 Logo 而不是 Python 的；
- 运行时 `brand.icon()` 兜底（Qt 读 SVG 优先，ICO 只服务外部工具与系统外壳）。

源图用 `logo-tile.svg`（蓝底白犬方形图标）：小尺寸下比透明底犬形更清楚，
与界面里的透明犬形徽标是同一犬形路径的两种呈现。

用法（普通环境，直接写盘）：

    python tools\\make_ico.py

本机注意（写入进程加密）：Python 进程写出的文件，系统外壳与查看器读不到，
必须让 shell 落盘——

    python tools\\make_ico.py --stdout > app\\assets\\uTopilot.ico

帧格式：≤64px 用 32bpp BMP（带 alpha 与 AND mask，小尺寸缩放不糊），
128/256 用 PNG（Vista+ 支持，体积小）。全部来自 `app/assets/logo-tile.svg`。
"""
import argparse
import os
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QBuffer, QByteArray, QRectF, Qt          # noqa: E402
from PyQt5.QtGui import QImage, QPainter                         # noqa: E402
from PyQt5.QtSvg import QSvgRenderer                             # noqa: E402

SIZES = (16, 24, 32, 48, 64, 128, 256)
SVG = ROOT / "app" / "assets" / "logo-tile.svg"
OUT = ROOT / "app" / "assets" / "uTopilot.ico"


def render(size, svg=None):
    """把 SVG 渲染成 size×size 的 ARGB32 图（透明底，抗锯齿）。"""
    svg = Path(svg or SVG)
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    r = QSvgRenderer(str(svg))
    if not r.isValid():
        raise SystemExit(f"SVG 无法解析：{svg}")
    r.render(p, QRectF(0, 0, size, size))
    p.end()
    return img


def bmp_frame(img):
    """32bpp BMP 帧（BITMAPINFOHEADER + bottom-up BGRA + AND mask）。"""
    w, h = img.width(), img.height()
    img = img.convertToFormat(QImage.Format_ARGB32)
    rows = [bytes(img.constScanLine(y).asstring(w * 4)) for y in range(h - 1, -1, -1)]
    pixels = b"".join(rows)
    mask_stride = ((w + 31) // 32) * 4                 # AND mask 按 4 字节对齐
    mask = b"\x00" * (mask_stride * h)                 # 透明由 alpha 决定，掩码留空
    header = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0,
                         len(pixels) + len(mask), 0, 0, 0, 0)
    return header + pixels + mask


def png_frame(img):
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(ba)


def build_ico(frames):
    """按 ICO 目录结构拼装：6 字节头 + 每帧 16 字节目录项 + 帧数据。"""
    n = len(frames)
    offset = 6 + 16 * n
    entries = b""
    blobs = b""
    for size, data in frames:
        dim = 0 if size >= 256 else size                # 256 在目录项里记 0
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)
    return struct.pack("<HHH", 0, 1, n) + entries + blobs


def main():
    ap = argparse.ArgumentParser(description="从 logo.svg 生成多尺寸 ICO")
    ap.add_argument("--svg", default=str(SVG))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--stdout", action="store_true",
                    help="把 ICO 字节写到 stdout（本机加密系统下由 shell 重定向落盘）")
    args = ap.parse_args()

    frames = []
    for s in SIZES:
        img = render(s, args.svg)
        frames.append((s, png_frame(img) if s > 64 else bmp_frame(img)))
    data = build_ico(frames)

    if args.stdout:
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
        return 0
    Path(args.out).write_bytes(data)
    print(f"已生成 {args.out}（{len(SIZES)} 个尺寸，{len(data)} 字节）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
