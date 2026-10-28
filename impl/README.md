# impl · 多版本实现

每个子目录是一套**独立可构建、可运行**的实现。它们共享 `docs/` 的规格与契约，但代码彼此隔离。

## 版本矩阵

| 版本 | 技术栈 | 目录 | 文档 | 状态 |
|---|---|---|---|---|
| Electron | Electron + 原生 JS + Node fetch | [`electron/`](electron/) | [README](electron/README.md) | ✅ 可用（含 exe 安装包） |
| Python + PyQt5 | PyQt5 + requests + cryptography | [`python-qt/`](python-qt/) | [README](python-qt/README.md) | ✅ 可用 |

## 隔离规则

- 每个版本目录自带依赖清单与启动脚本，独立安装/构建。
- 版本之间**不共享源码**，只共享 `docs/` 定义的契约。
- 版本运行时不读取 `../shared` 或 `../docs`，避免打包越界。

## 新增一个实现版本

1. 在 `impl/` 下新建目录，如 `impl/tauri/`。
2. 按 `docs/SHARED-CONTRACT.md` 实现：Provider 协议、模板字段、主题 token、热键、存储文件与 Key 加密。
3. 提供版本自身的 `README.md`（构建、运行、依赖、已知问题）。
4. 在本文件的“版本矩阵”中登记。
5. 与既有版本做一次功能对齐自测（模型探测、流式对话、多轮累积、划词、收藏、主题）。
