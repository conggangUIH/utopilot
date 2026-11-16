"""__APP_NAME__ 应用（脚手架生成）。

改这三处就能变成自己的应用：
1. `_load` / `_save` —— 存储结构（当前是 [{id,title,body,created_at,updated_at}]）
2. `_render` —— 列表项显示什么
3. `MarkdownAI(...)` —— 给正文控件的元数据（surface_id / label / constraints /
   actions / ghost_action / variables）。AI 文本面、工具带、三视图由控件内建，
   **不需要写 `TextSurface` 子类、不需要摆按钮、也不需要 `ai.run`**（APP-R16~R20）。

宿主能力只经 `self.ctx` 获取：`ctx.ai` / `ctx.doc()` / `ctx.toast()` / `ctx.open_page()`。
"""
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidgetItem,
    QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from ...core.storage import new_id, now_ms
from ...core.uikit import ListDetailPage
from ...ui.dialogs import ConfirmDialog
from ...ui.md_editor import MarkdownAI, MarkdownPreviewEditor
from ...ui.widgets import ElideLabel, EmptyState, TwoLineDelegate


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
        self._mode_applied = False          # 构造期按设置定一次态（NS-15 / APP-R15）
        self._build_ui()
        # 文本面由正文控件内建并自注册（APP-R16 / TA-23）：这里只留别名。
        self._surface = self.body.surface()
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
        # 同屏预览必须在 early return 之前应用（APP-R18 / AS-2）
        self.body.set_live_preview(bool(self.ctx.settings.get("live_preview", True)))
        self.body.refresh_ai_actions()
        # 构造期定一次态；之后用户手动切过模式就不再被「保存设置」抢回去。
        if self._mode_applied and self._cur_id:
            return
        self._set_mode(bool(self.ctx.settings.get("default_preview", True)))
        self._mode_applied = True

    # ---------- 界面 ----------
    def _build_ui(self):
        btn_new = QPushButton("＋ 新建", self, objectName="Primary")
        btn_new.setFixedHeight(30)
        btn_new.clicked.connect(self.new_item)
        self.left_header.addWidget(btn_new)
        self.left_header.addStretch(1)
        self.list.setItemDelegate(TwoLineDelegate(self.list))
        self.list.itemSelectionChanged.connect(self._on_select)
        self.count = ElideLabel("", self, objectName="AppCount", natural=True)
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
        btn_set = QPushButton("⚙", pane, objectName="GhostMini")
        btn_set.setToolTip("应用设置与提示词")
        btn_set.clicked.connect(self.open_settings)
        head.addWidget(btn_set)
        btn_del = QPushButton("删除", pane, objectName="Danger")
        btn_del.clicked.connect(self.delete_current)
        head.addWidget(btn_del)
        v.addLayout(head)

        # 正文区用平台共享控件（APP-R15 / APP-R16）：默认预览，控件自带 AI 文本面。
        self.body = MarkdownPreviewEditor(
            pane, default_preview=True, ctx=self.ctx,
            ai=MarkdownAI(
                surface_id="__APP_ID__.body",
                label="正文",
                constraints={"format": "Markdown"},
                variables={"language": "与原文同语言"},
            ),
        )
        # 一行接入（APP-R17）：工具条 / AI 文本面 / 图片回落 / 采纳落盘全在控件里，
        # 页面只把「改了之后怎么办」四个回调交给它。
        self.body.bind(self._flush, self._touch, None,
                       self._on_mode_changed)
        self.body.editor.setPlaceholderText("支持 Markdown")
        # 别名：保存仍按老名字取正文，换成平台控件不必全页改写
        self.editor = self.body.editor
        self.preview = self.body.preview
        self.body_stack = self.body.stack
        v.addWidget(self.body, 1)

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
        else:
            self.stack.setCurrentIndex(1)
            self.title_edit.setText(item.get("title") or "")
            self.body.set_text(item.get("body") or "", key=self._cur_id)
        self._loading = False

    # ---------- 编辑 ----------
    def _touch(self):
        if self._loading or not self._cur_id:
            return
        self._dirty = True
        # 内容版本号由正文控件维护（APP-R16 / TA-23）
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

    def _is_preview(self):
        """当前正文是不是只读渲染态（TA-22）。"""
        return self.body.is_preview()

    def _on_mode_changed(self, preview):
        if preview:
            self._flush()

    def _set_mode(self, preview):
        self.body.set_mode(bool(preview))

    def open_settings(self):
        """交给宿主在「应用」页内嵌呈现（PRD AL-2），应用不自己造窗口。"""
        self.ctx.open_app_settings(0)

    # ---------- 宿主钩子 ----------
    def on_search(self, text):
        self._query = text or ""
        self.refresh()
        return len(self._rows)

    def on_deactivate(self):
        self._flush()

    def apply_theme(self):
        self.body.apply_theme()
        self.list.viewport().update()


