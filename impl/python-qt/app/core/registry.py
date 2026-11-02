"""应用发现、懒加载与失败降级（PRD APP-R3 / APP-R5）。

发现规则：
- 扫描 `app/apps/*/manifest.json`（下划线开头的目录视为私有模板，跳过）；
- 目录名必须等于 `manifest.id`；
- manifest 非法 / 插件导入异常 / `create_plugin` 返回类型不对 → 记录问题并跳过，
  **绝不影响启动**与其他应用；
- 页面在第一次进入应用时才构造，构造失败显示占位页而不是崩溃。
"""
import importlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from .plugin import AppContext, AppPlugin, Manifest, ManifestError, load_manifest

APPS_DIR = Path(__file__).resolve().parents[1] / "apps"
CORE = "core"
COMPONENT = "component"


@dataclass
class AppEntry:
    """导航上的一个应用条目。"""

    manifest: Manifest
    plugin: Optional[AppPlugin] = None
    kind: str = COMPONENT
    factory: Optional[Callable] = None          # 内置应用由宿主提供页面构造器
    _page: object = field(default=None, repr=False)
    error: str = ""

    # ---------- 元信息 ----------
    @property
    def id(self):
        return self.manifest.id

    @property
    def name(self):
        return self.manifest.name

    @property
    def icon(self):
        return self.manifest.icon

    @property
    def label(self):
        return f"{self.manifest.icon}  {self.manifest.name}"

    @property
    def searchable(self):
        return self.manifest.searchable

    @property
    def placeholder(self):
        return self.manifest.placeholder

    @property
    def order(self):
        return self.manifest.order

    # ---------- 页面 ----------
    def page(self, ctx: AppContext):
        """懒构造页面；构造失败降级为可读的占位页（不抛给宿主）。"""
        if self._page is not None:
            return self._page
        try:
            if self.kind == CORE and self.factory is not None:
                page = self.factory()
            elif self.plugin is not None:
                page = self.plugin.create_page(ctx)
            else:
                raise RuntimeError("既没有插件也没有宿主构造器")
            if page is None:
                raise RuntimeError("create_page 返回 None")
            self._page = page
        except Exception as e:                  # noqa: BLE001 - 应用故障不得影响宿主
            self.error = f"{type(e).__name__}: {e}"
            from .uikit import FailurePage
            self._page = FailurePage(self.manifest.name, self.error)
        return self._page


class AppRegistry:
    def __init__(self, entries: Optional[List[AppEntry]] = None,
                 problems: Optional[List[str]] = None):
        self.entries = entries or []
        self.problems = problems or []

    # ---------- 查询 ----------
    def find(self, app_id: str) -> Optional[AppEntry]:
        return next((e for e in self.entries if e.id == app_id), None)

    def components(self) -> List[AppEntry]:
        return [e for e in self.entries if e.kind == COMPONENT]

    def apps(self) -> List[AppEntry]:
        """应用段（内置 + 组件），按 order 升序。"""
        return sorted(self.entries, key=lambda e: (e.manifest.order, e.manifest.name))

    # ---------- 登记 ----------
    def add(self, entry: AppEntry):
        self.entries.append(entry)
        return entry


def _import_plugin(dir_name: str, manifest: Manifest, problems: List[str]):
    mod_name = f"app.apps.{dir_name}.plugin"
    try:
        importlib.invalidate_caches()
        module = importlib.import_module(mod_name)
    except Exception as e:                      # noqa: BLE001
        problems.append(f"{dir_name}: 插件导入失败（{type(e).__name__}: {e}）")
        return None
    factory = getattr(module, "create_plugin", None)
    if not callable(factory):
        problems.append(f"{dir_name}: plugin.py 缺少 create_plugin(manifest)")
        return None
    try:
        plugin = factory(manifest)
    except Exception as e:                      # noqa: BLE001
        problems.append(f"{dir_name}: create_plugin 执行失败（{type(e).__name__}: {e}）")
        return None
    if not isinstance(plugin, AppPlugin):
        problems.append(f"{dir_name}: create_plugin 必须返回 AppPlugin 实例，"
                        f"实际为 {type(plugin).__name__}")
        return None
    return plugin


def discover(apps_dir=None, logger=None) -> AppRegistry:
    """扫描应用目录。问题写日志（不弹窗），返回可用的应用列表。"""
    root = Path(apps_dir or APPS_DIR)
    problems: List[str] = []
    entries: List[AppEntry] = []
    seen = set()

    if not root.exists():
        return AppRegistry([], [f"应用目录不存在：{root}"])

    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        if d.name.startswith("_"):
            continue
        if not (d / "manifest.json").exists():
            continue
        try:
            manifest = load_manifest(d / "manifest.json")
        except ManifestError as e:
            problems.append(f"{d.name}: {e}")
            continue
        if manifest.id != d.name:
            problems.append(f"{d.name}: 目录名与 manifest.id（{manifest.id}）不一致，已跳过")
            continue
        if manifest.id in seen:
            problems.append(f"{d.name}: id 重复，已跳过")
            continue
        plugin = _import_plugin(d.name, manifest, problems)
        if plugin is None:
            continue
        seen.add(manifest.id)
        entries.append(AppEntry(manifest=manifest, plugin=plugin))

    entries.sort(key=lambda e: (e.manifest.order, e.manifest.name))
    if problems and logger:
        for p in problems:
            logger(f"[apps] {p}")
    return AppRegistry(entries, problems)
