"""__APP_NAME__ 应用（脚手架生成）。

改这三处就能变成自己的应用：
1. `_load` / `_save` —— 存储结构（当前是 [{id,title,body,created_at,updated_at}]）
2. `_render` —— 列表项显示什么
3. `AppBodySurface` —— 文本面声明。AI 动作由宿主按这份声明渲染到浮条与菜单上，
   **不需要写任何 `ai.run`**（§19 TA-2）。

宿主能力只经 `self.ctx` 获取：`ctx.ai` / `ctx.doc()` / `ctx.toast()` / `ctx.open_page()`。
"""
from PyQt5.QtCore import QPoint, Qt, QTimer
from PyQt5.QtGui import QTextCursor
from PyQt5.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidgetItem, QPlainTextEdit,
    QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from ...core.storage import new_id, now_ms
from ...core.text_ai import MODE_APPEND, MODE_INSERT, MODE_REPLACE, TextSurface
from ...core.uikit import ListDetailPage, MarkdownView, insert_block_text
from ...ui.dialogs import ConfirmDialog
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
        self._build_ui()
        # 文本面注册（§19 TA-2）：声明「哪个控件是正文」，AI 就接上了
        self._rev = 0
        self._surface = AppBodySurface(self)
        self.ctx.text_ai.attach(self._surface)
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
        self.ai_btn = QPushButton("✨ AI", pane, objectName="GhostMini")
        self.ai_btn.setToolTip("对选中的文字或整篇做 AI 加工")
        self.ai_btn.clicked.connect(self._show_ai_menu)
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
        self._rev += 1
        if item is None:
            self.stack.setCurrentIndex(0)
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
        self._rev += 1                     # 内容版本，采纳前用来拦「正文已变」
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

    # ---------- AI（§19） ----------
    def _show_ai_menu(self):
        """动作清单由宿主按 `AppBodySurface` 的声明生成，本页不维护按钮表。"""
        menu = self.ctx.text_menu_for(self.editor, self)
        if menu is None:
            self.ctx.toast("文字助手不可用", "warn")
            return
        if not menu.actions():
            return
        menu.exec_(self.ai_btn.mapToGlobal(QPoint(0, self.ai_btn.height() + 4)))
        menu.deleteLater()          # 每次点击都新建菜单，用完就回收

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
        self.preview.apply_theme()
        self.list.viewport().update()


class AppBodySurface(TextSurface):
    """正文的文本面（§19 TA-1）。

    换成自己的应用时，这个类通常只需要改 `app_id` / `surface_id` / `label`
    与 `constraints()`——取文与回写的模式不用动。
    """

    app_id = "__APP_ID__"
    surface_id = "__APP_ID__.body"
    label = "正文"
    # 默认不声明 `ghost_action`（TA-15）：这个模板只有「摘要」，且编辑器不是
    # `MediaTextEdit`（没有 set_ghost）。新应用若要就地建议，换成 MediaTextEdit
    # 并补一条 `continue` 动作提示词，再写 `ghost_action = "continue"`。

    def __init__(self, page):
        self.page = page
        self._sel = None
        self._blk = None
        self._scope = ""

    def widget(self):
        return self.page.editor

    def text(self):
        self._scope = "document"
        return self.page.editor.toPlainText()

    def selection(self):
        cur = self.page.editor.textCursor()
        if not cur.hasSelection():
            self._sel = None
            return ""
        self._scope = "selection"
        self._sel = QTextCursor(cur)
        return cur.selectedText()

    def block(self):
        cur = self.page.editor.textCursor()
        self._scope = "paragraph"
        self._blk = QTextCursor(cur)
        self._blk.select(QTextCursor.BlockUnderCursor)
        return cur.block().text()

    def constraints(self):
        """这个应用对输出的额外要求；没有就返回 {}。"""
        return {"format": "Markdown"}

    def revision(self):
        return f"{self.page._cur_id}:{self.page._rev}"

    def apply(self, text, mode):
        ed = self.page.editor
        if not self.page._cur_id:
            return False
        # 三种模式都要处理：动作声明决定用哪种（摘要=插入、续写=追加、排版=替换），
        # 只实现替换的话，模板自带的「摘要」点下去会写不回来。
        if mode == MODE_REPLACE:
            if self._scope == "selection" and self._sel is not None:
                QTextCursor(self._sel).insertText(text)
            elif self._scope == "paragraph" and self._blk is not None:
                QTextCursor(self._blk).insertText(text)
            else:
                # 不用 setPlainText：它会清空撤销栈，让「采纳整篇重写」无法撤回，
                # 还会把光标弹回文档开头（TA-12 / TA-19）。
                cur = QTextCursor(ed.document())
                cur.select(QTextCursor.Document)
                cur.insertText(text)
        elif mode == MODE_INSERT:
            insert_block_text(ed, text)
        elif mode == MODE_APPEND:
            # 用光标追加，不用 setPlainText：后者会把光标重置到文档开头、
            # 清空撤销栈——就地建议按 Tab 采纳后用户会突然「跳回开头」，
            # 而且这一次采纳无法撤销（TA-15）。
            body = ed.toPlainText()
            sep = "" if not body or body.endswith("\n") else "\n\n"
            cur = QTextCursor(ed.document())
            cur.movePosition(QTextCursor.End)
            cur.insertText(sep + text.strip() + "\n")
            ed.setTextCursor(cur)
        else:
            return False
        self._sel = None
        self._blk = None
        self.page._touch()
        self.page._flush()
        return True
