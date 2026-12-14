"""一条命令打包（PRD §15.1 / PK-1~PK-3）。

产出两个东西：

    dist/uih.topilot/uih.topilot.exe            # onedir 应用目录（带图标、带版本资源）
    dist/uih.topilot-<版本>-setup.exe           # 安装包（按用户安装，不弹 UAC）

两个产物的文件名都派生自 `app/config.py::APP_NAME`（PK-10，`uih.` 前缀），
脚本里不再出现第二份硬编码的名字。

用法：

    .venv\\Scripts\\python.exe tools\\build_exe.py                # 全流程
    .venv\\Scripts\\python.exe tools\\build_exe.py --exe-only     # 只出目录（调试打包问题）
    .venv\\Scripts\\python.exe tools\\build_exe.py --setup-only   # 复用已构建目录，只重打安装包
    .venv\\Scripts\\python.exe tools\\build_exe.py --clean        # 先删 build/ dist/

为什么要有这个脚本，而不是把参数写在 README 里：版本号只有一个真源
（`app/config.py::VERSION`），要在三处保持一致 —— exe 版本资源、安装包文件名、
`[Setup] AppVersion`。手敲三遍必然漂移，所以这里读一次、渲染一次、传一次。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # impl/python-qt
SPEC = ROOT / "packaging" / "uTopilot.spec"
ISS = ROOT / "packaging" / "uTopilot.iss"
VERSION_FILE = ROOT / "packaging" / "version_info.txt"
ICON = ROOT / "app" / "assets" / "uTopilot.ico"
CONFIG = ROOT / "app" / "config.py"

# 大小上限（PK-8）：超了不算失败，但要醒目提示，避免「包越滚越大没人发现」
MAX_DIR_MB = 120
MAX_SETUP_MB = 60

ISCC_CANDIDATES = [
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"),
    r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    r"C:\Program Files\Inno Setup 6\ISCC.exe",
    r"C:\Program Files (x86)\Inno Setup 5\ISCC.exe",
]


class StageError(RuntimeError):
    """某一阶段失败。带上阶段名，让报错能一眼定位（PK-1 不做静默跳过）。"""


def _config_str(name):
    """从 `app/config.py` 读一个字符串常量。

    与 `read_version()` 同理：用正则读而不是 import，构建进程不该为了拿一个名字
    去拉起整个 app 包。
    """
    m = re.search(rf'^{name}\s*=\s*"([^"]+)"', CONFIG.read_text(encoding="utf-8"), re.M)
    if not m:
        raise StageError(f"读取 {name} 失败：app/config.py 里找不到它")
    return m.group(1)


# 可执行文件与安装目录的主名（PK-10）：唯一真源是 `app/config.py::APP_NAME`
# （`uih.topilot`）。spec / iss / 产物路径全部由它派生 —— 三个地方各写一遍的话，
# 改一处忘两处的表现不是报错，而是「产物名悄悄变回旧名字」。
APP_NAME = _config_str("APP_NAME")
APP_EXE = APP_NAME + ".exe"
EXE_DIR = ROOT / "dist" / APP_NAME
EXE = EXE_DIR / APP_EXE


def _say(msg):
    print(msg, flush=True)


def _mb(path):
    if path.is_dir():
        total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    else:
        total = path.stat().st_size
    return total / (1024 * 1024)


def read_version():
    """版本号唯一真源：`app/config.py::VERSION`。

    用正则读而不是 import：构建环境里不需要拉起 PyQt，也不该被 app 包的导入副作用影响。
    """
    text = CONFIG.read_text(encoding="utf-8")
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', text, re.M)
    if not m:
        raise StageError("读取版本号失败：app/config.py 里找不到 VERSION")
    ver = m.group(1)
    if not re.fullmatch(r"\d+\.\d+\.\d+", ver):
        raise StageError(f"版本号格式不对（要 x.y.z）：{ver!r}")
    return ver


def write_version_file(ver):
    """渲染 exe 的版本资源（PK-3）：属性页里的版本号跟界面左下角一致。"""
    major, minor, patch = (int(x) for x in ver.split("."))
    body = f"""# UTF-8
# 由 tools/build_exe.py 从 app/config.py::VERSION 生成，不要手改（改了下次构建会被覆盖）。
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({major}, {minor}, {patch}, 0),
    prodvers=({major}, {minor}, {patch}, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        u'080404B0',
        [StringStruct(u'CompanyName', u'UIH'),
         StringStruct(u'FileDescription', u'uTopilot 桌面 AI 助手'),
         StringStruct(u'FileVersion', u'{ver}'),
         StringStruct(u'InternalName', u'{APP_NAME}'),
         StringStruct(u'LegalCopyright', u'Copyright (C) 2026 UIH'),
         StringStruct(u'OriginalFilename', u'{APP_EXE}'),
         StringStruct(u'ProductName', u'uTopilot'),
         StringStruct(u'ProductVersion', u'{ver}')])
    ]),
    VarFileInfo([VarStruct(u'Translation', [2052, 1200])])
  ]
)
"""
    VERSION_FILE.write_bytes(body.replace("\n", "\r\n").encode("utf-8"))
    _say(f"[1/4] 版本资源已渲染：packaging/version_info.txt（版本 {ver}）")


def run(cmd, what, cwd=ROOT):
    """跑子进程；失败抛 StageError（带阶段名与最后几行输出）。"""
    _say(f"      $ {' '.join(str(c) for c in cmd[:3])} …")
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode != 0:
        tail = "\n".join((p.stdout or "").strip().splitlines()[-25:])
        err = "\n".join((p.stderr or "").strip().splitlines()[-25:])
        raise StageError(f"{what} 失败（退出码 {p.returncode}）\n--- stdout ---\n{tail}\n--- stderr ---\n{err}")
    return p


def build_exe():
    if not ICON.exists():
        raise StageError(f"缺少图标文件：{ICON}\n先跑 `python tools/make_ico.py --stdout > app/assets/uTopilot.ico`")
    # 先把生成物刷新一遍（TH-27）：qrc 与 QSS 位图都是从 svg 派生的，
    # 忘了重生成不会报错，只会让包里带着上一版的图 —— 典型的「改了没生效」。
    _say("[2/4] 刷新资源：QSS 位图 + qrc 模块…")
    run([sys.executable, str(ROOT / "tools" / "make_qss_icons.py"), "--all"], "QSS 图标生成")
    run([sys.executable, str(ROOT / "tools" / "build_rc.py")], "qrc 编译")
    _say("[3/4] PyInstaller 构建中（onedir，首次约 1~3 分钟）…")
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"),
         str(SPEC)], "PyInstaller")
    if not EXE.exists():
        raise StageError(f"构建完成但没找到 {EXE}")
    size = _mb(EXE_DIR)
    flag = "" if size <= MAX_DIR_MB else f"  ← 超过 {MAX_DIR_MB}MB 上限（PK-8）"
    _say(f"      exe 目录：{EXE_DIR}（{size:.1f} MB）{flag}")


def find_iscc():
    """找 Inno Setup 编译器：环境变量 → 常见安装路径 → PATH → 注册表。"""
    env = os.environ.get("INNO_SETUP_DIR") or os.environ.get("ISCC")
    if env:
        p = Path(env)
        if p.is_dir():
            p = p / "ISCC.exe"
        if p.exists():
            return p
    for cand in ISCC_CANDIDATES:
        if Path(cand).exists():
            return Path(cand)
    which = shutil.which("iscc") or shutil.which("ISCC")
    if which:
        return Path(which)
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for key in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1",
                        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1"):
                try:
                    with winreg.OpenKey(hive, key) as k:
                        loc, _ = winreg.QueryValueEx(k, "InstallLocation")
                        p = Path(loc) / "ISCC.exe"
                        if p.exists():
                            return p
                except OSError:
                    continue
    except Exception:
        pass
    return None


def build_setup(ver):
    iscc = find_iscc()
    if iscc is None:
        raise StageError(
            "找不到 Inno Setup 编译器 ISCC.exe。\n"
            "  装一个 Inno Setup 6（https://jrsoftware.org/isdl.php），或把 ISCC.exe 所在目录设到\n"
            "  环境变量 INNO_SETUP_DIR。只想先要 exe 目录的话加 --exe-only。")
    _say("[4/4] Inno Setup 生成安装包…")
    run([str(iscc), f"/DAppVersion={ver}", f"/DAppDirName={APP_NAME}",
         f"/DAppExe={APP_EXE}", str(ISS)], "Inno Setup")
    setup = ROOT / "dist" / f"{APP_NAME}-{ver}-setup.exe"
    if not setup.exists():
        raise StageError(f"ISCC 成功但没找到 {setup}")
    size = _mb(setup)
    flag = "" if size <= MAX_SETUP_MB else f"  ← 超过 {MAX_SETUP_MB}MB 上限（PK-8）"
    _say(f"      安装包：{setup}（{size:.1f} MB）{flag}")
    return setup


def check_frozen_layout():
    """构建后自检：随包资源齐不齐（PK-7）。

    这一条值钱的地方在于它是**静态**检查 —— 不用启动 exe 就能发现「图标/应用漏带」，
    否则问题只在装到别人机器上时暴露，而且表现是「图标空了但程序正常运行」。
    """
    internal = EXE_DIR / "_internal"
    base = internal if internal.exists() else EXE_DIR
    need = [base / "app" / "assets" / "logo.svg",
            base / "app" / "assets" / "logo-tile.svg",
            base / "app" / "assets" / "assets.qrc",
            base / "app" / "assets" / "qss" / "check.png"]
    apps = ROOT / "app" / "apps"
    for manifest in sorted(apps.glob("*/manifest.json")):
        need.append(base / "app" / "apps" / manifest.parent.name / "manifest.json")
    missing = [str(p.relative_to(base)) for p in need if not p.exists()]
    if missing:
        raise StageError("随包资源缺失（PK-7）：\n  " + "\n  ".join(missing))
    # uTopilot.ico 只服务构建期的 `--icon`，不是运行期必需（图标走 qrc）。
    # 本机构建机上它偶尔会被安全软件从 dist 清掉，缺了不该拦住构建，但要吱一声。
    if not (base / "app" / "assets" / "uTopilot.ico").exists():
        _say("      提示：dist 里没有 uTopilot.ico（不影响运行，图标走 qrc 资源）")
    _say(f"      资源自检通过：assets 与 {len(need) - 4} 个应用 manifest 都在包里")


def main():
    ap = argparse.ArgumentParser(description="打包 uTopilot（exe + 安装包）")
    ap.add_argument("--exe-only", action="store_true", help="只构建 exe 目录")
    ap.add_argument("--setup-only", action="store_true", help="复用已有 dist 目录，只重打安装包")
    ap.add_argument("--clean", action="store_true", help="先删除 build/ 与 dist/")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出结果（自动化用）")
    args = ap.parse_args()

    result = {}
    try:
        ver = read_version()
        result["version"] = ver
        if args.clean:
            for d in (ROOT / "build", ROOT / "dist"):
                if d.exists():
                    shutil.rmtree(d)
                    _say(f"      已删除 {d}")
        if not args.setup_only:
            write_version_file(ver)
            build_exe()
            check_frozen_layout()
        else:
            if not EXE.exists():
                raise StageError(f"--setup-only 需要已构建的 {EXE}")
            _say(f"[1/3] 复用已有 dist/{APP_NAME}")
        if not args.exe_only:
            result["setup"] = str(build_setup(ver))
        result["exe"] = str(EXE)
        result["ok"] = True
    except StageError as e:
        result["ok"] = False
        result["error"] = str(e)
        _say(f"\n构建失败：\n{e}")
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        return 1

    _say("\n完成：")
    _say(f"  exe     {EXE}")
    if result.get("setup"):
        _say(f"  安装包  {result['setup']}")
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
