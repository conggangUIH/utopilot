# uTopilot · 桌面 AI 智能助手

> 五个无边框窗口（主窗 / 快速条 / 会话窗 / 悬浮球 / 托盘）+ 统一错误提示窗 · 快速提问秒转会话 · 智能探测与自动选型 · 失败换模型重试 · 多领域提示词模板 · 结构化答案 · 记录与收藏支持关键字检索。

本项目采用「**一套规格、多套实现**」组织：产品规格与契约集中共享，各实现版本彼此隔离、可独立构建运行。

## 实现版本

| 版本 | 技术栈 | 文档 | 状态 |
|---|---|---|---|
| **Python + PyQt5** | PyQt5 + requests + cryptography | [impl/python-qt](impl/python-qt/README.md) | ✅ **唯一活跃实现** |
| Electron | Electron + 原生 JS + Node fetch | [archive/electron](archive/electron/README.md) | 🗄 已归档冻结 |

> 架构决策（2026-10-28）：放弃 Electron 版，专注 PyQt5 实现。原 `impl/electron` 已整体移入 `archive/electron`，不再演进。

## 目录结构

```
uTopilot/
├─ README.md                # 项目总览（本文件）
├─ docs/                    # 【共享】需求 / 架构 / 契约
│  ├─ PRD-uTopilot.md       #   产品需求文档 v3.2（唯一有效需求源）
│  ├─ ARCHITECTURE.md
│  ├─ SHARED-CONTRACT.md
│  └─ INTERACTION.md
├─ design/                  # 【共享】Logo 与交互原型
├─ shared/                  # 【共享】契约数据（Provider / 模板 / 主题 token）
├─ impl/
│  └─ python-qt/            # PyQt5 实现（main.py / app / .bat）
└─ archive/
   └─ electron/             # 已归档的 Electron 实现（只读）
```

## 快速开始

- **Python-Qt 版**：进入 `impl/python-qt`，双击 `run.bat`（首次自动装依赖）。
- 常用入口：`Alt+Space` 快速提问 → Enter 转入会话窗；`Alt+Shift+U` 主窗口；`Ctrl+K` 搜索记录 / 收藏。

各版本的详细运行、构建与排错见对应目录的 `README.md`。

## 文档

- [文档索引](docs/README.md)
- [产品需求文档 PRD](docs/PRD-uTopilot.md)
- [工程架构](docs/ARCHITECTURE.md)
- [共享契约](docs/SHARED-CONTRACT.md)

## 设计资产

- [Logo](design/logo/uTopilot-logo.svg) ｜ [主界面原型](design/mockup/main-window.html) ｜ [设计说明](design/README.md)

## 开发约定

- 产品行为、数据契约、设计规范 → 只改 `docs/` 与 `shared/`。
- 版本专属内容（构建、依赖、已知问题）→ 只写各版本 `README.md`。
- 新增实现：在 `impl/` 下新建目录，按 [共享契约](docs/SHARED-CONTRACT.md) 落地，并更新 [实现版本矩阵](impl/README.md)。
