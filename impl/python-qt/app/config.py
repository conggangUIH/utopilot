"""全局配置、路径、默认值与运行参数。"""
import os
from pathlib import Path

PRODUCT_NAME = "uTopilot"
APP_NAME = "uih.topilot"          # 工程名 / 数据目录名 / 可执行文件主名，沿用旧值以兼容已有数据
# 可执行文件名（PRD PK-10）：UIH 出品的程序一律 `uih.` 前缀，主名与 APP_NAME 同源，
# 不再单独维护一份。改名只影响文件名，显示名仍是 APP_TITLE。
APP_EXE = APP_NAME + ".exe"       # → uih.topilot.exe
APP_TITLE = "uTopilot"
# 任务栏身份（PRD W5-R7）：Windows 按 AppID 归组任务栏按钮，缺了它从 python.exe
# 启动就显示 Python 的图标与名称。改这个值等于换一个应用身份，别随便动。
APP_ID = "UIH.uTopilot"
VERSION = "4.1.0"

# 数据目录：优先环境变量（便于测试），否则 %APPDATA%/uih.topilot
_base = os.environ.get("UTOPILOT_DATA_DIR") or os.environ.get("APPDATA") or str(Path.home())
APP_DIR = Path(_base) / APP_NAME
DATA_DIR = APP_DIR / "data"

# ---------------- 密钥（PRD 6.1.1 / MP-6~MP-9） ----------------
ENV_API_KEY = "UTOPILOT_API_KEY"     # 优先级最高的密钥来源，仅内存持有、不落盘
PLACEHOLDER_KEY = "<YOUR_API_KEY>"   # 出厂占位符：仓库永不承载真实密钥（MP-6）

FILES = {
    "sessions": "sessions.json",
    "favorites": "favorites.json",
    "folders": "favorite_folders.json",
    "templates": "prompt_templates.json",
    "providers": "llm_providers.json",
    "models": "llm_models.json",
    "settings": "settings.json",
    "error_policy": "error_policy.json",      # 错误响应策略外部覆盖文件（PRD 3.9.7 / ERR-R5）
}

# ---------------- 错误策略行为取值对照表（PRD 3.9.7 / ERR-R5） ----------------
# 行为字段（kind / level）的合法取值与含义，作为 error_policy.json 自带对照表的单一事实来源。
# 用户从表中选取，不得写任意字符串；非法值在启动自检中报告并安全降级。
ERROR_KIND_REFERENCE = {
    "config": "打开主窗「模型管理」并定位出错的 Provider（去配置）",
    "retry": "重发上次提问（手动重试，自动换模型失败后的兜底）",
    "probe": "重新探测该 Provider 的模型列表",
    "main_chat": "回到主窗口会话页，问题回填输入框并聚焦（不自动发送）",
    "dir": "打开数据目录",
}
ERROR_LEVEL_REFERENCE = {
    "warn": "警告：轻提示，5s 自动消失",
    "error": "错误：需用户关注，8s 自动消失",
    "fatal": "严重：必须处理，不自动消失",
    "info": "信息：中性提示",
}
# 省略 kind 或写 null 表示「无主操作」（仅提示，不提供按钮）。

DEFAULT_HOTKEYS = {"quick": "Alt+Space", "selection": "Alt+Q", "main": "Alt+Shift+U"}

# 主题色（与 shared/theme.tokens.json 一致）
PRIMARY = "#4F6BFF"
ACCENT = "#7C5CFF"

# ---------------- 运行参数（PRD 5.4 / 6.2 / 7.2） ----------------
FIRST_TOKEN_TIMEOUT = 20        # 首字超时（秒），超时判定该模型失败
HEDGE_MS = 2500                 # 首字对冲：超过这么久没见到首字就并行发下一个（0 = 关闭）
HEDGE_GROWTH = 1.5              # 对冲逐次放宽：第 n 次等待 = HEDGE_MS * HEDGE_GROWTH^(n-1)
LIVE_TTFT_ALPHA = 0.4           # 实测首字的平滑系数（旧值权重 1-alpha）
LIVE_TTFT_SLOW_MS = 6000        # 「首选模型偏慢」判据：实测首字超过 6s
LIVE_TTFT_SLOW_RATIO = 2.0      # 且超过最优候选实测的 2 倍
PROBE_TIMEOUT = 15              # 单模型探测超时（秒）
PROBE_CONCURRENCY = 4           # 探测并发数
RETRY_MAX = 3                   # 失败后换模型重试次数（共 1+3 次请求，对冲计入同一预算）
STREAM_RENDER_MS = 80           # 流式渲染节流基数（毫秒，实际间隔随缓冲长度放大，见 FL-10）
HISTORY_MAX_ROUNDS = 6          # 带入上下文的最大轮次
HISTORY_MAX_CHARS = 12000       # 带入上下文的最大字符数

# 窗口默认几何（PRD 3.2）
MAIN_SIZE = (1120, 740)
MAIN_MIN = (960, 620)
SESSION_SIZE = (780, 660)
SESSION_MIN = (560, 420)
QUICK_SIZE = (720, 72)
BALL_SIZE = 60

# 会话来源标记
SOURCE_LABEL = {"main": "主窗口", "quick": "快速", "selection": "划词"}

SETTINGS_DEFAULTS = {
    "theme": "light",
    "autoStart": False,
    "hotkeys": dict(DEFAULT_HOTKEYS),
    "routing.mode": "auto",
    "routing.retryMax": RETRY_MAX,
    "routing.hedgeMs": HEDGE_MS,
    "routing.demoteSlowDefault": True,
    "probe.concurrency": PROBE_CONCURRENCY,
    "probe.timeout": PROBE_TIMEOUT,
    "firstTokenTimeout": FIRST_TOKEN_TIMEOUT,
    "showBall": True,
    "sessionTopmost": True,
    "hasSeenTrayTip": False,
}
