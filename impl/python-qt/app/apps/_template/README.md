# __APP_NAME__（`__APP_ID__`）

> 由 `tools/scaffold_app.py` 生成的应用骨架。契约见 `docs/APP-PLATFORM.md`。

## 结构

| 文件 | 作用 |
|---|---|
| `manifest.json` | 导航名 / 图标 / 排序 / 搜索占位文案 |
| `plugin.py` | 契约入口：`create_plugin(manifest)` → `AppPlugin` |
| `page.py` | 页面：左列表 + 右详情 + AI 面板 |

## 改什么

1. **数据**：`AppPage._items` 的记录结构 + `_save()` 的落盘（已走 `ctx.doc()` 原子写）。
2. **列表**：`refresh()` 里的标题与副行。
3. **AI**：`AI_SYSTEM` 提示词 + `run_ai()` 的输入组装 + `_apply_replace()` 的回写方式。

## 规则（务必遵守）

- 不 import `app.ui.main_window` / `Controller`；宿主能力只经 `self.ctx`。
- 不自己发网络请求；AI 一律走 `ctx.ai.run(...)`。
- 数据只写 `ctx.doc()`，不要直接 `open()` 业务文件。
- 实现 `on_search(text)`（返回命中数）与 `apply_theme()`，否则搜索和暗色主题会失真。

## 调试

```bash
cd impl/python-qt
set UTOPILOT_DATA_DIR=%TEMP%\utopilot-dev   # 可选：隔离数据
python main.py
```
