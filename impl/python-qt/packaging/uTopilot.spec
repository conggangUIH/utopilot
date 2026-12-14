# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（PRD §15.1 / PK-1~PK-3、PK-7）。

为什么是 spec 而不是一串命令行参数：图标、版本资源、随包资源、动态导入的应用模块
这四件事都要写在同一个地方，写成命令行既漏得掉也 review 不出来（漏 `--add-data`
的表现是「图标静默变空」，不漏一眼看不出来）。

产物：`dist/uih.topilot/uih.topilot.exe`（onedir + 无控制台）。
- **文件名只有一个真源**：`app/config.py::APP_NAME`（PK-10，`uih.` 前缀）。
  这里 import 它而不是再写一遍字符串 —— 改了 config 却忘了改 spec，产物名会
  悄悄错回去，而自检也只能事后发现。
- `icon` / `version` 决定**资源管理器与任务栏看到的图标、属性页里的版本号**（PK-2 / PK-3）；
- `datas` 决定运行期 `brand.icon()` 与 `registry` 能不能找到 SVG 与 manifest（PK-7）；
- `hiddenimports` 决定 `app.apps.<id>` 这些**动态导入**的应用会不会缺模块（PK-7）。
"""
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

# SPECPATH 指向本文件所在目录（packaging/），工程根是它的上一级。
ROOT = Path(SPECPATH).resolve().parent          # impl/python-qt
APP = ROOT / "app"

sys.path.insert(0, str(ROOT))
from app.config import APP_NAME  # noqa: E402  可执行文件名（uih.topilot）

ENTRY = str(ROOT / "main.py")
ICON = str(APP / "assets" / "uTopilot.ico")
VERSION_FILE = str(Path(SPECPATH).resolve() / "version_info.txt")

# ---- 随包资源（PK-7）----
# assets：logo.svg / logo-outline.svg / logo-tile.svg（界面徽标 / 深色 / 托盘任务栏）与 uTopilot.ico（兜底）。
# apps：*每应用只带 manifest.json* —— 代码走 collect_submodules 进 PYZ，
#       把 .py 当数据再带一份只会让包里有两份事实来源。
datas = [(str(APP / "assets"), "app/assets")]
for manifest in sorted((APP / "apps").glob("*/manifest.json")):
    datas.append((str(manifest), f"app/apps/{manifest.parent.name}"))

# ---- 动态导入的应用（PK-7）----
# registry 用 importlib.import_module("app.apps.<id>.plugin") 懒加载，
# 静态分析看不到这些模块，必须显式收进来。
hiddenimports = collect_submodules("app")

# 明确排除：没用到，白白撑体积（PK-8 的 120MB 上限）
excludes = [
    "tkinter", "unittest", "pydoc", "doctest", "pytest",
    "PyQt5.QtWebEngineWidgets", "PyQt5.QtWebEngineCore", "PyQt5.QtWebEngineQuick",
    "PyQt5.QtQuick", "PyQt5.QtQml", "PyQt5.QtMultimedia", "PyQt5.QtBluetooth",
    "PyQt5.QtDesigner", "PyQt5.QtHelp", "PyQt5.QtTest",
    "PyQt5.QtXmlPatterns", "PyQt5.QtLocation", "PyQt5.QtPositioning",
    "PyQt5.QtSerialPort", "PyQt5.QtSql", "PyQt5.QtWebChannel", "PyQt5.QtWebSockets",
]

a = Analysis(
    [ENTRY],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

# ---- 再砍一刀：Qt 的 QML / 软件 OpenGL 全家桶（PK-8）----
# 这是纯 Widgets 应用，从不 import QtQuick，也不走 OpenGL 渲染，但 PyQt5 的 hook 会把
# Qt5Quick / Qt5Qml / opengl32sw / d3dcompiler 一并收进来（约 35MB）。删掉不影响任何界面，
# 删错的表现是「exe 双击没反应」，所以构建后必须真启动一次验证。
SKIP_DLLS = (
    "qt5quick", "qt5qml", "qt5qmlmodels", "qt5quickwidgets", "qt5quickparticles",
    "libglesv2", "libegl", "d3dcompiler_47", "opengl32sw",
)
a.binaries = [b for b in a.binaries
              if not any(k in os.path.basename(b[0]).lower() for k in SKIP_DLLS)]

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,               # uih.topilot → uih.topilot.exe（PK-10）
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                    # UPX 压缩过的 exe 更容易被杀软误报，不值得
    console=False,                # 无控制台黑框（PK-1）
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON,
    version=VERSION_FILE if os.path.exists(VERSION_FILE) else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,               # 产物目录 dist/uih.topilot/（PK-10）
)
