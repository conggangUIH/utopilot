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

KINDS = ("ask", "note", "memo")
CONFIDENCE_FLOOR = 0.60
CLASSIFY_TIMEOUT_MS = 3000
MAX_INPUT_CHARS = 600
LOG_LIMIT = 200

# 页面 id：分流结果 → 应用（与 app/apps/<id> 目录名一致）
CAPTURE_PAGES = {"note": "notes", "memo": "memo"}

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.S | re.I)
_MD_LEAD_RE = re.compile(
    r"^(?:(?:#{1,6}|>)\s+|[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+|\[[ xX]\]\s+)")

# 显式前缀：(正则, kind, 是否剥掉前缀)。顺序即优先级，规则命中后不再看启发式。
_RULES = (
    (re.compile(r"^#笔记\s+"), "note", True),
    (re.compile(r"^/note\s+", re.I), "note", True),
    (re.compile(r"^(?:帮我|给我|请)?(?:记一下|记下|记录|记住|笔记)[：:，,\s]+"), "note", True),
    (re.compile(r"^/memo\s+", re.I), "memo", True),
    (re.compile(r"^(?:帮我|给我|请)?(?:备忘|待办|提醒我|提醒|todo)[：:，,\s]+", re.I), "memo", True),
    (re.compile(r"^- \[ \]"), "memo", False),
    (re.compile(r"^(?:问一下|请问|帮我查|查一下)[：:，,\s]+"), "ask", True),
)

# 问句 / 请求启发式：命中即 ask，不联网。刻意不含「写 / 生成 / 给个」——
# 「写下今天的想法」是笔记、「写一封邮件」是请求，靠这几个词分不干净，交给小模型。
_QUESTION_RE = re.compile(
    r"^(?:什么|怎么|怎样|为什么|为何|如何|哪|谁|何时|几时|多少|是否|能不能|"
    r"可不可以|有没有|请问|帮我|请|解释|说明|总结|翻译|改写|润色|纠错|查|搜索|"
    r"列出|对比|分析|推荐|看看)"
)

CLASSIFY_SYSTEM = """你是输入分诊器。只输出一个 JSON 对象，不要代码围栏，不要解释：
{"kind":"ask|note|memo","confidence":0.0,"title":""}

判定规则：
1. ask：用户需要你回答、解释、改写、检索或给出建议。
2. note：用户要长期保存的文字——记录、想法、资料、摘抄、会议内容。
3. memo：用户要去做或要记住的事——待办、提醒、有时间的安排。
4. 混合内容按主要意图判一个，不要输出多个类别。
5. 拿不准时 kind=ask 且 confidence<0.5。
6. title 只对 note/memo 填：取原文首句，≤40 字，不改写、不加冒号；ask 时留空。"""


@dataclass(frozen=True)
class Route:
    """一次分流的结论。`body` 是最终**要落库的正文**（ask 时不用）。"""

    kind: str
    confidence: float = 0.0
    title: str = ""
    body: str = ""
    decision: str = "fallback"          # rule | heuristic | llm | fallback


def fallback_route(text: str = "") -> Route:
    """任何失败都回退问答：答错的代价最小，吞输入不可接受（D7）。"""
    return Route(kind="ask", confidence=0.0, body=text, decision="fallback")


def apply_floor(route: Route) -> Route:
    """置信门槛（CD-6）：note / memo 低于 0.60 一律回退问答，不落库。"""
    if route.kind in ("note", "memo") and route.confidence < CONFIDENCE_FLOOR:
        return Route(kind="ask", confidence=0.0, body=route.body, decision="fallback")
    return route


def derive_title(text: str, limit: int = 40) -> str:
    """从原文首行抽标题：去 Markdown 前导符、压成单行、截断，不改写内容。"""
    for line in str(text or "").splitlines():
        s = _MD_LEAD_RE.sub("", line.strip()).strip()
        if s:
            return " ".join(s.split())[:limit]
    return ""


def _looks_like_question(text: str) -> bool:
    t = text.rstrip()
    if t.endswith("?") or t.endswith("？"):
        return True
    return bool(_QUESTION_RE.match(t))


def quick_route(text: str) -> Optional[Route]:
    """同步分流：规则 → 问句启发式。未命中返回 None（交给小模型）。"""
    if not text or not text.strip():
        return None
    t = text.strip()
    for rx, kind, strip_prefix in _RULES:
        m = rx.match(t)
        if not m:
            continue
        body = t[m.end():].strip() if strip_prefix else t
        if not body:
            body = t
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
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)

    def classify(self, text: str):
        self.cancel()
        self._settled = False
        body = (text or "").strip()
        messages = [
            {"role": "system", "content": CLASSIFY_SYSTEM},
            {"role": "user", "content": body[:MAX_INPUT_CHARS]},
        ]
        self._task = self._gateway.run_once(messages, app_id="capture", timeout=6)
        self._task.done.connect(self._on_done)
        self._task.failed.connect(self._on_failed)
        self._timer.start(CLASSIFY_TIMEOUT_MS)
        self._task.start()

    def cancel(self):
        """用户取消（Esc）或发起新一次分类：停掉请求，且不再发结果。"""
        self._settled = True
        self._timer.stop()
        if self._task is not None:
            try:
                self._task.stop()
            except Exception:      # noqa: BLE001 - 停表失败不该影响交互
                pass
            self._task = None

    # ---------- 内部 ----------
    def _finish(self, route: Route):
        if self._settled:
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

    def _on_done(self, text, meta):
        if self._settled:
            return
        if (meta or {}).get("aborted"):
            self._finish(fallback_route())
            return
        route = parse_reply(text)
        self._finish(route if route is not None else fallback_route())

    def _on_failed(self, _err):
        self._finish(fallback_route())

    def _on_timeout(self):
        if self._settled:
            return
        task = self._task
        self._task = None
        if task is not None:
            try:
                task.stop()
            except Exception:      # noqa: BLE001
                pass
        self._settled = True
        self.routed.emit(fallback_route())


class CaptureLog:
    """分流决策日志：只记指纹与元数据，不记正文与标题（DT-16~DT-18 / CD-13）。"""

    def __init__(self, path=None, limit: int = LOG_LIMIT):
        self.path = Path(path) if path else config.DATA_DIR / "dispatch.json"
        self.doc = JsonDoc(self.path, [])
        self.limit = max(1, int(limit))

    def append(self, *, source: str, kind: str, confidence: float, decision: str,
               latency_ms: int = 0, text: str = "", event: str = "route"):
        rows = self.doc.load()
        if not isinstance(rows, list):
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