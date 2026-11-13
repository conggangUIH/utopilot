# uTopilot · 桌面 AI 智能助手

> 五个无边框窗口（主窗 / 快速条 / 会话窗 / 悬浮球 / 托盘）+ 统一错误提示窗 · 快速提问秒转会话 · 智能探测与自动选型 · 失败换模型重试 · 结构化答案 · 记录与收藏支持关键字检索。
>
> v3.28 起改造为**组件化应用平台**：大模型访问收敛到内核 `app/core/ai.py`，**一个目录 = 一个应用**（笔记 / 备忘录已接入），新增应用不需要改宿主代码。详见 [平台契约](docs/APP-PLATFORM.md) 与 [PRD §18](docs/PRD-uTopilot.md)。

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
├─ docs/                    # 【共享】需求 / 契约 / 架构
│  ├─ PRD-uTopilot.md       #   产品需求文档 v3.64（唯一有效需求源）
│  ├─ APP-PLATFORM.md       #   组件化应用平台契约（manifest / 内核 / 应用资产）
│  ├─ AI-TEXT-ASSISTANT.md  #   AI 文字助手设计（PRD §19 详版，P0~P3-5 全部落地）
│  ├─ ARCHITECTURE.md       #   工程架构与分层
│  ├─ SHARED-CONTRACT.md    #   运行契约（Provider / 模板 / 主题 / 热键 / 存储）
│  ├─ prompt-optimization.md#   内置模板提示词的逐条优化记录
│  └─ README.md             #   文档索引
├─ design/                  # 【共享】Logo 与交互原型
├─ shared/                  # 【共享】契约数据（Provider / 模板 / 主题 token）
├─ impl/
│  ├─ README.md             #   实现版本矩阵
│  └─ python-qt/            # PyQt5 实现（唯一活跃）
│     ├─ main.py            #   宿主 Controller：托盘 / 热键 / 窗口编排 / 交接
│     ├─ app/ui/            #   宿主：窗口与页面
│     ├─ app/core/          #   内核：AI 网关 / 插件契约 / 注册表 / 提示词 / 设置 / 存储
│     ├─ app/apps/          #   应用：notes / memo / _template（自包含界面 + 提示词 + 设置）
│     ├─ tests/check_apps.py#   离屏自检 86 项
│     └─ tools/scaffold_app.py  # 应用脚手架
└─ archive/
   └─ electron/             # 已归档的 Electron 实现（只读）
```

## 快速开始

- **Python-Qt 版（源码跑）**：进入 `impl/python-qt`，双击 `run.bat`（首次自动装依赖）。
- **装成桌面程序**：`impl/python-qt` 下执行 `python tools\build_exe.py`，产出免安装目录 `dist\uih.topilot\`（主程序 `uih.topilot.exe`）与安装包 `dist\uih.topilot-<版本>-setup.exe`；安装包按用户装到 `%LOCALAPPDATA%\Programs\uTopilot`，自带图标、开始菜单快捷方式，卸载默认保留笔记与密钥（PRD §15.1）。
- 常用入口：`Alt+Space` 快速提问 → Enter 转入会话窗；`Alt+Shift+U` 主窗口；`Ctrl+K` 搜索记录 / 收藏。

各版本的详细运行、构建与排错见对应目录的 `README.md`。

## 文档

- [文档索引](docs/README.md)
- [产品需求文档 PRD](docs/PRD-uTopilot.md)（v3.64）
- [组件化应用平台契约](docs/APP-PLATFORM.md)
- [AI 文字助手设计](docs/AI-TEXT-ASSISTANT.md)（PRD §19 详版，P0~P3 全部落地，v3.58 把取文默认反转为「无选中即整篇」）
- [工程架构](docs/ARCHITECTURE.md)
- [共享契约](docs/SHARED-CONTRACT.md)

## 设计资产

- [Logo](design/logo/uTopilot-logo.svg) ｜ [主界面原型](design/mockup/main-window.html) ｜ [设计说明](design/README.md)

## 开发约定

- 产品行为、数据契约、设计规范 → 只改 `docs/` 与 `shared/`。
- 版本专属内容（构建、依赖、已知问题）→ 只写各版本 `README.md`。
- **实现与 PRD 冲突时先改 PRD 再改代码**，不允许「代码即规范」；PRD 里每处行为都在对应章节留编号（便于验收追溯）。
- 新增实现：在 `impl/` 下新建目录，按 [共享契约](docs/SHARED-CONTRACT.md) 落地，并更新 [实现版本矩阵](impl/README.md)。
- 新增应用：先过 [PRD §18.8 准入判据](docs/PRD-uTopilot.md)，再用 `tools/scaffold_app.py` 生成骨架；**本期不新增应用**。
