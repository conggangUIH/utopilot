"""品牌标识渲染（PRD v3.18 / TH-16）。

Logo 唯一真源：`design/logo/uTopilot-logo.svg`（主标）、`uTopilot-logo-outline.svg`（白色线稿）；
运行时副本：`app/assets/logo.svg` / `logo-outline.svg`（部署时不带 design/ 目录也能工作）。

所有徽标（导航 / 标题栏 / 快速条）、悬浮球、托盘与任务栏图标都必须从这里取图：
- 不得再用「渐变方块 + 文字 U」近似；
- 不得用 PNG（本机加密系统导致 PNG 不可读，Qt 可直接解码 SVG）。
"""
from pathlib import Path

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QIcon, QPainter, QPixmap
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import QApplication, QLabel

ASSETS = Path(__file__).resolve().parent / "assets"
LOGO = ASSETS / "logo.svg"
LOGO_OUTLINE = ASSETS / "logo-outline.svg"

# 悬浮球取样区（512 画布坐标）：完整内容包围盒（方底 32~480、尾巴到 ~509）
# 四周再留 10~24 呼吸边距的方形窗口。悬浮球直接铺这一块，
# 即得「圆角方底 + 尾巴 + U + 红点」的完整品牌剪影。
BALL_BOX = QRectF(10.0, 8.0, 502.0, 502.0)

# 交给系统按 DPI 取用的尺寸集（PRD W5-R1）
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)

_cache = {}


def _dpr(dpr=None):
    if dpr is not None:
        return float(dpr)
    scr = QApplication.primaryScreen()
    return float(scr.devicePixelRatio()) if scr else 1.0


def _render(path, size, dpr=1.0, box=None):
    """把 SVG 渲染成 size 逻辑像素的 QPixmap（内部按 dpr 放大，避免高 DPI 发糊）。"""
    px = max(1, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    if not Path(path).exists():          # 资源缺失时给透明图，不抛异常打断启动
        pm.setDevicePixelRatio(dpr)
        return pm
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    r = QSvgRenderer(str(path))
    if box is not None:
        r.setViewBox(box)                # 只渲染指定区域（裁出 U 主体）
    r.render(p, QRectF(0, 0, px, px))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def pixmap(size, outline=False, dpr=None):
    """整枚 Logo（气泡 + U + 红点）。outline=True 取白色线稿版（深色界面用）。"""
    d = _dpr(dpr)
    key = (int(size), bool(outline), round(d, 2), "full")
    if key not in _cache:
        _cache[key] = _render(LOGO_OUTLINE if outline else LOGO, size, d)
    return _cache[key]


def ball_pixmap(size, dpr=None):
    """悬浮球用：整枚 Logo 气泡剪影（含尾巴），按内容包围盒铺满方形。"""
    d = _dpr(dpr)
    key = (int(size), round(d, 2), "ball")
    if key not in _cache:
        _cache[key] = _render(LOGO, size, d, box=BALL_BOX)
    return _cache[key]


def icon():
    """托盘 / 任务栏 / 窗口图标：同一 SVG 的多尺寸集合。

    打包漏带 `--add-data` 时 SVG 会找不到（`_render` 只给透明图，不报错），
    此时退到同源派生的 `uTopilot.ico`（W5-R7）—— 图标变空是那种「装完了才发现」
    的静默失败，多一层兜底比事后排查便宜。
    """
    if not LOGO.exists():
        ico = ASSETS / "uTopilot.ico"
        if ico.exists():
            return QIcon(str(ico))
    ic = QIcon()
    for s in ICON_SIZES:
        ic.addPixmap(_render(LOGO, s, 1.0))
    return ic


def badge(size, parent=None, object_name="LogoBadge"):
    """带 Logo 的 QLabel，替代原来的「渐变方块 + 文字 U」。"""
    lb = QLabel(parent)
    lb.setObjectName(object_name)
    lb.setFixedSize(size, size)
    lb.setAlignment(Qt.AlignCenter)
    lb.setPixmap(pixmap(size))
    return lb
