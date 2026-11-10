"""全局热键（基于 keyboard 库），通过 Qt 信号切回主线程。

register() 返回失败的动作名（PRD HK-3：不静默丢弃，明确提示）。
"""
from PyQt5.QtCore import QObject, pyqtSignal


def _note(msg):
    """热键相关问题写 `app.log`，**不用 print**。

    打包成窗口程序后 `sys.stdout` 是 None（PyInstaller windowed 模式），
    `print()` 会抛 `AttributeError`；这里本来就在 `except` 分支里，
    异常顶出去的表现是「双击 exe 没反应、日志空白」。见 `main._guard_streams`。
    """
    try:
        import time
        from . import config
        config.APP_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.APP_DIR / "app.log", "a", encoding="utf-8") as f:
            f.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} [hotkeys] {msg}\n")
    except Exception:
        pass


class HotkeyBus(QObject):
    quick = pyqtSignal()
    selection = pyqtSignal()
    main = pyqtSignal()


def _to_combo(acc):
    return (acc or "").lower().replace("control", "ctrl").strip()


class HotkeyManager:
    def __init__(self):
        self.bus = HotkeyBus()
        self._handles = []
        self.failed = None

    def register(self, hotkeys):
        self.unregister_all()
        self.failed = None
        try:
            import keyboard
        except Exception as e:
            _note(f"keyboard 不可用：{e}")
            self.failed = next(iter((hotkeys or {})), None)
            return
        mapping = {"quick": self.bus.quick, "selection": self.bus.selection, "main": self.bus.main}
        for key, acc in (hotkeys or {}).items():
            sig = mapping.get(key)
            if not sig or not acc:
                continue
            try:
                h = keyboard.add_hotkey(_to_combo(acc), lambda s=sig: s.emit())
                self._handles.append(h)
            except Exception as e:
                _note(f"注册失败 {acc}：{e}")
                self.failed = self.failed or key

    def unregister_all(self):
        try:
            import keyboard
        except Exception:
            self._handles = []
            return
        for h in self._handles:
            try:
                keyboard.remove_hotkey(h)
            except Exception:
                pass
        self._handles = []
