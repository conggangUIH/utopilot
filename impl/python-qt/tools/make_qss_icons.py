"""把 QSS 用到的矢量图标预渲染成 PNG（PRD v3.60 / TH-27）。

为什么 QSS 不能直接吃 SVG —— 两条路都是坑，实测过的：

1. **走文件路径**（`url(app/assets/chevron-down.svg)`）：本机装了按写入进程生效的
   透明加密系统，PyInstaller 复制出去的 `.svg` 落盘即密文，只有 Python 进程自己能解。
   打包后的 exe 读到乱码，QSS 静默加载失败 → 下拉箭头、勾选中对勾全部消失，
   而且不报错，只能靠眼睛发现。
2. **走 qrc**（`url(:/assets/chevron-down.svg)`）：PyQt5 的 `qsvg` 图像格式插件在
   Qt resource engine 上会**硬崩**（`QPixmap(":/assets/x.svg")` → 进程直接退出，
   退出码 127，没有任何 traceback）。所以 qrc + SVG + QPixmap 这条路必须避开。

PNG 两端都安全：解码由 QtGui 内建插件（`qpng`）负责，qrc 里的 PNG 是二进制资源，
编译进 pyc，不经过文件系统，加密系统管不到。

用法（输出走 stdout，由 shell 落盘 —— Python 直接写盘的文件本机读不了）：

    python tools\\make_qss_icons.py check-white 24 > app\\assets\\qss\\check.png

或一次生成全部：

    python tools\\make_qss_icons.py --all          # 内部用 subprocess 逐个重定向
"""
import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ASSETS = ROOT / "app" / "assets"
OUT_DIR = ASSETS / "qss"

# QSS 里引用的图标：源 SVG → 输出名（后缀由 QSS 按主题挑）
ICONS = {
    "check-white": "check",
    "chevron-down-light": "chevron-down-light",
    "chevron-up-light": "chevron-up-light",
    "chevron-down-dark": "chevron-down-dark",
    "chevron-up-dark": "chevron-up-dark",
}


def render_png(svg_name, size):
    """把一张 SVG 渲染成 size×size 的 PNG 字节（透明底、抗锯齿）。"""
    from PyQt5.QtCore import QBuffer, QByteArray, QRectF, Qt
    from PyQt5.QtGui import QImage, QPainter
    from PyQt5.QtSvg import QSvgRenderer
    from PyQt5.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])      # noqa: F841
    svg = ASSETS / f"{svg_name}.svg"
    r = QSvgRenderer(str(svg))
    if not r.isValid():
        raise SystemExit(f"SVG 打不开：{svg}")
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    r.render(p, QRectF(0, 0, size, size))
    p.end()
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(ba)


def main():
    ap = argparse.ArgumentParser(description="把 QSS 图标渲染为 PNG")
    ap.add_argument("svg", nargs="?", help="源 SVG 名（不含扩展名），如 check-white")
    ap.add_argument("--size", type=int, default=24, help="输出边长（默认 24，显示时由 QSS 缩小）")
    ap.add_argument("--all", action="store_true", help="生成全部，并直接写进 app/assets/qss/")
    args = ap.parse_args()

    if args.all:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        for svg, name in ICONS.items():
            out = OUT_DIR / f"{name}.png"
            # 关键：走 `>` 让 cmd.exe 持有写句柄。用 Python 的 open() 写盘会被
            # 本机透明加密系统按「写入进程」加密，落盘即密文，Qt / pyrcc 都读不了。
            cmd = f'"{sys.executable}" "{__file__}" {svg} --size {args.size} > "{out}"'
            p = subprocess.run(cmd, shell=True)
            if p.returncode != 0 or not out.exists() or out.stat().st_size == 0:
                raise SystemExit(f"生成失败：{out}")
            print(f"  {svg}.svg -> {out.relative_to(ROOT)}（{out.stat().st_size} 字节）")
        print("好了。接着跑：python tools\\build_rc.py")
        return 0

    if not args.svg:
        ap.error("要么给一个 SVG 名，要么加 --all")
    sys.stdout.buffer.write(render_png(args.svg, args.size))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
