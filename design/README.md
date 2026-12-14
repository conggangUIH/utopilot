# design · 共享设计资产

与实现无关的设计资产，供所有版本共用。

| 路径 | 说明 |
|---|---|
| `logo/uTopilot-logo.svg` | 应用 Logo 主标（方形：品牌蓝 `#4D6BFE` 底 + 白色犬形） |
| `logo/uTopilot-logo-outline.svg` | 白色犬形：透明底，用于深色界面 / 水印 |
| `logo/uTopilot-logo-tile.svg` | 与主标同源的方形图标，用于托盘 / 任务栏 / exe / 安装包 |
| `logo/archive/uTopilot-logo-v1.svg` | 旧版 Logo（渐变底板 + U + 右上角光点），仅留档 |
| `ai-assistant-icon-u-light.svg` / `-dark.svg` | 备选 AI 助手图标（U 怀抱 + AI 芯核），仅备选 |
| `mockup/main-window.html` | 主窗口交互原型（左导航 + 右内容，可用浏览器直接打开） |

## Logo 释义（方形犬形）

- **犬形**：单一封闭轮廓，耳朵与口鼻在负空间中形成记忆点，表达陪伴、警觉与守护——AI 助手替人看住零散信息。
- **方形蓝底**：品牌蓝 `#4D6BFE` 铺底、白色犬形反白；小尺寸下轮廓最清楚，也适合做系统图标。
- **两种呈现**：方形蓝底白犬（界面徽标 / 托盘 / 任务栏 / exe）、圆形蓝底白犬 + 2px 白边（悬浮球，由方形主标裁切）；另备白色犬形（深色界面 / 水印）。
- **使用规范**：安全留白不小于 Logo 高度的 1/8；主标不得拉伸、旋转或改色；系统图标只用方形版，界面徽标也用同一方形版。
- **构建约束**：犬形是单一 `path`；改 Logo 只改 `logo/*.svg` 与运行期副本，然后重跑 `tools/make_ico.py` 与 `tools/build_rc.py`，**不要手改 `uTopilot.ico`**。

## 设计规范摘要

- 品牌色：`primary #4F6BFF`，`accent #7C5CFF`；Logo 专用蓝 `#4D6BFE`。
- 风格：现代化 Web、极简、卡片化；圆角 8–14px；柔和悬停；细滚动条。
- 布局：左侧 220px 导航 + 右侧内容区；亮/暗双主题。
- 完整 token 见 [`../shared/theme.tokens.json`](../shared/theme.tokens.json)。