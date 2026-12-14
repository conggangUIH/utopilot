"""品牌标识渲染（PRD v3.18 / TH-16、v3.60 / TH-27）。

Logo 唯一真源：`design/logo/uTopilot-logo.svg`（蓝底白犬方形主标）、`uTopilot-logo-outline.svg`
（白色犬形，深色界面 / 水印用）与 `uTopilot-logo-tile.svg`（与主标同源的方形图标）；
运行时副本：`app/assets/logo.svg` / `logo-outline.svg` / `logo-tile.svg`，并由 `tools/build_rc.py`
编译进 `app/rc_assets.py`（Qt 资源系统，`:/assets/logo.svg`）。

所有徽标（导航 / 标题栏 / 快速条）、悬浮球、托盘与任务栏图标都必须从这里取图：
- 不得再用「渐变方块 + 文字 U」近似；
- 不得用 PNG（本机加密系统导致 PNG 不可读，Qt 可直接解码 SVG）；
- **取图先走 qrc，磁盘文件只作开发期兜底**（TH-27）：本机装了按写入进程生效的
  透明加密系统，PyInstaller 复制出去的 `.svg` 落盘即密文，只有 Python 进程自己能解，
  打包后的 exe 读到乱码 → `QSvgRenderer.isValid()` 为 False → 图标全透明。
  表现是「装完图标全空」：任务栏白块、托盘没图、悬浮球整颗消失。qrc 编进 pyc，
  不经过文件系统，这条链路上没有加密系统的事。
"""
from pathlib import Path

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import QApplication, QLabel

from . import rc_assets  # noqa: F401  注册 :/assets/*（TH-27），必须早于任何取图

ASSETS = Path(__file__).resolve().parent / "assets"
LOGO = ASSETS / "logo.svg"
LOGO_OUTLINE = ASSETS / "logo-outline.svg"
LOGO_TILE = ASSETS / "logo-tile.svg"

# 交给系统按 DPI 取用的尺寸集（PRD W5-R1）
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)

_cache = {}


def _dpr(dpr=None):
    if dpr is not None:
        return float(dpr)
    scr = QApplication.primaryScreen()
    return float(scr.devicePixelRatio()) if scr else 1.0


def qrc(path):
    """磁盘文件名 → 同名 qrc 路径（`:/assets/<name>`）。"""
    return f":/assets/{Path(path).name}"


def renderer(path):
    """取 SVG 渲染器：qrc 优先，磁盘文件兜底，两边都坏时返回空渲染器（不抛）。"""
    r = QSvgRenderer(qrc(path))
    if r.isValid():
        return r
    if Path(path).exists():          # 开发期改了 SVG 还没跑 build_rc 时仍能看见效果
        r2 = QSvgRenderer(str(path))
        if r2.isValid():
            return r2
    return QSvgRenderer()            # 调用方按 isValid() 决定退回透明图


def _render(path, size, dpr=1.0):
    """把 SVG 渲染成 size 逻辑像素的 QPixmap（内部按 dpr 放大，避免高 DPI 发糊）。"""
    px = max(1, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    r = renderer(path)
    if not r.isValid():              # 资源缺失时给透明图，不抛异常打断启动
        pm.setDevicePixelRatio(dpr)
        return pm
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    r.render(p, QRectF(0, 0, px, px))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def pixmap(size, outline=False, dpr=None):
    """整枚 Logo（蓝底白犬方形）。outline=True 取白色犬形（深色界面 / 水印用）。"""
    d = _dpr(dpr)
    key = (int(size), bool(outline), round(d, 2), "full")
    if key not in _cache:
        _cache[key] = _render(LOGO_OUTLINE if outline else LOGO, size, d)
    return _cache[key]


def ball_pixmap(size, dpr=None):
    """悬浮球用：蓝底圆形 + 白色犬形 + 2px 白边（方形主标裁成球形）。

    方形 tile 直接铺进 60px 方窗会是「蓝方块」，所以这里做圆形裁切：
    先铺满品牌蓝的圆，再把主标缩进 10% 画进圆内——犬形四角不会碰到圆边，
    窗口四角保持透明，叠在桌面上就是一颗球。最外圈再压 2px 白描边（按 dpr
    换算成物理像素），深色桌面上也能看清球体边界。
    """
    d = _dpr(dpr)
    key = (int(size), round(d, 2), "ball")
    if key in _cache:
        return _cache[key]
    px = max(1, int(round(size * d)))
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    r = renderer(LOGO)
    if not r.isValid():
        pm.setDevicePixelRatio(d)
        _cache[key] = pm
        return pm
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    circle = QPainterPath()
    circle.addEllipse(QRectF(0, 0, px, px))
    p.setClipPath(circle)
    p.fillRect(QRectF(0, 0, px, px), QColor("#4D6BFE"))
    inset = px * 0.10
    r.render(p, QRectF(inset, inset, px - 2 * inset, px - 2 * inset))
    pen_w = max(1.0, 2.0 * d)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor("#FFFFFF"), pen_w))
    p.drawEllipse(QRectF(pen_w / 2, pen_w / 2, px - pen_w, px - pen_w))
    p.end()
    pm.setDevicePixelRatio(d)
    _cache[key] = pm
    return pm


def _blank(pm):
    img = pm.toImage()
    if img.isNull():
        return True
    for y in range(0, img.height(), max(1, img.height() // 8)):
        for x in range(0, img.width(), max(1, img.width() // 8)):
            if img.pixelColor(x, y).alpha() > 8:
                return False
    return True


def icon():
    """托盘 / 任务栏 / 窗口图标：方形蓝底白犬的多尺寸集合（16px 也认得出）。

    qrc 正常时这一步就够；万一 qrc 也没编进去（构建漏跑 build_rc），
    退到同源派生的 `uTopilot.ico` —— 图标变空是那种「装完了才发现」的静默失败，
    多一层兜底比事后排查便宜。两层都空也不抛，只返回空图标。
    """
    ic = QIcon()
    for s in ICON_SIZES:
        ic.addPixmap(_render(LOGO_TILE, s, 1.0))
    if _blank(ic.pixmap(32, 32)):
        ico = ASSETS / "uTopilot.ico"
        if ico.exists():
            return QIcon(str(ico))
    return ic


def badge(size, parent=None, object_name="LogoBadge"):
    """带犬形 Logo 的 QLabel，替代原来的「渐变方块 + 文字 U」。"""
    lb = QLabel(parent)
    lb.setObjectName(object_name)
    lb.setFixedSize(size, size)
    lb.setAlignment(Qt.AlignCenter)
    lb.setPixmap(pixmap(size))
    return lb
