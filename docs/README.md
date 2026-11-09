# 文档索引

本项目的文档分为**共享文档**与**版本专属文档**两类，避免互相污染。

## 共享文档（`docs/`）

| 文档 | 说明 | 状态 |
|---|---|---|
| [PRD-uTopilot.md](PRD-uTopilot.md) | **产品需求文档 v3.55**：五窗体 + W6 错误窗、交接流程与队列、智能探测与路由、**首字对冲 / 实测首字反馈**、**文本复制（悬停角标 / 整段 / 笔记）**、失败换模型重试、进度反馈、关键字检索（记录/收藏）、数据契约（含应用资产文件）、**组件化应用平台（§18）**、**应用资产（提示词 / 设置）与入口布局（§18.5~§18.7）**、**AI 文字助手（§19：TextSurface 契约 / 六个内置动作 / 浮条 / 命令面板 / 结果卡 / 就地建议 / 采纳率统计 / 用户自建动作 / 只读答案 / TA-1~TA-18）**、新增应用准入判据、验收清单 | ✅ **唯一有效需求源** |
| [APP-PLATFORM.md](APP-PLATFORM.md) | **组件化应用平台契约**：AI 网关、插件契约、注册表、应用存储、**提示词（§6）/ 设置（§7）/ 入口布局（§8，含内嵌面板）**、导入导出格式、脚手架 | ✅ 有效 |
| [AI-TEXT-ASSISTANT.md](AI-TEXT-ASSISTANT.md) | **AI 文字助手设计文档**：把「对文本做一次 AI 加工」从应用功能上移为平台能力——`TextSurface` 契约、六类出厂动作 + 用户自建动作、内容要求、浮条 / 动作菜单 / 命令面板 / 结果卡 / 就地建议 / 采纳率统计、采纳度量与 TA-1~TA-18；**P0 内核 + P1 宿主壳 + P2 命令面板 + P3-1 就地建议 + P3-2 采纳率面板 / 用户自建动作 / 只读答案已落地（P3 收官）** | ✅ 有效（PRD §19 详版） |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 工程架构、目录分层、单实现（PyQt5）决策 | ✅ 有效 |
| [SHARED-CONTRACT.md](SHARED-CONTRACT.md) | 运行契约（Provider 协议 / 模板 / 主题 / 热键 / 存储路径） | ✅ 有效 |
| [INTERACTION.md](INTERACTION.md) | 交互细则补充（已并入 PRD 第 3–7、10 章） | ⚠️ 历史参考 |
| [SDD-uTopilot.md](SDD-uTopilot.md) | 初版设计文档（Electron 时代，含里程碑） | 🗄 已被 PRD v3.7 取代 |

共享设计资产见 [`../design/`](../design/)；共享契约数据见 [`../shared/`](../shared/)。

## 版本专属文档

| 版本 | 文档 | 状态 |
|---|---|---|
| Python + PyQt5 | [`../impl/python-qt/README.md`](../impl/python-qt/README.md) | ✅ 活跃开发 |
| Electron | [`../archive/electron/README.md`](../archive/electron/README.md) | 🗄 已归档冻结 |

## 约定

- **产品行为、交互细节、数据契约**只写在 `docs/`，不写进任何单一版本的 README。
- **版本专属**的构建步骤、依赖、目录结构、已知问题写在各自的 README 中。
- 实现与 PRD 冲突时，**先改 PRD 再改代码**，不允许「代码即规范」。
