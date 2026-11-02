"""平台内核：与具体应用无关的能力。

- `ai`       大模型访问的唯一入口（流式 / 路由 / 重试 / 错误分类）
- `plugin`   应用契约（Manifest / AppPlugin / AppContext）
- `registry` 应用发现、懒加载与失败降级
- `storage`  应用私有原子 JSON 存储
- `uikit`    跨应用复用控件（Markdown 视图 / AI 面板 / 两栏骨架）

依赖方向：宿主 → 内核 ← 应用。内核不依赖 `app.ui`，也不认识任何具体应用。
契约文档见 `docs/APP-PLATFORM.md`。
"""
