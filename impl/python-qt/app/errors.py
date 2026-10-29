"""错误分类与文案（PRD 3.9.3 / FB-4）。

一处定义，三处复用：会话窗轮次内联、W6 错误提示窗、阶段条提示。
所有文案都遵守「发生了什么 + 可以怎么做」，且禁止把原始 JSON 当标题。
"""

_DEFAULT = ("请求失败", "error", "未知错误", "出现未预期的错误，可稍后重试", "重试")

# code -> (prefix, level, 定性标题, 正文模板, 主操作)
TABLE = {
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

# 配置类错误：修配置才能解决，重试无意义（ERR-R1）
CONFIG_CODES = frozenset({"no_model", "no_key", "auth", "bad_url"})

# 可由 HTTP 状态码直接判定的配置类错误（MP-20 探测分类复用）
CONFIG_HTTP_CODES = ("auth", "bad_url")

# 应对策略（ERR-R3）：code -> (是否允许自动换模型重试, 主操作类型)
# 主操作类型：config 去配置 / probe 重新探测 / retry 重发上次提问
#             main_chat 改在主窗提问 / dir 打开数据目录 / None 无主操作
POLICY = {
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


def is_config(code):
    return code in CONFIG_CODES


def is_retryable(code):
    """是否值得换下一个模型再试（路由/重试预算用）。"""
    return POLICY.get(code, (False, None))[0]


def action_kind(err):
    """主操作类型（ERR-R3）：UI 只问「该做什么」，不判断 code 字符串。

    W6-R18：探测来源的重试一律回到探测，绝不重发上次提问。
    """
    kind = POLICY.get(err.get("code"), (False, None))[1]
    if err.get("origin") == "probe" and kind == "retry":
        return "probe"
    return kind


def validate():
    """启动自检（ERR-R4）：文案与分发类型必须双向对应，缺一即为缺口。"""
    problems = []
    for code, row in TABLE.items():
        if code not in POLICY:
            problems.append(f"{code}: 缺少响应策略")
            continue
        if row[4] and not POLICY[code][1]:
            problems.append(f"{code}: 有主操作「{row[4]}」但无分发类型")
        if not row[4] and POLICY[code][1]:
            problems.append(f"{code}: 有分发类型「{POLICY[code][1]}」但无按钮文案")
    for code in POLICY:
        if code not in TABLE:
            problems.append(f"{code}: 策略存在但目录无文案")
    return problems


def describe(code, **kw):
    """生成统一错误描述。

    返回 dict：code / level / prefix / title / body / action / detail / origin
    `title` 已按 W6-R4 组合为「发生了什么：定性」，可直接作为窗口标题。
    `origin` 标记错误来源（chat / probe），供 W6-R18 决定「重试」类动作的分发目标。
    """
    prefix, level, qualifier, body, action = TABLE.get(code, _DEFAULT)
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
