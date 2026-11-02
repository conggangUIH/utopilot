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
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
        os.replace(str(tmp), str(self.path))
        return data
