"""__APP_NAME__ 应用（脚手架生成）。

改这三处就能变成自己的应用：
1. `_load` / `_save` —— 存储结构（当前是 [{id,title,body,created_at,updated_at}]）
2. `_render` —— 列表项显示什么
3. `run_ai` —— AI 动作（提示词与回写方式）

宿主能力只经 `self.ctx` 获取：`ctx.ai` / `ctx.doc()` / `ctx.toast()` / `ctx.open_page()`。
"""
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidgetItem, QPlainTextEdit,
    QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from ...core.storage import new_id, now_ms
from ...core.uikit import AIPanel, ListDetailPage, MarkdownView
from ...ui.dialogs import ConfirmDialog
from ...ui.widgets import EmptyState, TwoLineDelegate


class AppPage(ListDetailPage):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.doc = ctx.doc("__APP_ID__", [])
        raw = self.doc.load()
        self._items = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
        self._cur_id = ""
        self._dirty = False
        self._loading = False
        self._query = ""
        self._rows = []
        self._build_ui()
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(800)
        self._save_timer.timeout.connect(lambda: self._flush())
        self.refresh()
        self.apply_settings()

    # ---------- 应用设置（§18.7） ----------
    def apply_settings(self):
        """设置改完后宿主会调这里，让新值立刻生效（不必重启）。"""
        self._save_timer.setInterval(max(300, int(self.ctx.settings.get("autosave_ms", 800) or 800)))

    # ---------- 界面 ----------
    def _build_ui(self):
        btn_new = QPushButton("＋ 新建", self, objectName="Primary")
        btn_new.setFixedHeight(30)
        btn_new.clicked.connect(self.new_item)
        self.left_header.addWidget(btn_new)
        self.left_header.addStretch(1)
        self.list.setItemDelegate(TwoLineDelegate(self.list))
        self.list.itemSelectionChanged.connect(self._on_select)
        self.count = QLabel("", self, objectName="AppCount")
        self.left_footer.addWidget(self.count)

        self.stack = QStackedWidget(self)
        self.right_layout.addWidget(self.stack, 1)
        empty = QWidget(self)
        ev = QVBoxLayout(empty)
        self.empty = EmptyState("🧩", "还没有内容", "点左上角「＋ 新建」开始", empty)
        ev.addWidget(self.empty, 1)
        self.stack.addWidget(empty)

        pane = QWidget(self)
        v = QVBoxLayout(pane)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        head = QHBoxLayout()
        self.title_edit = QLineEdit(pane, objectName="AppTitle")
        self.title_edit.setPlaceholderText("未命名")
        self.title_edit.textEdited.connect(self._touch)
        head.addWidget(self.title_edit, 1)
        self.ai_btn = QPushButton("✨ AI 摘要", pane, objectName="GhostMini")
        self.ai_btn.clicked.connect(self.run_ai)
        head.addWidget(self.ai_btn)
        btn_set = QPushButton("⚙", pane, objectName="GhostMini")
        btn_set.setToolTip("应用设置与提示词")
        btn_set.clicked.connect(self.open_settings)
        head.addWidget(btn_set)
        btn_del = QPushButton("删除", pane, objectName="Danger")
        btn_del.clicked.connect(self.delete_current)
        head.addWidget(btn_del)
        v.addLayout(head)

        self.body_stack = QStackedWidget(pane)
        self.editor = QPlainTextEdit(self.body_stack)
        self.editor.setObjectName("MdEditor")
        self.editor.setPlaceholderText("支持 Markdown")
        self.editor.textChanged.connect(self._touch)
        self.preview = MarkdownView(self.body_stack)
        self.body_stack.addWidget(self.editor)
        self.body_stack.addWidget(self.preview)
        v.addWidget(self.body_stack, 1)

        modes = QHBoxLayout()
        self.btn_edit = QPushButton("编辑", pane, objectName="GhostMini")
        self.btn_edit.setCheckable(True)
        self.btn_edit.setChecked(True)
        self.btn_edit.clicked.connect(lambda: self._set_mode(False))
        self.btn_preview = QPushButton("预览", pane, objectName="GhostMini")
        self.btn_preview.setCheckable(True)
        self.btn_preview.clicked.connect(lambda: self._set_mode(True))
        modes.addWidget(self.btn_edit)
        modes.addWidget(self.btn_preview)
        modes.addStretch(1)
        v.addLayout(modes)

        self.ai = AIPanel(ctx=self.ctx, parent=pane, title="AI 助手", apply_text="替换正文")
        self.ai.applied.connect(self._apply_replace)
        v.addWidget(self.ai)

        self.stack.addWidget(pane)

    # ---------- 列表 ----------
    def refresh(self, select=None):
        q = (self._query or "").strip().lower()
        rows = [it for it in self._items
                if not q or q in f"{it.get('title','')} {it.get('body','')}".lower()]
        self._rows = rows
        self._loading = True
        self.list.clear()
        for it in rows:
            row = QListWidgetItem(it.get("title") or "未命名")
            row.setData(Qt.UserRole + 1, (it.get("body") or "").strip()[:40] or "空白")
            row.setData(Qt.UserRole + 2, it["id"])
            self.list.addItem(row)
        self._loading = False
        self.count.setText(f"{len(rows)} 条")
        ids = [it["id"] for it in rows]
        target = select or self._cur_id
        if target in ids:
            self._select_row(target)
        elif ids:
            self._select_row(ids[0])
        else:
            self._load(None)

    def _select_row(self, iid):
        self._loading = True
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole + 2) == iid:
                self.list.setCurrentRow(i)
                break
        self._loading = False
        self._load(self._get(iid))

    def _on_select(self):
        if self._loading:
            return
        self._flush()
        item = self.list.currentItem()
        iid = item.data(Qt.UserRole + 2) if item else ""
        self._load(self._get(iid) if iid else None)

    def _get(self, iid):
        return next((x for x in self._items if x["id"] == iid), None)

    def _load(self, item):
        self._loading = True
        self._save_timer.stop()
        self._dirty = False
        self._cur_id = item["id"] if item else ""
        if item is None:
            self.stack.setCurrentIndex(0)
            self.ai.dismiss()
        else:
            self.stack.setCurrentIndex(1)
            self.title_edit.setText(item.get("title") or "")
            self.editor.setPlainText(item.get("body") or "")
            self.preview.set_markdown(item.get("body") or "")
        self._loading = False

    # ---------- 编辑 ----------
    def _touch(self):
        if self._loading or not self._cur_id:
            return
        self._dirty = True
        self._save_timer.start()

    def _flush(self):
        if not self._cur_id or not self._dirty:
            return
        item = self._get(self._cur_id)
        if item is None:
            return
        item["title"] = self.title_edit.text()
        item["body"] = self.editor.toPlainText()
        item["updated_at"] = now_ms()
        self._save()
        self._dirty = False
        self.refresh(select=self._cur_id)

    def _save(self):
        self.doc.save(self._items)

    def new_item(self):
        item = {"id": new_id(), "title": "", "body": "",
                "created_at": now_ms(), "updated_at": now_ms()}
        self._items.insert(0, item)
        self._save()
        self.refresh(select=item["id"])
        self.title_edit.setFocus()
        self.ctx.toast("已新建", "ok")

    def delete_current(self):
        if not self._cur_id:
            self.ctx.toast("请先选择一条", "warn")
            return
        if ConfirmDialog("删除", "确定删除这一条？", parent=self).exec_() != QDialog.Accepted:
            return
        self._items = [x for x in self._items if x["id"] != self._cur_id]
        self._save()
        self._cur_id = ""
        self.refresh()
        self.ctx.toast("已删除", "ok")

    def _set_mode(self, preview):
        self._flush()
        if preview:
            self.preview.set_markdown(self.editor.toPlainText())
        self.body_stack.setCurrentIndex(1 if preview else 0)

    # ---------- AI ----------
    def run_ai(self):
        text = self.editor.toPlainText().strip()
        if not text:
            self.ctx.toast("先写点内容", "warn")
            return
        # 提示词来自本应用的 prompts.py，用户可在「提示词设置」里改写
        p = self.ctx.prompts.prompt("summarize", text)
        self.ai.run(p["system"], p["user"])

    def open_settings(self):
        from ...ui.app_hub import AppHubDialog
        d = AppHubDialog("示例应用", "🧩", self.ctx.prompts, self.ctx.settings,
                         self.ctx.data_dir, parent=self, on_saved=self.apply_settings)
        d.exec_()

    def _apply_replace(self, text):
        self.editor.setPlainText(text)
        self._touch()
        self._flush()
        self.ctx.toast("已写入正文", "ok")

    # ---------- 宿主钩子 ----------
    def on_search(self, text):
        self._query = text or ""
        self.refresh()
        return len(self._rows)

    def on_deactivate(self):
        self._flush()

    def apply_theme(self):
        self.preview.apply_theme()
        self.ai.view.apply_theme()
        self.list.viewport().update()
