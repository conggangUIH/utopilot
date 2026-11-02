"""笔记应用页面（PRD §18.3 NS-1~NS-10）。

结构：左列表（新建 / 导入 / 计数 / 导出全部）+ 右详情（标题 + 编辑/预览 + AI 面板）。
落盘：800ms 防抖自动保存，切换条目 / 切页 / 关闭前强制保存。
"""
import time
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QButtonGroup, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidgetItem,
    QMenu, QPlainTextEdit, QPushButton, QShortcut, QStackedWidget, QVBoxLayout, QWidget,
)

from ...core.uikit import AIPanel, ListDetailPage, MarkdownView
from ...ui.dialogs import ConfirmDialog, InputDialog
from ...ui.widgets import ElideLabel, EmptyState, TwoLineDelegate
from .data import (
    NoteRepo, display_title, from_json, from_markdown, plain_preview,
    safe_filename, sub_line, to_markdown, unique_name,
)

AI_TITLE = {"polish": "润色", "summary": "摘要", "continue": "续写"}


class NotesPage(ListDetailPage):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.repo = NoteRepo(ctx)
        self._cur_id = ""
        self._dirty = False
        self._loading = False
        self._query = ""
        self._last_toast = 0.0
        self._rows = []                     # 当前列表展示的笔记（已过滤排序）

        self._build_left()
        self._build_right()
        self._bind_shortcuts()

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(800)
        self._save_timer.timeout.connect(lambda: self._flush())

        hint = self.repo.corrupt_backup()
        self.refresh()
        self.apply_settings()
        if hint:
            self.ctx.toast(f"笔记数据损坏，已备份为 {hint.name}", "warn")

    # ================= 应用设置（§18.7） =================
    def apply_settings(self):
        """把本应用的设置落到实际行为上（保存设置后由页面自己重新应用）。"""
        st = self.ctx.settings
        ms = int(st.get("autosave_ms", 800) or 800)
        self._save_timer.setInterval(max(300, ms))
        if not self._cur_id:
            preview = bool(st.get("default_preview", False))
            self._set_mode(preview)
            self.btn_preview.setChecked(preview)
            self.btn_edit.setChecked(not preview)

    def open_settings(self):
        """本应用的可调项（设置 / 提示词 / 数据）——交给宿主在「应用」页内嵌呈现。

        应用不自己造窗口：面板的返回按钮会回到笔记页（PRD AL-2 / AL-7）。
        """
        self.ctx.open_app_settings(0)

    # ================= 左栏 =================
    def _build_left(self):
        btn_new = QPushButton("＋ 新建", self, objectName="Primary")
        btn_new.setFixedHeight(30)
        btn_new.clicked.connect(self.new_note)
        self.left_header.addWidget(btn_new)
        self.left_header.addStretch(1)
        btn_import = QPushButton("导入", self, objectName="GhostMini")
        btn_import.setToolTip("导入 .md / .json 笔记")
        btn_import.clicked.connect(self.import_notes)
        self.left_header.addWidget(btn_import)
        btn_set = QPushButton("⚙", self, objectName="GhostMini")
        # 同备忘录：按 sizeHint（字形 + QSS 内边距）给宽，不写死 32px 这种
        # 「刚好够、改个字号就切」的魔数（TH-18）。
        btn_set.setFixedSize(btn_set.sizeHint())
        btn_set.setToolTip("笔记应用设置")
        btn_set.clicked.connect(self.open_settings)
        self.left_header.addWidget(btn_set)

        self.list.setItemDelegate(TwoLineDelegate(self.list))
        self.list.itemSelectionChanged.connect(self._on_select)
        self.list.customContextMenuRequested.connect(self._menu)

        self.count = ElideLabel("", self, objectName="AppCount", natural=True)
        self.left_footer.addWidget(self.count)
        self.left_footer.addStretch(1)
        btn_all = QPushButton("导出全部", self, objectName="GhostMini")
        btn_all.clicked.connect(self.export_all)
        self.left_footer.addWidget(btn_all)

    # ================= 右栏 =================
    def _build_right(self):
        self.stack = QStackedWidget(self)
        self.right_layout.addWidget(self.stack, 1)

        empty = QWidget(self)
        ev = QVBoxLayout(empty)
        ev.setContentsMargins(0, 0, 0, 0)
        self.empty = EmptyState("📝", "还没有笔记",
                               "点左上角「＋ 新建」写下第一条；支持 Markdown，Ctrl+S 立即保存", empty)
        ev.addWidget(self.empty, 1)
        self.empty_page = empty

        editor = QWidget(self)
        v = QVBoxLayout(editor)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        self.editor_page = editor

        head = QHBoxLayout()
        head.setSpacing(8)
        self.title_edit = QLineEdit(editor, objectName="AppTitle")
        self.title_edit.setPlaceholderText("未命名笔记")
        self.title_edit.textEdited.connect(self._on_title_edited)
        head.addWidget(self.title_edit, 1)
        self.meta = QLabel("", editor, objectName="AppMeta")
        head.addWidget(self.meta)
        v.addLayout(head)

        # 动作行单独一行：最小窗宽下（右侧仅约 400px）六个按钮与标题挤在一起会溢出
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.ai_btn = QPushButton("✨ AI", editor, objectName="GhostMini")
        self.ai_btn.setToolTip("交给 AI 加工选中笔记")
        ai_menu = QMenu(self.ai_btn)
        ai_menu.addAction("润色这段", lambda: self.run_ai("polish"))
        ai_menu.addAction("生成摘要", lambda: self.run_ai("summary"))
        ai_menu.addAction("接着写下去", lambda: self.run_ai("continue"))
        self.ai_btn.setMenu(ai_menu)

        self.btn_edit = QPushButton("编辑", editor, objectName="GhostMini")
        self.btn_preview = QPushButton("预览", editor, objectName="GhostMini")
        for b in (self.btn_edit, self.btn_preview):
            b.setCheckable(True)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_group.addButton(self.btn_edit, 0)
        self.mode_group.addButton(self.btn_preview, 1)
        self.btn_edit.setChecked(True)
        self.btn_edit.clicked.connect(lambda: self._set_mode(False))
        self.btn_preview.clicked.connect(lambda: self._set_mode(True))

        self.btn_export = QPushButton("导出", editor, objectName="GhostMini")
        self.btn_export.clicked.connect(self.export_current)
        self.btn_del = QPushButton("删除", editor, objectName="Danger")
        self.btn_del.clicked.connect(self.delete_current)

        bar.addWidget(self.ai_btn)
        bar.addWidget(self.btn_edit)
        bar.addWidget(self.btn_preview)
        bar.addStretch(1)
        bar.addWidget(self.btn_export)
        bar.addWidget(self.btn_del)
        v.addLayout(bar)

        self.body_stack = QStackedWidget(editor)
        self.editor = QPlainTextEdit(self.body_stack)
        self.editor.setObjectName("MdEditor")
        self.editor.setPlaceholderText(
            "支持 Markdown：# 标题　- 列表　**粗体**　`代码`　| 表格 |　``` 代码块 ```")
        self.editor.textChanged.connect(self._touch)
        self.preview = MarkdownView(self.body_stack)
        self.body_stack.addWidget(self.editor)
        self.body_stack.addWidget(self.preview)
        v.addWidget(self.body_stack, 1)

        self.ai = AIPanel(ctx=self.ctx, parent=editor,
                          title="AI 助手", apply_text="插入到光标", second_text="替换正文")
        self.ai.applied.connect(self._insert_ai)
        self.ai.second_applied.connect(self._replace_ai)
        v.addWidget(self.ai)

        self.stack.addWidget(empty)
        self.stack.addWidget(editor)

    def _bind_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.manual_save)

    # ================= 列表 =================
    def _visible(self):
        """当前检索下的展示序列（顺序即列表顺序，refresh / 重排共用）。"""
        q = (self._query or "").strip().lower()
        notes = self.repo.ordered()
        return [n for n in notes if q in self._hit_text(n)] if q else notes

    def refresh(self, select=None, reload=True):
        q = (self._query or "").strip().lower()
        notes = self._visible()
        self._rows = notes

        self._loading = True
        self.list.clear()
        for n in notes:
            title, sub, tip = self._row_texts(n)
            self.list.addItem(_list_item(title, sub, n["id"], tip=tip))
        self._loading = False

        self.count.setText(f"命中 {len(notes)} / 共 {len(self.repo.all())} 条" if q
                           else f"{len(notes)} 条笔记")
        target = select or self._cur_id
        ids = [n["id"] for n in notes]
        if target in ids:
            self._select_row(target, reload=reload)
        elif ids:
            self._select_row(ids[0], reload=reload)
        else:
            self._load(None)
            if q:
                self.empty.set_text("🔍", "没有匹配的笔记", f"没有找到包含「{self._query}」的笔记 · 清空搜索")
            else:
                self.empty.set_text("📝", "还没有笔记",
                                    "点左上角「＋ 新建」写下第一条；支持 Markdown，Ctrl+S 立即保存")

    @staticmethod
    def _hit_text(n):
        return f"{n.get('title','')} {n.get('body','')} {' '.join(n.get('tags') or [])}".lower()

    def _select_row(self, nid, reload=True):
        self._loading = True
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole + 2) == nid:
                self.list.setCurrentRow(i)
                break
        self._loading = False
        if reload:
            self._load(self.repo.get(nid))

    def _on_select(self):
        if self._loading:
            return
        self._flush()
        it = self.list.currentItem()
        nid = it.data(Qt.UserRole + 2) if it is not None else ""
        self._resort(keep=nid)
        if nid and self._row_of(nid) < 0:
            # 改完标题后不再命中当前检索词：这条已被移出列表，右栏跟着列表走，
            # 不能留一份「列表没选中它、右栏却在显示它」的错位
            it = self.list.currentItem()
            nid = it.data(Qt.UserRole + 2) if it is not None else ""
        self._load(self.repo.get(nid) if nid else None)

    def _load(self, note):
        self._loading = True
        self._save_timer.stop()
        self._dirty = False
        self._cur_id = note["id"] if note else ""
        if note is None:
            self.stack.setCurrentWidget(self.empty_page)
            self.ai.dismiss()
        else:
            self.stack.setCurrentWidget(self.editor_page)
            self.title_edit.setText(note.get("title") or "")
            self.editor.setPlainText(note.get("body") or "")
            self.preview.set_markdown(note.get("body") or "")
            self._update_meta(note)
        self._loading = False

    def _update_meta(self, note):
        dt = time.strftime("%m-%d %H:%M", time.localtime(note.get("updated_at", 0) / 1000))
        self.meta.setText(f"{len(note.get('body') or '')} 字 · 更新 {dt}")

    # ================= 编辑与保存 =================
    def _touch(self):
        if self._loading or not self._cur_id:
            return
        self._dirty = True
        self.meta.setText("未保存…")
        self._save_timer.start()

    def _flush(self, manual=False):
        if not self._cur_id or not self._dirty:
            if manual and self._cur_id:
                self.ctx.toast("没有需要保存的修改", "info")
            return
        body = self.editor.toPlainText()
        note = self.repo.update(self._cur_id, title=self.title_edit.text(), body=body)
        self._dirty = False
        if note is None:
            return
        self._update_meta(note)
        self._refresh_row(note)
        if self.mode_group.checkedId() == 1:
            self.preview.set_markdown(body)
        now = time.time()
        if manual or now - self._last_toast > 3:
            self._last_toast = now
            self.ctx.toast("已保存", "ok")

    def manual_save(self):
        self._flush(manual=True)

    # ---------- 列表行同步（NS-11） ----------
    def _row_of(self, nid):
        """按业务 id 找列表行号（找不到返回 -1）。"""
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole + 2) == nid:
                return i
        return -1

    @staticmethod
    def _row_texts(note):
        """列表行三段文案：标题 / 副行 / tooltip。

        refresh 建行与编辑后就地同步共用这一份，避免「重建时对、就地更新时少一段」
        这种只有肉眼才能发现的分叉（NS-11）。
        """
        title = display_title(note)
        sub = sub_line(note)
        if note.get("pinned"):
            sub = "📌 " + sub
        body = note.get("body") or ""
        tip = title + ("\n" + plain_preview(body, 160) if body else "")
        return title, sub, tip

    def _on_title_edited(self, _text):
        """标题击键：立即同步列表标题，不等 800ms 防抖。

        标题是列表的主展示文本，防抖是「什么时候落盘」的优化，不该顺带把
        列表刷新也推迟——用户改完标题抬头看列表还是旧字，就是数据没保存。
        """
        self._touch()
        self._sync_typing()

    def _sync_typing(self):
        """编辑中就地更新本行标题与 tooltip 首行（副行时间 / 字数等落盘后再更新）。"""
        i = self._row_of(self._cur_id)
        if i < 0:
            return
        text = self.title_edit.text()
        # 只有标题为空、需要回退到正文一级标题时才去取正文
        body = "" if text.strip() else self.editor.toPlainText()
        title = display_title({"title": text, "body": body})
        it = self.list.item(i)
        it.setData(Qt.DisplayRole, title)
        # tooltip 的正文预览不跟着每次击键重算（正则扫全文，长笔记会掉字感），
        # 只换首行标题，落盘后整体刷新
        head, sep, rest = it.toolTip().partition("\n")
        it.setToolTip(title + (sep + rest if sep else ""))

    def _refresh_row(self, note):
        """保存后全量同步该行：标题 + 副行 + tooltip（NS-11）。"""
        i = self._row_of(note["id"])
        if i < 0:
            return
        title, sub, tip = self._row_texts(note)
        it = self.list.item(i)
        it.setData(Qt.DisplayRole, title)
        it.setData(Qt.UserRole + 1, sub)
        it.setToolTip(tip)
        # 副行字数变化可能改变折行数 → 行高要重算；延迟布局不动滚动位置（TH-20）
        self.list.scheduleDelayedItemsLayout()

    def _order_ids(self):
        return [n["id"] for n in self._visible()]

    def _order_stale(self):
        return self._order_ids() != [
            self.list.item(i).data(Qt.UserRole + 2) for i in range(self.list.count())]

    def _resort(self, keep=None):
        """按真实排序重排列表（NS-12）。

        排序键是 `updated_at`，一保存当前条目就该排到最前；但**编辑过程中不重排**，
        否则正在写的那一行会突然跳到顶上，光标准心一起被夺走。只在「离开这条」
        （切换条目 / 切页）时才补上这次重排。

        走 `refresh(reload=False)` 而不是搬行：改标题可能让这条不再命中当前检索词，
        搬行只会把它留在原地，列表就多出一条不该显示的条目。
        """
        if not self._order_stale():
            return False
        self.refresh(select=keep or self._cur_id, reload=False)
        return True

    def _set_mode(self, preview):
        if preview:
            self._flush()
            self.preview.set_markdown(self.editor.toPlainText())
            self.body_stack.setCurrentWidget(self.preview)
        else:
            self.body_stack.setCurrentWidget(self.editor)
            self.editor.setFocus()

    # ================= 动作 =================
    def new_note(self):
        self._flush()
        note = self.repo.create()
        self.refresh(select=note["id"])
        self._set_mode(False)
        self.title_edit.setFocus()
        self.title_edit.selectAll()
        self.ctx.toast("已新建笔记", "ok")

    def delete_current(self):
        if not self._cur_id:
            self.ctx.toast("请先选择一条笔记", "warn")
            return
        note = self.repo.get(self._cur_id)
        dlg = ConfirmDialog("删除笔记", f"确定删除「{display_title(note)}」？删除后不可恢复。", parent=self)
        if dlg.exec_() != QDialog.Accepted:
            return
        nid = self._cur_id
        self._dirty = False
        self.repo.delete(nid)
        self._cur_id = ""
        self.refresh()
        self.ctx.toast("已删除笔记", "ok")

    def toggle_pin(self, nid):
        note = self.repo.get(nid)
        if note is None:
            return
        self.repo.update(nid, pinned=not note.get("pinned"))
        self.refresh(select=nid)
        self.ctx.toast("已置顶" if not note.get("pinned") else "已取消置顶", "ok")

    def rename(self, nid):
        note = self.repo.get(nid)
        if note is None:
            return
        dlg = InputDialog("重命名笔记", "输入新的标题", note.get("title") or display_title(note), parent=self)
        if dlg.exec_() != QDialog.Accepted:
            return
        title = dlg.edit.text().strip()
        self.repo.update(nid, title=title)
        self.refresh(select=nid)
        self.ctx.toast("已重命名", "ok")

    # ================= AI =================
    def run_ai(self, kind):
        note = self.repo.get(self._cur_id)
        if note is None:
            self.ctx.toast("请先选择一条笔记", "warn")
            return
        body = self.editor.toPlainText().strip()
        if not body:
            self.ctx.toast("笔记还是空的，先写点内容吧", "warn")
            return
        self._flush()
        # 提示词属于本应用（app/apps/notes/prompts.py），用户可在「提示词」里逐条改写
        item = self.ctx.prompts.get(kind) or {}
        p = self.ctx.prompts.prompt(kind, body)
        self.ai.set_actions(
            apply_text="插入到光标" if kind != "continue" else "追加到末尾",
            second_text="替换正文" if kind in ("polish",) else "",
        )
        self.ai.title.setText(f"AI 助手 · {item.get('name') or AI_TITLE.get(kind, '')}")
        self.ai.run(p["system"], p["user"])

    def _insert_ai(self, text):
        if not self._cur_id:
            return
        if self.ai.apply_btn.text() == "追加到末尾":
            body = self.editor.toPlainText()
            sep = "" if not body or body.endswith("\n") else "\n\n"
            self.editor.setPlainText(body + sep + text.strip() + "\n")
        else:
            cursor = self.editor.textCursor()
            cursor.insertText(text)
            self.editor.setTextCursor(cursor)
        self._touch()
        self._flush()
        self.ctx.toast("已写入笔记", "ok")

    def _replace_ai(self, text):
        if not self._cur_id:
            return
        self.editor.setPlainText(text)
        self._touch()
        self._flush()
        self.ctx.toast("已替换正文", "ok")

    # ================= 导入 / 导出 =================
    def _with_meta(self):
        """导出是否带 front-matter（应用设置 export_frontmatter）。"""
        return bool(self.ctx.settings.get("export_frontmatter", True))

    def export_current(self):
        note = self.repo.get(self._cur_id)
        if note is None:
            self.ctx.toast("请先选择一条笔记", "warn")
            return
        self._flush()
        suggested = str(Path.home() / f"{safe_filename(display_title(note))}.md")
        path, _ = QFileDialog.getSaveFileName(self, "导出笔记", suggested, "Markdown (*.md)")
        if not path:
            return
        try:
            Path(path).write_text(to_markdown(note, self._with_meta()), encoding="utf-8")
        except OSError as e:
            self.ctx.toast(f"导出失败：{e}", "error")
            return
        self.ctx.toast(f"已导出 {Path(path).name}", "ok")

    def export_all(self):
        notes = self.repo.ordered()
        if not notes:
            self.ctx.toast("还没有可导出的笔记", "warn")
            return
        self._flush()
        folder = QFileDialog.getExistingDirectory(self, "选择导出目录", str(Path.home()))
        if not folder:
            return
        used, ok = set(), 0
        base = Path(folder)
        for n in notes:
            name = unique_name(safe_filename(display_title(n)), used) + ".md"
            try:
                (base / name).write_text(to_markdown(n, self._with_meta()), encoding="utf-8")
                ok += 1
            except OSError:
                continue
        self.ctx.toast(f"已导出 {ok}/{len(notes)} 条笔记", "ok" if ok == len(notes) else "warn")

    def import_notes(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "导入笔记", str(Path.home()),
            "笔记文件 (*.md *.markdown *.json);;Markdown (*.md *.markdown);;JSON (*.json);;所有文件 (*.*)")
        if not paths:
            return
        imported, failed = [], []
        for p in paths:
            try:
                text = Path(p).read_text("utf-8", errors="replace")
                notes = from_json(text) if p.lower().endswith(".json") else [from_markdown(text, p)]
                imported.extend([n for n in notes if (n.get("body") or n.get("title"))])
            except Exception as e:                  # noqa: BLE001 - 单文件失败不阻断其它文件
                failed.append(f"{Path(p).name}（{e}）")
        if imported:
            self.repo.append_many(imported)
            self.refresh(select=imported[0]["id"])
        if failed:
            self.ctx.toast(f"导入完成 {len(imported)} 条，{len(failed)} 个文件失败：{failed[0]}", "warn")
        elif imported:
            self.ctx.toast(f"已导入 {len(imported)} 条笔记", "ok")
        else:
            self.ctx.toast("没有可导入的内容", "warn")

    # ================= 菜单 =================
    def _menu(self, pos):
        it = self.list.itemAt(pos)
        if it is None:
            return
        nid = it.data(Qt.UserRole + 2)
        note = self.repo.get(nid)
        if note is None:
            return
        menu = QMenu(self)
        a_open = menu.addAction("查看这条笔记")
        a_pin = menu.addAction("取消置顶" if note.get("pinned") else "置顶")
        a_ren = menu.addAction("重命名")
        a_exp = menu.addAction("导出为 .md")
        menu.addSeparator()
        a_del = menu.addAction("删除")
        act = menu.exec_(self.list.mapToGlobal(pos))
        if act is None:
            return
        if act is a_open:
            self._select_row(nid)
        elif act is a_pin:
            self.toggle_pin(nid)
        elif act is a_ren:
            self.rename(nid)
        elif act is a_exp:
            self._select_row(nid)
            self.export_current()
        elif act is a_del:
            self._select_row(nid)
            self.delete_current()

    # ================= 宿主钩子 =================
    def on_search(self, text):
        self._query = text or ""
        self.refresh()
        return len(self._rows)

    def on_activate(self):
        pass

    def on_deactivate(self):
        self._flush()
        self._resort()

    def apply_theme(self):
        self.preview.apply_theme()
        self.ai.view.apply_theme()
        self.list.viewport().update()


def _list_item(title, sub, nid, tip=""):
    """列表项：DisplayRole=标题，UserRole+1=副行，UserRole+2=业务 id。"""
    it = QListWidgetItem(title)
    it.setData(Qt.UserRole + 1, sub)
    it.setData(Qt.UserRole + 2, nid)
    it.setToolTip(tip or title)
    return it
