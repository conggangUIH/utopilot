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
CLASSIFY_TIMEOUT_MS = 3000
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

CLASSIFY_SYSTEM = """你是输入分诊器。判断用户这段输入应该被「回答」还是「保存」。只输出一个 JSON 对象，不要代码围栏，不要解释：
{"kind":"ask|note|memo","confidence":0.0,"reason":"question|record|task|mixed","title":""}

判定规则：
1. ask：用户要你产出内容或给出判断——回答问题、解释、总结、改写、翻译、检索、比较、建议、分析。哪怕前面贴了一大段材料，只要末尾让你处理它（如“帮我总结这段”），也是 ask。
2. note：用户自己提供的、值得长期保存的内容——记录、想法、会议纪要、资料、摘抄、结论、待验证的问题。包括“先记下来：为什么……”这种把问题本身存档的情况。
3. memo：未来要去做、要去、要记得的事——带时间、截止、提醒、待办、预约、安排。
4. 不要因为出现时间词就判 memo：记录已经发生的事（“昨天开会决定……”）是 note；指向未来行动（“下周三交材料”）才是 memo。
5. 不要因为句子以问号结尾就判 ask；用户明确在记录一个问题时（“先记下来：为什么……”），判 note。
6. 混合内容按主要意图判一个，不要输出多个类别。
7. 拿不准时 kind=ask 且 confidence<=0.4；不要猜成 note/memo。
8. title 只对 note/memo 填：原文首句，≤40 字，不改写、不加冒号；ask 时留空。
9. reason 与 kind 对应：ask→question，note→record，memo→task，混合→mixed。

示例：
输入：明天下午三点和影像科对齐标注规范
输出：{"kind":"memo","confidence":0.92,"reason":"task","title":"明天下午三点和影像科对齐标注规范"}
输入：昨天开会决定采用方案 B
输出：{"kind":"note","confidence":0.90,"reason":"record","title":"昨天开会决定采用方案 B"}
输入：把方案 B 发给张总
输出：{"kind":"memo","confidence":0.90,"reason":"task","title":"把方案 B 发给张总"}
输入：方案 B 和方案 C 有什么区别？
输出：{"kind":"ask","confidence":0.95,"reason":"question","title":""}
输入：这段话没看懂，先记下来：FFR 指标为什么分设备
输出：{"kind":"note","confidence":0.85,"reason":"record","title":"FFR 指标为什么分设备"}
输入：帮我总结这段会议记录
输出：{"kind":"ask","confidence":0.95,"reason":"question","title":""}
输入：周五前把 FFR 文档发给张总
输出：{"kind":"memo","confidence":0.92,"reason":"task","title":"周五前把 FFR 文档发给张总"}"""


@dataclass(frozen=True)
class Route:
    """一次分流的结论。`body` 是最终**要落库的正文**（ask 时不用）。"""

    kind: str
    confidence: float = 0.0
    title: str = ""
    body: str = ""
    decision: str = "fallback"          # rule | heuristic | llm | fallback | forced


def fallback_route(text: str = "") -> Route:
    """任何失败都回退问答：答错的代价最小，吞输入不可接受（D7）。"""
    return Route(kind="ask", confidence=0.0, body=text, decision="fallback")


def apply_floor(route: Route) -> Route:
    """置信门槛（CD-6）：note / memo 低于 0.60 一律回退问答，不落库。"""
    if route.kind in ("note", "memo") and route.confidence < CONFIDENCE_FLOOR:
        return Route(kind="ask", confidence=0.0, body=route.body, decision="fallback")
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


def parse_reply(raw: str) -> Optional[Route]:
    """解析小模型输出：非法即返回 None（调用方回退 ask）。"""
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

    kind = str(payload.get("kind") or "").strip().lower()
    if kind not in KINDS:
        return None
    conf = payload.get("confidence")
    if isinstance(conf, bool) or not isinstance(conf, (int, float)):
        return None
    conf = max(0.0, min(1.0, round(float(conf), 2)))
    title = payload.get("title")
    if title is None:
        title = ""
    if not isinstance(title, str):
        return None
    if kind == "ask":
        title = ""
    return Route(kind=kind, confidence=conf, title=" ".join(title.split())[:40],
                 decision="llm")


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

    def classify(self, text: str):
        self.cancel()
        self._attempt += 1
        attempt = self._attempt
        self._settled = False
        body = (text or "").strip()
        messages = [
            {"role": "system", "content": CLASSIFY_SYSTEM},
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
        task = self._task
        self._task = None
        if task is not None:
            try:
                task.stop()
            except Exception:      # noqa: BLE001
                pass
        self._settled = True
        self.routed.emit(apply_floor(fallback_route()))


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