"""AI 文字助手：对当前编辑的文本做一次 AI 加工（PRD §19 / TA-1~TA-20）。

职责边界
- **有**：取文范围解析（含 TA-5 的段落降级与 TA-19 的显式整篇兜底）、内容要求渲染、
  提示词取用与缺失判定、只读降级、用户自建动作解析、采纳记录与只读聚合；
- **没有**：UI（浮条 / 命令面板 / 结果卡 / 统计卡在 `app/ui`）、线程与路由（`AIGateway`）、
  写入（应用自己的 `surface.apply`）。

应用只声明一个 `TextSurface`（五个方法），不再自己拼 messages、不再自己建 AI 面板。
动作是数据（`TextAction`），同一份声明同时喂给浮条、命令面板与快捷键。
"""
import json
import time
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .. import config
from . import storage
from .prompts import (ACTION_MODES, ACTION_SCOPES, CUSTOM_ACTION_PREFIX,
                      KIND_ACTION, RESERVED_VARIABLES, PromptStore)

# ---------------------------------------------------------------- 枚举
SCOPE_SELECTION = "selection"
SCOPE_PARAGRAPH = "paragraph"
SCOPE_DOCUMENT = "document"
SCOPES = ACTION_SCOPES

MODE_REPLACE = "replace"
MODE_INSERT = "insert"
MODE_APPEND = "append"
MODE_CLIPBOARD = "clipboard"
MODE_REPORT = "report"
MODES = ACTION_MODES


def is_readonly_result(mode: str) -> bool:
    """这个 mode 的结果**不该写回正文**：只读降级（clipboard）与诊断报告（report）。

    判定放在内核而不是让 UI 各写一遍：结果卡的主按钮文案、副「复制」按钮的
    显隐、采纳分支（复制并记账 vs 写回正文）判的是同一件事，两处各写一个
    `== MODE_CLIPBOARD` 早晚漂移——一旦漂移，「查错」的清单会被灌进正文。
    """
    return mode in (MODE_CLIPBOARD, MODE_REPORT)

# 内容要求的固定顺序与中文名（顺序即渲染顺序，不随 dict 插入序漂移）
CONSTRAINT_LABELS = (
    ("tone", "语气"),
    ("length", "篇幅"),
    ("language", "语言"),
    ("format", "格式"),
    ("must_keep", "必须保留"),
    ("must_avoid", "禁止出现"),
)
CONSTRAINT_KEYS = tuple(k for k, _ in CONSTRAINT_LABELS)

JOURNAL_MAX = 500


# ---------------------------------------------------------------- 异常
class AssistError(ValueError):
    """文字助手的可预期拒绝：都带一句能直接展示给用户的 hint。"""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.message = message
        self.hint = hint


class UnknownAction(AssistError):
    """动作 id 不在该 surface 的可用集里。"""


class MissingPrompt(AssistError):
    """动作没有对应的提示词 —— TA-4 要拦住的正是这种情况。"""


class EmptyInput(AssistError):
    """取文为空：没有选中、段落也是空的。"""


# ---------------------------------------------------------------- 动作
@dataclass(frozen=True)
class TextAction:
    """一个文本动作的声明（数据，不是按钮）。

    `scope` 决定取哪段文本，`mode` 决定结果怎么写回。两者都不该由 UI 层临时决定，
    否则同一个「润色」在浮条和菜单里会取到不同的范围。
    """

    id: str
    label: str
    alias: Tuple[str, ...] = ()
    scope: str = SCOPE_SELECTION
    mode: str = MODE_REPLACE
    stream: bool = True
    hint: str = ""

    def __post_init__(self):
        if not (self.id or "").strip():
            raise ValueError("TextAction.id 不能为空")
        if not (self.label or "").strip():
            raise ValueError(f"TextAction[{self.id}] label 不能为空")
        if self.scope not in SCOPES:
            raise ValueError(f"TextAction[{self.id}] scope 非法：{self.scope!r}")
        if self.mode not in MODES:
            raise ValueError(f"TextAction[{self.id}] mode 非法：{self.mode!r}")

    def matches(self, word: str) -> bool:
        w = (word or "").strip().lower()
        if not w:
            return False
        pool = (self.id, self.label) + tuple(self.alias)
        return any(w in str(x).lower() for x in pool)


# 跨应用通用的动作目录。
# id 必须沿用历史上已经发布的写法（notes 用 format/polish/summary/continue），
# 改 id 会让用户已经改过的提示词变成取不到的孤儿（PR-3 的差异存储按 id 对齐）。
CATALOG: Dict[str, TextAction] = {a.id: a for a in (
    TextAction("format", "智能排版", ("排版", "format"),
               SCOPE_DOCUMENT, MODE_REPLACE,
               hint="只调结构，信息不增不减"),
    TextAction("polish", "润色", ("polish", "通顺", "改通顺"),
               SCOPE_SELECTION, MODE_REPLACE,
               hint="只改表达，保留原意与事实"),
    TextAction("rewrite", "重写", ("rewrite", "换个说法", "改写"),
               SCOPE_SELECTION, MODE_REPLACE,
               hint="可改结构，保留意图与关键事实"),
    # 文案不叫「纠错」：纠错暗示修改行为，而它是零写入的诊断动作（TA-20）。
    TextAction("proofread", "查错", ("proofread", "查错", "纠错", "错别字",
                                     "拼写", "语义", "校对", "找错", "检查错误"),
               SCOPE_DOCUMENT, MODE_REPORT,
               hint="通读全文列出拼写与语义等错误，只出清单、不改正文"),
    TextAction("summary", "摘要", ("summarize", "总结", "提炼"),
               SCOPE_DOCUMENT, MODE_INSERT,
               hint="压缩为要点，插入到光标处"),
    TextAction("continue", "续写", ("continue", "接着写", "往下写"),
               SCOPE_DOCUMENT, MODE_APPEND,
               hint="承接末尾继续写，原文不动"),
    TextAction("translate", "翻译", ("translate", "译文"),
               SCOPE_SELECTION, MODE_REPLACE,
               hint="中英互译，专有名词与代码不动"),
)}


def catalog_actions() -> List[TextAction]:
    """内置动作（按声明顺序，供浮条/命令面板渲染）。"""
    return list(CATALOG.values())


def parse_custom_actions(items) -> List[TextAction]:
    """把提示词仓库里的用户自建动作条目解析成 `TextAction`（TA-17 / DT-14）。

    这是一道**入口侧校验**：手工改坏的 JSON、缺字段、非法枚举、与出厂动作
    撞 id 的条目一律跳过，绝不生成点了没反应的按钮（ERR-R4）。
    """
    out: List[TextAction] = []
    seen = set()
    for it in items or ():
        if not isinstance(it, dict) or it.get("isBuiltin"):
            continue
        if str(it.get("kind") or "") != KIND_ACTION:
            continue
        pid = str(it.get("id") or "").strip()
        scope = str(it.get("action_scope") or "")
        mode = str(it.get("action_mode") or "")
        if (not pid.startswith(CUSTOM_ACTION_PREFIX) or pid in CATALOG
                or pid in seen or scope not in SCOPES or mode not in MODES):
            continue
        label = str(it.get("name") or "").strip() or pid
        hint = str(it.get("output_schema_hint") or "").strip()
        try:
            # 自建动作与出厂动作同源：取文同样按 TA-21（有选中取选中、无选中取整篇），
            # 不再有「出厂动作能整篇、自建动作只改一段」这种看不见的差异。
            out.append(TextAction(pid, label, (label, "自建"), scope, mode,
                                 hint=hint or "用户自建动作"))
        except ValueError:
            continue
        seen.add(pid)
    return out


def resolve_action(surface, action, extra: Iterable[TextAction] = ()) -> TextAction:
    """把 id / 中文名 / TextAction 解析成该 surface 真正可用的动作。

    先查 surface 自己声明的集合（应用专属动作如「提取待办」在这里），
    再回退内置目录。`extra` 是内核从提示词仓库解析出的用户自建动作（TA-17）：
    它与出厂动作共用同一条执行链，不另开一条分支。
    找不到就抛 `UnknownAction`，绝不静默当成「原样返回」。
    """
    pool = (list(surface.actions) if surface.actions else list(CATALOG.values()))
    pool += list(extra or ())
    if isinstance(action, TextAction):
        if action.id not in {a.id for a in pool}:
            raise UnknownAction(
                f"「{surface.label}」不支持动作「{action.label}」",
                "换一个动作，或让应用补上这条动作声明")
        return action

    word = str(action or "").strip()
    if not word:
        raise UnknownAction("没有指定动作", "选择一个动作再试")
    for act in pool:
        if act.id == word:
            return act
    for act in pool:
        if act.matches(word):
            return act
    # 内置目录兜底：应用显式声明了 actions 时，内置动作依然可用（除非应用刻意收窄）
    for act in CATALOG.values():
        if act.id == word:
            return act
    for act in CATALOG.values():
        if act.matches(word):
            return act
    raise UnknownAction(f"未知动作：{word}", "从动作列表里选一个")


# ---------------------------------------------------------------- 文本表面
class TextSurface:
    """应用声明的文本上下文。子类只实现「这段文字是什么」。

    只读 surface（问答答案、AI 生成结果）也能接入：动作会自动降级为
    `clipboard`，结果只复制、不写回（TA-8）。
    """

    app_id = ""
    surface_id = ""          # 全局唯一，形如 "notes.body"
    label = ""               # 「笔记正文」
    readonly = False
    actions: Tuple[TextAction, ...] = ()   # 空 = 取内置目录全部
    # 就地建议（TA-15）：写一个动作 id（如 "continue"）表示这个文本面适合被就地续写；
    # 空串 = 不提供。为什么交给应用声明：清单 / 摘要类文本续写在语义上不成立，
    # 宿主不能替应用判断「哪种文字适合接着写」。
    ghost_action: str = ""

    # ---------- 取文 ----------
    def text(self) -> str:
        """全文。"""
        return ""

    def selection(self) -> str:
        """选中文本；没有选中返回空串（不要返回全文）。"""
        return ""

    def block(self) -> str:
        """光标所在段落；拿不到返回空串。"""
        return ""

    # ---------- 语义 ----------
    def constraints(self) -> Dict[str, Any]:
        """内容要求：tone / length / language / format / must_keep / must_avoid。"""
        return {}

    def variables(self) -> Dict[str, Any]:
        """本次 AI 加工的模板参数（TA-26 / v3.67，可选扩展）。

        默认空：v3.67 之前的 surface 一行都不用改。运行时注入由
        `MarkdownPreviewEditor.set_variables()` 提供，这里只负责把值交给内核。
        """
        return {}

    def auto_apply(self) -> bool:
        """可写回动作完成后是否直接覆盖正文（TA-27 / v3.68，可选扩展）。

        默认 `False`：结果卡确认（点「替换 / 插入」）仍是通用语义，问答
        答案区等只读面与 v3.68 之前的 surface 一行都不用改。返回 `True` 时
        `AssistHost.run()` 在流式完成后自动走 `_accept()` —— 仍是同一条
        `adopt()` 链路，revision 防误写与采纳记账逐条不变。
        """
        return False

    def widget(self):
        """本 surface 的主编辑控件（浮条据此定位、工具栏据此取动作）。

        返回 None 时宿主退化成「按焦点控件定位」，但那样在浮层场景下容易弹错位置，
        所以接入的应用应该实现它（多数情况就是 `return self.editor`）。
        """
        return None

    def revision(self) -> str:
        """内容版本（TA-11）：plan 记下它，采纳前比对。

        为什么需要：结果卡是浮层，用户完全可能在看结果的十几秒里切了另一条笔记、
        或又改了几笔。此时把答案写回去，覆盖的是**别的内容**——这是不可撤销的，
        比「白跑一次请求」严重得多。默认空串表示不校验（只读文本、一次性控件）。
        """
        return ""

    def owns(self, widget) -> bool:
        """这个 QWidget 是否属于本 surface（宿主据此决定浮条出现位置）。"""
        w = self.widget()
        if w is None or widget is None:
            return False
        # 复合控件（图片编辑器之类）的焦点可能落在内部子控件上，所以要判祖先
        return widget is w or (hasattr(w, "isAncestorOf") and w.isAncestorOf(widget))

    # ---------- 回写 ----------
    def apply(self, text: str, mode: str) -> bool:
        """把结果写回。只读 surface 不实现（返回 False）。"""
        return False

    # ---------- 自省 ----------
    def available_actions(self) -> List[TextAction]:
        return list(self.actions) if self.actions else list(CATALOG.values())


def validate_surface(surface) -> List[str]:
    """surface 声明是否合法；返回问题列表（空 = 通过）。"""
    errs: List[str] = []
    sid = str(getattr(surface, "surface_id", "") or "")
    if not sid:
        errs.append("surface_id 不能为空")
    elif "." not in sid:
        errs.append(f"surface_id 建议写成「应用.区域」：{sid}")
    if not str(getattr(surface, "label", "") or "").strip():
        errs.append(f"「{sid or '?'}」缺少 label")
    if not str(getattr(surface, "app_id", "") or "").strip():
        errs.append(f"「{sid or '?'}」缺少 app_id")
    seen = set()
    for act in getattr(surface, "actions", ()) or ():
        if act.id in seen:
            errs.append(f"「{sid}」动作 id 重复：{act.id}")
        seen.add(act.id)
    ghost = str(getattr(surface, "ghost_action", "") or "")
    if ghost:
        try:
            pool = {a.id for a in surface.available_actions()}
        except Exception:                  # noqa: BLE001 - 声明异常不该让 attach 崩
            pool = set(CATALOG)
        if ghost not in pool:
            errs.append(f"「{sid}」ghost_action「{ghost}」不在可用动作里")
    return errs


# ---------------------------------------------------------------- 注册表
class TextHub:
    """surface 注册表 + 焦点归属判定。

    宿主只持有它，不 import 任何具体 surface；应用通过 `AppContext.text_ai`
    注册自己的 surface。用弱引用持有，页面销毁后不留悬挂引用。
    """

    def __init__(self):
        self._refs: Dict[str, Any] = {}
        self._strong: Dict[str, Any] = {}
        self.problems: List[str] = []

    # ---------- 生命周期 ----------
    def attach(self, surface) -> bool:
        errs = validate_surface(surface)
        if errs:
            self.problems.extend(errs)
            return False
        if surface.surface_id in self._live():
            self.problems.append(f"surface_id 重复注册：{surface.surface_id}")
            return False
        try:
            self._refs[surface.surface_id] = weakref.ref(surface)
        except TypeError:                       # 定义了 __slots__ 且无 __weakref__
            self._strong[surface.surface_id] = surface
        return True

    def detach(self, surface) -> bool:
        sid = surface if isinstance(surface, str) else getattr(surface, "surface_id", "")
        hit = self._refs.pop(sid, None) is not None
        hit = self._strong.pop(sid, None) is not None or hit
        return hit

    def get(self, surface_id: str) -> Optional[TextSurface]:
        return self._live().get(surface_id)

    def all(self) -> List[TextSurface]:
        return list(self._live().values())

    def owner_of(self, widget) -> Optional[TextSurface]:
        """焦点控件属于哪个 surface；没有就返回 None（宿主据此不弹浮条）。"""
        if widget is None:
            return None
        for surface in self._live().values():
            try:
                if surface.owns(widget):
                    return surface
            except Exception:                  # noqa: BLE001 - 单个 surface 出错不该影响其它
                continue
        return None

    def _live(self) -> Dict[str, TextSurface]:
        out: Dict[str, TextSurface] = {}
        for sid, ref in list(self._refs.items()):
            obj = ref() if callable(ref) else None
            if obj is None:
                self._refs.pop(sid, None)
            else:
                out[sid] = obj
        out.update(self._strong)
        return out


# ---------------------------------------------------------------- 取文与拼装
def resolve_body(surface, scope: str) -> Tuple[str, str]:
    """按 scope 取文；返回 `(正文, 实际使用的范围)`。

    TA-5 / TA-21（v3.58 反转）：只有两条默认——
    - **有选中 → 只取选中**：用户选了一段却看到整篇被改，是这类功能最典型的事故；
    - **无选中 → 取整篇**：用户什么都没选时，期望的是「处理整篇」，而不是
      「处理光标碰巧所在的那一行」。v3.49~v3.57 的段落降级在笔记里等于「只改一句话」，
      已经让「重写」「润色」两次表现成「只应答一行」。

    `paragraph` 只在动作显式声明 `scope=paragraph` 时才走，不再做任何隐式兜底。
    `text()` 会把 surface 的 `_scope` 记成 document，采纳时按同一范围整篇替换。
    """
    if scope == SCOPE_DOCUMENT:
        return (surface.text() or ""), SCOPE_DOCUMENT

    if scope == SCOPE_PARAGRAPH:
        blk = surface.block() or ""
        if blk.strip():
            return blk, SCOPE_PARAGRAPH
        return (surface.selection() or ""), SCOPE_SELECTION

    sel = (surface.selection() or "")
    if sel.strip():
        return _clean(sel), SCOPE_SELECTION
    whole = surface.text() or ""
    if whole.strip():
        return _clean(whole), SCOPE_DOCUMENT
    return "", SCOPE_SELECTION


def _clean(text: str) -> str:
    """Qt 的选区用 U+2029 表示段落分隔，送模型前换回换行。"""
    return (text or "").replace("\u2029", "\n")


def validate_constraints(data: Optional[Dict[str, Any]]) -> List[str]:
    """返回无法识别的内容要求键（自检用；运行期直接忽略，不阻断请求）。"""
    if not isinstance(data, dict):
        return ["内容要求必须是 dict"]
    return [k for k in data.keys() if k not in CONSTRAINT_KEYS]


def render_constraints(data: Optional[Dict[str, Any]], label: str = "") -> str:
    """把内容要求渲染成一段自然语言（模型对自然语言的服从度高于 JSON）。"""
    if not isinstance(data, dict) or not data:
        return ""
    rows: List[str] = []
    for key, name in CONSTRAINT_LABELS:
        val = data.get(key)
        if val is None:
            continue
        if isinstance(val, (list, tuple, set)):
            parts = [str(x).strip() for x in val if str(x).strip()]
            if not parts:
                continue
            val = "、".join(parts)
        val = str(val).strip()
        if not val:
            continue
        rows.append(f"- {name}：{val}")
    if not rows:
        return ""
    head = f"内容要求（由「{label}」声明，必须遵守）：" if label else "内容要求（必须遵守）："
    return head + "\n" + "\n".join(rows)


def surface_variables(surface, action) -> Tuple[Dict[str, str], Dict[str, str]]:
    """返回 (应用声明的变量, 合并保留字后的变量)（TA-26）。

    旧 surface 没有 `variables()` 时按空处理，不抛异常；保留字由宿主注入，
    应用变量不得覆盖 `input` / `label` / `app_id` / `action`。
    """
    app_vars: Dict[str, str] = {}
    getter = getattr(surface, "variables", None)
    if callable(getter):
        try:
            raw = getter() or {}
        except Exception:  # noqa: BLE001
            raw = {}
        if isinstance(raw, dict):
            app_vars = {str(k): "" if v is None else str(v)
                        for k, v in raw.items()
                        if str(k) not in RESERVED_VARIABLES}
    merged = dict(app_vars)
    merged.update({
        "label": str(getattr(surface, "label", "") or ""),
        "app_id": str(getattr(surface, "app_id", "") or ""),
        "action": str(getattr(action, "label", "") or ""),
    })
    return app_vars, merged


def render_variable_hint(variables) -> str:
    """把应用变量列进 system：模板没写 `{{key}}` 也能收到本次参数。"""
    if not isinstance(variables, dict) or not variables:
        return ""
    rows = [f"- {k}：{v}" for k, v in sorted(variables.items())
            if str(k) and str(v)]
    if not rows:
        return ""
    return "本次参数（由应用注入，必须遵守）：\n" + "\n".join(rows)


def assemble_system(base: str, surface, action: TextAction) -> str:
    """system = 应用的提示词 + 应用声明的内容要求。"""
    parts: List[str] = []
    b = (base or "").strip()
    if b:
        parts.append(b)
    c = render_constraints(surface.constraints(), surface.label)
    if c:
        parts.append(c)
    return "\n\n".join(parts)


# ---------------------------------------------------------------- 一次加工
@dataclass
class AssistPlan:
    """一次待执行的加工：取文、动作、拼好的 messages 都在这里，UI 只读。"""

    surface: TextSurface
    action: TextAction
    body: str
    scope_used: str
    mode: str
    messages: List[Dict[str, str]] = field(default_factory=list)
    started_at: float = 0.0
    stamp: str = ""                     # 取文时的内容版本（TA-11）

    @property
    def chars_in(self) -> int:
        return len(self.body)


class TextAssistant:
    """文字助手的执行链：取文 → 拼装 → 请求 → 采纳 → 记录。

    不 import `app.ui`；不认识任何具体应用；不决定界面长什么样。
    """

    def __init__(self, gateway=None, journal_path=None, journal_limit: int = JOURNAL_MAX):
        self.gateway = gateway
        self.journal_path = Path(journal_path) if journal_path else (
            Path(config.DATA_DIR) / "text_ai_log.json")
        self.journal_limit = max(1, int(journal_limit))
        self._stores: Dict[str, PromptStore] = {}

    # ---------- 可用动作 ----------
    def store_for(self, surface) -> PromptStore:
        """按 app_id 缓存提示词仓库：每次选中都读一遍盘会抖。"""
        aid = str(getattr(surface, "app_id", "") or "")
        store = self._stores.get(aid)
        if store is None:
            store = PromptStore(aid)
            self._stores[aid] = store
        return store

    def custom_actions(self, surface) -> List[TextAction]:
        """该应用的用户自建动作（读盘失败按空表，不影响出厂动作）。"""
        try:
            return parse_custom_actions(self.store_for(surface).items("action"))
        except Exception:                       # noqa: BLE001
            return []

    def actions_for(self, surface) -> List[TextAction]:
        """本次真正能用的动作 = (surface 声明或内置目录 + 用户自建动作) ∩ 真有提示词。

        TA-4 / TA-13 的入口侧版本：只声明了 4 条提示词的应用，不该在浮条上
        摆出 6 个按钮；用户自建动作也走同一份过滤（TA-17）。过滤放在内核，
        浮条 / ✨ 菜单 / 命令面板 / 计划执行不用各写一遍。
        """
        store = self.store_for(surface)
        try:
            # 一次 `items()` 取全表，不要逐条 `get()`：后者每条都重新读一遍盘，
            # 而这段代码在「鼠标一选中」就执行。
            items = store.items("action")
            have = {x["id"] for x in items if isinstance(x, dict)}
        except Exception:                      # noqa: BLE001 - 读不出来就退回声明本身
            return list(surface.available_actions())
        pool = list(surface.available_actions()) + parse_custom_actions(items)
        return [a for a in pool if a.id in have]

    def ghost_action_for(self, surface):
        """就地建议能不能用（TA-15）：应用声明 ∩ 真有提示词 ∩ 可写。

        宿主按一次快捷键就问这里，别自己拼判断条件——否则「声明了 continue
        但这个应用没写这条提示词」会变成一次点了没反应的死请求。
        """
        aid = str(getattr(surface, "ghost_action", "") or "")
        if not aid or getattr(surface, "readonly", False):
            return None
        try:
            return next((a for a in self.actions_for(surface) if a.id == aid), None)
        except Exception:                  # noqa: BLE001
            return None

    # ---------- 计划 ----------
    def plan(self, surface, action) -> AssistPlan:
        act = resolve_action(surface, action, extra=self.custom_actions(surface))
        body, used = resolve_body(surface, act.scope)
        if not body.strip():
            raise EmptyInput(
                "没有可加工的文本",
                "先写点内容，或选中要处理的文字")

        store = self.store_for(surface)
        if store.get(act.id) is None:
            # `PromptStore.prompt()` 缺失时会静默退化成「正文原样发出」——
            # 那等于点了按钮什么也没做。这里必须拦成显式错误（TA-4）。
            raise MissingPrompt(
                f"「{surface.label}」没有声明动作「{act.label}」的提示词",
                f"在应用面板的提示词分区里补一条 id={act.id} 的动作")

        app_vars, variables = surface_variables(surface, act)
        p = store.prompt(act.id, body, variables=variables)
        system = assemble_system(p["system"], surface, act)
        hint = render_variable_hint(app_vars)
        if hint:
            system = f"{system}\n\n{hint}".strip()
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": p["user"]})

        mode = MODE_CLIPBOARD if surface.readonly else act.mode
        stamp = str(surface.revision() or "")
        return AssistPlan(surface=surface, action=act, body=body, scope_used=used,
                          mode=mode, messages=messages, stamp=stamp)

    # ---------- 请求 ----------
    def start(self, plan: AssistPlan, gateway=None):
        gw = gateway or self.gateway
        if gw is None:
            raise RuntimeError("TextAssistant 没有可用的 AIGateway")
        plan.started_at = time.monotonic()
        task = gw.run(plan.messages, app_id=plan.surface.app_id)
        task.start()
        return task

    # ---------- 采纳 ----------
    def adopt(self, plan: AssistPlan, text: str) -> Dict[str, Any]:
        """写回并记账。只读 surface 不写（mode 已是 clipboard，由壳负责复制）。"""
        text = text or ""
        ok = False
        error = ""
        stale = False
        if plan.surface.readonly:
            error = "只读文本不写回"
        elif plan.mode == MODE_REPORT:
            # TA-20：报告是「关于正文的清单」，不是正文的替身——写回去等于
            # 把审查结果污染进原文。复制即采纳，走 adopt_clipboard()。
            error = "报告类结果不写回正文"
        elif not text.strip():
            error = "结果为空"
        elif plan.stamp and str(plan.surface.revision() or "") not in ("", plan.stamp):
            # TA-11：取文之后正文变了，就不写。宁可让用户重新生成一次，
            # 也不能把这段答案盖到另一条笔记/另一段文字上。
            stale = True
            error = "正文在生成期间已变化，未写回"
        else:
            try:
                ok = bool(plan.surface.apply(text, plan.mode))
                if not ok:
                    error = "应用拒绝写入"
            except Exception as e:              # noqa: BLE001 - 写入失败要有落点，不能抛给 UI
                error = f"{type(e).__name__}: {e}"

        logged = self._record(plan, text, ok)
        return {"ok": ok, "mode": plan.mode, "chars_out": len(text),
                "error": error, "stale": stale, "logged": logged}

    def dismiss(self, plan: AssistPlan) -> bool:
        """放弃也要记一条 `adopted=false`（TA-15）。

        只记采纳的话，采纳率的分母是假的——用户看了一眼不要，在日志里等于
        这次请求从没发生，采纳率面板会一直显示 100%。
        """
        return self._record(plan, "", False) if plan is not None else False

    def adopt_clipboard(self, plan: AssistPlan, text: str) -> Dict[str, Any]:
        """不写回结果的「采纳」= 复制（TA-8 / TA-18 / TA-20）。

        `adopt()` 对 readonly surface 与 report 模式都会刻意返回 `ok=False`
        （它们不写回）；但用户点了「复制结果 / 复制清单」就是采纳了这次建议，
        采纳率必须算上它。这里不写回、不动 surface，只记一条 `adopted=true`。
        """
        text = text or ""
        logged = self._record(plan, text, True)
        return {"ok": True, "mode": plan.mode, "chars_out": len(text),
                "error": "", "stale": False, "logged": logged}

    # ---------- 日志（只记元数据，不记原文） ----------
    def _record(self, plan: AssistPlan, text: str, adopted: bool) -> bool:
        ms = int((time.monotonic() - plan.started_at) * 1000) if plan.started_at else 0
        return self._append({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "app": plan.surface.app_id,
            "surface": plan.surface.surface_id,
            "action": plan.action.id,
            "action_label": plan.action.label,
            "scope": plan.scope_used,
            "chars_in": plan.chars_in,
            "chars_out": len(text),
            "ms": ms,
            "adopted": bool(adopted),
            "mode": plan.mode,
        })

    def read_journal(self) -> List[Dict[str, Any]]:
        try:
            raw = json.loads(Path(self.journal_path).read_text("utf-8"))
        except Exception:                       # noqa: BLE001 - 缺失/畸形都当空表
            return []
        return [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []

    def _append(self, rec: Dict[str, Any]) -> bool:
        try:
            data = self.read_journal()
            data.append(rec)
            data = data[-self.journal_limit:]
            storage.atomic_write(self.journal_path,
                                 json.dumps(data, ensure_ascii=False, indent=1))
            return True
        except Exception:                       # noqa: BLE001 - 记账失败不影响采纳结果
            return False

    # ---------- 统计（只读聚合，TA-16） ----------
    def stats(self) -> Dict[str, Any]:
        """把日志聚合成设置页统计卡要的形状。

        纯读、不写盘、不缓存：日志是唯一真源，UI 不做第二份统计。字段畸形
        （缺键 / 字符串数字 / 未知动作 id）一律按 0 或 id 本身处理，绝不因为
        一条历史脏记录让整个设置页打不开（与 read_journal 的安全回退一致）。
        """
        rows = self.read_journal()
        total = adopted = 0
        ms_sum = chars_sum = 0
        by_action: Dict[str, List[int]] = {}
        by_app: Dict[str, List[int]] = {}
        action_labels: Dict[str, str] = {}
        last_ts = ""

        def num(v) -> int:
            try:
                return max(0, int(v))
            except (TypeError, ValueError):
                return 0

        for r in rows:
            total += 1
            ok = 1 if r.get("adopted") is True else 0
            adopted += ok
            ms_sum += num(r.get("ms"))
            chars_sum += num(r.get("chars_in"))
            ts = str(r.get("ts") or "")
            if ts > last_ts:
                last_ts = ts
            aid = str(r.get("action") or "")
            app = str(r.get("app") or "")
            label = str(r.get("action_label") or "").strip()
            if label and aid and aid not in action_labels:
                action_labels[aid] = label
            a = by_action.setdefault(aid, [0, 0])
            a[0] += 1
            a[1] += ok
            b = by_app.setdefault(app, [0, 0])
            b[0] += 1
            b[1] += ok

        def pack(d, with_label: bool) -> List[Dict[str, Any]]:
            out = []
            for key, (n, yes) in d.items():
                item: Dict[str, Any] = {
                    "id": key, "total": n, "adopted": yes,
                    "rate": (yes / n if n else None),
                }
                if with_label:
                    # 用户自建动作优先显示用户起的名字；旧日志没有 label 字段时
                    # 退回内置目录，再退回 id（DT-12：日志不含任何正文片段）。
                    item["label"] = (action_labels.get(key)
                                     or (CATALOG[key].label if key in CATALOG else key))
                out.append(item)
            return sorted(out, key=lambda x: (-x["total"], x["id"]))

        return {
            "total": total,
            "adopted": adopted,
            "dismissed": total - adopted,
            "rate": (adopted / total if total else None),
            "apps": len(by_app),
            "avg_ms": int(ms_sum / total) if total else 0,
            "avg_chars": int(chars_sum / total) if total else 0,
            "last_ts": last_ts,
            "limit": self.journal_limit,
            "by_action": pack(by_action, True),
            "by_app": pack(by_app, False),
        }

    def clear_journal(self) -> bool:
        """清空统计（设置页二次确认后才调用）：只删元数据日志，不碰正文 / 会话。

        写空数组而不是删文件：下次 `_append` 仍走同一条 atomic_write 路径，
        也避免「文件不存在」和「刚刚清空」在界面上表现不一致。
        """
        try:
            storage.atomic_write(self.journal_path, "[]")
            return True
        except Exception:                       # noqa: BLE001 - 清空失败要有返回值，不抛给 UI
            return False
