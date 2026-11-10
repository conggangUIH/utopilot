"""冻结环境自检：打包后的 exe 到底能不能取到图标（PRD TH-27 的排查工具）。

`tests/check_apps.py` 跑在源码环境，能证明「资源已经编进 qrc」，但证明不了
「打包后的 exe 也取得到」——v3.60 踩的正是这个缝：源码里图标好得很，装完却是
一块空白。这个脚本就是那道缝的显微镜：它自己和主程序一样被 PyInstaller 冻结，
逐项打印「磁盘文件存在吗 / QSvgRenderer 认不认 / QIcon 每个尺寸有多少不透明像素」。

用法（半小时才有一次，命令长一点没关系）：

    .venv\\Scripts\\pyinstaller.exe --noconfirm --clean --onedir --console ^
        --name probe_frozen --paths . ^
        --add-data "app/assets;app/assets" ^
        --hidden-import app.brand --hidden-import app.rc_assets ^
        --distpath %TEMP%\\probe --workpath %TEMP%\\probe-build ^
        --specpath %TEMP%\\probe-spec tools\\probe_frozen.py

    %TEMP%\\probe\\probe_frozen\\probe_frozen.exe

判读：
- `svg valid: False` 是**预期**的——磁盘上的 `.svg` 在构建机上是密文；
- 只要 `size 32x32 … opaque=` 不是 0，图标就是好的；
- `qss ...: opaque=` 全为 0 说明 QSS 位图没进包（跑 tools/make_qss_icons.py + build_rc.py）。
"""
import sys

from PyQt5.QtWidgets import QApplication

app = QApplication(sys.argv)

from app import brand, theme                       # noqa: E402

print("frozen:", getattr(sys, "frozen", False))
print("MEIPASS:", getattr(sys, "_MEIPASS", None))
print("ASSETS:", brand.ASSETS, "exists:", brand.ASSETS.exists())
print("LOGO:", brand.LOGO, "exists:", brand.LOGO.exists())
print("ICO:", (brand.ASSETS / "uTopilot.ico").exists())

from PyQt5.QtSvg import QSvgRenderer               # noqa: E402

r = QSvgRenderer(str(brand.LOGO))
print("磁盘 svg 直读 valid:", r.isValid(), "（构建机上是密文，False 属预期）")

ic = brand.icon()
print("icon null:", ic.isNull(), "sizes:", [s.width() for s in ic.availableSizes()])
for s in ic.availableSizes():
    pm = ic.pixmap(s)
    img = pm.toImage()
    nz = sum(1 for y in range(img.height()) for x in range(img.width())
             if img.pixelColor(x, y).alpha() > 0)
    flag = "" if nz else "   ← 空的，图标会在任务栏显示成空白"
    print(f"  {s.width():>3}x{s.height():<3} nonTransparent={nz}{flag}")

ball = brand.ball_pixmap(60).toImage()
bz = sum(1 for y in range(ball.height()) for x in range(ball.width())
         if ball.pixelColor(x, y).alpha() > 0)
print("悬浮球 60px nonTransparent:", bz, "" if bz else "  ← 空，球会整颗不见")

from PyQt5.QtGui import QPixmap                     # noqa: E402

for name in ("check", "chevron-down-light", "chevron-up-light"):
    pm = QPixmap(f":/assets/qss/{name}.png")
    nz = 0
    if not pm.isNull():
        img = pm.toImage()
        nz = sum(1 for y in range(img.height()) for x in range(img.width())
                 if img.pixelColor(x, y).alpha() > 0)
    print(f"qss {name}: null={pm.isNull()} {pm.width()}x{pm.height()} opaque={nz}")

qss = theme.stylesheet("light")
print("QSS 生成正常:", "$" not in qss, "| url() 数量:", qss.count("url("))
