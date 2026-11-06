"""本地 JSON 存储 + API Key 加密（机器绑定的 Fernet）。

写入采用「临时文件 + 原子替换」，避免进程中断导致文件半截（PRD DT-2）。
"""
import base64
import hashlib
import json
import os
import socket
import time
import uuid
from pathlib import Path

from cryptography.fernet import Fernet

from . import config

# ---------------- API Key 加密 ----------------
_fernet = None


def _machine_key() -> bytes:
    seed = (socket.gethostname() + "|uih-topilot|" + "win").encode("utf-8")
    return base64.urlsafe_b64encode(hashlib.sha256(seed).digest())


def _f() -> Fernet:
    global _fernet
    if _fernet is None:
        _fernet = Fernet(_machine_key())
    return _fernet


def encrypt_secret(v):
    if v is None or v == "":
        return v
    return "enc::" + _f().encrypt(str(v).encode("utf-8")).decode("ascii")


def decrypt_secret(v):
    if not isinstance(v, str) or not v.startswith("enc::"):
        return v  # 兼容旧明文
    try:
        return _f().decrypt(v[5:].encode("ascii")).decode("utf-8")
    except Exception:
        return ""


# ---------------- 文件读写 ----------------
def _path(key: str) -> Path:
    return config.DATA_DIR / config.FILES[key]


def _read(key, fallback):
    p = _path(key)
    try:
        if not p.exists():
            return fallback
        return json.loads(p.read_text("utf-8"))
    except Exception:
        # 文件损坏：备份后回退默认，不丢用户可见数据（PRD DT-3）
        try:
            p.replace(p.with_suffix(".corrupt"))
        except Exception:
            pass
        return fallback


def _write(key, data):
    # 原子写 + 短暂占用重试：Windows 上目标文件可能被杀软 / 透明加密瞬时占用，
    # 直接在 os.replace 上抛 PermissionError 会表现为「偶发保存失败」
    from .core.storage import atomic_write
    atomic_write(_path(key), json.dumps(data, ensure_ascii=False, indent=2))


def uid() -> str:
    return time.strftime("%y%m%d%H%M%S") + uuid.uuid4().hex[:6]


# ---------------- 会话 / 轮次 ----------------
def get_sessions():
    return _read("sessions", [])


def save_sessions(lst):
    _write("sessions", lst)


def get_session(sid):
    return next((s for s in get_sessions() if s.get("id") == sid), None)


def add_session(meta=None):
    s = {"id": uid(), "created_at": int(time.time() * 1000), "title": "", "rounds": []}
    if meta:
        s.update(meta)
    lst = get_sessions()
    lst.insert(0, s)
    save_sessions(lst)
    return s


def update_session(sid, patch):
    lst = get_sessions()
    s = next((x for x in lst if x["id"] == sid), None)
    if s is None:
        return None
    s.update(patch or {})
    save_sessions(lst)
    return s


def add_round(session_id, rnd):
    lst = get_sessions()
    s = next((x for x in lst if x["id"] == session_id), None)
    if not s:
        return None
    r = {"id": uid(), "seq": len(s["rounds"]) + 1, "created_at": int(time.time() * 1000)}
    r.update(rnd)
    s["rounds"].append(r)
    if not s.get("title") and rnd.get("question"):
        s["title"] = str(rnd["question"]).strip()[:40]
    save_sessions(lst)
    return r


def delete_session(sid):
    save_sessions([x for x in get_sessions() if x["id"] != sid])


# ---------------- 收藏 ----------------
def get_folders():
    f = _read("folders", None)
    if not f:
        f = [{"id": "default", "name": "默认收藏夹", "sort": 0}]
        _write("folders", f)
    return f


def add_folder(name):
    f = get_folders()
    item = {"id": uid(), "name": name, "sort": len(f)}
    f.append(item)
    _write("folders", f)
    return item


def get_favorites():
    return _read("favorites", [])


def add_favorite(fav):
    lst = get_favorites()
    item = {"id": uid(), "created_at": int(time.time() * 1000)}
    item.update(fav)
    lst.insert(0, item)
    _write("favorites", lst)
    return item


def delete_favorite(fid):
    _write("favorites", [x for x in get_favorites() if x["id"] != fid])


# 收藏有两种粒度（W1-C12）：
#   scope="session" —— 会话列表里整段收藏（note 存整段会话文本）
#   scope 缺省      —— 会话面板「★ 收藏」存下的单轮答案
# 两者都出现在收藏页，但会话列表的星标只看「会话级」，取消收藏也只删会话级，
# 不会误删用户单独收藏的某一轮答案。
def get_session_favorite(sid):
    return next((f for f in get_favorites()
                 if f.get("scope") == "session" and f.get("session_id") == sid), None)


def remove_session_favorite(sid):
    """删除该会话的整段收藏，返回删除条数（单轮收藏不动）。"""
    lst = get_favorites()
    keep = [f for f in lst
            if not (f.get("scope") == "session" and f.get("session_id") == sid)]
    if len(keep) != len(lst):
        _write("favorites", keep)
    return len(lst) - len(keep)


# ---------------- 提示词模板 ----------------
def get_templates():
    t = _read("templates", None)
    from .templates import builtins
    b = builtins()
    if not t:
        _write("templates", b)
        return b
    # 升级迁移：按 id 补齐新增内置模板，不覆盖用户模板与顺序（PRD TP-4）
    ids = {x.get("id") for x in t}
    missing = [x for x in b if x["id"] not in ids]
    if missing:
        t = list(t) + missing
        _write("templates", t)
    # 出厂提示词升级迁移（W1-T6 / v3.27）：已存内置模板的 system_prompt 与
    # 任一历史出厂文案**完全相等** → 未被用户改过，自动升级到新版；否则视为
    # 用户定制，原样保留（TP-4「不覆盖用户模板」的补充约定）。
    #
    # v3.31 修：这里原是 `text in LEGACY_PROMPTS[bid]`（裸字符串子串判断），
    # 用户把系统提示词清空后 `"" in "..."` 恒为真，下次启动就被静默还原成出厂，
    # 清空操作被吞掉且无任何提示。改成精确相等（见 templates.is_legacy_prompt）。
    from .templates import is_legacy_prompt
    changed = False
    for i, x in enumerate(t):
        bid = x.get("id")
        if not x.get("isBuiltin"):
            continue
        if is_legacy_prompt(bid, x.get("system_prompt")):
            nb = next((y for y in b if y["id"] == bid), None)
            if nb is None:
                continue
            for k in ("system_prompt", "user_template", "output_schema_hint"):
                if x.get(k) != nb.get(k):
                    x[k] = nb[k]
                    changed = True
    # 图标自愈：字体缺字形的历史图标（如 🩻）换成替身，否则界面上是空方块
    from .templates import LEGACY_ICONS
    for x in t:
        ic = x.get("icon")
        if ic in LEGACY_ICONS:
            x["icon"] = LEGACY_ICONS[ic]
            changed = True
    if changed:
        _write("templates", t)
    return t


def save_templates(lst):
    _write("templates", lst)


def upsert_template(tpl):
    lst = get_templates()
    if tpl.get("id"):
        i = next((k for k, x in enumerate(lst) if x["id"] == tpl["id"]), -1)
        if i >= 0:
            lst[i].update(tpl)
        else:
            lst.append(tpl)
    else:
        item = {"id": uid(), "isBuiltin": False, "icon": "✏️"}
        item.update(tpl)
        lst.append(item)
    save_templates(lst)
    return lst


def delete_template(tid):
    save_templates([x for x in get_templates() if x["id"] != tid or x.get("isBuiltin")])


# ---------------- 默认模板（W1-T5） ----------------
def get_default_template():
    """默认模板：最多一个，新会话自动采用；未设置返回 None。"""
    return next((x for x in get_templates() if x.get("is_default")), None)


def set_default_template(tid=None):
    """设为默认模板；tid 为空 = 清除默认。单选，切换自动取消旧默认。"""
    lst = get_templates()
    changed = False
    for x in lst:
        if tid and x.get("id") == tid:
            if not x.get("is_default"):
                x["is_default"] = True
                changed = True
        elif x.get("is_default"):
            x.pop("is_default")
            changed = True
    if changed:
        save_templates(lst)
    return next((x for x in lst if x.get("is_default")), None)


# ---------------- 大模型 Provider / Model ----------------
def env_api_key() -> str:
    """环境变量中的密钥（MP-7 最高优先级），仅内存持有、不落盘（MP-9）。"""
    return (os.environ.get(config.ENV_API_KEY) or "").strip()


def _clean_key(v) -> str:
    """规范化密钥：去空白；占位符与空值一律视为「未配置」（MP-6）。"""
    s = (v or "").strip() if isinstance(v, str) else ""
    return "" if s == config.PLACEHOLDER_KEY else s


def stored_key(provider_id) -> str:
    """只读取落盘密钥，忽略环境变量——用于编辑对话框回写，避免把 env 值持久化。"""
    for p in _read("providers", []):
        if p.get("id") == provider_id:
            return _clean_key(decrypt_secret(p.get("api_key")))
    return ""


def keyless_provider():
    """第一个启用但未配置密钥的 Provider（W6-R17 跳转定位用），无则 None。"""
    for p in get_providers():
        if p.get("enabled", True) and not p.get("api_key"):
            return p
    return None


def resolve_provider(p) -> dict:
    """按 MP-7 优先级解析有效密钥，并标注来源 `key_source`：env / store / none。"""
    q = dict(p)
    ek = env_api_key()
    if ek:
        q["api_key"], q["key_source"] = ek, "env"
    else:
        sk = _clean_key(decrypt_secret(q.get("api_key")))
        q["api_key"], q["key_source"] = sk, ("store" if sk else "none")
    return q


def get_providers():
    return [resolve_provider(p) for p in _read("providers", [])]


def save_providers(lst):
    out = []
    for p in lst:
        q = dict(p)
        q["api_key"] = encrypt_secret(q.get("api_key"))
        out.append(q)
    _write("providers", out)


def upsert_provider(p):
    lst = _read("providers", [])
    item = dict(p)
    item.pop("key_source", None)          # 运行期派生字段，不入库
    key = _clean_key(item.pop("api_key", None))
    # 环境变量注入的密钥只驻内存，绝不落盘（MP-9）；留空则保留原存值（MP-5）
    if key and key != env_api_key():
        item["api_key"] = encrypt_secret(key)
    else:
        item.pop("api_key", None)
    if item.get("id"):
        i = next((k for k, x in enumerate(lst) if x["id"] == item["id"]), -1)
        if i >= 0:
            lst[i].update(item)
        else:
            lst.append(item)
    else:
        item.setdefault("enabled", True)
        item.setdefault("protocol", "openai")
        item["id"] = uid()
        lst.append(item)
    _write("providers", lst)
    return get_providers()


def delete_provider(pid):
    _write("providers", [x for x in _read("providers", []) if x["id"] != pid])
    save_models([m for m in get_models() if m.get("provider_id") != pid])


def get_models():
    return _read("models", [])


def save_models(lst):
    _write("models", lst)


def models_of(provider_id):
    return [m for m in get_models() if m.get("provider_id") == provider_id]


def replace_models_of(provider_id, models):
    """替换某 Provider 的模型列表，保留原默认标记（PRD MP-18）。"""
    all_models = [m for m in get_models() if m.get("provider_id") != provider_id]
    all_models.extend(models)
    save_models(all_models)
    return all_models


def set_default_model(model_id):
    models = get_models()
    for m in models:
        m["is_default"] = (m.get("id") == model_id)
    save_models(models)
    return models


def record_model_ttft(model_id, ttft_ms):
    """把一次**真实提问**的首字延迟写回模型（PRD FL-15 / MP-26）。

    为什么单独存 `live_*` 而不是覆盖 `ttft_ms`：探测值（`max_tokens:1` + `hi`）
    量的是「空载首字」，实测值量的是「带长提示词 + 真实长度输出」的表现，两者
    差一个数量级（本机实测 0.17~2.35s vs 13~17s）。混在一起会互相污染：
    重新探测会把实测抹掉，实测又会把探测的心智模型打乱。所以两份都留，
    路由优先取实测（router.effective_ttft）。

    用 EMA（0.6 旧 + 0.4 新）而不是直接覆盖：单次抖动（网关偶发排队）不该
    立刻改写排序结果；但也要跟得上——4 次之内就能反映真实水位变化。
    """
    if not model_id or not isinstance(ttft_ms, int) or ttft_ms <= 0:
        return None
    models = get_models()
    hit = next((m for m in models if m.get("id") == model_id), None)
    if hit is None:
        return None
    old = hit.get("live_ttft_ms")
    alpha = config.LIVE_TTFT_ALPHA
    hit["live_ttft_ms"] = int(round(ttft_ms if old is None
                                    else old * (1 - alpha) + ttft_ms * alpha))
    hit["live_n"] = min(999, int(hit.get("live_n") or 0) + 1)
    hit["live_at"] = int(time.time() * 1000)
    save_models(models)
    return hit


# ---------------- 设置 ----------------
def get_settings():
    s = dict(config.SETTINGS_DEFAULTS)
    s.update(_read("settings", {}) or {})
    return s


def save_settings(patch):
    s = _read("settings", {}) or {}
    s.update(patch or {})
    _write("settings", s)
    return s


# ---------------- 错误响应策略（外部可配置，PRD 3.9.7 / ERR-R5） ----------------
def get_error_policy():
    """读取用户覆盖文件（error_policy.json）；不存在或损坏返回 None。"""
    return _read("error_policy", None)


def save_error_policy(policy):
    """写回用户覆盖文件（临时文件 + 原子替换，与 _write 同语义）。"""
    _write("error_policy", policy)
    return policy


def ensure_error_policy_file():
    """首次运行写出示例文件，供用户查看结构与扩展；已存在则不动（避免覆盖用户改动）。"""
    p = config.DATA_DIR / config.FILES["error_policy"]
    if not p.exists():
        _write("error_policy", {
            "_help": (
                "错误响应策略覆盖文件（外部可配置）。仅在 codes 下写你想覆盖或新增的 code；"
                "未列出的 code 沿用内置出厂默认。fallback 用于「策略未覆盖的未知 code」的兜底渲染与动作。"
                "行为字段（kind / level）的取值必须来自文件内的 reference 对照表，不要写对照表以外的字符串；"
                "非法值会在启动时自检并报出、自动安全降级。省略 kind 或写 null 表示「无主操作」。"
                "支持的 code 字段：retryable(bool) / kind / level / prefix / qualifier / body / action。"
            ),
            "reference": {
                "kinds": dict(config.ERROR_KIND_REFERENCE),
                "levels": dict(config.ERROR_LEVEL_REFERENCE),
            },
            "fallback": {},
            "codes": {},
            "config_codes": [],
            "config_http_codes": [],
        })
    return p
