"""uTopilot（uih.topilot）入口：控制器 + 五个窗口 + 托盘 + 热键（PRD 3.2）。"""
import os
import re
import subprocess
import sys
import time
import traceback

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)


def _guard_streams():
    """打包成窗口程序后 `sys.stdout` / `sys.stderr` 是 None（PyInstaller 的 windowed 模式）。

    这本身没错，但代码里任何一句 `print(...)` 都会变成
    `AttributeError: 'NoneType' object has no attribute 'write'`；如果这句 print
    在 except 分支里（例如 `hotkeys` 探测全局热键失败），异常会直接顶出去，
    表现是**双击 exe 什么事都没发生、日志里也没有任何记录**（stderr 也是 None，
    traceback 打不出来）。源码跑永远复现不了，因为那时 stdout 是控制台。

    所以启动第一步就把两条流接到 devnull：诊断信息照旧走 `app.log`，
    界面程序不该因为「打印了一句话」而崩。
    """
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            try:
                setattr(sys, name, open(os.devnull, "w", encoding="utf-8", errors="replace"))
            except OSError:
                pass


_guard_streams()

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from app import brand, config, llm, probe, router, store, theme
from app.capture import capture_selection
from app.core.ai import AIGateway
from app.core.dispatch import (
    Action, CONFIDENCE_FLOOR, CaptureLog, Classifier, Route, derive_title,
    fallback_route, quick_route,
)
from app.hotkeys import HotkeyManager
from app.templates import DEFAULT_PROVIDER
from app.ui.error_window import ErrorCenter
from app.ui.float_ball import FloatBall
from app.ui.main_window import CAPTURE_PAGES, MainWindow
from app.ui.quick_window import QuickWindow
from app.ui.session_window import SessionWindow

# 显隐项文案（W4-R11 / W5-R8）：托盘与球右键菜单共用同一对常量，
# 自检也读它们，避免「界面写『隐藏』、断言写『关闭』」这种假一致。
BALL_HIDE_TEXT = "隐藏悬浮球"
BALL_SHOW_TEXT = "显示悬浮球"
BALL_HIDE_TIP = "悬浮球已隐藏，可在托盘菜单或设置页重新显示"


def _log_line(text):
    try:
        config.APP_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.APP_DIR / "app.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + f"  {text}\n")
    except Exception:
        pass


def _log_exception(t, v, tb):
    try:
        config.APP_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.APP_DIR / "app.log", "a", encoding="utf-8") as f:
            f.write("\n" + time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
            traceback.print_exception(t, v, tb, file=f)
    except Exception:
        pass
    traceback.print_exception(t, v, tb)


class Controller:
    def __init__(self, app):
        self.app = app
        self.hotkeys = HotkeyManager()
        self.boot_probe = None
        self._failed_q = ""          # 交接失败待续的问题（handoff_failed 主操作回填）
        self._boot()

    # ================= 启动 =================
    def _boot(self):
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        store.ensure_error_policy_file()      # PRD 3.9.7：首次运行写出策略示例文件，供外部覆盖/扩展
        store.get_templates()
        self._seed_provider()
        theme.apply(self.app, store.get_settings().get("theme", "light"))

        # AI 网关全局唯一：所有窗口与应用共用同一条路由/重试管线（APP-R1）
        self.ai = AIGateway()
        # 统一输入分流（§20）：分类器与决策日志由控制器持有，窗口只报状态。
        self.dispatch_log = CaptureLog()
        self.classifier = Classifier(self.ai)
        self.classifier.routed.connect(self._on_dispatched)
        self._pending_input = None
        self._suggestion = None
        self.error_center = ErrorCenter(self)
        self.main_win = MainWindow(self)
        self.quick_win = QuickWindow(self)
        self.session_win = SessionWindow(self)
        self.session_win.save_requested.connect(self.save_suggestion)
        self.ball = FloatBall(self)
        self._setup_tray()
        self._wire_hotkeys()

        self.ball.setVisible(self.ball_visible())   # W4-R11：启动就按持久状态，别无条件 show()
        self.main_win.show()
        self._warm_conn()                     # FL-16：先把连接握手付掉，别算进首字
        QTimer.singleShot(900, self._auto_probe)

    def _warm_conn(self):
        """预热当前 Provider 的连接（PRD FL-16）。

        为什么挑「呼出快速条」和「启动完成」两个点：这两个时刻用户马上要提问，
        而预热是后台线程 + 60s 节流，不会挡住界面。失败静默——连不上时由真正的
        请求去报错，预热不该抢着报。
        """
        try:
            p = next((x for x in store.get_providers()
                      if x.get("enabled", True) and x.get("api_key")), None)
            if p:
                llm.warmup(p)
        except Exception:
            pass

    def _seed_provider(self):
        if not store.get_providers():
            store.upsert_provider(dict(DEFAULT_PROVIDER))

    def _auto_probe(self):
        """首次启动自动探测一次，失败静默降级（MP-4）；无密钥则跳过（MP-8）。"""
        if store.get_models():
            return
        p = next((x for x in store.get_providers() if x.get("enabled", True)), None)
        if not p:
            return
        if not p.get("api_key"):        # 未配置密钥：不发起必然失败的探测，交由模型页横幅引导
            return
        s = store.get_settings()
        self.boot_probe = probe.ProbeWorker(
            p, concurrency=s.get("probe.concurrency", 4), timeout=s.get("probe.timeout", 15))
        self.boot_probe.finished_ok.connect(self._on_boot_probe)
        self.boot_probe.failed.connect(self._on_boot_probe_failed)
        self.boot_probe.start()

    def _on_boot_probe(self, info):
        try:
            if self.main_win.isVisible():
                self.main_win.load_providers()
                self.main_win.toast(f"已自动探测 {info['total']} 个模型，{info['ok']} 个可用", "ok")
        except Exception:
            pass

    def _on_boot_probe_failed(self, err):
        from app import errors
        err = dict(err)
        if not errors.is_config(err.get("code")):
            err["level"] = "warn"      # 静默降级：5s 自动消失（3.9.4）
        # 配置类错误（Key 错 / 地址错）不降级：用户不主动改就永远探测不了（W6-R19）
        self.error_center.show(err, None)

    # ================= 托盘 =================
    def _make_icon(self):
        """托盘图标（PRD W5-R1 / TH-16）：由 app/assets/logo.svg 渲染多尺寸，不再画字符「U」。"""
        return brand.icon()

    def _setup_tray(self):
        self.tray = QSystemTrayIcon(self._make_icon(), self.app)
        self.tray.setToolTip("uTopilot · 桌面 AI 助手")
        self.tray.activated.connect(self._on_tray)
        self.refresh_tray_menu()
        self.tray.show()

    def app_menu(self, parent=None):
        """「应用」子菜单：托盘与悬浮球共用同一份构造，两处入口不许分叉（APP-R8）。

        由注册表生成——导航里有的应用，任何一个快捷入口都得能直达；否则用户
        在托盘里学会的路径，换到悬浮球上就断了。注册表为空（构建早期）返回 None，
        调用方按「没有应用段」处理，不摆一个空子菜单。
        """
        entries = list(getattr(getattr(self, "main_win", None), "app_entries", None) or [])
        if not entries:
            return None
        m = QMenu("🧩 应用", parent)
        for entry in entries:
            m.addAction(entry.label).triggered.connect(
                lambda _, k=entry.id: self.show_main(page=k))
        return m

    # ================= 悬浮球显隐 / 快捷菜单 =================
    def ball_visible(self):
        """唯一状态真源是 `settings.showBall`（W4-R11）。

        不另外在内存里存一份布尔值：托盘、球、设置页、启动四处都从同一处读，
        才不会出现「设置页说显示、托盘说隐藏」两套事实。
        """
        return bool(store.get_settings().get("showBall", True))

    def set_ball_visible(self, on, notify=True):
        """切换显隐并落盘；`on` 是目标值，不是「翻面」指令。

        翻面（toggle）在这里是错的：菜单文案是打开菜单那一刻的状态快照，
        期间状态若被设置页改过，`not 当前值` 会执行出与文案相反的动作。
        """
        on = bool(on)
        ball = getattr(self, "ball", None)
        if on and ball is not None:
            # 显示器拔掉 / 分辨率改了之后，旧 ballPos 可能在屏幕外；不重校验一次，
            # 用户点「显示悬浮球」的表现就是「点了没反应」。
            ball.restore_position()
        if ball is not None:
            ball.setVisible(on)          # hide() 不销毁窗口，位置与对象都留着
        store.save_settings({"showBall": on})
        # 托盘菜单里也有一枚显隐项，状态一变必须立刻重建，否则球没了托盘还写「隐藏」
        if getattr(self, "tray", None) is not None:
            self.refresh_tray_menu()
        mw = getattr(self, "main_win", None)
        sync = getattr(mw, "sync_ball_setting", None)
        if sync is not None:
            sync()                       # 已打开的设置页也要跟着变，不能只在构造时回填
        if notify:
            if mw is not None and getattr(mw, "isVisible", lambda: False)():
                mw.toast(BALL_HIDE_TIP if not on else "悬浮球已显示", "ok")
            tray = getattr(self, "tray", None)
            if not on and tray is not None and tray.isVisible():
                tray.showMessage("uTopilot", BALL_HIDE_TIP,
                                 QSystemTrayIcon.Information, 4000)
        return on

    def quick_menu(self, parent=None):
        """托盘与悬浮球共用的**整份**右键菜单（APP-R8 / W5-R8）。

        v3.37 只把「应用」子菜单抽成一份，其余条目仍是两处各写一遍；本期显隐项
        的文案要随状态变，再各写一遍就必然分叉。菜单顺序即 PRD W4-R7 / W5-R4。
        """
        hk = store.get_settings().get("hotkeys") or config.DEFAULT_HOTKEYS
        m = QMenu(parent)
        m.addAction(f"💬 快速输入 ({hk.get('quick', 'Alt+Space')})").triggered.connect(self.show_quick)
        m.addAction(f"✂ 划词提问 ({hk.get('selection', 'Alt+Q')})").triggered.connect(self.capture_and_quick)
        m.addAction("🗂 打开主窗口").triggered.connect(self.show_main)
        sub = self.app_menu(m)
        if sub:
            m.addMenu(sub)
        m.addSeparator()
        visible = self.ball_visible()
        target = not visible             # 写着「隐藏」就只做隐藏，不猜当前状态
        label = BALL_HIDE_TEXT if visible else BALL_SHOW_TEXT
        # 延后一拍：在球自己的右键菜单里当场 hide() 会把正在弹出的菜单一起带走。
        m.addAction(label).triggered.connect(
            lambda _, s=self, t=target: QTimer.singleShot(0, lambda: s.set_ball_visible(t)))
        m.addAction("⏻ 退出 uTopilot").triggered.connect(self.quit)
        return m

    def refresh_tray_menu(self):
        # 显隐切换会频繁重建托盘菜单。无 parent 的 QMenu 一旦被 Python wrapper
        # 回收就连同 C++ 对象一起 delete，而托盘可能还指着它；挂到长生命周期的
        # 主窗口上，被换下的那份再走 deleteLater()（下一轮事件循环再删），
        # 既不悬空也不随切换次数累积菜单对象。
        old = getattr(self, "_tray_menu", None)
        parent = getattr(self, "main_win", None)
        m = self.quick_menu(parent if isinstance(parent, QWidget) else None)
        self.tray.setContextMenu(m)
        self._tray_menu = m
        if old is not None:
            old.deleteLater()

    def _on_tray(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.show_quick()
        elif reason == QSystemTrayIcon.DoubleClick:
            self.show_main()

    # ================= 热键 =================
    def _wire_hotkeys(self):
        self.hotkeys.bus.quick.connect(lambda: self.show_quick())
        self.hotkeys.bus.selection.connect(self.capture_and_quick)
        self.hotkeys.bus.main.connect(self.show_main)
        self.register_hotkeys(self.hotkeys_map())

    def register_hotkeys(self, hk):
        """返回 (成功映射, 失败的热键动作名)。"""
        self.hotkeys.register(hk)
        failed = getattr(self.hotkeys, "failed", None)
        name = {"quick": "快速输入", "selection": "划词提问", "main": "主窗口"}
        return hk, (name.get(failed, "") if failed else "")

    def hotkeys_map(self):
        return store.get_settings().get("hotkeys") or dict(config.DEFAULT_HOTKEYS)

    # ================= 窗口动作 =================
    def show_main(self, page="chat", session_id=None, provider_id=None):
        self.main_win.show()
        if self.main_win.isMinimized():
            self.main_win.showNormal()
        self.main_win.raise_()
        self.main_win.activateWindow()
        self.main_win.load_sessions()
        if page:
            self.main_win.goto(page, session_id, provider_id)
        if session_id:
            self.main_win.chat.load(session_id)

    def on_main_hidden(self):
        s = store.get_settings()
        if not s.get("hasSeenTrayTip") and self.tray.isVisible():
            self.tray.showMessage("uTopilot", "uTopilot 仍在后台运行，右键托盘图标可退出。",
                                  QSystemTrayIcon.Information, 4000)
            store.save_settings({"hasSeenTrayTip": True})

    def show_quick(self, text=None, source="quick"):
        self._warm_conn()
        self.quick_win.open_with(text, source)

    def capture_and_quick(self):
        sel = capture_selection()
        self.show_quick(sel or "", "selection")
        if not sel:
            self.quick_win.show_inline("未捕获到选中文本，可直接输入", None, None)

    # ================= 交接（3.8） =================
    def request_dispatch(self, snapshot):
        """快速条 Enter 的落点，返回 ok / no_model / queue_full / error。"""
        q = (snapshot.get("question") or "").strip()
        if not q:
            return "empty"
        if not router.has_usable_model():
            return "no_model"
        busy = self.session_win.panel.is_busy()
        if busy and len(self.session_win.panel.queue) >= 3:
            return "queue_full"
        try:
            if busy:
                # 生成中：入队，不打断当前回合（HQ-1）；队列项各自独立成会话（HQ-8）
                self.session_win.panel.ask(q, snapshot.get("template_id"),
                                           snapshot.get("source"), enqueue_if_busy=True,
                                           new_session=True)
                self.session_win.show()
                self.session_win.raise_()
                self.session_win.activateWindow()
            else:
                self.session_win.dispatch(snapshot)
        except Exception as e:
            from app import errors
            self._failed_q = q
            err = errors.describe("handoff_failed", detail=str(e))
            QTimer.singleShot(50, lambda: (
                self.quick_win.rollback(q),
                self.error_center.show(err, self.quick_win)))
            return "error"
        return "ok"

    # ================= 统一输入分流（§20） =================
    def submit_input(self, snapshot):
        """统一输入 Dock 的冷启动输入（主窗首页不再分流，见 PRD §20.1）。"""
        text = (snapshot.get("question") or "").strip()
        if not text:
            return "empty"
        return self._submit_text(text, source=snapshot.get("source") or "quick",
                                 snapshot=snapshot)

    def _submit_text(self, text, *, source, snapshot):
        """唯一的分流内核：规则 → 问句启发式 → 小模型 → 回退问答（CD-1~CD-6）。"""
        self._abandon_pending()
        self._hide_suggestions()
        self._suggestion = None
        started = time.monotonic()
        if snapshot is not None and snapshot.get("force_ask"):
            # 撤销回执后按 Enter：用户明确要改判为问答，跳过规则与分类
            route = Route(kind="ask", confidence=1.0, body=text, decision="forced")
        else:
            route = quick_route(text)
            if route is None:
                if source == "selection":
                    # 划词是「提问」入口：只认显式前缀，其余直接问答，不猜成笔记
                    route = Route(kind="ask", confidence=1.0, body=text, decision="rule")
                elif not self.ai.available():
                    route = fallback_route(text, suggestions=("note", "memo"))
                else:
                    self._pending_input = {
                        "source": source, "text": text,
                        "snapshot": snapshot, "started": started,
                    }
                    try:
                        self.classifier.classify(text, context=self._context_titles())
                    except Exception:           # noqa: BLE001 - 分类起不来也得回答
                        self._pending_input = None
                        route = fallback_route(text, suggestions=("note", "memo"))
                    else:
                        return "routing"
        self._log_route(route, text, source, started)
        return self._resolve_quick(route, snapshot, text, started, source)

    def _abandon_pending(self):
        """新的冷启动输入到来：作废旧分类并解锁快速条，避免两次输入互踩。"""
        if self._pending_input is None:
            return
        self._pending_input = None
        self.classifier.cancel()
        try:
            self.quick_win.abandon_routing()
        except Exception:                       # noqa: BLE001 - 解锁失败不该挡住新输入
            pass

    def cancel_capture(self):
        """快速条 Esc：取消分类、保留原文。"""
        if self._pending_input is None:
            return
        self._pending_input = None
        self.classifier.cancel()

    def _on_dispatched(self, route):
        pending = self._pending_input
        self._pending_input = None
        if pending is None:
            return
        text = pending["text"]
        self._log_route(route, text, pending["source"], pending["started"])
        snapshot = dict(pending["snapshot"])
        snapshot["question"] = text
        status = self._resolve_quick(route, snapshot, text,
                                     pending["started"], pending["source"])
        if status == "ok":
            self.quick_win.finish_after_routing()
        elif status != "captured":
            self.quick_win.routing_failed(status, text)

    def _log_route(self, route, text, source, started=None):
        """每次冷启动分流都记一条（含 ask / fallback），供回看误判比例（DT-16~DT-18）。"""
        if source not in ("quick", "selection"):
            source = "quick"
        latency = int((time.monotonic() - started) * 1000) if started else 0
        try:
            self.dispatch_log.append(
                source=source, kind=route.kind, confidence=route.confidence,
                decision=route.decision, latency_ms=latency, text=text)
        except Exception as e:                  # noqa: BLE001 - 日志失败不得挡住分流
            _log_line(f"[dispatch] log failed: {type(e).__name__}: {e}")

    def _resolve_quick(self, route, snapshot, text, started=None, source="quick"):
        """按策略执行：回答优先；保存动作自动执行或降级为回执上的“一键存”。"""
        actions = route.all_actions()
        asks = [a for a in actions if a.type == "ask"]
        saves = [a for a in actions if a.type in ("note", "memo")]
        valid = [a for a in saves
                 if a.confidence >= CONFIDENCE_FLOOR and self._body_ok(a, text)]
        suggestions = list(route.suggestions)
        for act in saves:
            if act.type not in suggestions:
                suggestions.append(act.type)

        if asks:
            status = self.request_dispatch(snapshot)
            if status == "ok" and suggestions:
                self._arm_suggestion(text, suggestions)
            return status
        if valid:
            ok, _title = self._capture(valid[0], text, started, source, route.decision)
            return "captured" if ok else "error"
        # 保存动作全部被置信度/正文校验拒绝：仍然回答，并把“存”留给用户一键决定
        status = self.request_dispatch(snapshot)
        if status == "ok" and suggestions:
            self._arm_suggestion(text, suggestions)
        return status

    @staticmethod
    def _body_ok(action, text):
        body = (action.body or "").strip()
        return not body or body in text

    def _capture(self, action, text, started=None, source="quick",
                 decision="rule", origin="quick"):
        """按应用落库；origin=quick 时给快速条回执，session 时由调用方提示。"""
        body = action.body or text
        try:
            item_id, title = self.main_win.capture(action.type, body, action.title)
        except Exception as e:                  # noqa: BLE001 - 落库失败不得吞输入
            _log_line(f"[dispatch] capture failed: {type(e).__name__}: {e}")
            if origin == "quick":
                self.quick_win.show_inline("保存失败，原文已保留", None, None)
            return False, ""
        if origin == "quick":
            self.quick_win.show_capture_receipt(
                action.type, title,
                on_open=lambda: self.open_capture(action.type, item_id),
                on_undo=lambda: self.undo_capture(
                    action.type, item_id, text,
                    confidence=action.confidence, decision=decision, source=source),
                text=text)
        return True, title

    def _arm_suggestion(self, text, kinds):
        kinds = tuple(dict.fromkeys(k for k in kinds if k in ("note", "memo")))
        if not kinds:
            return
        self._suggestion = {"text": text, "kinds": kinds}
        win = getattr(self, "session_win", None)
        if win is not None:
            win.show_suggestions(kinds)

    def _hide_suggestions(self):
        win = getattr(self, "session_win", None)
        if win is not None:
            win.hide_suggestions()

    def save_suggestion(self, kind):
        """答案下方「存为笔记 / 存为备忘」：保存原文，不保存答案，也不二次分类。"""
        suggestion = self._suggestion
        if not suggestion or kind not in suggestion["kinds"]:
            return
        self._suggestion = None
        self._hide_suggestions()
        text = suggestion["text"]
        action = Action(kind, 1.0, derive_title(text), text)
        ok, title = self._capture(action, text, None, "quick", "user", origin="session")
        label = "笔记" if kind == "note" else "备忘"
        win = getattr(self, "session_win", None)
        if ok:
            try:
                self.dispatch_log.append(source="quick", kind=kind, confidence=1.0,
                                         decision="user", text=text, event="correction")
            except Exception as e:              # noqa: BLE001
                _log_line(f"[dispatch] correction log failed: {type(e).__name__}: {e}")
            if win is not None:
                win.toast(f"已存为{label}《{title}》", "ok")
        elif win is not None:
            win.toast("保存失败，原文还在会话里", "warn")

    def _context_titles(self):
        """最近几条笔记/备忘标题，给分类器做“这件事是否已有”的轻上下文。"""
        from app.core.storage import JsonDoc, app_data_dir
        out = []
        for app_id, name, label in (("notes", "notes", "笔记"), ("memo", "memos", "备忘")):
            try:
                rows = JsonDoc(app_data_dir(app_id) / f"{name}.json", []).load()
                if not isinstance(rows, list):
                    continue
                for item in rows[:4]:
                    if not isinstance(item, dict):
                        continue
                    title = (item.get("title") or item.get("body") or "").strip()
                    title = " ".join(title.split())[:24]
                    if title:
                        out.append(f"{label}：{title}")
            except Exception:                   # noqa: BLE001 - 上下文失败退化为无上下文
                continue
        return out[:6]

    def open_capture(self, kind, item_id):
        page = CAPTURE_PAGES.get(kind)
        if not page:
            return False
        self.show_main(page=page)
        return self.main_win.open_capture(kind, item_id)

    def undo_capture(self, kind, item_id, text="", *, confidence=0.0,
                     decision="rule", source):
        """撤销指定条目（按 id，不按“最后一次捕获”）：删库、记 undo、回填原文（CD-10）。"""
        if not kind or not item_id:
            return False, text
        try:
            ok = self.main_win.delete_capture(kind, item_id)
        except Exception as e:                  # noqa: BLE001 - 写盘失败也必须能回填原文
            _log_line(f"[dispatch] undo failed: {type(e).__name__}: {e}")
            return False, text
        if ok:
            try:
                self.dispatch_log.append(
                    source=source, kind=kind, confidence=confidence,
                    decision=decision, text=text, event="undo")
            except Exception as e:              # noqa: BLE001
                _log_line(f"[dispatch] undo log failed: {type(e).__name__}: {e}")
        return ok, text

    def retry_last(self):
        if self.session_win.isVisible():
            self.session_win.panel.retry()
        else:
            self.main_win.chat.retry()

    def retry_probe(self, provider_id=None):
        """重新探测（W6-R18）：探测类错误的主操作落在这里，而不是重发上次提问。"""
        self.show_main(page="models", provider_id=provider_id)
        self.main_win.probe_current(provider_id)

    def ask_in_main(self):
        """交接失败后的落点（ERR-R4）：把问题回填到主窗输入框并聚焦，不自动发送。

        不自动发送是有意的：同一条问题刚刚派发失败过，直接重投可能重复投递，
        也让用户失去改主意的机会。
        """
        q = self._failed_q or ""
        self._failed_q = ""
        self.show_main(page="chat")
        if q:
            self.main_win.chat.input.setText(q)
        self.main_win.chat.input.setFocus()

    def open_queue(self):
        if not self.session_win.isVisible():
            self.session_win.show()
        self.session_win.panel._toggle_queue()

    # ================= 杂项 =================
    def open_data_dir(self):
        path = str(config.DATA_DIR)
        try:
            os.startfile(path)          # noqa: S606
        except Exception:
            subprocess.Popen(["explorer", path])

    def set_autostart(self, on):
        from app import autostart
        try:
            autostart.set_autostart(on)
        except Exception:
            pass
        store.save_settings({"autoStart": bool(on)})

    def apply_theme(self, name):
        theme.apply(self.app, name)
        store.save_settings({"theme": name})
        for w in (self.main_win, self.quick_win, self.session_win):
            if w is None:
                continue
            w.update()
            if hasattr(w, "_apply_style"):
                w._apply_style()
            if hasattr(w, "panel"):
                w.panel._apply_style()
                w.panel.transcript.refresh_layout()
            if hasattr(w, "chat"):
                w.chat._apply_style()
                w.chat.transcript.refresh_layout()
        self.main_win.refresh_theme()          # 组件应用（笔记/备忘录）重渲染预览（APP-R7）
        self.refresh_tray_menu()

    def reload_all(self):
        try:
            self.main_win.load_templates()
            self.quick_win.reload_templates()
            self.session_win.panel.reload_templates()
        except Exception:
            pass

    def quit(self):
        try:
            self.classifier.cancel()
        except Exception:
            pass
        try:
            self.ai.stop_all()
        except Exception:
            pass
        try:
            self.hotkeys.unregister_all()
        except Exception:
            pass
        try:
            self.error_center.close_all()
        except Exception:
            pass
        try:
            llm.close_sessions()          # FL-16：连接池是全局的，退出前收掉
        except Exception:
            pass
        self.app.quit()


def _dev_appid_plan(current_icon_uri, ico_path):
    """源码启动自注册：按注册表里现存的 IconUri 决定本次要写什么（PRD W5-R9）。

    纯函数，不碰注册表，自检可以直接测规则。返回 None = 别动这个键：
    - 已经是本仓库 ico 路径 → 幂等跳过；
    - 指向一个仍然有效的 .exe → **正式安装版**，绝不接管（否则开发机跑一次
      就把已装版本的任务栏图标改坏）；
    - 键缺失 / 指向 .ico / 指向已失效路径 → 可写或校正，仓库移动后旧路径
      会自动跟着更新。
    """
    ico = str(ico_path)
    cur = str(current_icon_uri or "").strip()
    if cur == ico:
        return None
    if cur and not (cur.lower().endswith(".ico") or not os.path.isfile(cur)):
        return None
    return {"DisplayName": config.APP_TITLE, "IconUri": ico}


def _ensure_dev_appid():
    """源码（非冻结）启动时幂等登记任务栏身份，返回是否真的写了（PRD W5-R9）。

    v3.38 起 main() 会调 SetCurrentProcessExplicitAppUserModelID 声明「我是谁」，
    v3.60 又查明「光声明不注册，Windows 找不到这个 AppID 的显示名与图标资源」，
    于是让安装包在 HKCU\\Software\\Classes\\AppUserModelId\\<APP_ID> 写
    DisplayName / IconUri。问题是 run.bat / pythonw.exe main.py **从不跑安装包**，
    开发机上这个键一直是空的 —— 任务栏按钮退成空白/黑块，还容易被误判成
    「qrc 没编进去」。这里补上源码路径：只写 HKCU（不需 UAC）、只在非冻结
    进程、只在键缺失或可由开发版接管时写；打包后的 exe 完全交给 iss，运行期
    不改注册表（卸载时 uninsdeletekey 才能干净清掉）。

    任何一步失败都静默降级：图标不对不该拦住程序启动。
    """
    if sys.platform != "win32" or getattr(sys, "frozen", False):
        return False
    try:
        import winreg
        ico = (brand.ASSETS / "uTopilot.ico").resolve()
        if not ico.is_file():
            return False
        subkey = r"Software\Classes\AppUserModelId" + "\\" + config.APP_ID
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0,
                                winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            try:
                current = winreg.QueryValueEx(key, "IconUri")[0]
            except OSError:                  # 键刚建、值还不存在
                current = ""
            values = _dev_appid_plan(current, ico)
            if not values:
                return False
            for name, value in values.items():
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        return True
    except Exception:
        return False


def _claim_taskbar_identity():
    r"""把进程挂到自己的 AppUserModelID（PRD W5-R7 / v3.63）。

    Windows 10 起任务栏按钮按 AppID 归组，并从 exe 资源取分组的图标与名称。
    不声明这一条，从 python.exe 启动时任务栏显示的是 Python 的 Logo 和「Python」，
    `setWindowIcon` 只改得了窗口标题栏，改不了外壳认知的「这个进程是谁」。
    声明之后，任务栏用窗口图标（我们的 Logo）；打包成 exe 后再配上 `--icon`，
    连资源管理器里的文件图标与右键「属性」都是同一枚。

    **声明 ≠ 登记**：AppID 的显示名与图标资源还得在 `HKCU\...\AppUserModelId\<APP_ID>`
    注册，Windows 才找得到（源码启动走 `_ensure_dev_appid()`，安装版走 iss `[Registry]`），
    否则按钮仍是一块空白/黑块（PK-9 / W5-R9）。

    非 Windows / 调用失败返回 False，静默放过——图标不对不该拦住启动。
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        # 不写 argtypes 时全靠 ctypes 隐式转换传参，签名对不上会静默失败；
        # 原来的实现也不看 HRESULT，调用失败照样 return True —— 图标不对时
        # 完全无从查起。显式声明 Unicode 参数并只认 S_OK（v3.63）。
        fn = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        fn.argtypes = [ctypes.c_wchar_p]
        fn.restype = ctypes.c_long        # HRESULT；用 c_long 而非 ctypes.HRESULT，
                                          # 失败时我们要自己降级，不要让它抛 OSError
        return fn(config.APP_ID) == 0
    except Exception:
        return False


def _audit_errors():
    """启动自检（ERR-R4）：错误目录与响应策略对齐，缺口写入 app.log 与 stderr。"""
    from app import errors
    problems = errors.validate()
    if not problems:
        return
    msg = "错误目录自检发现 " + str(len(problems)) + " 处缺口：\n" + "\n".join(problems)
    print(msg, file=sys.stderr)
    try:
        config.APP_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.APP_DIR / "app.log", "a", encoding="utf-8") as f:
            f.write("\n" + time.strftime("%Y-%m-%d %H:%M:%S") + " [audit]\n" + msg + "\n")
    except Exception:
        pass


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(config.APP_NAME)
    app.setApplicationDisplayName(config.APP_TITLE)
    _ensure_dev_appid()                    # 源码启动先登记「我是谁 / 图标在哪」（W5-R9）
    _claim_taskbar_identity()              # 再声明进程身份，两者都要赶在第一个窗口之前
    app.setWindowIcon(brand.icon())        # 任务栏 / Alt+Tab 图标（PRD W5-R1）
    app.setQuitOnLastWindowClosed(False)
    sys.excepthook = _log_exception
    _audit_errors()
    Controller(app)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
