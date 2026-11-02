# 工程架构与目录分层

uTopilot 采用「**一份需求、单一实现**」的组织方式。产品需求与契约集中在 `docs/`、`shared/`，具体实现位于 `impl/`。

> 架构决策（2026-10-28）：放弃 Electron 版，只保留并持续演进 Python + PyQt5 实现。原 Electron 代码归档至 `archive/electron/`，仅作参考，不再修改。

## 目录分层

```
uTopilot/
├─ README.md                # 项目总览（版本导航）
├─ docs/                    # 【共享】需求文档、架构、契约
│  ├─ PRD-uTopilot.md       #   唯一有效需求源
│  ├─ APP-PLATFORM.md       #   组件化应用平台契约（插件 / AI 网关 / 脚手架）
│  ├─ ARCHITECTURE.md       #   本文件
│  ├─ SHARED-CONTRACT.md    #   运行契约
│  └─ INTERACTION.md        #   交互细则（已并入 PRD）
├─ design/                  # 【共享】设计资产（Logo、原型）
├─ shared/                  # 【共享】契约数据（Provider / 模板 / 主题 token）
├─ impl/
│  └─ python-qt/            # 唯一实现（Python 3.10+ / PyQt5）
└─ archive/
   └─ electron/             # 已归档实现（只读参考）
```

## 运行时分层（v3.28 组件化）

```
宿主（main.py / app/ui）──依赖──> 内核（app/core）<──依赖── 应用（app/apps/<id>）
```

- **内核**：AI 网关（唯一大模型入口）、插件契约、注册表、应用私有存储、复用控件。
  内核不得依赖 `app/ui`，因此可被任意宿主（主窗 / 会话窗 / 未来新窗口）复用。
- **应用**：一个目录 = 一个应用（`manifest.json` + `plugin.py` + 页面），只经 `AppContext`
  使用宿主能力，不持有 `Controller`。
- **宿主**：通过注册表发现应用，导航 / 搜索 / 托盘 / 主题全部自动接入；**新增应用不改宿主**。

契约细节见 `docs/APP-PLATFORM.md`，产品需求见 PRD §18。

## 分层原则

1. **实现自包含**：`impl/python-qt/` 能独立安装依赖、构建、运行，不在运行时 import `shared/` 或 `docs/`。
2. **契约集中**：Provider 协议、模板、主题色、热键、存储路径定义在 `docs/SHARED-CONTRACT.md` 与 `shared/`。
3. **运行时副本**：共享内容以副本形式存在于实现内部（如 `app/templates.py` 镜像 `shared/prompt-templates.json`），避免打包时跨目录依赖。
4. **文档分层**：产品/交互/契约只在 `docs/`；构建、依赖、排错只在 `impl/python-qt/README.md`。
5. **先改文档再改代码**：实现与 PRD 冲突时，先更新 PRD，再落到代码。

## 契约与运行时副本对照

| 契约项 | 共享定义 | Python-Qt 运行时副本 |
|---|---|---|
| 默认 Provider | `shared/provider.default.json` | `app/templates.py::DEFAULT_PROVIDER` |
| 内置模板 + 回答契约 | `shared/prompt-templates.json` | `app/templates.py::builtins()` / `ANSWER_CONTRACT` |
| 主题 token | `shared/theme.tokens.json` | `app/theme.py` |

## 版本演进

- 修改**产品行为/交互**：先改 `docs/PRD-uTopilot.md`，再改实现。
- 修改**运行契约**：改 `docs/SHARED-CONTRACT.md` + `shared/`，同步运行时副本，并登记变更记录。
- 新增实现版本：在 `impl/` 下新建目录并遵循契约；当前无此计划。
