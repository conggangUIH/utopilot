"""应用设置：配置项归应用自己（PRD §18.7 / docs/APP-PLATFORM.md §7）。

和提示词同一个道理：笔记的「自动保存延迟」对备忘录没有意义，备忘录的
「默认筛选」对问答更没有意义。所以设置项由应用声明，宿主只负责渲染表单，
不维护一张越来越长的全局配置表。

应用在 `app/apps/<id>/settings.py` 声明 SCHEMA：

    DEFAULTS = [
        {"key": "autosave_ms", "label": "自动保存延迟", "type": "int",
         "default": 800, "min": 300, "max": 5000, "step": 100, "unit": "ms",
         "hint": "停止输入多久后落盘"},
        {"key": "default_preview", "label": "打开时预览", "type": "bool", "default": False},
        {"key": "default_filter", "label": "默认筛选", "type": "choice", "default": "all",
         "choices": [("all", "全部"), ("open", "未完成")]},
    ]

存储：`data/apps/<id>/settings.json`（只存用户改过的值）。读取时逐项校验：
类型不对 / 超范围 / 未知 key 一律退回出厂默认，绝不让一个坏配置把页面弄瘫。
"""
import importlib
from typing import Any, Dict, List

TYPES = ("bool", "int", "choice", "text")


class SettingsError(ValueError):
    """应用设置声明非法（只在自检里暴露，运行时静默跳过该字段）。"""


def _coerce(field: Dict[str, Any], value: Any) -> Any:
    """按声明把值转成合法类型；非法时返回该字段的默认值。"""
    kind = field.get("type") or "text"
    default = field.get("default")
    if kind == "bool":
        return bool(value) if isinstance(value, bool) else bool(default)
    if kind == "int":
        try:
            n = int(value)
        except (TypeError, ValueError):
            n = int(default or 0)
        lo, hi = field.get("min"), field.get("max")
        if isinstance(lo, int):
            n = max(lo, n)
        if isinstance(hi, int):
            n = min(hi, n)
        return n
    if kind == "choice":
        allowed = {str(k) for k, _label in field.get("choices") or []}
        s = str(value if value is not None else default)
        return s if s in allowed else str(default)
    return str(value if value is not None else (default or ""))


def load_schema(app_id: str) -> List[Dict[str, Any]]:
    """读取应用的设置声明；没有声明 / 声明有误时返回空表。"""
    try:
        mod = importlib.import_module(f"app.apps.{app_id}.settings")
    except ModuleNotFoundError:
        return []
    except Exception:                       # noqa: BLE001 - 应用声明损坏不得影响宿主
        return []
    raw = getattr(mod, "DEFAULTS", None)
    if not isinstance(raw, (list, tuple)):
        return []
    out, seen = [], set()
    for f in raw:
        if not isinstance(f, dict):
            continue
        key = str(f.get("key") or "").strip()
        if not key or key in seen:
            continue
        kind = f.get("type") or "text"
        if kind not in TYPES:
            continue
        item = {
            "key": key,
            "label": str(f.get("label") or key),
            "type": kind,
            "default": f.get("default"),
            "hint": str(f.get("hint") or ""),
        }
        for k in ("min", "max", "step", "unit", "choices"):
            if k in f:
                item[k] = f[k]
        seen.add(key)
        out.append(item)
    return out


class AppSettings:
    """单个应用的设置读写。应用经 `ctx.settings` 使用。"""

    def __init__(self, app_id: str):
        self.app_id = app_id
        self._doc = None

    @property
    def doc(self):
        if self._doc is None:
            from .storage import JsonDoc, app_data_dir
            self._doc = JsonDoc(app_data_dir(self.app_id) / "settings.json", {})
        return self._doc

    # ---------- 读 ----------
    def schema(self) -> List[Dict[str, Any]]:
        return load_schema(self.app_id)

    def field(self, key: str):
        return next((f for f in self.schema() if f["key"] == key), None)

    def values(self) -> Dict[str, Any]:
        raw = self.doc.load()
        if not isinstance(raw, dict):
            raw = {}
        return {f["key"]: _coerce(f, raw.get(f["key"], f.get("default")))
                for f in self.schema()}

    def get(self, key: str, fallback=None):
        f = self.field(key)
        if f is None:
            return fallback
        return self.values().get(key, f.get("default"))

    def is_default(self, key: str) -> bool:
        raw = self.doc.load()
        if not isinstance(raw, dict) or key not in raw:
            return True
        f = self.field(key)
        return f is None or raw.get(key) == _coerce(f, f.get("default"))

    # ---------- 写 ----------
    def set(self, key: str, value: Any) -> Any:
        f = self.field(key)
        if f is None:
            raise SettingsError(f"应用 {self.app_id} 没有设置项 {key!r}")
        raw = self.doc.load()
        raw = dict(raw) if isinstance(raw, dict) else {}
        raw[key] = _coerce(f, value)
        self.doc.save(raw)
        return raw[key]

    def update(self, values: Dict[str, Any]) -> Dict[str, Any]:
        """批量保存（表单一次提交）。未知 key 忽略，不做静默新增。"""
        raw = self.doc.load()
        raw = dict(raw) if isinstance(raw, dict) else {}
        for k, v in (values or {}).items():
            f = self.field(k)
            if f is not None:
                raw[k] = _coerce(f, v)
        self.doc.save(raw)
        return self.values()

    def reset(self) -> Dict[str, Any]:
        """全部恢复默认（文件保留为空对象，便于排查「确实改过又重置」）。"""
        self.doc.save({})
        return self.values()
