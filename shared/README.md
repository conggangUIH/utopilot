# shared · 跨版本共享契约

这里存放**与实现无关**的契约数据，作为各实现版本（Electron / Python-Qt …）保持一致的“单一事实来源”。

| 文件 | 说明 |
|---|---|
| `provider.default.json` | 出厂默认大模型 Provider（OpenAI 兼容）定义 |
| `prompt-templates.json` | 内置提示词模板（通用 / 医学影像 / 人工智能 / 计算机科学）+ 全局 `answer_contract`（回答结构规范 + 诚实原则） |
| `theme.tokens.json` | 主题色 token（亮/暗），两版 UI 共用 |

## 使用方式

- 这些文件是**契约参考**，不参与运行时直接加载（避免打包时跨目录依赖）。
- 每个实现在自己的目录内维护一份运行时副本：
  - Electron：`src/main/seed.js`、`src/main/templates.js`、`src/renderer/common.css`
  - Python-Qt：`app/templates.py`、`app/theme.py`
- 修改契约时，请**同时更新本目录与各实现副本**，并在 `docs/SHARED-CONTRACT.md` 记录变更。

> ⚠️ `provider.default.json` 不含真实 API Key（仅占位），避免密钥进入共享层/仓库。
