"""应用面板：一个应用的设置 / 提示词 / 数据（PRD §18.7 / AL-2）。

面板**嵌在右侧内容区**，不是独立窗口 —— 它在应用页内部构成第二张视图
（卡片总览 ↔ 应用面板）。入口只有两个（避免同一功能四处入口）：

- 应用内 `⚙` —— 就近调整本应用，返回目标是来源应用；
- 平台「应用」页双击 / 右键卡片 —— 同一面板，返回目标是卡片总览。

宿主负责「换视图 + 顶部搜索框 + 返回去哪」，本模块只管面板自己。分区用一排可选中的
幽灵按钮（QTabWidget 没有主题化样式，会退回系统原生外观，违反 TH-6）。
"""
import uuid
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu,
    QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from .app_settings import SettingsForm
from .dialogs import ConfirmDialog
from .prompt_dialog import CustomActionDialog, PromptForm
from .widgets import ElideLabel, safe_icon

PARTS = ("设置", "提示词", "数据")


class AppHubPanel(QWidget):
    """一个应用的管理面板（内嵌页）。

    `back`  —— 用户点了头部的返回（宿决定回总览还是回来源应用）；
    `changed` —— 数据已变（保存 / 恢复 / 删除 / 设默认），宿主据此刷新卡片、下拉与其他页。
    """

    back = pyqtSignal()
    changed = pyqtSignal()

    def __init__(self, name, icon, prompts, settings, data_dir,
                 parent=None, part=0, is_chat=False):
        super().__init__(parent)
        self.app_name = name
        self.prompts = prompts
        self.settings = settings
        self.data_dir = Path(data_dir)
        self.is_chat = is_chat

        self._cur = ""
        self._new = False
        self._loading = False
        self._saving = False      # 保存期间屏蔽列表回填，避免在信号处理中重建条目
        self.setObjectName("AppHubPanel")

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 12)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.btn_back = QPushButton("← 所有应用", self, objectName="GhostMini")
        self.btn_back.setCursor(Qt.PointingHandCursor)
        self.btn_back.clicked.connect(self.back.emit)
        head.addWidget(self.btn_back)
        head.addSpacing(4)
        ic = QLabel(safe_icon(icon, name), self, objectName="TplIcon")
        ic.setFixedSize(30, 30)
        ic.setAlignment(Qt.AlignCenter)
        head.addWidget(ic)
        head.addWidget(QLabel(name, self, objectName="SectionTitle"))
        head.addSpacing(14)
        self.part_btns = {}
        for i, label in enumerate(PARTS):
            b = QPushButton(label, self, objectName="GhostMini")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=i: self.set_part(k))
            self.part_btns[i] = b
            head.addWidget(b)
        head.addStretch(1)
        root.addLayout(head)

        line = QFrame(self, objectName="NavDivider")
        line.setFixedHeight(1)
        root.addWidget(line)

        self.stack = QStackedWidget(self)
        self.stack.addWidget(self._build_settings_part())
        self.stack.addWidget(self._build_prompts_part())
        self.stack.addWidget(self._build_data_part())
        root.addWidget(self.stack, 1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.state = QLabel("", self, objectName="Tiny")
        foot.addWidget(self.state, 1)
        self.btn_restore = QPushButton("恢复默认", self, objectName="GhostMini")
        self.btn_restore.clicked.connect(lambda: self._restore())
        self.btn_save = QPushButton("保存", self, objectName="Primary")
        self.btn_save.clicked.connect(self._save)
        foot.addWidget(self.btn_restore)
        foot.addWidget(self.btn_save)
        root.addLayout(foot)

        self.set_part(part)

    # ---------- 宿主接口 ----------
    def set_back_text(self, text):
        self.btn_back.setText(text)

    def flush(self):
        """离开面板前强制落盘（提示词防抖队列 + 设置表单未保存的改动）。"""
        self._flush_prompt()
        if self.settings_form is not None:
            self.settings.update(self.settings_form.values())
            self.btn_save.setEnabled(True)

    # ================= 分区 =================
    def set_part(self, i):
        if i != 1:
            self._flush_prompt()          # 切走前落盘提示词，避免丢改动
        self._part = i
        self.stack.setCurrentIndex(i)
        for k, b in self.part_btns.items():
            b.setChecked(k == i)
        self.btn_save.setVisible(i in (0, 1))
        self.btn_restore.setVisible(i in (0, 1) and (
            bool(self.prompts.items()) if i == 1 else bool(self.settings.schema())))
        if i == 0:
            self.state.setText("改完点「保存」生效")
        elif i == 1:
            self.state.setText("提示词改完自动保存")
            if not self._cur and not self._new and self.list.count():
                self.list.setCurrentRow(0)     # 首次进入才选中，避免构造期触发回填
        else:
            self.state.setText("")
        self._sync_restore()

    def _sync_restore(self):
        """「恢复默认」只在**真的改过**时可用：未改动的条目点它没有任何变化，
        却会提示「已恢复出厂文案」——那是假的成功反馈（ERR-R4 同一条原则）。"""
        if self._part == 0:
            self.btn_restore.setEnabled(True)
            self.btn_restore.setToolTip("")
            return
        it = self.prompts.get(self._cur) if self._cur else None
        ok = bool(it and it.get("overridden"))
        self.btn_restore.setEnabled(ok)
        self.btn_restore.setToolTip("" if ok else "只对改动过的出厂提示词可用")

    # ---------- 设置 ----------
    def _build_settings_part(self):
        page = QWidget(self)
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 6, 0, 0)
        v.setSpacing(8)
        if self.settings.schema():
            v.addWidget(QLabel("这些设置只影响本应用。", page, objectName="Tiny"))
            self.settings_form = SettingsForm(self.settings, page)
            v.addWidget(self.settings_form, 1)
        else:
            self.settings_form = None
            v.addWidget(QLabel("本应用没有可配置项。", page, objectName="Tiny"))
            v.addStretch(1)
        return page

    # ---------- 提示词 ----------
    def _build_prompts_part(self):
        page = QWidget(self)
        h = QHBoxLayout(page)
        h.setContentsMargins(0, 6, 0, 0)
        h.setSpacing(14)

        left = QWidget(page)
        left.setFixedWidth(210)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(8)
        self.list = QListWidget(left)
        # 列表只有 ~200px 宽，长名称必须省略而不是把条目撑宽：
        # 默认 AsNeeded 横向滚动条会让条目按全文宽度排版，于是文字在视口边缘被
        # 硬切（半个字）、且下面多出一条谁也不会去拖的横向滚动条（v3.32 实测）。
        # 关掉横滚 + 明确 ElideRight，宽度就恒等于视口宽，Qt 才会画「…」。
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideRight)
        self.list.setWordWrap(False)
        self.list.currentRowChanged.connect(self._on_prompt_row)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._prompt_menu)
        lv.addWidget(self.list, 1)
        if self.is_chat:
            b_new = QPushButton("＋ 新建模板", left, objectName="GhostMini")
            b_new.clicked.connect(self._new_prompt)
            lv.addWidget(b_new)
        else:
            # 用户自建动作（TA-17）：入口只在组件应用的提示词分区，问答是模板应用，
            # 没有可回写的正文，不给它加动作。
            b_action = QPushButton("＋ 新增动作", left, objectName="GhostMini")
            b_action.clicked.connect(self._new_action)
            lv.addWidget(b_action)
        tip = QLabel("右键可设为默认 / 复制 / 删除。" if self.is_chat
                     else "每个 AI 动作各用一条提示词；「＋ 新增动作」会同时出现在菜单、浮条与命令面板。",
                     left, objectName="Tiny")
        tip.setWordWrap(True)
        lv.addWidget(tip)
        h.addWidget(left)

        right = QWidget(page)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(8)
        # 标题可能就是很长的模板名：给它省略能力，否则窄窗口下直接硬切，
        # 而右侧正是用户判断「我在改哪一条」的唯一线索（全文进 tooltip）
        self.prompt_title = ElideLabel("", right, objectName="SectionTitle")
        rv.addWidget(self.prompt_title)
        self.prompt_form = PromptForm(right)
        rv.addWidget(self.prompt_form, 1)
        for w in (self.prompt_form.name, self.prompt_form.icon):
            w.textEdited.connect(self._touch_prompt)
        for w in (self.prompt_form.sys, self.prompt_form.user, self.prompt_form.out):
            w.textChanged.connect(self._touch_prompt)
        h.addWidget(right, 1)

        self._prompt_timer = QTimer(self)
        self._prompt_timer.setSingleShot(True)
        self._prompt_timer.setInterval(800)
        self._prompt_timer.timeout.connect(lambda: self._save_prompt(manual=False))

        self._reload_prompts()
        return page

    def _reload_prompts(self):
        """只重建列表，不选中 —— 选中由 set_part / 保存后显式触发。"""
        self._loading = True
        self.list.clear()
        items = self.prompts.items()
        for it in items:
            star = "★ " if it.get("is_default") else ""
            # 只说「自定义」而不说「已改」：后者是对动作的归因（谁改的？），
            # 用户没亲手改过时会被问住；这里要表达的是属性——这条文案不是出厂那份。
            ic = safe_icon(it.get("icon"), "", blank=True)   # 缺字形就不画，别留方块
            label = f"{ic}  {it.get('name')}" if ic else str(it.get("name") or "")
            suffix = "  ·  自定义" if it.get("overridden") else ""
            if it.get("action_scope") and not it.get("isBuiltin"):
                suffix += "  ·  自建动作"
            row = QListWidgetItem(f"{star}{label}{suffix}")
            row.setData(Qt.UserRole, it["id"])
            # 列表会被省略，全文必须能通过悬停看到
            tips = [str(it.get("name") or "")]
            if it.get("is_default"):
                tips.append("新会话默认采用这条")
            if it.get("overridden"):
                tips.append("与出厂文案不同 · 右键可恢复出厂文案")
            row.setToolTip("\n".join(tips))
            self.list.addItem(row)
        self._loading = False
        if not items:
            self.prompt_title.setText("未声明提示词")
            self.prompt_form.setEnabled(False)
        else:
            self.prompt_form.setEnabled(True)
        return items

    # ---------- 提示词右键菜单（W1-T1/T2/T5） ----------
    def _prompt_menu(self, pos):
        row = self.list.itemAt(pos)
        if row is None:
            return
        pid = row.data(Qt.UserRole)
        item = self.prompts.get(pid) or {}
        is_builtin = bool(item.get("isBuiltin"))
        is_action = item.get("kind") == "action"

        menu = QMenu(self)
        if self.is_chat and not is_action:
            if item.get("is_default"):
                menu.addAction("取消默认", lambda: self._set_default(""))
            else:
                menu.addAction("★ 设为默认", lambda: self._set_default(pid))
            menu.addSeparator()
            menu.addAction("复制为新模板", lambda: self._copy_prompt(pid))
        is_custom = (not is_builtin and is_action
                     and str(pid or "").startswith("custom_"))
        act_del = menu.addAction("删除", lambda: self._delete_prompt(pid))
        # 出厂项不可删；用户自建动作可删（TA-17）。禁用而不是消失，避免用户以为功能没了。
        act_del.setEnabled(is_custom or (not is_builtin and not is_action))
        if not act_del.isEnabled():
            act_del.setToolTip("出厂动作与内置模板不可删除；只有用户自建项可删（W1-T2 / PR-5 / TA-17）")
        menu.addSeparator()
        act_restore = menu.addAction("恢复默认文案", lambda: self._restore(pid))
        act_restore.setEnabled(is_builtin or bool(item.get("overridden")))
        menu.exec_(self.list.viewport().mapToGlobal(pos))

    def _set_default(self, pid):
        self._flush_prompt()
        self.prompts.set_default(pid)
        self._reload_prompts()
        if pid:
            self._select_prompt(pid)
            self.state.setText("已设为默认：新会话自动采用")
        else:
            self.state.setText("已取消默认模板")
        self.changed.emit()

    def _copy_prompt(self, pid):
        base = self.prompts.get(pid) or {}
        if not base:
            return
        self._new = True
        self._cur = ""
        self._loading = True
        self.list.setCurrentRow(-1)
        self.prompt_form.load({
            "name": f"{base.get('name') or '模板'} 副本",
            "icon": base.get("icon") or "✏️",
            "system_prompt": base.get("system_prompt") or "",
            "user_template": base.get("user_template") or "{{input}}",
            "output_schema_hint": base.get("output_schema_hint") or "",
        })
        self._loading = False
        self.prompt_title.setText("复制为新模板")
        self.state.setText("改好名称后点「保存」")

    def _delete_prompt(self, pid):
        it = self.prompts.get(pid) or {}
        name = it.get("name") or "这条提示词"
        if ConfirmDialog("删除提示词", f"确认删除「{name}」？删除后无法恢复。",
                         ok_text="删除", parent=self).exec_() != 1:
            return
        if self.prompts.remove(pid):
            if self._cur == pid:
                self._cur = ""
            self._reload_prompts()
            if self.list.count():
                self.list.setCurrentRow(0)
            self.state.setText("已删除")
            self.changed.emit()
        else:
            self.state.setText("⚠ 该提示词不可删除")

    def _select_prompt(self, pid):
        """按 id 选中列表项。

        选中会触发 currentRowChanged；如果此时表单内容就是该条目（保存 / 恢复后），
        不需要再回填一次 —— 用 _loading 屏蔽，避免在信号处理里 clear 列表（会崩）。
        """
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == pid:
                self._loading = True
                self.list.setCurrentRow(i)
                self._loading = False
                return True
        return False

    def _on_prompt_row(self, row):
        if self._loading or self._saving or row < 0:
            return
        it = self.list.item(row)
        if it is None:
            return
        self._flush_prompt()
        pid = it.data(Qt.UserRole)
        item = self.prompts.get(pid)
        if item is None:
            return
        self._cur = pid
        self._new = False
        self._loading = True
        self.prompt_form.load(item)
        self._loading = False
        ic = safe_icon(item.get("icon"), "", blank=True)
        title = f"{ic}  {item.get('name')}" if ic else str(item.get("name") or "")
        self.prompt_title.setText(title)
        self.prompt_title.setToolTip(str(item.get("name") or ""))
        self.state.setText("自定义 · 与出厂文案不同" if item.get("overridden")
                           else "出厂文案")
        self._sync_restore()

    def _new_action(self):
        """新增一条用户自建动作：写进本应用 prompts.json 的 custom 段（TA-17）。

        宿主不缓存这个列表：菜单、浮条「更多」与命令面板每次都走
        `TextAssistant.actions_for()` 现取，所以创建完不用重启就立即可用。
        """
        self._flush_prompt()
        dlg = CustomActionDialog(self)
        if dlg.exec_() != 1:
            return
        v = dlg.values()
        pid = "custom_" + uuid.uuid4().hex[:8]
        try:
            self.prompts.save({
                "id": pid, "kind": "action", "name": v["name"], "icon": "✨",
                "system_prompt": v["system"], "user_template": "{{input}}",
                "output_schema_hint": "",
                "action_scope": v["scope"], "action_mode": v["mode"],
            })
        except ValueError as e:
            self.state.setText(f"⚠ {e}")
            return
        self._new = False
        self._cur = pid
        self._reload_prompts()
        self._select_prompt(pid)
        self.state.setText("动作已创建：菜单 / 浮条 / 命令面板立即可用")
        self.changed.emit()

    def _new_prompt(self):
        self._flush_prompt()
        self._new = True
        self._cur = ""
        self.btn_restore.setEnabled(False)
        self._loading = True
        self.list.setCurrentRow(-1)
        self.prompt_form.load({"name": "", "icon": "✏️", "system_prompt": "",
                               "user_template": "{{input}}", "output_schema_hint": ""})
        self._loading = False
        self.prompt_title.setText("新建问答模板")
        self.state.setText("填好后点「保存」")

    def _touch_prompt(self):
        if self._loading or (not self._cur and not self._new):
            return
        self.state.setText("正在编辑…")
        self._prompt_timer.start()

    def _flush_prompt(self):
        if self._prompt_timer.isActive():
            self._prompt_timer.stop()
            self._save_prompt(manual=False)

    def _save_prompt(self, manual=True):
        if self._saving or (not self._cur and not self._new):
            return
        self._saving = True
        try:
            base = self.prompts.get(self._cur) if self._cur else {}
            try:
                saved = self.prompts.save(self.prompt_form.collect(base))
            except ValueError as e:
                self.state.setText(f"⚠ {e}")
                return
            self._new = False
            self._cur = saved.get("id", self._cur)
            self._reload_prompts()
            self._select_prompt(self._cur)
            if manual:
                self.state.setText("已保存，立即生效")
        finally:
            self._saving = False

    # ---------- 数据 ----------
    def _build_data_part(self):
        page = QWidget(self)
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 6, 0, 0)
        v.setSpacing(10)
        v.addWidget(QLabel("本应用的数据独立存放：删除本目录不影响问答历史与其他应用。",
                           page, objectName="Tiny"))
        row = QHBoxLayout()
        row.setSpacing(8)
        # 路径比这一栏宽得多，只读输入框只能停在开头、末级目录永远看不见（TH-20）。
        # 与设置页同一个做法：中间省略保留盘符与末级目录，全文挂 tooltip，
        # 复制走右边的按钮拿到的才是完整路径。
        self.path_label = ElideLabel(str(self.data_dir), page,
                                     objectName="Tiny", mode=Qt.ElideMiddle)
        self.path_label.setMinimumWidth(80)
        self.path_label.setMinimumHeight(32)
        row.addWidget(self.path_label, 1)
        b_copy = QPushButton("复制路径", page, objectName="GhostMini")
        b_copy.clicked.connect(self._copy_path)
        row.addWidget(b_copy)
        b_open = QPushButton("打开目录", page, objectName="GhostMini")
        b_open.clicked.connect(self._open_dir)
        row.addWidget(b_open)
        v.addLayout(row)

        self.data_info = QLabel("", page, objectName="Tiny")
        self.data_info.setWordWrap(True)
        v.addWidget(self.data_info)
        v.addSpacing(6)
        note = QLabel("这些都是纯文本 JSON：可直接复制备份，换机时把整个目录拷到同一位置即可。"
                      "删除前请先在应用内导出，删掉不可恢复。", page, objectName="Tiny")
        note.setWordWrap(True)
        v.addWidget(note)
        v.addStretch(1)
        self._refresh_data_info()
        return page

    def _refresh_data_info(self):
        files, total = [], 0
        try:
            for f in sorted(self.data_dir.glob("*.json")):
                size = f.stat().st_size
                total += size
                files.append(f"{f.name}（{size / 1024:.1f} KB）")
        except OSError:
            pass
        body = "、".join(files) if files else "尚无数据文件"
        self.data_info.setText(f"当前文件：{body}\n合计 {total / 1024:.1f} KB")

    def _copy_path(self):
        from PyQt5.QtWidgets import QApplication
        QApplication.clipboard().setText(str(self.data_dir))
        self.state.setText("路径已复制")

    def _open_dir(self):
        import os
        try:
            os.startfile(str(self.data_dir))          # noqa: S606 - Windows 打开资源管理器
        except Exception:                             # noqa: BLE001
            self.state.setText("无法打开目录，请手动复制路径")

    # ================= 底部动作 =================
    def _restore(self, pid=None):
        """恢复默认：设置分区 = 全部恢复；提示词分区 = 当前（或指定）这一条。"""
        if self._part == 0:
            if ConfirmDialog("恢复默认", "把所有设置恢复为出厂默认值。",
                             ok_text="恢复", parent=self).exec_() != 1:
                return
            self.settings_form.load(self.settings.reset())
            self.state.setText("已恢复默认，点「保存」生效")
            return
        pid = pid or self._cur
        if not pid:
            return
        item = self.prompts.get(pid) or {}
        if not item.get("isBuiltin"):
            # 「自定义」在本模块专指「内置项被改过」；这里是用户新建的模板，
            # 说成自定义会与前者混淆，直接讲清它没有出厂文案。
            self.state.setText("这是自建动作，没有出厂文案可恢复"
                               if item.get("action_scope")
                               else "这是新建的模板，没有出厂文案可恢复")
            return
        if ConfirmDialog("恢复出厂", f"「{item.get('name')}」当前的改动会被丢弃，"
                                    "恢复为出厂文案。", ok_text="恢复", parent=self).exec_() != 1:
            return
        back = self.prompts.restore(pid)
        self._loading = True
        self.prompt_form.load(back)
        self._loading = False
        self._reload_prompts()
        self._select_prompt(pid)
        self.state.setText("已恢复出厂文案")
        self.changed.emit()

    def _save(self):
        if self._part == 0 and self.settings_form is not None:
            self.settings.update(self.settings_form.values())
            self.state.setText("设置已保存")
        elif self._part == 1:
            self._save_prompt(manual=True)
        self.changed.emit()
