"""重新生成 `app/rc_assets.py`（PRD v3.60 / TH-27）。

`app/assets/assets.qrc` 是资源清单，`pyrcc5` 把清单里的文件编译成 Python 模块
（每张图是 base64 字符串常量）。模块被 import 时 `qInitResources()` 注册
`:/assets/...`，之后 `QSvgRenderer(":/assets/logo.svg")`、QSS 的
`url(:/assets/qss/chevron-down-light.png)` 都能直接取到。

为什么要这一步、而不是运行时读磁盘：本机装了按写入进程生效的透明加密系统，
Python 进程写出去的 `.svg` / `.png` 是密文，打包后的 exe 读不了（详见 `app/brand.py`
与 `tools/make_qss_icons.py` 的说明）。编进 pyc 就绕开了文件系统。

改完 `logo.svg` 或 `assets.qrc` 都要重跑：

    .venv\\Scripts\\python.exe tools\\build_rc.py
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QRC = ROOT / "app" / "assets" / "assets.qrc"
OUT = ROOT / "app" / "rc_assets.py"


def main():
    if not QRC.exists():
        raise SystemExit(f"缺少资源清单：{QRC}")
    rcc = Path(sys.executable).with_name("pyrcc5.exe")
    if not rcc.exists():
        rcc = Path(sys.executable).with_name("pyside2-rcc.exe")   # 理论上用不到
    if not rcc.exists():
        raise SystemExit("找不到 pyrcc5.exe —— 确认当前解释器是装了 PyQt5 的那个 venv")
    # `>` 由 cmd.exe 落盘：Python 直接 open() 写出的 .py 会带加密头，
    # 之后 PyInstaller 读到的是密文，编译期不会报错但运行期资源为空。
    cmd = f'"{rcc}" "{QRC.resolve()}" > "{OUT}"'
    p = subprocess.run(cmd, shell=True)
    if p.returncode != 0:
        raise SystemExit(f"pyrcc5 失败（退出码 {p.returncode}）")
    size = OUT.stat().st_size
    if size < 1000:
        raise SystemExit(f"{OUT} 只有 {size} 字节，八成没编进去")
    n = OUT.read_text(encoding="utf-8", errors="replace").count(":/assets/")
    print(f"  {QRC.relative_to(ROOT)} -> {OUT.relative_to(ROOT)}（{size} 字节，{n} 条资源）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
