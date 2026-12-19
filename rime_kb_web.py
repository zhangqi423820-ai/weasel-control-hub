"""素玄 · 65% GPU 级无铬国潮软键盘（独立进程，Chromium GPU 合成 + Web Audio API 多音轨低延迟轴音）.

- 独立于 rime_bar.py：常驻状态栏零额外内存负担，点击软键盘按钮时按需唤醒。
- 零抢焦点：WS_EX_NOACTIVATE + WM_MOUSEACTIVATE -> MA_NOACTIVATE + 硬件扫描码 SendInput。
- 毫秒级同步：监听本地 UDP 47892，实时接收中枢/悬浮条的 theme / sound / toggle 指令。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import sys
from pathlib import Path
from typing import List, Set, Tuple

from PySide6.QtCore import QBuffer, QByteArray, QFile, QIODevice, QObject, QPoint, Qt, QTimer, QUrl, Slot
from PySide6.QtGui import QAction, QColor
from PySide6.QtNetwork import QHostAddress, QUdpSocket
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineScript
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMenu, QVBoxLayout, QWidget

import base64

RIME_DIR = Path(r"D:\ai\AGY\projects\Rime输入法DIY")
HTML_PATH = RIME_DIR / "rime_kb_ui.html"
HUB_CFG = RIME_DIR / "hub_state.json"
BAR_CFG = RIME_DIR / "bar_state.json"
AGY_DIR = Path(r"D:\ai\AGY\tools\AGYLauncher")
AGY_CFG = AGY_DIR / "launcher_config.json"
BG_NIGHT = AGY_DIR / "玄配图.jpg"
BG_DAY = AGY_DIR / "素配图.jpg"
KB_UDP_PORT = 47892

ASSETS_DIR = RIME_DIR / "assets"


def render_island_chassis_data_url(dn: str, w: int = 776, h: int = 238) -> str:
    """返回高清国潮配图（玄配图.jpg / 素配图.jpg）用于全幅跨键帽画卷映射."""
    bg = BG_DAY if dn == "day" else BG_NIGHT
    if bg.exists():
        return QUrl.fromLocalFile(str(bg)).toString()
    p = ASSETS_DIR / f"island_kb_{dn}.png"
    return QUrl.fromLocalFile(str(p)).toString() if p.is_file() else ""

user32 = ctypes.windll.user32
GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
MAPVK_VK_TO_VSC = 0
ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

EXTENDED_VKS: Set[int] = {
    0x21, 0x22, 0x23, 0x24,
    0x25, 0x26, 0x27, 0x28,
    0x2D, 0x2E,
    0x5B, 0x5C,
    0xA3, 0xA5,
}
MOD_VKS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B}


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


def _send_inputs(items: List[INPUT]) -> None:
    if not items:
        return
    arr = (INPUT * len(items))(*items)
    user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))


def _vk_input(vk: int, key_up: bool = False) -> INPUT:
    scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
    flags = (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0) | (KEYEVENTF_KEYUP if key_up else 0)
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return inp


def send_vk_combo(vk: int, mods: List[str]) -> None:
    seq: List[INPUT] = []
    mvks = [MOD_VKS[m] for m in mods if m in MOD_VKS]
    for mv in mvks:
        seq.append(_vk_input(mv, False))
    seq.append(_vk_input(vk, False))
    seq.append(_vk_input(vk, True))
    for mv in reversed(mvks):
        seq.append(_vk_input(mv, True))
    _send_inputs(seq)


def send_vk_tap(vk: int) -> None:
    _send_inputs([_vk_input(vk, False), _vk_input(vk, True)])


def read_current_dn() -> str:
    mode = "night"
    try:
        if HUB_CFG.exists():
            d = json.loads(HUB_CFG.read_text(encoding="utf-8"))
            mode = str(d.get("appearance_mode", "night"))
            if mode in ("day", "night"):
                return mode
    except Exception:
        pass
    if mode == "follow":
        try:
            if AGY_CFG.exists():
                ad = json.loads(AGY_CFG.read_text(encoding="utf-8"))
                return "day" if (ad.get("settings") or {}).get("theme") == "day" else "night"
        except Exception:
            pass
    return "night"


def read_sound_enabled() -> bool:
    try:
        if BAR_CFG.exists():
            return bool(json.loads(BAR_CFG.read_text(encoding="utf-8")).get("kb_sound", True))
    except Exception:
        pass
    return True


def save_sound_enabled(on: bool) -> None:
    try:
        d = json.loads(BAR_CFG.read_text(encoding="utf-8")) if BAR_CFG.exists() else {}
        d["kb_sound"] = bool(on)
        BAR_CFG.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


class KeyboardBridge(QObject):
    def __init__(self, win: "WebKeyboardWindow") -> None:
        super().__init__(win)
        self._win = win

    @Slot()
    def onReady(self) -> None:
        self._win.push_initial_state()

    @Slot(int)
    def sendTap(self, vk: int) -> None:
        send_vk_tap(int(vk))

    @Slot(int, str)
    def sendCombo(self, vk: int, mods_csv: str) -> None:
        mods = [m.strip() for m in mods_csv.split(",") if m.strip()]
        send_vk_combo(int(vk), mods)

    @Slot(int, int)
    def dragDelta(self, dx: int, dy: int) -> None:
        self._win.move_by_delta(int(dx), int(dy))

    @Slot(int, int)
    def openMenu(self, gx: int, gy: int) -> None:
        self._win.show_context_menu(QPoint(int(gx), int(gy)))


class WebKeyboardWindow(QWidget):
    def __init__(self) -> None:
        super().__init__(None)
        self._dn = read_current_dn()
        self._sound_on = read_sound_enabled()
        self._js_ready = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(796, 258)

        self._view = QWebEngineView(self)
        self._view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._view.page().setBackgroundColor(QColor(0, 0, 0, 0))
        self._view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._view)

        self._bridge = KeyboardBridge(self)
        self._channel = QWebChannel(self._view.page())
        self._channel.registerObject("kb", self._bridge)
        self._view.page().setWebChannel(self._channel)

        # 直接从 Qt 内置资源注入 qwebchannel.js，彻底绕开 file:// 加载 qrc:// 的跨域拦截
        qf = QFile(":/qtwebchannel/qwebchannel.js")
        if qf.open(QIODevice.OpenModeFlag.ReadOnly):
            js_code = bytes(qf.readAll()).decode("utf-8", errors="ignore")
            qf.close()
            sc = QWebEngineScript()
            sc.setName("qwebchannel")
            sc.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            sc.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
            sc.setSourceCode(js_code)
            self._view.page().scripts().insert(sc)

        self._view.load(QUrl.fromLocalFile(str(HTML_PATH)))

        # 居中贴近桌面下方（避开任务栏）
        scr = QApplication.primaryScreen()
        if scr:
            av = scr.availableGeometry()
            self.move(av.left() + (av.width() - self.width()) // 2, av.bottom() - self.height() - 16)

        # UDP 控制通道（与 rime_bar.py 毫秒级联动）
        self._udp = QUdpSocket(self)
        self._udp.bind(QHostAddress.SpecialAddress.LocalHost, KB_UDP_PORT, QUdpSocket.BindFlag.ShareAddress)
        self._udp.readyRead.connect(self._on_udp)

    def nativeEvent(self, eventType, message):
        try:
            if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = MSG.from_address(int(message))
                if msg.message == WM_MOUSEACTIVATE:
                    return True, MA_NOACTIVATE
        except Exception:
            pass
        return super().nativeEvent(eventType, message)

    def _apply_no_activate(self) -> None:
        try:
            hwnd = int(self.winId())
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        except Exception:
            pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_no_activate()
        if self._js_ready:
            caps = bool(user32.GetKeyState(0x14) & 1)
            self._view.page().runJavaScript(f"window.__setCaps && window.__setCaps({str(caps).lower()});")

    def push_initial_state(self) -> None:
        self._js_ready = True
        self._push_theme()
        self._view.page().runJavaScript(f"window.__setSound && window.__setSound({str(self._sound_on).lower()});")
        caps = bool(user32.GetKeyState(0x14) & 1)
        self._view.page().runJavaScript(f"window.__setCaps && window.__setCaps({str(caps).lower()});")

    def _push_theme(self) -> None:
        if not self._js_ready:
            return
        bg_url = render_island_chassis_data_url(self._dn, 732, 236)
        self._view.page().runJavaScript(
            f"window.__setTheme && window.__setTheme({json.dumps(self._dn)}, {json.dumps(bg_url)});"
        )

    def move_by_delta(self, dx: int, dy: int) -> None:
        nx = self.x() + dx
        ny = self.y() + dy
        scr = QApplication.screenAt(self.geometry().center()) or QApplication.primaryScreen()
        if scr:
            av = scr.availableGeometry()
            nx = max(av.left(), min(nx, av.right() - self.width()))
            ny = max(av.top(), min(ny, av.bottom() - self.height() - 4))
        self.move(nx, ny)

    def _toggle_sound(self) -> None:
        self._sound_on = not self._sound_on
        save_sound_enabled(self._sound_on)
        if self._js_ready:
            self._view.page().runJavaScript(f"window.__setSound && window.__setSound({str(self._sound_on).lower()});")

    def show_context_menu(self, gpos: QPoint) -> None:
        menu = QMenu(self)
        is_day = self._dn == "day"
        bg = "#FAF5EB" if is_day else "#181A22"
        fg = "#2B2319" if is_day else "#EDE6D6"
        bd = "#C2A15D"
        hi = "#B08022" if is_day else "#E8CA82"
        menu.setStyleSheet(
            f"QMenu {{ background: {bg}; color: {fg}; border: 1px solid {bd}; "
            f"border-radius: 8px; padding: 4px; font-family: 'Microsoft YaHei UI'; font-size: 12px; }}"
            f"QMenu::item {{ padding: 6px 16px; border-radius: 5px; }}"
            f"QMenu::item:selected {{ background: rgba(212,182,114,0.18); color: {hi}; }}"
        )
        act_snd = QAction("按键音效：已开启（点击关闭）" if self._sound_on else "按键音效：已关闭（点击开启）", menu)
        act_snd.triggered.connect(self._toggle_sound)
        menu.addAction(act_snd)

        act_hide = QAction("收起软键盘", menu)
        act_hide.triggered.connect(self.hide)
        menu.addAction(act_hide)

        act_quit = QAction("彻底关闭软键盘进程（释放内存）", menu)
        act_quit.triggered.connect(QApplication.quit)
        menu.addAction(act_quit)
        menu.exec(gpos)

    def _on_udp(self) -> None:
        while self._udp.hasPendingDatagrams():
            data, _, _ = self._udp.readDatagram(256)
            msg = bytes(data).decode("utf-8", errors="ignore").strip()
            if msg == "toggle":
                if self.isVisible():
                    self.hide()
                else:
                    self.show()
                    self.raise_()
                    self._apply_no_activate()
            elif msg == "show":
                self.show()
                self.raise_()
                self._apply_no_activate()
            elif msg == "hide":
                self.hide()
            elif msg == "quit":
                QApplication.quit()
            elif msg.startswith("theme:"):
                dn = msg.split(":", 1)[1].strip()
                if dn in ("day", "night") and dn != self._dn:
                    self._dn = dn
                    self._push_theme()
            elif msg.startswith("sound:"):
                self._sound_on = msg.endswith("1")
                if self._js_ready:
                    self._view.page().runJavaScript(f"window.__setSound && window.__setSound({str(self._sound_on).lower()});")


def main() -> int:
    if "--self-test" in sys.argv:
        app = QApplication(sys.argv)
        w = WebKeyboardWindow()
        assert HTML_PATH.exists(), "HTML missing"
        w.close()
        print("KB_WEB_SELF_TEST_OK")
        return 0

    mutex_name = "Global\\RimeXuanjinWebKeyboardMutex_v1"
    h = ctypes.windll.kernel32.CreateMutexW(None, False, mutex_name)
    if ctypes.windll.kernel32.GetLastError() == 183:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        cmd = b"show" if "--show" in sys.argv else b"toggle"
        s.sendto(cmd, ("127.0.0.1", KB_UDP_PORT))
        s.close()
        return 0

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    win = WebKeyboardWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
