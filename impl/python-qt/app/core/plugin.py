"""应用契约（PRD APP-R2 / APP-R10，详版见 docs/APP-PLATFORM.md §3）。

一个应用 = 一个目录：

    app/apps/<id>/
    ├─ manifest.json   元信息（发现入口）
    ├─ plugin.py       本文件的 AppPlugin 子类 + create_plugin(manifest)
    └─ page.py         页面实现

宿主只认 `Manifest` 与 `AppPlugin.create_page(ctx)`，不认识任何具体应用；
应用只经 `AppContext` 使用宿主能力，不持有 Controller、不 import 其他应用。
"""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional

# id 同时用作数据目录名与模块名，故限制为小写字母开头的短标识
_APP_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")


class ManifestError(ValueError):
    """manifest 非法（缺字段 / id 不合规 / 类型不对）。"""


@dataclass(frozen=True)
class Manifest:
    id: str
    name: str
    icon: str = "🧩"
    description: str = ""
    version: str = "1.0.0"
    order: int = 100
    searchable: bool = True
    placeholder: str = ""

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "Manifest":
        if not isinstance(raw, dict):
            raise ManifestError("manifest 必须是 JSON 对象")
        aid = str(raw.get("id") or "").strip()
        if not _APP_ID_RE.match(aid):
            raise ManifestError(f"id 非法：{aid!r}（只允许小写字母开头、2~32 位小写字母/数字/下划线）")
        name = str(raw.get("name") or "").strip()
        if not name:
            raise ManifestError("name 不能为空")
        try:
            order = int(raw.get("order", 100))
        except (TypeError, ValueError):
            order = 100
        return cls(
            id=aid,
            name=name,
            icon=str(raw.get("icon") or "🧩"),
            description=str(raw.get("description") or ""),
            version=str(raw.get("version") or "1.0.0"),
            order=order,
            searchable=bool(raw.get("searchable", True)),
            placeholder=str(raw.get("placeholder") or f"搜索{name}"),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "icon": self.icon,
            "description": self.description, "version": self.version,
            "order": self.order, "searchable": self.searchable,
            "placeholder": self.placeholder,
        }


@dataclass
class AppContext:
    """应用能拿到的全部宿主能力（窄接口，刻意不暴露窗口 / 控制器）。"""

    app_id: str
    app_dir: Path
    data_dir: Path
    ai: Any                                   # core.ai.AIGateway
    prompts: Any = None                       # core.prompts.PromptStore（按 app_id 隔离）
    settings: Any = None                      # core.settings.AppSettings（按 app_id 隔离）
    text_ai: Any = None                       # core.text_ai.TextHub（文本 surface 注册表，§19）
    text_menu: Any = None                     # callable(widget, parent) -> QMenu（动作菜单工厂）
    text_actions: Any = None                  # callable(surface) -> list[TextAction]（TA-25，只列不执行）
    _toast: Optional[Callable[[str, str], None]] = None
    _open_page: Optional[Callable[[str], None]] = None
    _open_app_hub: Optional[Callable[[str, int], None]] = None
    _log: Optional[Callable[[str], None]] = None
    _docs: Dict[str, Any] = field(default_factory=dict, repr=False)

    def __post_init__(self):
        # 提示词与设置永远可用：宿主没注入就按 app_id 自建（PRD §18.6 / §18.7）
        if self.prompts is None:
            from .prompts import PromptStore
            self.prompts = PromptStore(self.app_id)
        if self.settings is None:
            from .settings import AppSettings
            self.settings = AppSettings(self.app_id)
        # 文字 surface 注册表同样自建：宿主注入时全场共用一份（§19 TA-2）
        if self.text_ai is None:
            from .text_ai import TextHub
            self.text_ai = TextHub()

    # ---------- 宿主能力 ----------
    def toast(self, text: str, kind: str = "info"):
        """状态栏轻提示（2.6s 自动消失）。"""
        if self._toast:
            self._toast(text, kind)

    def open_page(self, page_id: str):
        """跳转到任意页（典型用法：无模型时去 `models` 配置密钥）。"""
        if self._open_page:
            self._open_page(page_id)

    def text_menu_for(self, widget, parent=None):
        """给某个文本控件生成一份 AI 动作菜单（PRD §19 TA-3）。

        应用只负责「把菜单挂在哪个按钮上」；动作从哪来、点了执行什么，都在宿主。
        这样同一个控件在浮条、工具栏、右键菜单里看到的动作永远一致。
        """
        if callable(self.text_menu):
            return self.text_menu(widget, parent)
        return None

    def text_actions_for(self, surface):
        """列出某文本面当前可用的 AI 动作（TA-25，只查询、不发起请求）。

        控件用它建 AI 工具栏；执行仍走 `text_menu_for()` 那张菜单的
        `triggered` 回调。宿主没注入时返回空列表，控件保留已有的按钮，
        等用户点 ✨ 时再按菜单生成——自检里的轻量上下文因此不受影响。
        """
        if not callable(self.text_actions):
            return []
        try:
            return list(self.text_actions(surface) or [])
        except Exception:  # noqa: BLE001 - 动作过滤失败不该让控件起不来
            return []

    def open_app_settings(self, part: int = 0):
        """打开**本应用**的管理面板（设置 / 提示词 / 数据）。

        面板嵌在平台的「应用」页内容区，不是独立窗口（PRD AL-2）；`part` 只是
        初始分区，用户可在面板内切换。应用不自己造窗口，才能保证「同一功能只有一个界面」。
        """
        if self._open_app_hub:
            self._open_app_hub(self.app_id, part)

    def tokens(self) -> Dict[str, str]:
        """当前主题 token（自绘内容取色用，与 theme.py 同源）。"""
        from .. import theme
        return theme.tokens()

    def log(self, text: str):
        """写 app.log（排错用，不弹窗）。"""
        if self._log:
            self._log(f"[{self.app_id}] {text}")

    # ---------- 数据 ----------
    def doc(self, name: str = "data", default: Any = None):
        """取应用私有 JSON 文档（同一 name 复用同一实例，避免并发写覆盖）。"""
        from .storage import JsonDoc
        key = name
        if key not in self._docs:
            self._docs[key] = JsonDoc(self.data_dir / f"{name}.json",
                                      [] if default is None else default)
        return self._docs[key]


class AppPlugin:
    """应用实现基类。子类至少实现 `create_page`。"""

    def __init__(self, manifest: Manifest):
        self.manifest = manifest

    def create_page(self, ctx: AppContext):
        raise NotImplementedError(f"{type(self).__name__}.create_page 未实现")

    # 可选钩子（宿主在存在时才调用）
    def on_activate(self, page):
        pass

    def on_deactivate(self, page):
        pass


def load_manifest(path) -> Manifest:
    """读取并校验 manifest.json。"""
    p = Path(path)
    try:
        raw = json.loads(p.read_text("utf-8"))
    except FileNotFoundError:
        raise ManifestError("缺少 manifest.json") from None
    except Exception as e:                      # noqa: BLE001
        raise ManifestError(f"manifest.json 解析失败：{e}") from None
    return Manifest.from_dict(raw)
