"""全局配置、路径、默认值与运行参数。"""
import os
from pathlib import Path

PRODUCT_NAME = "uTopilot"
APP_NAME = "uih.topilot"          # 工程名 / 数据目录名，沿用旧值以兼容已有数据
APP_TITLE = "uTopilot"
VERSION = "3.0.0"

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
}

DEFAULT_HOTKEYS = {"quick": "Alt+Space", "selection": "Alt+Q", "main": "Alt+Shift+U"}

# 主题色（与 shared/theme.tokens.json 一致）
PRIMARY = "#4F6BFF"
ACCENT = "#7C5CFF"

# ---------------- 运行参数（PRD 5.4 / 6.2 / 7.2） ----------------
FIRST_TOKEN_TIMEOUT = 20        # 首字超时（秒），超时判定该模型失败
PROBE_TIMEOUT = 15              # 单模型探测超时（秒）
PROBE_CONCURRENCY = 4           # 探测并发数
RETRY_MAX = 3                   # 失败后换模型重试次数（共 1+3 次请求）
STREAM_RENDER_MS = 80           # 流式渲染节流（毫秒）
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
    "probe.concurrency": PROBE_CONCURRENCY,
    "probe.timeout": PROBE_TIMEOUT,
    "firstTokenTimeout": FIRST_TOKEN_TIMEOUT,
    "sessionTopmost": True,
    "hasSeenTrayTip": False,
}
