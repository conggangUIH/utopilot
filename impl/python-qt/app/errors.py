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
                       "问题已回填到快速条，请重试或改用主窗口提问", "重试"),
    "queue_full": ("操作未执行", "warn", "队列已满",
                   "最多排队 3 个问题，请等当前回答完成后再提问", None),
    "stopped": ("已停止", "warn", "生成已中断", "内容已保留，可继续追问或重新发送", None),
}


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
