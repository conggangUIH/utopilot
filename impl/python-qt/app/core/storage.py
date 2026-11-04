"""应用私有数据的原子 JSON 存储（PRD §14.4 DT-4~DT-7 / APP-R4）。

与 `app.store` 的区别：这里只负责「应用自己的目录」，不涉及密钥、不做全局迁移逻辑，
因此任何应用删掉自己的数据都不会影响问答历史。
"""
import json
import os
import time
import uuid
from copy import deepcopy
from pathlib import Path

from .. import config


def now_ms() -> int:
    """毫秒时间戳（与 sessions.json 口径一致）。"""
    return int(time.time() * 1000)


def new_id() -> str:
    """时间前缀 + 随机后缀：天然按时间有序，且同一秒内不冲突。"""
    return time.strftime("%y%m%d%H%M%S") + uuid.uuid4().hex[:6]


def app_data_dir(app_id: str) -> Path:
    """应用的私有数据目录（不存在则创建）。"""
    p = config.DATA_DIR / "apps" / app_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def atomic_write(path, text, retries=5):
    """临时文件 + `os.replace` 落盘；replace 被短暂占用时重试。

    Windows 上目标文件可能被杀软 / 透明加密系统瞬时占用，`os.replace` 抛
    `PermissionError: [WinError 5]`。原来直接抛出，表现为「偶发保存失败」——
    实测自检里随机一个用例挂在 replace 上，且失败后留下半套数据。重试几次即可，
    真失败才向上抛（不吞错误）。
    """
    return atomic_write_bytes(Path(path), text.encode("utf-8"), retries)


def atomic_write_bytes(path, data, retries=5):
    """`atomic_write` 的字节版（图片等二进制资产共用同一套重试策略）。

    不能图省事直接 `Path.write_bytes`：本机透明加密 / 杀软会让 `os.replace`
    偶发抛 `PermissionError`，文本能重试、图片也得能重试。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    err = None
    for i in range(max(1, retries)):
        try:
            os.replace(str(tmp), str(p))
            return p
        except PermissionError as e:          # 仅这类瞬时占用值得重试
            err = e
            time.sleep(0.02 * (i + 1))
    try:
        tmp.unlink()
    except OSError:
        pass
    raise err


class JsonDoc:
    """单个 JSON 文档的读写。

    - 文件不存在 → 返回默认值（深拷贝，调用方改坏也不污染默认）；
    - 解析失败 → 备份为 `<name>.json.corrupt` 后返回默认值，绝不静默丢数据；
    - 写入 → 临时文件 + `os.replace`，进程中断不会留下半截文件。
    """

    def __init__(self, path, default):
        self.path = Path(path)
        self.default = default
        self.last_error = ""

    def load(self):
        try:
            if not self.path.exists():
                return deepcopy(self.default)
            return json.loads(self.path.read_text("utf-8"))
        except Exception as e:                      # noqa: BLE001 - 数据容错，不向上抛
            self.last_error = f"{type(e).__name__}: {e}"
            try:
                self.path.replace(self.path.with_name(self.path.name + ".corrupt"))
            except Exception:
                pass
            return deepcopy(self.default)

    def save(self, data):
        atomic_write(self.path, json.dumps(data, ensure_ascii=False, indent=2))
        return data
