"""应用脚手架（PRD APP-R9）。

用法（在 impl/python-qt 下）：

    python tools/scaffold_app.py list
    python tools/scaffold_app.py new reading --name 读书记录 --icon 📚 --order 40

生成 `app/apps/<id>/`（manifest + plugin + page + README），重启应用即可在导航
「应用」区看到它——不需要修改任何宿主代码。
"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
APPS = BASE / "app" / "apps"
TEMPLATE = APPS / "_template"
ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
TEXT_SUFFIX = {".py", ".json", ".md", ".txt"}


def _read_manifest(folder: Path):
    try:
        return json.loads((folder / "manifest.json").read_text("utf-8"))
    except Exception:                            # noqa: BLE001 - 列表场景只需容错
        return {}


def cmd_list(_args) -> int:
    if not APPS.exists():
        print(f"应用目录不存在：{APPS}")
        return 1
    rows = [d for d in sorted(APPS.iterdir()) if d.is_dir() and not d.name.startswith("_")]
    rows = [d for d in rows if (d / "manifest.json").exists()]
    if not rows:
        print("还没有组件应用（模板目录 `_template` 不参与发现）。")
        return 0
    print(f"已发现 {len(rows)} 个组件应用：")
    for d in rows:
        m = _read_manifest(d)
        print(f"  {m.get('icon', '🧩')} {m.get('name', d.name):<8} id={m.get('id', d.name):<12} "
              f"order={m.get('order', 100)}")
    return 0


def _replace(folder: Path, mapping):
    for f in folder.rglob("*"):
        if not f.is_file() or f.suffix.lower() not in TEXT_SUFFIX:
            continue
        text = f.read_text("utf-8")
        for key, val in mapping.items():
            text = text.replace(key, val)
        f.write_text(text, "utf-8")


def cmd_new(args) -> int:
    app_id = (args.app_id or "").strip().lower()
    if not ID_RE.match(app_id):
        print("✗ id 非法：只允许小写字母开头、2~32 位小写字母/数字/下划线", file=sys.stderr)
        return 2
    name = (args.name or "").strip()
    if not name:
        print("✗ 必须提供 --name", file=sys.stderr)
        return 2
    if not TEMPLATE.exists():
        print(f"✗ 模板目录缺失：{TEMPLATE}", file=sys.stderr)
        return 2

    dest = APPS / app_id
    if dest.exists() and not args.force:
        print(f"✗ 目录已存在：{dest}（如需覆盖加 --force）", file=sys.stderr)
        return 2
    if dest.exists():
        shutil.rmtree(dest)

    shutil.copytree(TEMPLATE, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    # 模板 README 改名，避免与仓库根 README 混淆
    readme = dest / "README.md"
    if readme.exists():
        readme.rename(dest / "APP.md")
    _replace(dest, {
        "__APP_ID__": app_id,
        "__APP_NAME__": name,
        "__APP_ICON__": (args.icon or "🧩").strip() or "🧩",
        "__APP_DESC__": (args.desc or f"{name}（组件应用）").strip(),
        "__APP_ORDER__": str(args.order),
    })

    print(f"✓ 已生成 {dest}")
    print("  下一步：")
    print(f"   1) 编辑 {dest / 'page.py'}（数据 / 列表 / MarkdownAI 元数据三处；工具带与 AI 由控件自带）")
    print(f"   2) 重启 uTopilot，导航「应用」区会出现「{name}」")
    print("   3) 自检：python tests/check_apps.py")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="uTopilot 组件应用脚手架")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("list", help="列出已发现的应用").set_defaults(func=cmd_list)

    p_new = sub.add_parser("new", help="新建一个应用")
    p_new.add_argument("app_id", help="应用 id（同时是目录名与数据目录名）")
    p_new.add_argument("--name", required=True, help="导航显示名")
    p_new.add_argument("--icon", default="🧩", help="导航图标（默认 🧩）")
    p_new.add_argument("--desc", default="", help="一句话描述（tooltip）")
    p_new.add_argument("--order", type=int, default=100, help="应用区排序，升序（默认 100）")
    p_new.add_argument("--force", action="store_true", help="目录已存在时覆盖")
    p_new.set_defaults(func=cmd_new)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
