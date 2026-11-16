"""提示词按应用隔离（PRD §18.6 / docs/APP-PLATFORM.md §6）。

一条提示词 = **某个应用的一项能力**，不是平台的全局配置：

| 应用 | 提示词 | 用途 |
|---|---|---|
| 问答 `chat` | `kind="template"`（7 条内置 + 用户自定义） | 用户可切换的角色模板 |
| 笔记 `notes` | `kind="action"`（润色 / 摘要 / 续写） | 页面上的 AI 按钮各用各的 |
| 备忘录 `memo` | `kind="action"`（提取待办 / 整理归类） | 同上 |

因此提示词的**归属**是应用，存储也放在应用私有目录：

    data/apps/<app_id>/prompts.json     {"overrides": {...}, "custom": [...]}

问答是历史包袱：模板早就存在 `data/templates.json`，且用户可能已经改过，
本模块对 `chat` 走委托，保持原文件不变（不迁移、不重写用户数据）。

设计约束：
- 出厂默认由应用在 `app/apps/<id>/prompts.py::DEFAULTS` 声明，本模块只读取；
- 用户改动只存**差异**（overrides），升级出厂文案后未被改过的项自动跟着升级；
- **出厂**动作类提示词（`kind="action"`）不允许删除 / 新增 / 改 id：页面上的 AI 按钮
  是代码写死的，凭空多一条会变成「点了没用的死条目」；只允许编辑与恢复默认。
- 例外（v3.54 / TA-17）：用户自建动作落在 `custom` 段，须带 `action_scope` /
  `action_mode`、id 以 `custom_` 开头；内核解析成 `TextAction` 后才进入动作入口，
  所以不会变成死按钮。可新增、可编辑、可删除。
- 例外（v3.57 / TA-20）：`report` 是诊断型结果——只输出报告并复制，不写回正文；
  出厂动作里目前只有「查错」用它，用户自建动作也可声明。
"""
import importlib
import re
from typing import Any, Dict, List, Optional

CHAT = "chat"
KIND_TEMPLATE = "template"
KIND_ACTION = "action"

# 用户自建动作的声明字段（单一真源：text_ai.py 直接引用这三组常量，
# 避免两处各写一份枚举后悄悄漂移）。
CUSTOM_ACTION_PREFIX = "custom_"
ACTION_SCOPES = ("selection", "paragraph", "document")
ACTION_MODES = ("replace", "insert", "append", "clipboard", "report")

# 合并后对外的统一字段（store.templates 的字段名保持一致，避免双份结构）
FIELDS = ("system_prompt", "user_template", "output_schema_hint")

# 问答答案区的只读动作提示词（TA-18 / DT-15）。
# 它们**不是问答模板**：不进 templates.json、不出现在模板下拉、不参与 is_default。
# 用户改动只写本模块 doc 的 overrides，与角色模板彻底隔离（PR-3）。
CHAT_ANSWER_ACTIONS = (
    {
        "id": "rewrite", "kind": KIND_ACTION, "name": "重写答案", "icon": "✍️",
        "system_prompt": "你是答案重写助手。在不改变原意与关键事实的前提下，允许调整段落结构与表达，"
                         "让答案更清晰易读。禁止臆造事实、引用、数据与 API；代码、专有名词与数字原样保留。",
        "user_template": "{{input}}",
        "output_schema_hint": "只输出重写后的答案本身，不要附解释、前后缀或标题。",
    },
    {
        "id": "summary", "kind": KIND_ACTION, "name": "提炼要点", "icon": "📌",
        "system_prompt": "你是要点提炼助手。把输入压缩成简短的要点列表，保留结论、条件与数字，"
                         "不补充原文没有的信息，不写导语与总结段。",
        "user_template": "{{input}}",
        "output_schema_hint": "用 Markdown 无序列表输出，每条一行，不超过 8 条。",
    },
    {
        "id": "translate", "kind": KIND_ACTION, "name": "中英互译", "icon": "🌐",
        "system_prompt": "你是中英互译助手。中文译成自然英文，英文译成简体中文，"
                         "保持术语一致与 Markdown 结构；代码、变量名、专有名词与数字不翻译。",
        "user_template": "{{input}}",
        "output_schema_hint": "只输出译文，不要附原文对照或说明。",
    },
)


def _chat_action_ids():
    return {str(x.get("id") or "") for x in CHAT_ANSWER_ACTIONS}


# ---------------------------------------------------------------- 工具
def fill(text: str, body: str, token: str = "{{input}}") -> str:
    """把正文填进模板。

    用户手改提示词时很容易把 `{{input}}` 删掉；此时不能静默丢正文，
    一律退化为「模板 + 空行 + 正文」（与 llm.build_messages 同一兜底）。
    """
    t = (text or "").strip()
    if not t:
        return body or ""
    if token in t:
        return t.replace(token, body or "")
    return f"{t}\n\n{body}" if body else t


RESERVED_VARIABLES = frozenset({"input", "label", "app_id", "action"})


def fill_vars(text: str, variables: Optional[Dict[str, Any]] = None) -> str:
    """把模板参数填进提示词（TA-26 / APP-R20）。

    只替换 `{{key}}`，且**跳过保留字**——`{{input}}` 必须留给 `fill()` 填正文，
    否则参数值里恰好带这个占位符时会把正文错填进 system。未提供的变量替换成
    空串，不把 `{{foo}}` 原样发给模型；模板里没写占位符的变量由
    `text_ai.render_variable_hint()` 列进 system，两条路互补。
    """
    t = text or ""
    if not t or variables is None:
        return t

    def _sub(m):
        key = m.group(1)
        if key in RESERVED_VARIABLES:
            return m.group(0)
        val = variables.get(key, "")
        return "" if val is None else str(val)

    return re.sub(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", _sub, t)


def _blank(item: Dict[str, Any]) -> bool:
    return not any((item.get(k) or "").strip() for k in FIELDS)


def _norm(raw: Dict[str, Any], app_id: str, builtin: bool, overridden: bool = False) -> Dict[str, Any]:
    return {
        "id": str(raw.get("id") or "").strip(),
        "app": app_id,
        "kind": raw.get("kind") or KIND_TEMPLATE,
        "name": str(raw.get("name") or "未命名提示词"),
        "icon": str(raw.get("icon") or "✨"),
        "system_prompt": raw.get("system_prompt") or "",
        "user_template": raw.get("user_template") or "{{input}}",
        "output_schema_hint": raw.get("output_schema_hint") or "",
        "isBuiltin": bool(builtin),
        "overridden": bool(overridden),
        # 自建动作的作用范围 / 结果处理（TA-17）；普通提示词为空串。
        "action_scope": str(raw.get("action_scope") or ""),
        "action_mode": str(raw.get("action_mode") or ""),
    }


def load_defaults(app_id: str) -> List[Dict[str, Any]]:
    """读取应用的出厂默认提示词；应用没声明 / 声明有误时返回空表（不抛异常）。"""
    if app_id == CHAT:
        from ..templates import builtins
        raw = list(builtins()) + [dict(x) for x in CHAT_ANSWER_ACTIONS]
    else:
        try:
            mod = importlib.import_module(f"app.apps.{app_id}.prompts")
        except ModuleNotFoundError:
            return []
        except Exception:                       # noqa: BLE001 - 应用声明损坏不得影响宿主
            return []
        raw = getattr(mod, "DEFAULTS", None)
    if not isinstance(raw, (list, tuple)):
        return []
    out = []
    for item in raw:
        if not isinstance(item, dict) or not str(item.get("id") or "").strip():
            continue
        out.append(dict(item))
    return out


# ---------------------------------------------------------------- 应用视图
class PromptStore:
    """单个应用的提示词仓库。应用经 `ctx.prompts` 使用，宿主经它做管理界面。"""

    def __init__(self, app_id: str):
        self.app_id = app_id
        self._doc = None

    # ---------- 存储 ----------
    @property
    def doc(self):
        if self._doc is None:
            from .storage import JsonDoc, app_data_dir
            self._doc = JsonDoc(app_data_dir(self.app_id) / "prompts.json",
                                {"overrides": {}, "custom": []})
        return self._doc

    def _raw(self) -> Dict[str, Any]:
        data = self.doc.load()
        if not isinstance(data, dict):
            return {"overrides": {}, "custom": []}
        ov = data.get("overrides")
        cu = data.get("custom")
        return {
            "overrides": ov if isinstance(ov, dict) else {},
            "custom": [x for x in cu if isinstance(x, dict)] if isinstance(cu, list) else [],
        }

    def _write(self, data):
        self.doc.save(data)

    # ---------- 读 ----------
    def builtins(self) -> List[Dict[str, Any]]:
        return [_norm(x, self.app_id, True) for x in load_defaults(self.app_id)]

    def items(self, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        """出厂默认 + 用户覆盖 + 用户新增（仅问答模板允许新增）。"""
        if self.app_id == CHAT:
            items = self._chat_items()
            # 答案动作提示词是「隐藏资产」：只按动作查询时才暴露，
            # 模板面板的默认视图仍严格等于 templates.json 的 7 条（DT-15 / PR-3）。
            if kind == KIND_ACTION:
                items = items + self._chat_action_items()
        else:
            raw = self._raw()
            items = []
            for base in self.builtins():
                ov = raw["overrides"].get(base["id"]) or {}
                if isinstance(ov, dict) and ov:
                    merged = dict(base)
                    for k in FIELDS + ("name", "icon"):
                        if k in ov:
                            merged[k] = ov[k]
                    merged["overridden"] = any(
                        (ov.get(k) or "") != (base.get(k) or "") for k in FIELDS)
                    items.append(merged)
                else:
                    items.append(base)
            seen = {x["id"] for x in items}
            for cu in raw["custom"]:
                if str(cu.get("id") or "") in seen:
                    continue
                items.append(_norm(cu, self.app_id, False))
        if kind:
            items = [x for x in items if x.get("kind") == kind]
        return items

    def _chat_items(self) -> List[Dict[str, Any]]:
        """问答模板存于 templates.json：这里只做字段映射与「是否改过」判定。"""
        from .. import store
        factory = {x["id"]: x for x in load_defaults(CHAT)}
        out = []
        for t in store.get_templates():
            if not isinstance(t, dict) or not t.get("id"):
                continue
            base = factory.get(t["id"])
            changed = bool(base) and any(
                (t.get(k) or "") != (base.get(k) or "") for k in FIELDS)
            item = _norm(t, CHAT, bool(t.get("isBuiltin")), changed)
            item["is_default"] = bool(t.get("is_default"))
            out.append(item)
        return out

    def _chat_action_items(self) -> List[Dict[str, Any]]:
        """答案动作：出厂文案 + prompts.json 的 overrides（不碰 templates.json）。"""
        raw = self._raw()
        out = []
        for base0 in CHAT_ANSWER_ACTIONS:
            base = _norm(base0, CHAT, True)
            ov = raw["overrides"].get(base["id"]) or {}
            if isinstance(ov, dict) and ov:
                merged = dict(base)
                for k in FIELDS + ("name", "icon"):
                    if k in ov:
                        merged[k] = ov[k]
                merged["overridden"] = any(
                    (ov.get(k) or "") != (base.get(k) or "") for k in FIELDS)
                out.append(merged)
            else:
                out.append(base)
        return out

    def get(self, pid: str) -> Optional[Dict[str, Any]]:
        it = next((x for x in self.items() if x["id"] == pid), None)
        if it is None and self.app_id == CHAT and pid in _chat_action_ids():
            # plan() 用 get() 判缺失：答案动作不在默认视图里，这里必须补上，
            # 否则会被误判成 MissingPrompt（TA-4）。
            it = next((x for x in self._chat_action_items() if x["id"] == pid), None)
        return it

    def system(self, pid: str, fallback: str = "") -> str:
        it = self.get(pid)
        return (it or {}).get("system_prompt") or fallback

    def prompt(self, pid: str, body: str,
               variables: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
        """取一条提示词并填好正文：`{"system": ..., "user": ...}`。

        提示词被删 / 文件损坏时退回出厂默认；连出厂都没有才用内联兜底，
        保证 AI 按钮永远不会因为提示词缺失而变成死按钮。
        """
        it = self.get(pid)
        if it is None:
            it = next((x for x in self.builtins() if x["id"] == pid), None)
        if it is None:
            return {"system": "", "user": body or ""}
        user = fill(fill_vars(it.get("user_template"), variables), body)
        hint = fill_vars(it.get("output_schema_hint"), variables).strip()
        if hint:
            user = f"{user}\n\n{hint}"
        system = fill_vars(it.get("system_prompt"), variables).strip()
        return {"system": system, "user": user}

    # ---------- 写 ----------
    def save(self, item: Dict[str, Any]) -> Dict[str, Any]:
        """保存一条提示词。

        - 出厂项：只把与出厂不同的字段写入 overrides（改回原样即等同恢复默认）；
        - 出厂动作：只能改已有项，不允许新增（避免死条目）；
        - 用户自建动作：写入 custom，必须带合法的 scope / mode（TA-17 / DT-14）；
        - 问答模板：走 `store.upsert_template`，与旧数据结构保持一致。
        """
        pid = str(item.get("id") or "").strip()
        if self.app_id == CHAT:
            if pid in _chat_action_ids():
                return self._save_chat_action(pid, item)
            # 问答模板允许新建：id 由 store.upsert_template 生成
            return self._chat_save(pid, item)
        if not pid:
            raise ValueError("提示词 id 不能为空")

        raw = self._raw()
        base = next((x for x in self.builtins() if x["id"] == pid), None)
        if base is None:
            kind = str(item.get("kind") or KIND_TEMPLATE)
            old = next((x for x in raw["custom"] if x.get("id") == pid), {}) or {}
            if kind == KIND_ACTION:
                # 编辑表单不一定回传声明字段（PromptForm 只认识文案）：
                # 从已存条目补全，避免保存一次之后动作就"消失"。
                scope = str(item.get("action_scope") or old.get("action_scope") or "")
                mode = str(item.get("action_mode") or old.get("action_mode") or "")
                if (not pid.startswith(CUSTOM_ACTION_PREFIX)
                        or scope not in ACTION_SCOPES or mode not in ACTION_MODES):
                    raise ValueError(
                        "自定义动作需要 custom_ 开头的 id，以及合法的作用范围 / 结果处理")
            entry = {
                "id": pid, "kind": kind,
                "name": item.get("name") or "未命名提示词",
                "icon": item.get("icon") or "✨",
            }
            for k in FIELDS:
                entry[k] = item.get(k) or ("" if k != "user_template" else "{{input}}")
            if kind == KIND_ACTION:
                entry["action_scope"] = scope
                entry["action_mode"] = mode
            raw["custom"] = [x for x in raw["custom"] if x.get("id") != pid] + [entry]
        else:
            diff = {}
            for k in FIELDS:
                if k in item and (item.get(k) or "") != (base.get(k) or ""):
                    diff[k] = item.get(k) or ""
            for k in ("name", "icon"):
                if k in item and (item.get(k) or "") != (base.get(k) or ""):
                    diff[k] = item.get(k) or ""
            if diff:
                raw["overrides"][pid] = diff
            else:
                raw["overrides"].pop(pid, None)
        self._write(raw)
        return self.get(pid) or {}

    def _chat_save(self, pid: str, item: Dict[str, Any]) -> Dict[str, Any]:
        from .. import store
        cur = next((x for x in store.get_templates() if pid and x.get("id") == pid), None)
        if not pid:
            pid = store.uid()                   # 新建问答模板：宿主生成 id
        tpl = dict(cur or {})
        tpl.update({
            "id": pid,
            "kind": KIND_TEMPLATE,
            "name": item.get("name") or tpl.get("name") or "未命名模板",
            "icon": item.get("icon") or tpl.get("icon") or "✏️",
        })
        for k in FIELDS:
            if k in item:
                tpl[k] = item.get(k) or ""
        tpl.setdefault("user_template", "{{input}}")
        if cur is None:
            tpl["isBuiltin"] = False
        store.upsert_template(tpl)
        return self.get(pid) or {}

    def _save_chat_action(self, pid: str, item: Dict[str, Any]) -> Dict[str, Any]:
        """答案动作只写 overrides 差异，绝不 upsert 到 templates.json（DT-15）。"""
        base = next((x for x in CHAT_ANSWER_ACTIONS if x["id"] == pid), None)
        if base is None:
            raise ValueError("未知的答案动作提示词")
        raw = self._raw()
        diff = {}
        for k in FIELDS + ("name", "icon"):
            if k in item and (item.get(k) or "") != (base.get(k) or ""):
                diff[k] = item.get(k) or ""
        if diff:
            raw["overrides"][pid] = diff
        else:
            raw["overrides"].pop(pid, None)
        self._write(raw)
        return self.get(pid) or {}

    def remove(self, pid: str) -> bool:
        """删除。出厂项与出厂动作不删；用户自建动作可删（TA-17）。"""
        it = self.get(pid)
        if it is None or it.get("isBuiltin"):
            return False
        if (it.get("kind") == KIND_ACTION
                and not str(it.get("id") or "").startswith(CUSTOM_ACTION_PREFIX)):
            return False
        if self.app_id == CHAT:
            from .. import store
            store.delete_template(pid)
            return True
        raw = self._raw()
        rest = [x for x in raw["custom"] if x.get("id") != pid]
        if len(rest) == len(raw["custom"]):
            return False
        raw["custom"] = rest
        raw["overrides"].pop(pid, None)
        self._write(raw)
        return True

    def set_default(self, pid: str) -> bool:
        """设为默认模板（W1-T5）：同时最多一个，`pid` 为空 = 取消默认。

        只对问答模板有意义 —— 动作类提示词没有「新会话」概念，谈不上默认。
        """
        if self.app_id != CHAT or str(pid or "") in _chat_action_ids():
            # 答案动作没有「新会话默认」概念，更不能把动作 id 设成默认模板。
            return False
        from .. import store
        store.set_default_template(pid or None)
        return True

    def restore(self, pid: str) -> Dict[str, Any]:
        """恢复出厂文案（只对出厂项有意义）。"""
        if self.app_id == CHAT and str(pid or "") not in _chat_action_ids():
            from .. import store
            base = next((x for x in load_defaults(CHAT) if x["id"] == pid), None)
            if base is None:
                return {}
            cur = next((x for x in store.get_templates() if x.get("id") == pid), {})
            tpl = dict(cur)
            for k in FIELDS + ("name", "icon"):
                tpl[k] = base.get(k, "")
            store.upsert_template(tpl)
            return self.get(pid) or {}
        raw = self._raw()
        diff = raw["overrides"].pop(pid, None)
        if diff is not None:
            # 顺带清掉可能残留的自定义同名项（历史文件手动编辑才会出现）
            raw["custom"] = [x for x in raw["custom"] if x.get("id") != pid]
            self._write(raw)
        return self.get(pid) or {}

    def signature(self) -> str:
        """提示词指纹：页面用它判断「用户改过提示词后要不要重跑」。"""
        return "|".join(
            f"{x['id']}:{hash((x.get('system_prompt'), x.get('user_template'), x.get('output_schema_hint')))}"
            for x in self.items())


class PromptHub:
    """跨应用汇总（宿主管理界面用）。"""

    def __init__(self, apps):
        # apps: [(app_id, name, icon)]，顺序即界面分组顺序
        self.apps = list(apps)
        self._stores: Dict[str, PromptStore] = {}

    def store(self, app_id: str) -> PromptStore:
        if app_id not in self._stores:
            self._stores[app_id] = PromptStore(app_id)
        return self._stores[app_id]

    def label(self, app_id: str) -> str:
        for aid, name, _icon in self.apps:
            if aid == app_id:
                return name
        return app_id

    def icon(self, app_id: str) -> str:
        for aid, _name, icon in self.apps:
            if aid == app_id:
                return icon or "🧩"
        return "🧩"

    def all(self) -> List[Dict[str, Any]]:
        out = []
        for aid, _name, _icon in self.apps:
            for it in self.store(aid).items():
                it["app_name"] = self.label(aid)
                out.append(it)
        return out

    def count(self) -> int:
        return sum(len(self.store(aid).items()) for aid, _n, _i in self.apps)
