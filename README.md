# uTopilot · 桌面 AI 智能助手

> 五个无边框窗口（主窗 / 快速条 / 会话窗 / 悬浮球 / 托盘）+ 统一错误提示窗 · 统一输入秒转会话 · 智能探测与自动选型 · 失败换模型重试 · 结构化答案 · 记录与收藏支持关键字检索。
>
> v3.28 起改造为**组件化应用平台**：大模型访问收敛到内核 `app/core/ai.py`，**一个目录 = 一个应用**（笔记 / 备忘录已接入），新增应用不需要改宿主代码。详见 [平台契约](docs/APP-PLATFORM.md) 与 [PRD §18](docs/PRD-uTopilot.md)。
>
> v4.1 起快速条升级为**统一输入口**：输入任意文本，由 AI 判定这次是**问答 / 笔记 / 备忘**再派发；问句走零延迟直通，笔记 / 备忘就地落库并给「打开 / 撤销」回执。详见 [PRD §20](docs/PRD-uTopilot.md) 与 [设计详版](docs/CAPTURE-DISPATCH.md)。
>
> v4.2 起工作流收敛为**唯一 Dock + 最多两个动作**：主窗首页回到纯问答，只有 `Alt+Space` Dock 做分流；小模型可同时给出「回答 + 保存」的混合意图，但只回答、保存降级为答案下方的「存为笔记 / 存为备忘」一键存；低置信 / 超时 / 无模型也不再静默丢捕获。

本项目采用「**一套规格、一套实现**」组织：产品规格与契约集中在 `docs/` 与 `shared/`，实现只有 `impl/python-qt` 一份（PRD §2.1 IM-1）。

## 实现

| 技术栈 | 目录 | 文档 | 状态 |
|---|---|---|---|
| **Python 3.10+ / PyQt5** + requests + cryptography | [impl/python-qt](impl/python-qt/README.md) | [README](impl/python-qt/README.md) | ✅ **唯一实现** |

> 架构决策（2026-10-28）：放弃早期 Web 技术栈实现，专注 PyQt5；**v3.65 起仓库内只保留一套实现**（PRD §2.1 IM-1）。初版设计意图见 `docs/SDD-uTopilot.md`（历史材料，不作为实现依据）。

## 目录结构

```
uTopilot/
├─ README.md                # 项目总览（本文件）
├─ docs/                    # 【共享】需求 / 契约 / 架构
│  ├─ PRD-uTopilot.md       #   产品需求文档 v4.2（唯一有效需求源）
│  ├─ APP-PLATFORM.md       #   组件化应用平台契约（manifest / 内核 / 应用资产）
│  ├─ AI-TEXT-ASSISTANT.md  #   AI 文字助手设计（PRD §19 详版，P0~P3-5 全部落地）
│  ├─ SDD-MARKDOWN-EDITOR.md#   Markdown 通用编辑器规格驱动设计（PRD v3.67~v4.0 实现依据）
│  ├─ ARCHITECTURE.md       #   工程架构与分层
│  ├─ SHARED-CONTRACT.md    #   运行契约（Provider / 模板 / 主题 / 热键 / 存储）
│  ├─ prompt-optimization.md#   内置模板提示词的逐条优化记录
│  └─ README.md             #   文档索引
├─ design/                  # 【共享】Logo 与交互原型
├─ shared/                  # 【共享】契约数据（Provider / 模板 / 主题 token）
└─ impl/                    # 唯一实现（IM-1）
   ├─ README.md             #   实现说明
   └─ python-qt/            # PyQt5 实现
      ├─ main.py            #   宿主 Controller：托盘 / 热键 / 窗口编排 / 交接
      ├─ app/ui/            #   宿主：窗口与页面（含 MarkdownPreviewEditor / AssistHost）
      ├─ app/core/          #   内核：AI 网关 / 插件契约 / 注册表 / 提示词 / 设置 / 存储
      ├─ app/apps/          #   应用：notes / memo / _template（自包含界面 + 提示词 + 设置）
      ├─ tests/check_apps.py#   全量离屏自检（契约 / 视觉 / AI 文字助手 / 仓库结构）
      └─ tools/scaffold_app.py  # 应用脚手架
```

## 快速开始

- **Python-Qt 版（源码跑）**：进入 `impl/python-qt`，双击 `run.bat`（首次自动装依赖）。
- **装成桌面程序**：`impl/python-qt` 下执行 `python tools\build_exe.py`，产出免安装目录 `dist\uih.topilot\`（主程序 `uih.topilot.exe`）与安装包 `dist\uih.topilot-<版本>-setup.exe`；安装包按用户装到 `%LOCALAPPDATA%\Programs\uTopilot`，自带图标、开始菜单快捷方式，卸载默认保留笔记与密钥（PRD §15.1）。
- 常用入口：`Alt+Space` 统一输入 → Enter 转入会话窗；`Alt+Shift+U` 主窗口；`Ctrl+K` 搜索记录 / 收藏。

运行、构建与排错见 `impl/python-qt/README.md`。

## 文档

- [文档索引](docs/README.md)
- [产品需求文档 PRD](docs/PRD-uTopilot.md)（v4.2，含 §20 统一输入分流）
- [组件化应用平台契约](docs/APP-PLATFORM.md)
- [AI 文字助手设计](docs/AI-TEXT-ASSISTANT.md)（PRD §19 详版，P0~P3 全部落地，v3.58 把取文默认反转为「无选中即整篇」）
- [工程架构](docs/ARCHITECTURE.md)
- [共享契约](docs/SHARED-CONTRACT.md)

## 设计资产

- [Logo](design/logo/uTopilot-logo.svg) ｜ [主界面原型](design/mockup/main-window.html) ｜ [设计说明](design/README.md)

## 开发约定

- 产品行为、数据契约、设计规范 → 只改 `docs/` 与 `shared/`。
- 构建、依赖、已知问题 → 只写 `impl/python-qt/README.md`。
- **实现与 PRD 冲突时先改 PRD 再改代码**，不允许「代码即规范」；PRD 里每处行为都在对应章节留编号（便于验收追溯）。
- **仓库只保留一套实现（IM-1）**：不新增实现版本、不保留归档实现；契约变更只需同步 `docs/`、`shared/` 与 `impl/python-qt` 里的唯一运行时副本。
- 新增应用：先过 [PRD §18.8 准入判据](docs/PRD-uTopilot.md)，再用 `tools/scaffold_app.py` 生成骨架；**本期不新增应用**。
- 改动后跑 `impl/python-qt/.venv/Scripts/python tests/check_apps.py` 全量自检（含仓库结构断言）。
