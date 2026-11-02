"""备忘录应用页面（PRD §18.4 MM-1~MM-8）。

左栏：快速新增 + 筛选 + 可勾选清单；右栏：标题 / 完成 / 重要 / 正文（编辑·预览）+ AI 面板。
与笔记共用 `ListDetailPage`、`MarkdownView`、`AIPanel`，差别只在数据结构与交互。
"""
import time
from pathlib import Path

from PyQt5.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidgetItem, QMenu, QPlainTextEdit, QPushButton, QShortcut, QStackedWidget,
    QVBoxLayout, QWidget,
)

from ...core.uikit import AIPanel, ListDetailPage, MarkdownView
from ...ui.dialogs import ConfirmDialog
from ...ui.widgets import ElideLabel, EmptyState
from .data import (
    MemoRepo, display_title, from_checklist, plain_preview, sub_line, to_checklist,
)

AI_TITLE = {"extract": "提取待办", "tidy": "整理归类"}
FILTERS = [("all", "全部"), ("open", "未完成"), ("done", "已完成")]


class MemoRow(QWidget):
    """列表行：勾选框 + 标题（完成置灰删除线）+ 副行（MM-1）。"""

    toggled = pyqtSignal(str, bool)

    def __init__(self, memo, parent=None):
        super().__init__(parent)
        self.nid = memo["id"]
        h = QHBoxLayout(self)
        h.setContentsMargins(8, 6, 8, 6)
        h.setSpacing(10)

        self.chk = QCheckBox(self)
        self.chk.setChecked(bool(memo.get("done")))
        self.chk.stateChanged.connect(
            lambda s: self.toggled.emit(self.nid, s == Qt.Checked))
        h.addWidget(self.chk, 0, Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)
        self.title = ElideLabel(display_title(memo), self, objectName="MemoTitle")
        self.title.setProperty("done", "true" if memo.get("done") else "false")
        col.addWidget(self.title)
        self.sub = ElideLabel(sub_line(memo), self, objectName="AppMeta")
        self.sub.setProperty("done", "true" if memo.get("done") else "false")
        col.addWidget(self.sub)
        h.addLayout(col, 1)
        self._apply_tip(memo)

    def _apply_tip(self, memo):
        tip = display_title(memo)
        preview = plain_preview(memo.get("body", ""), 200)
        if preview:
            tip += "\n" + preview
        # 只设行级 tooltip：标题自己的 tooltip 归 ElideLabel 管（省略时给全文），
        # 这里再设一遍会被它下一次 _apply 清空，形成「有时有、有时没有」。
        self.setToolTip(tip)

    def refresh_text(self, memo, live_title=None):
        """同步行文案（MM-9）：标题 / 副行 / 完成态样式。

        `live_title` 用于「标题还在输入、尚未落盘」的即时同步：此时副行的时间
        与字数还是旧的，不该跟着跳；正文预览也不重算（正则扫全文，长正文会卡字），
        只替换 tooltip 首行标题。
        """
        self.title.setText(display_title(memo) if live_title is None else live_title)
        if live_title is None:
            self.sub.setText(sub_line(memo))
            self._apply_tip(memo)
        else:
            head, sep, rest = self.toolTip().partition("\n")
            self.setToolTip(live_title + (sep + rest if sep else ""))
        done = "true" if memo.get("done") else "false"
        for w in (self.title, self.sub):
            w.setProperty("done", done)
            w.style().unpolish(w)
            w.style().polish(w)


class MemoPage(ListDetailPage):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.repo = MemoRepo(ctx)
        self._cur_id = ""
        self._dirty = False
        self._loading = False
        self._query = ""
        self._filter = "all"
        self._last_toast = 0.0
        self._rows = []

        self._build_left()
        self._build_right()
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.manual_save)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(800)
        self._save_timer.timeout.connect(lambda: self._flush())

        hint = self.repo.corrupt_backup()
        self.refresh()
        self.apply_settings()
        if hint:
            self.ctx.toast(f"备忘录数据损坏，已备份为 {hint.name}", "warn")

    # ================= 应用设置（§18.7） =================
    def apply_settings(self):
        st = self.ctx.settings
        self._save_timer.setInterval(max(300, int(st.get("autosave_ms", 800) or 800)))
        key = str(st.get("default_filter", "all") or "all")
        btn = self._filter_btns.get(key)
        if btn is not None:
            btn.setChecked(True)
        self.set_filter(key)

    def open_settings(self):
        """本应用的可调项（设置 / 提示词 / 数据）——交给宿主在「应用」页内嵌呈现。"""
        self.ctx.open_app_settings(0)

    # ================= 左栏 =================
    def _build_left(self):
        self.quick = QLineEdit(self)
        self.quick.setObjectName("Search")
        self.quick.setPlaceholderText("输入待办，回车添加")
        self.quick.returnPressed.connect(self.quick_add)
        self.left_header.addWidget(self.quick, 1)
        btn_add = QPushButton("＋", self, objectName="Primary")
        btn_add.setFixedHeight(30)
        btn_add.setFixedWidth(52)          # 主色按钮左右各 16px 内边距，太窄会把「＋」裁掉
        btn_add.setToolTip("新增备忘录")
        btn_add.clicked.connect(self.quick_add)
        self.left_header.addWidget(btn_add)

        # 筛选行插在「快速新增」与列表之间（MM-2）
        row = QWidget(self)
        rh = QHBoxLayout(row)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.setSpacing(4)
        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self._filter_btns = {}
        for i, (key, label) in enumerate(FILTERS):
            b = QPushButton(label, row, objectName="GhostMini")
            b.setCheckable(True)
            b.setChecked(key == "all")
            b.clicked.connect(lambda _, k=key: self.set_filter(k))
            self.filter_group.addButton(b)
            self._filter_btns[key] = b
            rh.addWidget(b)
        rh.addStretch(1)
        btn_set = QPushButton("⚙", row, objectName="GhostMini")
        # 宽度不能写死：⚙ 字形 13px + GhostMini 左右各 9px 内边距 = 31px，
        # 原来写 28px 只留 10px 可用区，齿轮被裁掉一块（TH-18）。
        btn_set.setFixedSize(btn_set.sizeHint())
        btn_set.setToolTip("备忘录应用设置")
        btn_set.clicked.connect(self.open_settings)
        rh.addWidget(btn_set)
        self.left_layout.insertWidget(1, row)

        self.list.itemSelectionChanged.connect(self._on_select)
        self.list.customContextMenuRequested.connect(self._menu)

        self.count = ElideLabel("", self, objectName="AppCount", natural=True)
        self.left_footer.addWidget(self.count)
        self.left_footer.addStretch(1)
        btn_import = QPushButton("导入", self, objectName="GhostMini")
        btn_import.clicked.connect(self.import_memos)
        self.left_footer.addWidget(btn_import)
        btn_export = QPushButton("导出", self, objectName="GhostMini")
        btn_export.clicked.connect(self.export_all)
        self.left_footer.addWidget(btn_export)

    # ================= 右栏 =================
    def _build_right(self):
        self.stack = QStackedWidget(self)
        self.right_layout.addWidget(self.stack, 1)

        empty = QWidget(self)
        ev = QVBoxLayout(empty)
        ev.setContentsMargins(0, 0, 0, 0)
        self.empty = EmptyState("🗒️", "暂无备忘录",
                                "在上方输入框写下待办，回车即可添加；选中条目可编辑正文", empty)
        ev.addWidget(self.empty, 1)
        self.empty_page = empty

        editor = QWidget(self)
        v = QVBoxLayout(editor)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        self.editor_page = editor

        top = QHBoxLayout()
        top.setSpacing(8)
        self.title_edit = QLineEdit(editor, objectName="AppTitle")
        self.title_edit.setPlaceholderText("未命名备忘")
        self.title_edit.textEdited.connect(self._on_title_edited)
        top.addWidget(self.title_edit, 1)
        self.meta = QLabel("", editor, objectName="AppMeta")
        top.addWidget(self.meta)
        v.addLayout(top)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.done_chk = QCheckBox("已完成", editor)
        self.done_chk.stateChanged.connect(self._on_done_toggle)
        bar.addWidget(self.done_chk)
        self.prio_btn = QPushButton("⭐ 重要", editor, objectName="GhostMini")
        self.prio_btn.setCheckable(True)
        self.prio_btn.clicked.connect(self._on_priority)
        bar.addWidget(self.prio_btn)

        self.ai_btn = QPushButton("✨ AI", editor, objectName="GhostMini")
        ai_menu = QMenu(self.ai_btn)
        ai_menu.addAction("提取待办", lambda: self.run_ai("extract"))
        ai_menu.addAction("整理归类", lambda: self.run_ai("tidy"))
        self.ai_btn.setMenu(ai_menu)
        bar.addWidget(self.ai_btn)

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
        bar.addWidget(self.btn_edit)
        bar.addWidget(self.btn_preview)
        bar.addStretch(1)
        self.btn_del = QPushButton("删除", editor, objectName="Danger")
        self.btn_del.clicked.connect(self.delete_current)
        bar.addWidget(self.btn_del)
        v.addLayout(bar)

        self.body_stack = QStackedWidget(editor)
        self.editor = QPlainTextEdit(self.body_stack)
        self.editor.setObjectName("MdEditor")
        self.editor.setPlaceholderText("补充说明、链接、子任务……支持 Markdown")
        self.editor.textChanged.connect(self._touch)
        self.preview = MarkdownView(self.body_stack)
        self.body_stack.addWidget(self.editor)
        self.body_stack.addWidget(self.preview)
        v.addWidget(self.body_stack, 1)

        self.ai = AIPanel(ctx=self.ctx, parent=editor,
                          title="AI 助手", apply_text="追加到正文", second_text="替换正文")
        self.ai.applied.connect(self._insert_ai)
        self.ai.second_applied.connect(self._replace_ai)
        v.addWidget(self.ai)

        self.stack.addWidget(empty)
        self.stack.addWidget(editor)

    # ================= 列表 =================
    def _visible(self):
        """当前检索 + 筛选下的展示序列（顺序即列表顺序）。"""
        q = (self._query or "").strip().lower()
        return [m for m in self.repo.ordered() if self._match(m, q)]

    def refresh(self, select=None, reload=True):
        q = (self._query or "").strip().lower()
        rows = self._visible()
        self._rows = rows

        self._loading = True
        self.list.clear()
        for m in rows:
            it = QListWidgetItem()
            it.setData(Qt.UserRole + 2, m["id"])
            it.setSizeHint(QSize(0, 64))
            self.list.addItem(it)
            row = MemoRow(m, self.list)
            row.toggled.connect(self._toggle_from_row)
            self.list.setItemWidget(it, row)
        self._loading = False

        total, open_n = len(self.repo.all()), self.repo.open_count()
        # 左栏底栏只剩 ~176px（还要放导入/导出），「0 条未完成 · 共 0 条」实测 182px
        # 装不下，1120 宽下也会被省略成「3 条未…」。去掉量词后约 120px，常规即可完整显示；
        # 条数涨到五六位时仍由 ElideLabel 兜底（省略 + 全文 tooltip）。
        if q:
            self.count.setText(f"命中 {len(rows)} · 共 {total}")
        else:
            self.count.setText(f"未完成 {open_n} · 共 {total}")

        ids = [m["id"] for m in rows]
        target = select or self._cur_id
        if target in ids:
            self._select_row(target, reload=reload)
        elif ids:
            self._select_row(ids[0], reload=reload)
        else:
            self._load(None)
            if q:
                self.empty.set_text("🔍", "没有匹配的备忘录",
                                    f"没有找到包含「{self._query}」的备忘录 · 清空搜索")
            elif self._filter == "open":
                self.empty.set_text("✅", "没有未完成的待办", "全部完成了，休息一下")
            elif self._filter == "done":
                self.empty.set_text("🗒️", "还没有已完成的备忘录", "勾选左侧条目即出现在这里")
            else:
                self.empty.set_text("🗒️", "暂无备忘录",
                                    "在上方输入框写下待办，回车即可添加；选中条目可编辑正文")

    def _match(self, memo, q):
        if self._filter == "open" and memo.get("done"):
            return False
        if self._filter == "done" and not memo.get("done"):
            return False
        if not q:
            return True
        return q in f"{memo.get('title','')} {memo.get('body','')}".lower()

    def set_filter(self, key):
        self._flush()
        self._filter = key
        self.refresh(select=self._cur_id)

    def _select_row(self, mid, reload=True):
        self._loading = True
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole + 2) == mid:
                self.list.setCurrentRow(i)
                break
        self._loading = False
        if reload:
            self._load(self.repo.get(mid))

    def _on_title_edited(self, _text):
        """标题击键：立即同步列表标题，不等 800ms 防抖（MM-9）。"""
        self._touch()
        self._sync_typing()

    def _sync_typing(self):
        """编辑中就地更新本行标题与 tooltip 首行；副行时间等落盘后再更新。"""
        if not self._cur_id:
            return
        memo = self.repo.get(self._cur_id) or {}
        text = self.title_edit.text()
        # 只有标题为空、需要回退到正文首行时才去取正文
        body = "" if text.strip() else self.editor.toPlainText()
        live = display_title({"title": text, "body": body})
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.UserRole + 2) != self._cur_id:
                continue
            w = self.list.itemWidget(it)
            if w is not None:
                w.refresh_text(memo, live_title=live)
            return

    def _order_ids(self):
        return [m["id"] for m in self._visible()]

    def _order_stale(self):
        return self._order_ids() != [
            self.list.item(i).data(Qt.UserRole + 2) for i in range(self.list.count())]

    def _resort(self, keep=None):
        """按真实排序重排列表（MM-9）。

        排序键含 `updated_at`，一保存当前条目就该排到最前；但编辑过程中不重排，
        否则正在写的那一行会突然跳走。只在「离开这条」（切换条目 / 切页）时补上。
        行是 `setItemWidget` 挂的 QWidget，搬 item 会连带把 widget 一起删掉，
        所以这里走 `reload=False` 的重建：只重排并选回 `keep`，不重新加载编辑器
        （不重置光标与正文）。
        """
        if not self._order_stale():
            return False
        self.refresh(select=keep or self._cur_id, reload=False)
        return True

    def _on_select(self):
        if self._loading:
            return
        self._flush()
        it = self.list.currentItem()
        mid = it.data(Qt.UserRole + 2) if it is not None else ""
        self._resort(keep=mid)
        if mid and not any(self.list.item(i).data(Qt.UserRole + 2) == mid
                           for i in range(self.list.count())):
            # 改完标题后不再命中当前检索词：右栏跟着列表走，不留错位
            it = self.list.currentItem()
            mid = it.data(Qt.UserRole + 2) if it is not None else ""
        self._load(self.repo.get(mid) if mid else None)

    def _load(self, memo):
        self._loading = True
        self._save_timer.stop()
        self._dirty = False
        self._cur_id = memo["id"] if memo else ""
        if memo is None:
            self.stack.setCurrentWidget(self.empty_page)
            self.ai.dismiss()
        else:
            self.stack.setCurrentWidget(self.editor_page)
            self.title_edit.setText(memo.get("title") or "")
            self.editor.setPlainText(memo.get("body") or "")
            self.preview.set_markdown(memo.get("body") or "")
            self.done_chk.setChecked(bool(memo.get("done")))
            self.prio_btn.setChecked(memo.get("priority") == "high")
            self._update_meta(memo)
        self._loading = False

    def _update_meta(self, memo):
        dt = time.strftime("%m-%d %H:%M", time.localtime(memo.get("updated_at", 0) / 1000))
        state = "已完成" if memo.get("done") else "未完成"
        self.meta.setText(f"{state} · 更新 {dt}")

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
        memo = self.repo.update(self._cur_id, title=self.title_edit.text(), body=body)
        self._dirty = False
        if memo is None:
            return
        self._update_meta(memo)
        self._refresh_row(memo)
        if self.mode_group.checkedId() == 1:
            self.preview.set_markdown(body)
        now = time.time()
        if manual or now - self._last_toast > 3:
            self._last_toast = now
            self.ctx.toast("已保存", "ok")

    def manual_save(self):
        self._flush(manual=True)

    def _refresh_row(self, memo):
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.UserRole + 2) != memo["id"]:
                continue
            w = self.list.itemWidget(it)
            if w is not None:
                w.refresh_text(memo)
            return

    def _set_mode(self, preview):
        if preview:
            self._flush()
            self.preview.set_markdown(self.editor.toPlainText())
            self.body_stack.setCurrentWidget(self.preview)
        else:
            self.body_stack.setCurrentWidget(self.editor)
            self.editor.setFocus()

    # ================= 动作 =================
    def quick_add(self):
        title = self.quick.text().strip()
        if not title:
            self.ctx.toast("先输入一条待办", "warn")
            return
        self._flush()
        memo = self.repo.create(title=title)
        self.quick.clear()
        self.refresh(select=memo["id"])
        self._set_mode(False)
        self.editor.setFocus()
        self.ctx.toast("已添加备忘录", "ok")

    def _toggle_from_row(self, mid, done):
        self._loading = True                 # 刷新会重建行，避免触发选中回调
        self.repo.update(mid, done=done)
        self._loading = False
        self.refresh(select=mid)
        self.ctx.toast("已标记完成" if done else "已取消完成", "ok")

    def _on_done_toggle(self, state):
        if self._loading or not self._cur_id:
            return
        done = state == Qt.Checked
        self.repo.update(self._cur_id, done=done)
        memo = self.repo.get(self._cur_id)
        if memo:
            self._update_meta(memo)
        self.refresh(select=self._cur_id)

    def _on_priority(self):
        if self._loading or not self._cur_id:
            return
        high = self.prio_btn.isChecked()
        self.repo.update(self._cur_id, priority="high" if high else "normal")
        self.refresh(select=self._cur_id)
        self.ctx.toast("已标记为重要" if high else "已取消重要", "ok")

    def delete_current(self):
        if not self._cur_id:
            self.ctx.toast("请先选择一条备忘录", "warn")
            return
        memo = self.repo.get(self._cur_id)
        dlg = ConfirmDialog("删除备忘录", f"确定删除「{display_title(memo)}」？删除后不可恢复。",
                            parent=self)
        if dlg.exec_() != QDialog.Accepted:
            return
        mid = self._cur_id
        self._dirty = False
        self.repo.delete(mid)
        self._cur_id = ""
        self.refresh()
        self.ctx.toast("已删除备忘录", "ok")

    # ================= AI =================
    def run_ai(self, kind):
        memo = self.repo.get(self._cur_id)
        if memo is None:
            self.ctx.toast("请先选择一条备忘录", "warn")
            return
        self._flush()
        content = "\n".join(x for x in [self.title_edit.text().strip(),
                                        self.editor.toPlainText().strip()] if x)
        if not content:
            self.ctx.toast("先写点内容，AI 才知道要整理什么", "warn")
            return
        self.ai.set_actions(apply_text="追加到正文", second_text="替换正文")
        # 提示词属于本应用（app/apps/memo/prompts.py），可逐条改写或恢复默认
        item = self.ctx.prompts.get(kind) or {}
        p = self.ctx.prompts.prompt(kind, content)
        self.ai.title.setText(f"AI 助手 · {item.get('name') or AI_TITLE.get(kind, '')}")
        self.ai.run(p["system"], p["user"])

    def _insert_ai(self, text):
        if not self._cur_id:
            return
        body = self.editor.toPlainText()
        sep = "" if not body.strip() or body.endswith("\n") else "\n\n"
        self.editor.setPlainText(body + sep + text.strip() + "\n")
        self._touch()
        self._flush()
        self.ctx.toast("已追加到正文", "ok")

    def _replace_ai(self, text):
        if not self._cur_id:
            return
        if self.ctx.settings.get("confirm_replace", True):
            dlg = ConfirmDialog("替换正文", "将用 AI 生成的内容替换当前正文，原内容会被覆盖。",
                                ok_text="替换", parent=self)
            if dlg.exec_() != QDialog.Accepted:
                return
        self.editor.setPlainText(text)
        self._touch()
        self._flush()
        self.ctx.toast("已替换正文", "ok")

    # ================= 导入 / 导出 =================
    def export_all(self):
        memos = self.repo.ordered()
        if not memos:
            self.ctx.toast("还没有可导出的备忘录", "warn")
            return
        self._flush()
        default = str(Path.home() / f"备忘录-{time.strftime('%Y%m%d')}.md")
        path, _ = QFileDialog.getSaveFileName(self, "导出备忘录", default, "Markdown (*.md)")
        if not path:
            return
        try:
            Path(path).write_text(to_checklist(memos), encoding="utf-8")
        except OSError as e:
            self.ctx.toast(f"导出失败：{e}", "error")
            return
        self.ctx.toast(f"已导出 {len(memos)} 条备忘录", "ok")

    def import_memos(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "导入备忘录", str(Path.home()),
            "Markdown (*.md *.markdown);;所有文件 (*.*)")
        if not paths:
            return
        imported, failed = [], []
        for p in paths:
            try:
                text = Path(p).read_text("utf-8", errors="replace")
                imported.extend(from_checklist(text, p))
            except Exception as e:              # noqa: BLE001 - 单文件失败不阻断其它文件
                failed.append(f"{Path(p).name}（{e}）")
        if imported:
            self.repo.append_many(imported)
            self.refresh(select=imported[0]["id"])
        if failed:
            self.ctx.toast(f"导入完成 {len(imported)} 条，{len(failed)} 个文件失败：{failed[0]}", "warn")
        elif imported:
            self.ctx.toast(f"已导入 {len(imported)} 条备忘录", "ok")
        else:
            self.ctx.toast("没有可导入的内容", "warn")

    # ================= 菜单 =================
    def _menu(self, pos):
        it = self.list.itemAt(pos)
        if it is None:
            return
        mid = it.data(Qt.UserRole + 2)
        memo = self.repo.get(mid)
        if memo is None:
            return
        menu = QMenu(self)
        a_open = menu.addAction("查看这条备忘录")
        a_done = menu.addAction("取消完成" if memo.get("done") else "标记完成")
        a_copy = menu.addAction("复制正文")
        menu.addSeparator()
        a_del = menu.addAction("删除")
        act = menu.exec_(self.list.mapToGlobal(pos))
        if act is None:
            return
        if act is a_open:
            self._select_row(mid)
        elif act is a_done:
            self._toggle_from_row(mid, not memo.get("done"))
        elif act is a_copy:
            from PyQt5.QtWidgets import QApplication
            QApplication.clipboard().setText(display_title(memo) + "\n\n" + (memo.get("body") or ""))
            self.ctx.toast("已复制到剪贴板", "ok")
        elif act is a_del:
            self._select_row(mid)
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
