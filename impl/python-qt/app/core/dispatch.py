"""统一输入分流（PRD §20 / CD-1~CD-14）。

只回答一个问题：**这次输入该去哪**——问答（ask）、笔记（note）还是备忘（memo）。

- 规则与问句启发式同步命中，零网络；只有都不命中才发起一次小模型分类。
- 分类失败一律回退 `ask`：宁可把一句像笔记的话先当问题回答，也不能吞掉输入。
- 本模块**不落库**：笔记 / 备忘由应用页面的 `ingest` 自己写（APP-R4 / D6）。
- 不 import ui / apps；AI 只走 `AIGateway`（APP-R1）。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from .. import config
from .storage import JsonDoc
from .textutil import derive_title

KINDS = ("ask", "note", "memo")
CONFIDENCE_FLOOR = 0.60
CLASSIFY_TIMEOUT_MS = 4000
MAX_INPUT_CHARS = 600
LOG_LIMIT = 200

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.S | re.I)

# 显式前缀：(正则, kind, 是否剥掉前缀)。顺序即优先级，规则命中后不再看启发式。
_RULES = (
    (re.compile(r"^#笔记\s+"), "note", True),
    (re.compile(r"^/note\s+", re.I), "note", True),
    (re.compile(r"^(?:笔记)[：:，,\s]+"), "note", True),
    (re.compile(r"^/memo\s+", re.I), "memo", True),
    (re.compile(r"^(?:帮我|给我|请)?(?:备忘|待办|提醒我|提醒|todo)[：:，,\s]+", re.I), "memo", True),
    (re.compile(r"^- \[ \]"), "memo", True),
    (re.compile(r"^(?:问一下|请问|帮我查|查一下)[：:，,\s]+"), "ask", True),
)

# 泛记录前缀：用户只说「记一下 / 先记下来」，没说记成笔记还是备忘。
# 这类不能一刀切成 note——「记一下：下周三下午三点对齐规范」是备忘，
# 「记一下：昨天开会决定方案 B」才是笔记。剥掉前缀后按内容判。
_AUTO_RECORD_RE = re.compile(
    r"^(?:帮我|给我|请)?(?:先记一下|先记下来|记下来|记一下|记下|记录|记住)[：:，,\s]+")
_NOTE_TARGET_RE = re.compile(
    r"^(?:帮我|给我|请)?(?:把(?:这段|这个|一下)?)?"
    r"(?:记到|记进|存到|存进|存为|保存为)(?:我的)?笔记(?:里|中)?[：:，,\s]*")
_MEMO_TARGET_RE = re.compile(
    r"^(?:帮我|给我|请)?(?:把(?:这段|这个|一下)?)?"
    r"(?:记到|记进|存到|存进|存为|保存为)(?:我的)?(?:备忘|待办)(?:里|中)?[：:，,\s]*")

# 泛记录里判断「是不是未来要做的事」：未来时间 + 截止/提醒/安排，或明确的待办动词。
# 刻意不把「今天/昨天/周五」单独当信号——「记一下：昨天开会决定…」是笔记不是备忘。
_MEMO_CUE_RE = re.compile(
    r"(明天|后天|大后天|下周|下个?月|下星期)"
    r"|(周[一二三四五六日天].{0,10}?(?:前|之前|上午|下午|晚上|\d{1,2}\s*[点:：]))"
    r"|(截[止至]|deadline|记得|别忘|提醒|预约|安排|待办)", re.I)

# 问句 / 请求启发式：命中即 ask，不联网。刻意不含「写 / 生成 / 给个」——
# 「写下今天的想法」是笔记、「写一封邮件」是请求，靠这几个词分不干净，交给小模型。
_QUESTION_RE = re.compile(
    r"^(?:什么|怎么|怎样|为什么|为何|如何|哪|谁|何时|几时|多少|是否|能不能|"
    r"可不可以|有没有|请问|帮我|请|解释|说明|总结|翻译|改写|润色|纠错|查|搜索|"
    r"列出|对比|分析|推荐|看看)"
)

CLASSIFY_SYSTEM = """你是输入分诊器。判断用户这段输入应该被「回答」还是「保存」，可以同时给出两类动作。只输出一个 JSON 对象，不要代码围栏，不要解释：
{"actions":[{"type":"answer|note|memo","confidence":0.0,"title":"","body":""}],"reason":"question|record|task|mixed"}

判定规则：
1. actions 必须有 1~2 个，type 不能重复。
2. answer：用户要你产出内容或给出判断——回答问题、解释、总结、改写、翻译、检索、比较、建议、分析。哪怕前面贴了一大段材料，只要末尾让你处理它（如“帮我总结这段”），也要给 answer。
3. note：用户自己提供的、值得长期保存的内容——记录、想法、会议纪要、资料、摘抄、结论、待验证的问题。包括“先记下来：为什么……”这种把问题本身存档的情况。
4. memo：未来要去做、要去、要记得的事——带时间、截止、提醒、待办、预约、安排。
5. 不要因为出现时间词就判 memo：记录已经发生的事（“昨天开会决定……”）是 note；指向未来行动（“下周三交材料”）才是 memo。
6. 不要因为句子以问号结尾就判 answer；用户明确在记录一个问题时（“先记下来：为什么……”），判 note。
7. 既要你处理、又要保存 → answer + note/memo 两个动作；拿不准时只给 answer 且 confidence<=0.4。
8. title 只对 note/memo 填：原文首句，≤40 字，不改写、不加冒号。
9. body 只对 note/memo 有意义：必须是原文的连续片段，不得改写；留空表示整段原文。
10. reason：只有 answer→question，只有保存→record/task，混合→mixed。

示例：
输入：明天下午三点和影像科对齐标注规范
输出：{"actions":[{"type":"memo","confidence":0.92,"title":"明天下午三点和影像科对齐标注规范","body":""}],"reason":"task"}
输入：昨天开会决定采用方案 B
输出：{"actions":[{"type":"note","confidence":0.90,"title":"昨天开会决定采用方案 B","body":""}],"reason":"record"}
输入：把方案 B 发给张总
输出：{"actions":[{"type":"memo","confidence":0.90,"title":"把方案 B 发给张总","body":""}],"reason":"task"}
输入：方案 B 和方案 C 有什么区别？
输出：{"actions":[{"type":"answer","confidence":0.95,"title":"","body":""}],"reason":"question"}
输入：先记下来：FFR 指标为什么分设备
输出：{"actions":[{"type":"note","confidence":0.85,"title":"FFR 指标为什么分设备","body":""}],"reason":"record"}
输入：帮我总结这段会议记录
输出：{"actions":[{"type":"answer","confidence":0.95,"title":"","body":""}],"reason":"question"}
输入：记下这个结论并解释为什么：方案 B 更稳
输出：{"actions":[{"type":"answer","confidence":0.90,"title":"","body":""},{"type":"note","confidence":0.88,"title":"方案 B 更稳","body":"方案 B 更稳"}],"reason":"mixed"}
输入：周五前把 FFR 文档发给张总
输出：{"actions":[{"type":"memo","confidence":0.92,"title":"周五前把 FFR 文档发给张总","body":""}],"reason":"task"}"""


@dataclass(frozen=True)
class Action:
    """分流建议中的一个动作（一次输入最多 2 个）。"""

    type: str                          # ask | note | memo
    confidence: float = 0.0
    title: str = ""
    body: str = ""                     # 空 = 整段原文；非空必须是原文的连续片段


@dataclass(frozen=True)
class Route:
    """一次分流的结论。

    `kind` 是主动作（有 answer 时优先 answer，否则是唯一的保存动作），保留给日志与
    兼容调用方；`actions` 才是完整建议（可能 answer + note/memo）。
    `suggestions` 是“没被自动执行、但建议用户一键保存”的 kind。
    """

    kind: str
    confidence: float = 0.0
    title: str = ""
    body: str = ""
    decision: str = "fallback"          # rule | heuristic | llm | fallback | forced | user
    actions: tuple = ()
    suggestions: tuple = ()

    def all_actions(self):
        if self.actions:
            return self.actions
        return (Action(self.kind, self.confidence, self.title, self.body),)


def fallback_route(text: str = "", suggestions=()) -> Route:
    """任何失败都回退问答：答错的代价最小，吞输入不可接受（D7）。"""
    return Route(kind="ask", confidence=0.0, body=text, decision="fallback",
                 suggestions=tuple(suggestions))


def apply_floor(route: Route) -> Route:
    """置信门槛（CD-6）：单动作 note / memo 低于 0.60 回退问答，并留下“可存”建议。"""
    if route.actions and len(route.actions) > 1:
        return route                    # 多动作的逐项门槛交给 Controller 的策略层
    if route.kind in ("note", "memo") and route.confidence < CONFIDENCE_FLOOR:
        return Route(kind="ask", confidence=0.0, body=route.body, decision="fallback",
                     suggestions=(route.kind,))
    return route


def _looks_like_question(text: str) -> bool:
    t = text.rstrip()
    if t.endswith("?") or t.endswith("？"):
        return True
    return bool(_QUESTION_RE.match(t))


def _sample_text(text: str) -> str:
    """分类取样：长输入取「头 400 + 尾 200」。

    只截前 600 会漏掉末尾指令——用户贴 2000 字材料再在最后写「帮我总结这段」，
    只看开头会把整段判成 note。取头也取尾，两头都能看到意图。
    """
    t = (text or "").strip()
    if len(t) <= MAX_INPUT_CHARS:
        return t
    return t[:400] + "\n……\n" + t[-200:]


def quick_route(text: str) -> Optional[Route]:
    """同步分流：规则 → 问句启发式。未命中返回 None（交给小模型）。"""
    if not text or not text.strip():
        return None
    t = text.strip()

    # 1) 泛记录前缀：剥掉后按内容判 note / memo（「记一下」不等于「笔记」）
    m = _AUTO_RECORD_RE.match(t)
    if m:
        body = t[m.end():].strip()
        if body:
            kind = "memo" if _MEMO_CUE_RE.search(body) else "note"
            title = derive_title(body)
            return Route(kind=kind, confidence=1.0, title=title, body=body, decision="rule")

    # 2) 「记到笔记 / 记到备忘」这类明确落点
    for rx, kind in ((_NOTE_TARGET_RE, "note"), (_MEMO_TARGET_RE, "memo")):
        m = rx.match(t)
        if m:
            body = t[m.end():].strip()
            if body:
                title = derive_title(body)
                return Route(kind=kind, confidence=1.0, title=title, body=body, decision="rule")

    # 3) 固定前缀
    for rx, kind, strip_prefix in _RULES:
        m = rx.match(t)
        if not m:
            continue
        body = t[m.end():].strip() if strip_prefix else t
        if not body:
            continue          # 只有前缀（“记一下：”）不构成一次捕获，交给启发式 / 小模型
        title = derive_title(body) if kind != "ask" else ""
        return Route(kind=kind, confidence=1.0, title=title, body=body, decision="rule")
    if _looks_like_question(t):
        return Route(kind="ask", confidence=0.90, body=t, decision="heuristic")
    return None


def _action_from(raw) -> Optional[Action]:
    """把一条动作 JSON 变成 Action；任何字段非法都返回 None。"""
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("type") or raw.get("kind") or "").strip().lower()
    if kind == "answer":              # 契约里叫 answer，内部统一叫 ask
        kind = "ask"
    if kind not in KINDS:
        return None
    conf = raw.get("confidence")
    if isinstance(conf, bool) or not isinstance(conf, (int, float)):
        return None
    conf = max(0.0, min(1.0, round(float(conf), 2)))
    title = raw.get("title")
    title = "" if title is None else title
    if not isinstance(title, str):
        return None
    body = raw.get("body")
    body = "" if body is None else body
    if not isinstance(body, str):
        return None
    if kind == "ask":
        title, body = "", ""
    return Action(kind, conf, " ".join(title.split())[:40], body.strip())


def parse_reply(raw: str) -> Optional[Route]:
    """解析小模型输出：支持 actions[]（1~2 条）与旧的单 kind 格式。非法返回 None。"""
    if not raw or not str(raw).strip():
        return None
    text = str(raw).strip()
    m = _FENCE_RE.match(text)
    candidate = m.group(1) if m else text
    try:
        payload = json.loads(candidate)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None

    items = payload.get("actions")
    if isinstance(items, list):
        if not 1 <= len(items) <= 2:
            return None
        actions = []
        for item in items:
            act = _action_from(item)
            if act is None:
                return None
            actions.append(act)
        kinds = [a.type for a in actions]
        if len(set(kinds)) != len(kinds):
            return None                    # 同一类型不能出现两次
        if len(actions) == 2 and all(a.type in ("note", "memo") for a in actions):
            return None                    # 两个保存动作无法同时执行，交回退处理
        primary = next((a for a in actions if a.type == "ask"), actions[0])
        return Route(kind=primary.type, confidence=primary.confidence,
                     title=primary.title, body=primary.body, decision="llm",
                     actions=tuple(actions))

    act = _action_from(payload)            # 兼容旧版单 kind 输出
    if act is None:
        return None
    return Route(kind=act.type, confidence=act.confidence, title=act.title,
                 body=act.body, decision="llm")


class Classifier(QObject):
    """一次小模型分类（≤3s）。

    与 `AIGateway.run_once` 共用同一条模型路由；超时 / 非法输出 / 失败都只发一次
    `routed(fallback)`，不会既报结果又报错。
    """

    routed = pyqtSignal(object)

    def __init__(self, gateway, parent=None):
        super().__init__(parent if isinstance(parent, QObject) else None)
        self._gateway = gateway
        self._task = None
        self._settled = True
        self._attempt = 0                       # 每次 classify 一个编号：旧任务迟到的终态必须作废
        self._timer_attempt = -1            # 3s 超时属于哪一次 attempt（防止旧 timeout 打到新请求）
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)

    def classify(self, text: str, context=()):
        self.cancel()
        self._attempt += 1
        attempt = self._attempt
        self._settled = False
        body = (text or "").strip()
        system = CLASSIFY_SYSTEM
        items = [str(c).strip() for c in (context or ()) if str(c).strip()]
        if items:
            system += ("\n\n本地相关上下文（仅供判断，不要复述、不要编造）：\n"
                       + "\n".join(f"- {c}" for c in items[:6]))
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": _sample_text(body)},
        ]
        try:
            task = self._gateway.run_once(messages, app_id="capture", timeout=6,
                                          temperature=0.0)
            self._task = task
            # 闭包绑定这一次的 task 与编号：cancel 之后旧任务的 done/failed 一律作废
            task.done.connect(lambda t, m, a=attempt, tk=task: self._on_done(tk, a, t, m))
            task.failed.connect(lambda e, a=attempt, tk=task: self._on_failed(tk, a, e))
            self._timer_attempt = attempt
            self._timer.start(CLASSIFY_TIMEOUT_MS)
            task.start()
        except Exception:               # noqa: BLE001 - 网关异常不得让入口卡死
            # 异步回退：保证 classify() 返回时不会已同步 settle（同栈 emit 会把
            # 快速条从 routing 直接推进到终态，调用方拿到的 "routing" 就成了假状态）
            QTimer.singleShot(0, lambda a=attempt: self._finish(fallback_route(), a))

    def cancel(self):
        """用户取消（Esc）或发起新一次分类：停掉请求，且不再发结果。"""
        self._attempt += 1              # 旧 attempt 的所有回调立即失效
        self._timer_attempt = -1        # 旧 timeout 也不得命中下一次请求
        self._settled = True
        self._timer.stop()
        if self._task is not None:
            try:
                self._task.stop()
            except Exception:      # noqa: BLE001 - 停表失败不该影响交互
                pass
            self._task = None

    # ---------- 内部 ----------
    def _mine(self, task, attempt) -> bool:
        return (not self._settled) and attempt == self._attempt and task is self._task

    def _finish(self, route: Route, attempt: int):
        if self._settled or attempt != self._attempt:
            return
        self._settled = True
        self._timer.stop()
        task = self._task
        self._task = None
        if task is not None:
            try:
                task.stop()
            except Exception:      # noqa: BLE001
                pass
        self.routed.emit(apply_floor(route))

    def _on_done(self, task, attempt: int, text, meta):
        if not self._mine(task, attempt):
            return
        if (meta or {}).get("aborted"):
            self._finish(fallback_route(), attempt)
            return
        route = parse_reply(text)
        self._finish(route if route is not None else fallback_route(), attempt)

    def _on_failed(self, task, attempt: int, _err):
        if not self._mine(task, attempt):
            return
        self._finish(fallback_route(), attempt)

    def _on_timeout(self):
        if self._settled or self._timer_attempt != self._attempt:
            return
        self._settled = True
        self._timer.stop()
        task = self._task
        self._task = None
        # 先发回退、再停表：停表要关闭底层响应，可能阻塞几十到几百毫秒，
        # 不能让 UI 等到停完才拿到结果。
        self.routed.emit(apply_floor(fallback_route()))
        if task is not None:
            try:
                task.stop()
            except Exception:      # noqa: BLE001
                pass


class CaptureLog:
    """分流决策日志：只记指纹与元数据，不记正文与标题（DT-16~DT-18 / CD-13）。

    约定：一个进程只允许一个写者（Controller 持有），不要在多处 new 第二个实例——
    `JsonDoc` 是“整份读改写”，两个实例会互相覆盖。
    """

    def __init__(self, path=None, limit: int = LOG_LIMIT):
        self.path = Path(path) if path else config.DATA_DIR / "dispatch.json"
        self.doc = JsonDoc(self.path, [])
        self.limit = max(1, int(limit))

    def append(self, *, source: str, kind: str, confidence: float, decision: str,
               latency_ms: int = 0, text: str = "", event: str = "route"):
        rows = self.doc.load()
        if not isinstance(rows, list):
            # DT-16：结构非法也要留证，不能静默覆盖（JsonDoc 只处理 JSON 解析失败）
            target = self.path.with_name(self.path.name + ".corrupt")
            if target.exists():
                target = self.path.with_name(
                    f"{self.path.name}.corrupt-{int(time.time() * 1000)}")
            try:
                self.path.replace(target)
            except Exception:       # noqa: BLE001 - 备份失败仍继续，至少不丢后续记录
                pass
            rows = []
        rows.append({
            "ts": int(time.time() * 1000),
            "event": event,
            "source": source,
            "kind": kind,
            "confidence": round(float(confidence), 2),
            "decision": decision,
            "latency_ms": int(latency_ms),
            "text_sha1_12": hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:12],
        })
        self.doc.save(rows[-self.limit:])
        return rows[-1]

    def entries(self):
        rows = self.doc.load()
        return rows if isinstance(rows, list) else []