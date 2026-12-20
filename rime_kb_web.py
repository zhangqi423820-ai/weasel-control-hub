"""素玄 · 微软传统 5 行 GPU 软键盘（独立进程，5 档真实机械轴体模拟 + 全域防误触拖动 + 可扩展静默语音）.

- 所有设置统一收口至「小狼毫输入法中枢」(rime_hub.py)，本窗体零右键设置菜单，保持极致纯粹。
- 零抢焦点：WS_EX_NOACTIVATE + WM_MOUSEACTIVATE -> MA_NOACTIVATE + 硬件扫描码 SendInput。
- 可扩展语音架构：默认保底调用微软原生语音（Win+H）并在 Win32 层自动静默隐藏微软白色悬浮框，
  并与悬浮状态栏双向同步录音状态。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import socket
import sys
import time
import winreg
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QAbstractNativeEventFilter, QFile, QIODevice, QObject, QPoint, Qt, QTimer, QUrl, Slot
from PySide6.QtGui import QColor
from PySide6.QtNetwork import QHostAddress, QUdpSocket
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineScript
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

RIME_DIR = Path(__file__).resolve().parent
HTML_PATH = RIME_DIR / "rime_kb_ui.html"
HUB_CFG = RIME_DIR / "hub_state.json"
BAR_CFG = RIME_DIR / "bar_state.json"
ASSETS_DIR = RIME_DIR / "assets"
BAR_SYNC_PORT = 47891
KB_UDP_PORT = 47892

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
psapi = ctypes.windll.psapi

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
LWA_ALPHA = 0x00000002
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


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


def _send_bar_udp(msg: str) -> None:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setblocking(False)
        s.sendto(msg.encode("utf-8"), ("127.0.0.1", BAR_SYNC_PORT))
        s.close()
    except Exception:
        pass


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


def _get_proc_name_by_pid(pid: int) -> str:
    h = kernel32.OpenProcess(0x0410, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        if psapi.GetModuleBaseNameW(h, None, buf, 260):
            return buf.value.lower()
    except Exception:
        pass
    finally:
        kernel32.CloseHandle(h)
    return ""


def suppress_ms_voice_typing_windows() -> None:
    """在 Win32 层将微软语音听写（Win+H / TextInputHost.exe）白色悬浮框透明化并设为鼠标穿透."""
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not pid.value or _get_proc_name_by_pid(pid.value) != "textinputhost.exe":
                return True
            rc = RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rc)):
                return True
            w, h = rc.right - rc.left, rc.bottom - rc.top
            if 140 <= w <= 560 and 60 <= h <= 300:
                ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW)
                user32.SetLayeredWindowAttributes(hwnd, 0, 0, LWA_ALPHA)
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass


def render_island_chassis_data_url(dn: str) -> str:
    p = ASSETS_DIR / f"island_kb_{dn}.png"
    if p.is_file():
        return QUrl.fromLocalFile(str(p)).toString()
    return ""


def read_windows_system_theme() -> str:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as k:
            val, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
            return "day" if int(val) == 1 else "night"
    except Exception:
        return "night"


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
        return read_windows_system_theme()
    return "night"


def load_kb_prefs() -> Dict[str, Any]:
    prefs: Dict[str, Any] = {
        "kb_switch": "brown",       # brown(茶轴) / blue(青轴) / red(红轴) / game(游戏打击) / silent(静音)
        "kb_hover_snd": "silk",     # silk(丝滑轻拂) / tick(清脆拨动) / off(关闭)
        "kb_fx": "off",             # off(关闭) / gold_spark(流金火花) / ink_ripple(墨韵波纹)
        "kb_scale_pct": 100,        # 75 ~ 135 等比缩放百分比
        "voice_engine": "off",      # off(关闭) / local_custom(本地引擎) / api_custom(云端 API)
    }
    for path in (HUB_CFG, BAR_CFG):
        try:
            if path.exists():
                d = json.loads(path.read_text(encoding="utf-8"))
                if d.get("kb_switch") in ("brown", "blue", "red", "game", "silent"):
                    prefs["kb_switch"] = d["kb_switch"]
                if d.get("kb_hover_snd") in ("silk", "tick", "off"):
                    prefs["kb_hover_snd"] = d["kb_hover_snd"]
                if d.get("kb_fx") in ("off", "gold_spark", "ink_ripple"):
                    prefs["kb_fx"] = d["kb_fx"]
                if d.get("kb_scale_pct") is not None:
                    prefs["kb_scale_pct"] = max(50, min(150, int(d["kb_scale_pct"])))
                if d.get("voice_engine") in ("off", "local_custom", "api_custom"):
                    prefs["voice_engine"] = d["voice_engine"]
        except Exception:
            pass
    return prefs


def _is_bar_running() -> bool:
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k32.OpenMutexW.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        h = k32.OpenMutexW(0x00100000, False, "Global\\RimeXuanjinFloatingBarMutex_v4")
        err = ctypes.get_last_error()
        if h:
            k32.CloseHandle(h)
            return True
        if err == 5:
            return True
    except Exception:
        pass
    return False


def _read_saved_zh_mode() -> bool:
    try:
        if BAR_CFG.exists():
            d = json.loads(BAR_CFG.read_text(encoding="utf-8"))
            if isinstance(d, dict) and "zh_mode" in d:
                return bool(d["zh_mode"])
    except Exception:
        pass
    return True


def _save_zh_mode(zh_mode: bool) -> None:
    try:
        d: Dict[str, Any] = {}
        if BAR_CFG.exists():
            raw = json.loads(BAR_CFG.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                d = raw
        d["zh_mode"] = bool(zh_mode)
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
        self._win.ensure_target_focus()
        send_vk_tap(int(vk))

    @Slot(int, str)
    def sendCombo(self, vk: int, mods_csv: str) -> None:
        mods = [m.strip() for m in mods_csv.split(",") if m.strip()]
        self._win.ensure_target_focus()
        send_vk_combo(int(vk), mods)

    @Slot(int, int)
    def dragDelta(self, dx: int, dy: int) -> None:
        self._win.move_by_delta(int(dx), int(dy))

    @Slot(bool)
    def toggleVoice(self, _active: bool) -> None:
        self._win.request_voice_toggle()

    @Slot()
    def toggleLang(self) -> None:
        self._win.request_lang_toggle()


class _NoActivateChildFilter(QAbstractNativeEventFilter):
    """拦截 Chromium 子窗口（Chrome_WidgetWin / RenderWidgetHost）的 WM_MOUSEACTIVATE，彻底防止抢占目标软件焦点。"""

    GA_ROOT = 2

    def __init__(self, win: "WebKeyboardWindow") -> None:
        super().__init__()
        self._win = win

    def nativeEventFilter(self, eventType, message):
        try:
            if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = MSG.from_address(int(message))
                if msg.message == WM_MOUSEACTIVATE and msg.hwnd:
                    root = user32.GetAncestor(msg.hwnd, self.GA_ROOT)
                    if root and int(root) == int(self._win.winId()):
                        return True, MA_NOACTIVATE
        except Exception:
            pass
        return False, 0


def _load_saved_kb_pos() -> Optional[Tuple[int, int]]:
    try:
        if BAR_CFG.exists():
            d = json.loads(BAR_CFG.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("kb_x") is not None and d.get("kb_y") is not None:
                return int(d["kb_x"]), int(d["kb_y"])
    except Exception:
        pass
    return None


def _save_kb_pos(x: int, y: int) -> None:
    try:
        d: Dict[str, Any] = {}
        if BAR_CFG.exists():
            raw = json.loads(BAR_CFG.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                d = raw
        d["kb_x"] = int(x)
        d["kb_y"] = int(y)
        BAR_CFG.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


class WebKeyboardWindow(QWidget):
    def __init__(self) -> None:
        super().__init__(None)
        self._dn = read_current_dn()
        self._prefs = load_kb_prefs()
        self._js_ready = False
        self._voice_active = False
        self._zh_mode = _read_saved_zh_mode()
        self._my_pid = os.getpid()
        self._last_target_hwnd: int = 0

        self._save_pos_timer = QTimer(self)
        self._save_pos_timer.setSingleShot(True)
        self._save_pos_timer.setInterval(260)
        self._save_pos_timer.timeout.connect(self._persist_position)

        self._fg_poll_timer = QTimer(self)
        self._fg_poll_timer.setInterval(120)
        self._fg_poll_timer.timeout.connect(self._track_foreground_window)
        self._fg_poll_timer.start()

        self.setWindowTitle("XuanjinSoftKeyboardWeb")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        # 以原 90% 尺寸作为新的 100% 标准基准（支持 50% ~ 150%，每 5% 一档）
        self._scale_pct = max(50, min(150, int(self._prefs.get("kb_scale_pct", 100))))
        eff_zoom = 0.90 * (self._scale_pct / 100.0)
        self.setFixedSize(int(round(780 * eff_zoom)), int(round(242 * eff_zoom)))

        self._view = QWebEngineView(self)
        self._view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._view.page().setBackgroundColor(QColor(0, 0, 0, 0))
        self._view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self._view.setZoomFactor(eff_zoom)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._view)

        self._bridge = KeyboardBridge(self)
        self._channel = QWebChannel(self._view.page())
        self._channel.registerObject("kb", self._bridge)
        self._view.page().setWebChannel(self._channel)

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
        self._restore_saved_position()

        self._udp = QUdpSocket(self)
        self._udp.bind(QHostAddress.SpecialAddress.LocalHost, KB_UDP_PORT, QUdpSocket.BindFlag.ShareAddress)
        self._udp.readyRead.connect(self._on_udp)

    def _restore_saved_position(self) -> None:
        saved = _load_saved_kb_pos()
        if saved is not None:
            sx, sy = saved
            scr = QApplication.screenAt(QPoint(sx + self.width() // 2, sy + self.height() // 2)) or QApplication.primaryScreen()
            if scr:
                av = scr.availableGeometry()
                nx = max(av.left(), min(sx, av.right() - self.width()))
                ny = max(av.top(), min(sy, av.bottom() - self.height() - 4))
                self.move(nx, ny)
                return
        scr = QApplication.primaryScreen()
        if scr:
            av = scr.availableGeometry()
            self.move(av.left() + (av.width() - self.width()) // 2, av.bottom() - self.height() - 16)

    def _persist_position(self) -> None:
        _save_kb_pos(self.x(), self.y())

    def _hwnd_pid(self, hwnd: int) -> int:
        if not hwnd:
            return 0
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def _ensure_topmost(self) -> None:
        """强制维持 Win32 HWND_TOPMOST 顶层层级且绝不抢占前台焦点。"""
        try:
            if not self.isVisible():
                return
            hwnd = int(self.winId())
            user32.SetWindowPos(
                wintypes.HWND(hwnd),
                wintypes.HWND(-1),  # HWND_TOPMOST
                0, 0, 0, 0,
                0x0001 | 0x0002 | 0x0010,  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
            )
        except Exception:
            pass

    def _is_topmost_or_fullscreen_overlay(self, hwnd: int) -> bool:
        """检测前台窗口是否为置顶浮层（如 QQ/微信/系统截屏、开始菜单）或全屏独占窗口，避免抢置顶导致截屏卡死。"""
        try:
            ex_style = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
            if ex_style & 0x00000008:  # WS_EX_TOPMOST
                return True
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return False
            hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            if not hmon:
                return False

            class MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD),
                ]

            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                mon_w = mi.rcMonitor.right - mi.rcMonitor.left
                mon_h = mi.rcMonitor.bottom - mi.rcMonitor.top
                win_w = rect.right - rect.left
                win_h = rect.bottom - rect.top
                if mon_w > 0 and mon_h > 0 and win_w >= mon_w - 4 and win_h >= mon_h - 4:
                    return True
        except Exception:
            pass
        return False

    def _track_foreground_window(self) -> None:
        try:
            fg = int(user32.GetForegroundWindow())
            if fg and user32.IsWindow(fg) and self._hwnd_pid(fg) != self._my_pid:
                changed = (fg != self._last_target_hwnd)
                self._last_target_hwnd = fg
                if changed and self.isVisible() and not self._is_topmost_or_fullscreen_overlay(fg):
                    self._ensure_topmost()
        except Exception:
            pass

    def ensure_target_focus(self) -> None:
        """若点击软键盘时目标软件意外失去前台焦点，在 SendInput 前瞬时恢复原目标窗口焦点。"""
        try:
            fg = int(user32.GetForegroundWindow())
            if fg and self._hwnd_pid(fg) != self._my_pid:
                self._last_target_hwnd = fg
                return
            tgt = self._last_target_hwnd
            if not tgt or not user32.IsWindow(tgt):
                return
            cur_tid = int(kernel32.GetCurrentThreadId())
            tgt_tid = int(user32.GetWindowThreadProcessId(tgt, None))
            attached = False
            if tgt_tid and tgt_tid != cur_tid:
                attached = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
            try:
                user32.SetForegroundWindow(tgt)
            finally:
                if attached:
                    user32.AttachThreadInput(cur_tid, tgt_tid, False)
            time.sleep(0.01)
        except Exception:
            pass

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
            self._ensure_topmost()
        except Exception:
            pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_no_activate()
        _send_bar_udp("kb_state:1")
        if self._js_ready:
            caps = bool(user32.GetKeyState(0x14) & 1)
            self._zh_mode = _read_saved_zh_mode()
            self._view.page().runJavaScript(
                f"window.__setCaps && window.__setCaps({str(caps).lower()});"
                f"window.__setLang && window.__setLang({str(self._zh_mode).lower()});"
            )

    def push_initial_state(self) -> None:
        self._js_ready = True
        self._push_theme()
        self._push_prefs()
        caps = bool(user32.GetKeyState(0x14) & 1)
        self._zh_mode = _read_saved_zh_mode()
        self._view.page().runJavaScript(
            f"window.__setCaps && window.__setCaps({str(caps).lower()});"
            f"window.__setLang && window.__setLang({str(self._zh_mode).lower()});"
        )
        _send_bar_udp("kb_state:1" if self.isVisible() else "kb_state:0")

    def _push_theme(self) -> None:
        if not self._js_ready:
            return
        bg_url = render_island_chassis_data_url(self._dn)
        self._view.page().runJavaScript(
            f"window.__setTheme && window.__setTheme({json.dumps(self._dn)}, {json.dumps(bg_url)});"
        )

    def _push_prefs(self) -> None:
        if not self._js_ready:
            return
        self._view.page().runJavaScript(
            f"window.__setPrefs && window.__setPrefs({json.dumps(self._prefs)});"
        )

    def apply_scale(self, pct: int) -> None:
        pct = max(50, min(150, int(pct)))
        if pct == self._scale_pct:
            return
        cx = self.x() + self.width() // 2
        cy = self.y() + self.height() // 2
        self._scale_pct = pct
        self._prefs["kb_scale_pct"] = pct
        eff_zoom = 0.90 * (pct / 100.0)
        nw = int(round(780 * eff_zoom))
        nh = int(round(242 * eff_zoom))
        self.setFixedSize(nw, nh)
        self._view.setZoomFactor(eff_zoom)
        scr = QApplication.screenAt(QPoint(cx, cy)) or QApplication.primaryScreen()
        nx = cx - nw // 2
        ny = cy - nh // 2
        if scr:
            av = scr.availableGeometry()
            nx = max(av.left(), min(nx, av.right() - nw))
            ny = max(av.top(), min(ny, av.bottom() - nh - 4))
        self.move(nx, ny)
        self._save_pos_timer.start()

    def move_by_delta(self, dx: int, dy: int) -> None:
        nx = self.x() + dx
        ny = self.y() + dy
        scr = QApplication.screenAt(QPoint(nx + self.width() // 2, ny + self.height() // 2)) or QApplication.primaryScreen()
        if scr:
            av = scr.availableGeometry()
            nx = max(av.left(), min(nx, av.right() - self.width()))
            ny = max(av.top(), min(ny, av.bottom() - self.height() - 4))
        self.move(nx, ny)
        self._save_pos_timer.start()

    def request_voice_toggle(self) -> None:
        # 统一交由常驻悬浮条中的 VoiceDictationController 作为唯一真源，避免状态脱节
        _send_bar_udp("voice_toggle")

    def request_lang_toggle(self) -> None:
        # 优先收口到悬浮条统一发 Shift 并双向同步；悬浮条未启动时本地兜底直接切 Shift
        if _is_bar_running():
            _send_bar_udp("lang_toggle")
        else:
            self.ensure_target_focus()
            send_vk_tap(0x10)
            self._zh_mode = not self._zh_mode
            _save_zh_mode(self._zh_mode)
            if self._js_ready:
                self._view.page().runJavaScript(f"window.__setLang && window.__setLang({str(self._zh_mode).lower()});")

    def set_voice_recording(self, active: bool, notify_bar: bool = False) -> None:
        if notify_bar:
            _send_bar_udp("voice_toggle" if active else "voice_stop")
        else:
            self._voice_active = bool(active)
            if self._js_ready:
                self._view.page().runJavaScript(f"window.__setVoice && window.__setVoice({str(self._voice_active).lower()});")

    def hideEvent(self, event) -> None:
        self._persist_position()
        _send_bar_udp("kb_state:0")
        if self._voice_active:
            self.set_voice_recording(False, notify_bar=True)
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._persist_position()
        _send_bar_udp("kb_state:0")
        if self._voice_active:
            self.set_voice_recording(False, notify_bar=True)
        super().closeEvent(event)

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
            elif msg.startswith("switch:"):
                sw = msg.split(":", 1)[1].strip()
                if sw in ("brown", "blue", "red", "game", "silent"):
                    self._prefs["kb_switch"] = sw
                    self._push_prefs()
            elif msg.startswith("hover_snd:"):
                hs = msg.split(":", 1)[1].strip()
                if hs in ("silk", "tick", "off"):
                    self._prefs["kb_hover_snd"] = hs
                    self._push_prefs()
            elif msg.startswith("fx:"):
                fx = msg.split(":", 1)[1].strip()
                if fx in ("off", "gold_spark", "ink_ripple"):
                    self._prefs["kb_fx"] = fx
                    self._push_prefs()
            elif msg.startswith("scale:"):
                try:
                    pct = max(50, min(150, int(msg.split(":", 1)[1].strip())))
                    self.apply_scale(pct)
                except Exception:
                    pass
            elif msg.startswith("voice_engine:"):
                ve = msg.split(":", 1)[1].strip()
                if ve in ("off", "local_custom", "api_custom"):
                    self._prefs["voice_engine"] = ve
                    if ve == "off" and self._voice_active:
                        self.set_voice_recording(False, notify_bar=True)
                    self._push_prefs()
            elif msg == "query_state":
                _send_bar_udp("kb_state:1" if self.isVisible() else "kb_state:0")
            elif msg.startswith("lang_state:"):
                zh = msg.endswith(":1")
                self._zh_mode = zh
                if self._js_ready:
                    self._view.page().runJavaScript(f"window.__setLang && window.__setLang({str(zh).lower()});")
            elif msg.startswith("voice_state:"):
                # 仅同步来自悬浮条的录音状态展示（避免重复发 Win+H）
                st = msg.endswith("1")
                self._voice_active = st
                if self._js_ready:
                    self._view.page().runJavaScript(f"window.__setVoice && window.__setVoice({str(st).lower()});")


def _install_crash_guard(tag: str) -> None:
    import faulthandler, threading, traceback
    from datetime import datetime
    log_path = RIME_DIR / "app_crash.log"
    try:
        if log_path.exists() and log_path.stat().st_size > 256 * 1024:
            log_path.write_text("", encoding="utf-8")
        fh = open(log_path, "a", encoding="utf-8", buffering=1)
        faulthandler.enable(file=fh, all_threads=True)
        globals()["_CRASH_LOG_FH"] = fh
    except Exception:
        pass

    def _log_exc(prefix: str, exc_type, exc_val, exc_tb) -> None:
        try:
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            msg = f"\n[{ts}] [{tag}] {prefix}:\n" + "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(msg)
        except Exception:
            pass

    sys.excepthook = lambda t, v, tb: _log_exc("UNHANDLED", t, v, tb)
    threading.excepthook = lambda args: _log_exc(f"THREAD({args.thread.name})", args.exc_type, args.exc_value, args.exc_traceback)


def main() -> int:
    if "--self-test" in sys.argv:
        app = QApplication(sys.argv)
        w = WebKeyboardWindow()
        assert HTML_PATH.exists(), "HTML missing"
        w.close()
        print("KB_WEB_SELF_TEST_OK")
        return 0

    _install_crash_guard("rime_kb_web")
    mutex_name = "Global\\RimeXuanjinWebKeyboardMutex_v1"
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.CreateMutexW.restype = wintypes.HANDLE
    h = _k32.CreateMutexW(None, False, mutex_name)
    _err = ctypes.get_last_error()
    if (not h) or _err in (5, 183):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        cmd = b"show" if "--show" in sys.argv else b"toggle"
        s.sendto(cmd, ("127.0.0.1", KB_UDP_PORT))
        s.close()
        return 0

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    win = WebKeyboardWindow()
    child_filter = _NoActivateChildFilter(win)
    app.installNativeEventFilter(child_filter)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
