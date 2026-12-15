"""OpenAI 兼容大模型接入：模型列表、流式对话、错误归类。

本模块只做「网络 + 协议」这一层，不判断该用哪个模型（见 router.py），
也不管理线程（见 worker.py / core/ai.py）。
"""
import json
import re
import threading
import time

import requests

from . import errors
from .templates import ANSWER_CONTRACT

# 非对话模型（PRD MP-11）
NON_CHAT_RE = r"bge|embed|rerank|jina|image|tts|whisper|clip|speech|stable-diffusion|flux"

JSON_HDR = {"Content-Type": "application/json"}

# ---------------- 连接复用（PRD FL-16） ----------------
# 为什么不再用模块级 requests.post/get：那样每次调用都新建 Session，
# 等于每次请求都重新 DNS + TCP + TLS。实测本机到 AI 网关：新建连接 70~80ms、
# 复用同一连接 11~32ms。单次看是零头，但流式请求一次提问至少一次、重试/对冲
# 还要再来，且企业网关跨区时握手能到几百毫秒——这些时间全都算在「首字」里。
_SESSIONS = {}
_SESSION_LOCK = threading.Lock()
_WARM_AT = {}
_WARM_LOCK = threading.Lock()
_WARM_MIN_GAP = 60.0          # 预热节流：同一 Provider 60s 内最多热一次


def _session(provider):
    """按 base_url 取（或建）一个带连接池的 Session。同一 Provider 全进程共用一个。"""
    key = base_url(provider) or "?"
    with _SESSION_LOCK:
        s = _SESSIONS.get(key)
        if s is None:
            s = requests.Session()
            # 连接池要够宽：探测是并发的（默认 4，可到 8），池太小会让并发退化成排队。
            adapter = requests.adapters.HTTPAdapter(
                pool_connections=8, pool_maxsize=16, max_retries=0)
            s.mount("https://", adapter)
            s.mount("http://", adapter)
            _SESSIONS[key] = s
        return s


def warmup(provider, timeout=3, force=False):
    """后台预热连接：先付掉握手成本，让「首字」只包含模型的排队 + prefill。

    不改任何状态、不抛异常、失败静默（网关不通时由真正的请求去报错）。
    返回是否真的发起了预热（被节流或配置不全时为 False）。
    """
    url = base_url(provider)
    if not url:
        return False
    key = url
    now = time.time()
    with _WARM_LOCK:
        if not force and now - _WARM_AT.get(key, 0.0) < _WARM_MIN_GAP:
            return False
        _WARM_AT[key] = now

    def body():
        try:
            r = _session(provider).get(url + "/models", headers=headers(provider),
                                       timeout=(timeout, timeout), stream=True)
            r.close()
        except Exception:
            pass

    threading.Thread(target=body, daemon=True, name="llm-warmup").start()
    return True


def close_sessions():
    """退出时关掉连接池（不关也不影响正确性，只是别让 socket 挂在那里）。"""
    with _SESSION_LOCK:
        for s in _SESSIONS.values():
            try:
                s.close()
            except Exception:
                pass
        _SESSIONS.clear()


# ---------------- 请求组装 ----------------
def build_messages(template, question, history=None, context=None):
    """系统提示词 = 模板 system + 输出规范 + 全局契约，顺序不可变（FL-6）。"""
    if template:
        sys = template.get("system_prompt", "") or "你是一个有用的中文 AI 助手。"
        if template.get("output_schema_hint"):
            sys += "\n\n" + template["output_schema_hint"]
        sys += "\n\n" + ANSWER_CONTRACT
        user_tpl = template.get("user_template") or "{{input}}"
        if "{{input}}" not in user_tpl:
            user_tpl = user_tpl + "\n\n{{input}}"
        user_text = user_tpl.replace("{{input}}", question)
        if "{{context}}" in user_tpl:
            user_text = user_text.replace("{{context}}", context or "")
    else:
        sys = "你是一个有用的中文 AI 助手。\n\n" + ANSWER_CONTRACT
        user_text = question

    msgs = [{"role": "system", "content": sys}]
    for r in (history or []):
        if r.get("question"):
            msgs.append({"role": "user", "content": r["question"]})
        if r.get("answer_md"):
            msgs.append({"role": "assistant", "content": r["answer_md"]})
    msgs.append({"role": "user", "content": user_text})
    return msgs


def trim_history(rounds, max_rounds=6, max_chars=12000):
    """最近 N 轮 + 总字数上限，超出丢弃最早（FL-5）。"""
    picked, total = [], 0
    for r in reversed(rounds or []):
        size = len(r.get("question") or "") + len(r.get("answer_md") or "")
        if picked and (len(picked) >= max_rounds or total + size > max_chars):
            break
        picked.append(r)
        total += size
    picked.reverse()
    return picked


def base_url(provider):
    return (provider.get("base_url") or "").rstrip("/")


def headers(provider):
    h = dict(JSON_HDR)
    if provider.get("api_key"):
        h["Authorization"] = "Bearer " + provider["api_key"]
    return h


# ---------------- 错误文本 ----------------
def reason_from_text(text, status=None):
    """从网关返回里提取人话原因，禁止把整段 JSON 抛给用户（FL-36）。"""
    raw = (text or "").strip()
    if not raw:
        return f"HTTP {status}" if status else "无响应内容"
    try:
        j = json.loads(raw)
    except Exception:
        return raw[:300]
    if isinstance(j, dict):
        err = j.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or err)[:300]
        if isinstance(err, str) and err:
            return err[:300]
        for k in ("message", "detail", "msg"):
            if j.get(k):
                return str(j[k])[:300]
    return raw[:300]


def error_event(exc=None, status=None, text=None, code=None, **kw):
    """构造标准错误事件（供 worker / probe 直接发信号）。"""
    if code is None:
        if status:
            code = errors.http_code(status)
        elif exc is not None:
            code = "network"
        else:
            code = "network"
    reason = reason_from_text(text, status) if (text or status) else str(exc or "")
    return {
        "type": "error",
        "code": code,
        "status": status,
        "reason": reason,
        "exc": str(exc) if exc is not None else "",
        **kw,
    }


# ---------------- 模型列表 ----------------
class LLMError(RuntimeError):
    """带 HTTP 状态码的请求错误（MP-20）：上层据此区分鉴权、地址、限流等原因。"""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.message = message
        self.status = status


def list_models(provider, timeout=15):
    """一次 GET /models 拉全量（MP-10）。返回 [{model_name, context_length}]。"""
    url = base_url(provider) + "/models"
    r = _session(provider).get(url, headers=headers(provider), timeout=timeout)
    if r.status_code >= 400:
        raise LLMError(reason_from_text(r.text, r.status_code), r.status_code)
    j = r.json()
    arr = j.get("data") if isinstance(j, dict) else None
    if arr is None and isinstance(j, list):
        arr = j
    out = []
    for m in arr or []:
        name = m.get("id") or m.get("name") or m.get("model")
        if not name:
            continue
        out.append({
            "model_name": name,
            "context_length": m.get("context_length") or m.get("max_model_len") or m.get("context_window"),
        })
    return out


def is_chat_model(name):
    return not re.search(NON_CHAT_RE, name or "", re.I)


def guess_vision(name):
    return bool(re.search(r"vision|vl|image|multimodal", name or "", re.I))


def test_connection(provider, timeout=15):
    """连通性测试：返回 {ok, count, ms, error}，不抛异常（PRD 7.2）。"""
    t0 = time.perf_counter()
    try:
        models = list_models(provider, timeout=timeout)
        return {"ok": True, "count": len(models), "ms": int((time.perf_counter() - t0) * 1000)}
    except Exception as e:
        return {"ok": False, "count": 0, "ms": int((time.perf_counter() - t0) * 1000), "error": str(e)}


# ---------------- 流式对话 ----------------
def chat_stream(provider, model_name, messages, stop=None, holder=None,
                connect_timeout=10, first_timeout=20, temperature=0.7):
    """生成器，事件字典：

    - `{"type": "first", "ms": 820}`   收到首字
    - `{"type": "delta", "text": "…"}` 增量
    - `{"type": "done", "text": "全文", "ttft_ms": 820, "total_ms": 5300}`
    - `{"type": "error", ...}`          见 error_event()

    stop 为可调用对象，返回 True 时立即中止；holder 暴露底层响应以便外部 close()。
    """
    stop = stop or (lambda: False)
    url = base_url(provider) + "/chat/completions"
    payload = {
        "model": model_name,
        "messages": messages,
        "stream": True,
        "temperature": temperature,
    }
    t0 = time.perf_counter()
    try:
        resp = _session(provider).post(url, headers=headers(provider), json=payload,
                                       stream=True, timeout=(connect_timeout, first_timeout))
    except Exception as e:
        code = "network"
        msg = str(e).lower()
        if "timed out" in msg or "timeout" in msg:
            code = "first_token_timeout"
        yield error_event(exc=e, code=code, timeout=first_timeout)
        return
    if holder is not None:
        holder["resp"] = resp

    if resp.status_code >= 400:
        try:
            text = resp.text
        except Exception:
            text = ""
        yield error_event(status=resp.status_code, text=text)
        return

    full, ttft = "", None
    try:
        # chunk_size 不能取大：http.client 对流式响应按 amt 累积读取，
        # 1024 意味着「攒够 1024 字节才交给上层」，SSE 一条增量通常只有一两百字节，
        # 首字要等好几个 token 才冒出来（也把 ttft 量大了）。256 兼顾及时性与开销。
        for raw in resp.iter_lines(chunk_size=256):
            if stop():
                break
            if raw is None:
                continue
            line = raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else raw
            line = line.strip()
            if not line:
                continue
            if line.startswith("data:"):
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except Exception:
                    continue
                # 少数网关把错误塞进流里
                if isinstance(obj, dict) and obj.get("error"):
                    yield error_event(text=json.dumps(obj, ensure_ascii=False), status=503)
                    return
                choices = obj.get("choices") or [{}]
                delta = (choices[0].get("delta") or {}).get("content") or ""
                if delta:
                    if ttft is None:
                        ttft = (time.perf_counter() - t0) * 1000
                        yield {"type": "first", "ms": int(ttft)}
                    full += delta
                    yield {"type": "delta", "text": delta}
            elif line.startswith("{"):
                # 非 SSE 的 JSON 直出（部分代理）
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if obj.get("error"):
                    yield error_event(text=line, status=503)
                    return
    except Exception as e:
        if stop():
            yield {"type": "stopped", "text": full}
            return
        msg = str(e).lower()
        if ttft is None and ("timeout" in msg or "timed out" in msg):
            yield error_event(exc=e, code="first_token_timeout", timeout=first_timeout)
        elif ttft is None and not full:
            yield error_event(exc=e, code="network")
        else:
            # 中途断流：有内容按完成处理（FL-12）
            yield {"type": "done", "text": full, "ttft_ms": int(ttft or 0),
                   "total_ms": int((time.perf_counter() - t0) * 1000), "truncated": True}
        return

    total = int((time.perf_counter() - t0) * 1000)
    if stop():
        yield {"type": "stopped", "text": full}
        return
    if not full:
        yield error_event(status=502, text="模型未返回任何内容", code="model_busy")
        return
    yield {"type": "done", "text": full, "ttft_ms": int(ttft or 0), "total_ms": total}


# ---------------- 快速测速（探测用） ----------------
def probe_chat(provider, model_name, timeout=15):
    """max_tokens=1 的最小请求，测首字延迟（MP-12/13）。"""
    url = base_url(provider) + "/chat/completions"
    payload = {
        "model": model_name,
        "messages": [{"role": "user", "content": "hi"}],
        "stream": True,
        "max_tokens": 1,
        "temperature": 0,
    }
    t0 = time.perf_counter()
    try:
        resp = _session(provider).post(url, headers=headers(provider), json=payload,
                                       stream=True, timeout=(8, timeout))
    except Exception as e:
        msg = str(e).lower()
        return {
            "ok": False,
            "ttft_ms": None,
            "total_ms": int((time.perf_counter() - t0) * 1000),
            "error": "超时" if ("timeout" in msg or "timed out" in msg) else "连接失败",
            "code": "first_token_timeout" if ("timeout" in msg or "timed out" in msg) else "network",
        }
    try:
        if resp.status_code >= 400:
            return {
                "ok": False,
                "ttft_ms": None,
                "total_ms": int((time.perf_counter() - t0) * 1000),
                "error": reason_from_text(resp.text, resp.status_code)[:120],
                "code": errors.http_code(resp.status_code),
            }
        for raw in resp.iter_lines(chunk_size=512):
            if raw:
                return {
                    "ok": True,
                    "ttft_ms": int((time.perf_counter() - t0) * 1000),
                    "total_ms": int((time.perf_counter() - t0) * 1000),
                    "error": "",
                    "code": "",
                }
        return {"ok": False, "ttft_ms": None,
                "total_ms": int((time.perf_counter() - t0) * 1000),
                "error": "空响应", "code": "model_busy"}
    except Exception as e:
        msg = str(e).lower()
        return {
            "ok": False,
            "ttft_ms": None,
            "total_ms": int((time.perf_counter() - t0) * 1000),
            "error": "超时" if ("timeout" in msg or "timed out" in msg) else "连接失败",
            "code": "first_token_timeout" if ("timeout" in msg or "timed out" in msg) else "network",
        }
    finally:
        try:
            resp.close()
        except Exception:
            pass
