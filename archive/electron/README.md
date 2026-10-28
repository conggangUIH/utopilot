# uTopilot · Electron 版

> 悬浮球 / 系统托盘 / 全局热键呼出，主窗口内直接问答，快速解答 + 划词解答，可停止生成，7 个内置提示词模板，结构化答案，全局搜索，问答记录与收藏，大模型一次性探测。
> 技术栈：**Electron + 原生 JS + Node 内置 fetch（OpenAI 兼容）+ 本地 JSON 存储**（零 native 编译依赖，打包稳定）。

产品规格见 [`../../docs/SDD-uTopilot.md`](../../docs/SDD-uTopilot.md)，跨版本契约见 [`../../docs/SHARED-CONTRACT.md`](../../docs/SHARED-CONTRACT.md)。

## 目录结构

```
electron/
├─ package.json / package-lock.json
├─ src/
│  ├─ main/          主进程：窗口/托盘/热键/剪贴板/IPC、store.js、llm.js、templates.js、seed.js
│  └─ renderer/
│     ├─ common.css  共享样式（亮/暗）
│     ├─ util.js     Markdown / 结构化答案渲染
│     ├─ main/       主窗口：问答 / 收藏 / 模型管理 / 提示词 / 设置
│     ├─ quick/      快速解答 / 划词面板
│     └─ float/      圆形悬浮球（原生右键菜单）
├─ screenshots/      运行截图
└─ dist/             构建产物（安装包，已 gitignore）
```

## 本地运行（开发）

```bash
cd impl/electron
npm install
npm start
```

网络受限时可配置镜像：

```bash
npm config set registry https://registry.npmmirror.com
export ELECTRON_MIRROR="https://registry.npmmirror.com/-/binary/electron/"
export ELECTRON_BUILDER_BINARIES_MIRROR="https://registry.npmmirror.com/-/binary/electron-builder-binaries/"
```

## 打包为 Windows 安装包（exe）

```bash
cd impl/electron
npm run dist
```

产物：`dist/uih.topilot-Setup-<version>.exe`（NSIS，目标机无需预装 Node）。

## 使用

1. 首次启动自动预置 United Imaging AI Gateway 并探测模型；也可在「模型管理 → ＋ 添加 Provider」自定义。
2. `Alt+Space` 快速解答；选中文本后 `Alt+Q` 划词解答；`Alt+Shift+U` 主窗口。
3. 答案可「★ 收藏」；历史在「问答」中按日期分组；设置里可改主题/热键/开机自启。

## 已知限制

- 划词捕获采用「UIA 优先 + 模拟 Ctrl+C + 剪贴板还原」，个别受保护应用可能失败。
- 打包在当前环境未做代码签名（安装运行不受影响）。
