# impl · 唯一实现

本目录只有一套实现：`python-qt/`（Python 3.10+ / PyQt5）。产品规格与契约在 `docs/` 与 `shared/`，运行时副本在 `impl/python-qt/app/`。**v3.65 起不再保留第二套实现或归档目录**（PRD §2.1 IM-1）。

## 实现

| 目录 | 技术栈 | 文档 | 状态 |
|---|---|---|---|
| [`python-qt/`](python-qt/) | PyQt5 + requests + cryptography | [README](python-qt/README.md) | ✅ 唯一活跃实现 |

## 约定

- 实现自带依赖清单与启动脚本（`run.bat` / `.venv`），独立安装与构建。
- 运行时不读取 `../shared` 或 `../docs`，避免打包越界；契约变更须同步 `docs/`、`shared/` 与 `app/` 内的**唯一**运行时副本。
- **不新增第二套实现版本**：能力扩展走[组件化应用平台](../docs/APP-PLATFORM.md)（`impl/python-qt/tools/scaffold_app.py`）。
- 改完跑 `impl/python-qt/tests/check_apps.py` 全量自检。
