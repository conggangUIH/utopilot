"""错误分类与文案（PRD 3.9 / FB-4）。

策略外部可配置（PRD 3.9.7 / ERR-R5）：内置 TABLE / POLICY 为「出厂默认」，
运行时从 <数据目录>/error_policy.json 合并用户的「覆盖与新增」，未知 code 走
可配置兜底默认（fallback），不再写死。所有对外函数（describe / is_config /
is_retryable / action_kind / validate / http_code / inline_text /
get_config_codes / get_config_http_codes）在首次调用时惰性加载并缓存，后续调用零 IO。

一处定义，三处复用：会话窗轮次内联、W6 错误提示窗、阶段条提示。
所有文案都遵守「发生了什么 + 可以怎么做」，且禁止把原始 JSON 当标题。
"""

from . import config, store

# ---------------- 出厂默认（内置，用户不可直接改，由外部文件覆盖/扩展） ----------------
# code -> (prefix, level, 定性标题, 正文模板, 主操作)
FACTORY_TABLE = {
    "no_model": ("配置有误", "fatal", "未配置模型",
                 "请先在「模型管理」添加 Provider 并探测模型，然后重试", "去配置"),
    "no_key": ("配置有误", "fatal", "未配置 API Key",
               "请在「模型管理」为 Provider 填写 API Key，或设置环境变量 UTOPILOT_API_KEY 后重试", "去配置"),
    "auth": ("配置有误", "fatal", "鉴权失败",
             "API Key 无效或无该模型权限，请检查 Provider 配置", "去配置"),
    "bad_url": ("配置有误", "fatal", "接口地址不正确",
                "Base URL 可能缺少 /v1 或服务不可达，请核对后重试", "去配置"),
    "rate_limit": ("请求失败", "error", "触发限流",
                   "该模型当前请求过多，已自动切换其他模型；稍后再试", "重试"),
    "model_busy": ("请求失败", "error", "模型繁忙",
                   "服务端暂时不可用（HTTP {status}），已自动切换其他模型", "重试"),
    "first_token_timeout": ("请求失败", "error", "模型无响应",
                            "{timeout} 秒内未返回任何内容，已判定该模型不可用并切换", "重试"),
    "all_failed": ("请求失败", "error", "所有模型均失败",
                   "已尝试 {n} 个模型仍失败，最后原因：{reason}", "重试"),
    "network": ("请求失败", "error", "网络不可达",
                "无法连接到服务地址，请检查网络或代理设置", "重试"),
    "probe_failed": ("请求失败", "error", "探测失败",
                     "无法获取模型列表（{reason}），请检查 Base URL 与 Key", "重新探测"),
    "data_corrupt": ("数据异常", "warn", "数据文件损坏",
                     "已重置为默认并备份为 .corrupt 文件，原记录可能部分丢失", "打开目录"),
    "handoff_failed": ("打开失败", "error", "无法打开会话窗",
                       "问题已回填到快速条，可在主窗口继续提问", "在主窗口提问"),
    "queue_full": ("操作未执行", "warn", "队列已满",
                   "最多排队 3 个问题，请等当前回答完成后再提问", None),
    "stopped": ("已停止", "warn", "生成已中断", "内容已保留，可继续追问或重新发送", None),
}

# 应对策略（ERR-R3）：code -> (是否允许自动换模型重试, 主操作类型)
# 主操作类型：config 去配置 / probe 重新探测 / retry 重发上次提问
#             main_chat 改在主窗提问 / dir 打开数据目录 / None 无主操作
FACTORY_POLICY = {
    "no_model": (False, "config"),
    "no_key": (False, "config"),
    "auth": (True, "config"),          # 最多换 1 个模型，见 worker
    "bad_url": (True, "config"),
    "rate_limit": (True, "retry"),
    "model_busy": (True, "retry"),
    "first_token_timeout": (True, "retry"),
    "network": (True, "retry"),
    "all_failed": (False, "retry"),     # 预算已用尽
    "probe_failed": (False, "probe"),
    "handoff_failed": (False, "main_chat"),
    "data_corrupt": (False, "dir"),
    "queue_full": (False, None),
    "stopped": (False, None),
}

# 配置类错误：修配置才能解决，重试无意义（ERR-R1）
FACTORY_CONFIG_CODES = frozenset({"no_model", "no_key", "auth", "bad_url"})

# 可由 HTTP 状态码直接判定的配置类错误（MP-20 探测分类复用）
FACTORY_CONFIG_HTTP_CODES = ("auth", "bad_url")

# 兜底默认：用于「策略未覆盖的未知 code」（ERR-R5）。
# 未知错误默认渲染为 error 级、提供手动「重试」按钮（不自动换模型），避免无按钮死胡同。
FACTORY_FALLBACK = {
    "prefix": "请求失败",
    "level": "error",
    "qualifier": "未知错误",
    "body": "出现未预期的错误，可稍后重试",
    "action": "重试",
    "retryable": False,
    "kind": "retry",
}

# 行为取值合法集合（单一事实来源见 config.ERROR_*_REFERENCE）；None 表示「无主操作」
_ALLOWED_LEVELS = tuple(config.ERROR_LEVEL_REFERENCE.keys())
_ALLOWED_KINDS = tuple(config.ERROR_KIND_REFERENCE.keys()) + (None,)

# 维持模块级常量名兼容既有直接引用（probe.py 用 CONFIG_HTTP_CODES）
CONFIG_CODES = FACTORY_CONFIG_CODES
CONFIG_HTTP_CODES = FACTORY_CONFIG_HTTP_CODES

_EFFECTIVE = None  # 缓存合并结果


def _ensure():
    """惰性加载并合并外部策略文件，结果缓存；解析失败则退回纯出厂默认，不抛异常。

    非法行为取值（kind/level）在此处即被安全降级，并记入 issues 供启动自检报告，
    确保最终落到 UI 的值一定在对照表内（ERR-R5 / 不再「随意字符」）。
    """
    global _EFFECTIVE, CONFIG_CODES, CONFIG_HTTP_CODES
    if _EFFECTIVE is not None:
        return _EFFECTIVE

    table = {k: list(v) for k, v in FACTORY_TABLE.items()}
    policy = {k: list(v) for k, v in FACTORY_POLICY.items()}
    config_codes = set(FACTORY_CONFIG_CODES)
    config_http_codes = list(FACTORY_CONFIG_HTTP_CODES)
    fallback = dict(FACTORY_FALLBACK)
    issues = []

    raw = {}
    try:
        raw = store.get_error_policy() or {}
        if not isinstance(raw, dict):
            raw = {}
    except Exception:
        raw = {}

    # fallback：仅覆盖用户给出的字段，且非法值退回出厂
    if isinstance(raw.get("fallback"), dict):
        fallback.update({k: v for k, v in raw["fallback"].items() if k in FACTORY_FALLBACK})
    if fallback.get("level") not in _ALLOWED_LEVELS:
        issues.append(f"fallback.level「{fallback['level']}」非法，已退回 {FACTORY_FALLBACK['level']}（合法值见 reference.levels）")
        fallback["level"] = FACTORY_FALLBACK["level"]
    if fallback.get("kind") is not None and fallback.get("kind") not in _ALLOWED_KINDS:
        issues.append(f"fallback.kind「{fallback['kind']}」非法，已退回 {FACTORY_FALLBACK['kind']}（合法值见 reference.kinds）")
        fallback["kind"] = FACTORY_FALLBACK["kind"]

    # config 类集合：增量扩展，不替换出厂
    if isinstance(raw.get("config_codes"), list):
        config_codes.update(raw["config_codes"])
    if isinstance(raw.get("config_http_codes"), list):
        config_http_codes.extend(c for c in raw["config_http_codes"] if c not in config_http_codes)

    # codes：覆盖已有 + 新增未知 code（缺失渲染字段用 fallback 补齐，保证可渲染）
    codes = raw.get("codes")
    if isinstance(codes, dict):
        for code, ov in codes.items():
            if not isinstance(ov, dict):
                continue
            if code in table:
                base = dict(zip(("prefix", "level", "qualifier", "body", "action"), table[code]))
            else:
                base = dict(fallback)
            for f in ("prefix", "level", "qualifier", "body", "action"):
                if ov.get(f) is not None:
                    base[f] = ov[f]
            retryable = ov.get("retryable", policy[code][0] if code in policy else fallback["retryable"])
            kind = ov.get("kind", policy[code][1] if code in policy else fallback["kind"])
            # 非法 kind：整条覆盖作废，沿用出厂默认，避免「有按钮无落点」的死按钮（ERR-R4）
            if kind is not None and kind not in _ALLOWED_KINDS:
                issues.append(f"{code}: kind「{kind}」非法，已忽略该 code 的覆盖（沿用出厂默认；合法值见 reference.kinds）")
                continue
            # 级别仅影响展示，非法则退回兜底，不阻断其余字段
            lvl = base["level"]
            if lvl not in _ALLOWED_LEVELS:
                issues.append(f"{code}: level「{lvl}」非法，已退回 {fallback['level']}（合法值见 reference.levels）")
                lvl = fallback["level"]
            table[code] = [base["prefix"], lvl, base["qualifier"], base["body"], base["action"]]
            policy[code] = [bool(retryable), kind]

    _EFFECTIVE = {
        "table": table,
        "policy": policy,
        "config_codes": frozenset(config_codes),
        "config_http_codes": tuple(config_http_codes),
        "fallback": fallback,
        "issues": issues,
    }
    CONFIG_CODES = _EFFECTIVE["config_codes"]
    CONFIG_HTTP_CODES = _EFFECTIVE["config_http_codes"]
    return _EFFECTIVE


def ensure_loaded():
    """强制加载/刷新合并策略（启动自检或测试用）。"""
    return _ensure()


def reload():
    """丢弃缓存，下次访问重新合并（测试用）。"""
    global _EFFECTIVE
    _EFFECTIVE = None
    return _ensure()


# ---------------- 访问器（供测试/外部读取合并结果） ----------------
def get_table():
    return _ensure()["table"]


def get_policy():
    return _ensure()["policy"]


def get_config_codes():
    return _ensure()["config_codes"]


def get_config_http_codes():
    return _ensure()["config_http_codes"]


def get_fallback():
    return _ensure()["fallback"]


def is_config(code):
    return code in _ensure()["config_codes"]


def is_retryable(code):
    """是否值得换下一个模型再试（路由/重试预算用）。未知 code 走兜底默认。"""
    return bool(_ensure()["policy"].get(code, [FACTORY_FALLBACK["retryable"], None])[0])


def action_kind(err):
    """主操作类型（ERR-R3）：UI 只问「该做什么」，不判断 code 字符串。

    W6-R18：探测来源的重试一律回到探测，绝不重发上次提问。
    未知 code 走兜底默认 kind（ERR-R5）。
    """
    kind = _ensure()["policy"].get(err.get("code"), [None, FACTORY_FALLBACK["kind"]])[1]
    if err.get("origin") == "probe" and kind == "retry":
        return "probe"
    return kind


def validate():
    """启动自检（ERR-R4 / ERR-R5）：文案与分发类型必须双向对应，非法行为取值必须已安全降级。

    返回的问题列表包含两部分：_ensure 阶段捕获的「非法值已降级」提示，以及结构性缺口。
    所有提示均指向文件内 reference 对照表，方便用户修正。
    """
    eff = _ensure()
    table, policy, fallback = eff["table"], eff["policy"], eff["fallback"]
    problems = list(eff.get("issues", []))
    if fallback.get("level") not in _ALLOWED_LEVELS:
        problems.append(f"fallback.level 非法：{fallback.get('level')}（合法值见 reference.levels）")
    if fallback.get("kind") is not None and fallback.get("kind") not in _ALLOWED_KINDS:
        problems.append(f"fallback.kind 非法：{fallback.get('kind')}（合法值见 reference.kinds）")
    for code, row in table.items():
        if code not in policy:
            problems.append(f"{code}: 缺少响应策略（retryable/kind）")
            continue
        has_action = bool(row[4])
        has_kind = policy[code][1] is not None
        if has_action and not has_kind:
            problems.append(f"{code}: 有主操作「{row[4]}」但无分发类型")
        if not has_action and has_kind:
            problems.append(f"{code}: 有分发类型「{policy[code][1]}」但无按钮文案")
        if policy[code][1] is not None and policy[code][1] not in _ALLOWED_KINDS:
            problems.append(f"{code}: 分发类型非法：{policy[code][1]}（合法值见 reference.kinds）")
        if row[1] not in _ALLOWED_LEVELS:
            problems.append(f"{code}: 级别非法：{row[1]}（合法值见 reference.levels）")
    for code in policy:
        if code not in table:
            problems.append(f"{code}: 策略存在但目录无文案")
    return problems


def describe(code, **kw):
    """生成统一错误描述。

    返回 dict：code / level / prefix / title / body / action / detail / origin
    `title` 已按 W6-R4 组合为「发生了什么：定性」，可直接作为窗口标题。
    `origin` 标记错误来源（chat / probe），供 W6-R18 决定「重试」类动作的分发目标。
    未知 code 走兜底默认（ERR-R5），保持可渲染、可操作。
    """
    eff = _ensure()
    fb = eff["fallback"]
    prefix, level, qualifier, body, action = eff["table"].get(
        code, (fb["prefix"], fb["level"], fb["qualifier"], fb["body"], fb["action"]))
    try:
        body = body.format(**kw)
    except (KeyError, IndexError, ValueError):
        pass
    return {
        "code": code,
        "level": level,
        "prefix": prefix,
        "qualifier": qualifier,
        "title": f"{prefix}：{qualifier}",
        "body": body,
        "action": action,
        "detail": kw.get("detail") or "",
        "origin": kw.get("origin") or "chat",
        "reason": kw.get("reason") or "",
        "status": kw.get("status"),
        "provider": kw.get("provider") or "",
        "provider_id": kw.get("provider_id") or "",
        "model": kw.get("model") or "",
    }


def inline_text(err):
    """内联/阶段条用的一句话：`标题：正文`（正文过长截断）。"""
    body = (err.get("body") or "").strip()
    if len(body) > 90:
        body = body[:88] + "…"
    return f"{err.get('title') or '请求失败'}" + (f" · {body}" if body else "")


def http_code(status):
    """HTTP 状态码 -> 错误 code。"""
    if status in (401, 403):
        return "auth"
    if status == 404:
        return "bad_url"
    if status == 429:
        return "rate_limit"
    if status and status >= 500:
        return "model_busy"
    if status and 400 <= status < 500:
        return "model_busy"
    return "network"
