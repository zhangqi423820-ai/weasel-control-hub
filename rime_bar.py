"""素玄桌面悬浮状态栏 + 65% 无铬国潮立体全键盘（官方小狼毫徽标、1:1 AGY 贴边、游戏级顿帧打击感、可开关机械轴音效）.

核心特性：
- 官方原版小狼毫徽标：从本机 WeaselServer.exe 提取高分辨率原版字标并统一素玄配色着色。
- 零延迟主题同步：本地 UDP (127.0.0.1:47891) + QFileSystemWatcher 事件驱动毫秒级同步中枢主题。
- 1:1 复刻 AGY 启动台侧边凹耳灵动岛：EDGE_SNAP_THRESHOLD=28、DETACH_PULL_THRESHOLD=34、
  tab_w=36 / tab_h=65 / corner_r=13 / ear_r=10、190ms OutCubic 融入、175ms OutBack 脱磁（仅上/左/右三边）。
- 无铬极简国潮 65% 全键盘：零标题栏废话、零多余叉号；懒加载素玄国潮云纹底图；哑光半透玄石/宣纸键帽；
  游戏级按压打击感（32ms 顿帧 Hitstop + 瞬态流金冲击波纹 + OutBack 弹簧回弹 + 可开关轻脆机械轴音）；
  高定底灯带式组合键反馈（单次待命流金底灯 / 双击锁定朱砂鎏金灯带）。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import io
import json
import math
import os
import struct
import subprocess
import sys
import threading
import time
import wave
import winreg
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

try:
    import winsound
except ImportError:
    winsound = None

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QFileSystemWatcher,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtNetwork import QHostAddress, QUdpSocket
from PySide6.QtWidgets import (
    QApplication,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from rime_icons import draw_rime_svg
from rime_voice import VoiceDictationController, is_current_process_elevated

# ── 小狼毫真实中英文状态探测 + 被动只读 Shift/Caps 监听（零按键拦截、独立线程） ──
_user32_ime = ctypes.WinDLL("user32", use_last_error=True)
_kernel32_ime = ctypes.WinDLL("kernel32", use_last_error=True)
_imm32 = ctypes.WinDLL("imm32", use_last_error=True)

_WM_IME_CONTROL = 0x0283
_IMC_GETCONVERSIONMODE = 0x0001
_IMC_GETOPENSTATUS = 0x0005
_IME_CMODE_NATIVE = 0x0001
_SMTO_ABORTIFHUNG = 0x0002

_WH_KEYBOARD_LL = 13
_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_WM_SYSKEYDOWN = 0x0104
_WM_SYSKEYUP = 0x0105
_WM_QUIT = 0x0012
_LLKHF_INJECTED = 0x0010


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _IME_MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


_HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

_user32_ime.GetForegroundWindow.argtypes = []
_user32_ime.GetForegroundWindow.restype = wintypes.HWND
_user32_ime.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32_ime.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32_ime.GetKeyboardLayout.argtypes = [wintypes.DWORD]
_user32_ime.GetKeyboardLayout.restype = wintypes.HKL
_user32_ime.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32_ime.GetClassNameW.restype = ctypes.c_int
_user32_ime.SendMessageTimeoutW.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
    wintypes.UINT,
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_size_t),
]
_user32_ime.SendMessageTimeoutW.restype = ctypes.c_ssize_t
_user32_ime.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
_user32_ime.SetWindowsHookExW.restype = wintypes.HHOOK
_user32_ime.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
_user32_ime.CallNextHookEx.restype = ctypes.c_ssize_t
_user32_ime.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
_user32_ime.UnhookWindowsHookEx.restype = wintypes.BOOL
_user32_ime.GetMessageW.argtypes = [ctypes.POINTER(_IME_MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
_user32_ime.GetMessageW.restype = wintypes.BOOL
_user32_ime.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32_ime.PostThreadMessageW.restype = wintypes.BOOL
_kernel32_ime.GetCurrentThreadId.argtypes = []
_kernel32_ime.GetCurrentThreadId.restype = wintypes.DWORD
_imm32.ImmGetDefaultIMEWnd.argtypes = [wintypes.HWND]
_imm32.ImmGetDefaultIMEWnd.restype = wintypes.HWND


def _query_foreground_ime_state(skip_pid: int = 0) -> Tuple[Optional[bool], str, bool]:
    """查询当前前台窗口的真实中英文状态.

    返回 (is_zh 或 None表示未知, 前台窗口类名, 是否中文键盘布局).
    """
    try:
        fg = _user32_ime.GetForegroundWindow()
        if not fg:
            return None, "", False
        pid_val = wintypes.DWORD(0)
        tid = int(_user32_ime.GetWindowThreadProcessId(fg, ctypes.byref(pid_val)))
        if skip_pid and int(pid_val.value) == skip_pid:
            return None, "", False
        cls_buf = ctypes.create_unicode_buffer(128)
        n = int(_user32_ime.GetClassNameW(fg, cls_buf, 128))
        cls_name = cls_buf.value[:n] if n > 0 else ""
        hkl = int(_user32_ime.GetKeyboardLayout(tid) or 0)
        is_zh_layout = ((hkl & 0xFF) == 0x04) if hkl else False
        if hkl and not is_zh_layout:
            return False, cls_name, False
        ime_wnd = _imm32.ImmGetDefaultIMEWnd(fg)
        if not ime_wnd:
            return None, cls_name, is_zh_layout
        open_res = ctypes.c_size_t(0)
        ok_open = _user32_ime.SendMessageTimeoutW(
            ime_wnd, _WM_IME_CONTROL, _IMC_GETOPENSTATUS, 0, _SMTO_ABORTIFHUNG, 40, ctypes.byref(open_res)
        )
        if not ok_open:
            return None, cls_name, is_zh_layout
        if not open_res.value:
            return False, cls_name, is_zh_layout
        conv_res = ctypes.c_size_t(0)
        ok_conv = _user32_ime.SendMessageTimeoutW(
            ime_wnd, _WM_IME_CONTROL, _IMC_GETCONVERSIONMODE, 0, _SMTO_ABORTIFHUNG, 40, ctypes.byref(conv_res)
        )
        if not ok_conv:
            return None, cls_name, is_zh_layout
        return bool(conv_res.value & _IME_CMODE_NATIVE), cls_name, is_zh_layout
    except Exception:
        return None, "", False


class _ShiftKeyWatcher:
    """独立线程被动只读监听物理键盘的单独 Shift / Caps Lock 轻按，绝不拦截或延迟按键."""

    def __init__(self, on_lang_key_tap: Callable[[str], None]) -> None:
        self._on_tap = on_lang_key_tap
        self._thread: Optional[threading.Thread] = None
        self._thread_id: int = 0
        self._hook_handle = None
        self._cb_ref = None
        self._stop_ev = threading.Event()
        self._shift_down_ts: float = 0.0
        self._shift_down_vk: int = 0
        self._shift_combo_used: bool = False

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()
        tid = self._thread_id
        if tid:
            try:
                _user32_ime.PostThreadMessageW(tid, _WM_QUIT, 0, 0)
            except Exception:
                pass

    def _run(self) -> None:
        self._thread_id = int(_kernel32_ime.GetCurrentThreadId())

        def _proc(nCode: int, wParam: int, lParam: int) -> int:
            try:
                if nCode >= 0 and lParam:
                    kb = ctypes.cast(lParam, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                    # 忽略程序自身 send_vk_tap 注入的按键事件，避免和按钮切换重复计数
                    if not (kb.flags & _LLKHF_INJECTED):
                        vk = int(kb.vkCode)
                        is_down = wParam in (_WM_KEYDOWN, _WM_SYSKEYDOWN)
                        is_up = wParam in (_WM_KEYUP, _WM_SYSKEYUP)
                        if vk in (0xA0, 0xA1, 0x10):
                            if is_down:
                                if not self._shift_down_vk:
                                    self._shift_down_vk = vk
                                    self._shift_down_ts = time.monotonic()
                                    self._shift_combo_used = False
                            elif is_up:
                                if self._shift_down_vk:
                                    held = time.monotonic() - self._shift_down_ts
                                    alone = (not self._shift_combo_used) and held <= 0.45
                                    self._shift_down_vk = 0
                                    self._shift_combo_used = False
                                    if alone:
                                        self._on_tap("shift")
                        elif vk == 0x14:
                            if is_down and self._shift_down_vk:
                                self._shift_combo_used = True
                            elif is_up:
                                self._on_tap("caps")
                        elif is_down and self._shift_down_vk:
                            self._shift_combo_used = True
            except Exception:
                pass
            return int(_user32_ime.CallNextHookEx(self._hook_handle, nCode, wParam, lParam))

        self._cb_ref = _HOOKPROC(_proc)
        self._hook_handle = _user32_ime.SetWindowsHookExW(_WH_KEYBOARD_LL, self._cb_ref, None, 0)
        if not self._hook_handle:
            return
        msg = _IME_MSG()
        try:
            while not self._stop_ev.is_set():
                ret = int(_user32_ime.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if ret <= 0:
                    break
        finally:
            try:
                if self._hook_handle:
                    _user32_ime.UnhookWindowsHookEx(self._hook_handle)
            except Exception:
                pass
            self._hook_handle = None
            self._thread_id = 0

RIME_DIR = Path(__file__).resolve().parent
HUB_CFG = RIME_DIR / "hub_state.json"
BAR_CFG = RIME_DIR / "bar_state.json"
HUB_VBS = RIME_DIR / "启动小狼毫中枢.vbs"
HUB_SCRIPT = RIME_DIR / "rime_hub.py"
KB_SIGNAL_FILE = RIME_DIR / ".open_kb_signal"
KB_WEB_SCRIPT = RIME_DIR / "rime_kb_web.py"
MCP_SESSIONS_DIR = RIME_DIR / "mcp_sessions"
PYTHONW_EXE = Path(sys.executable).with_name("pythonw.exe")
BAR_SYNC_PORT = 47891
KB_UDP_PORT = 47892
HUB_UDP_PORT = 47893

# 加载预烘焙的 2x HiDPI 顶部灵动岛同源云纹丝缎贴图（零 numpy 依赖，常驻仅 ~30MB 内存）
ASSETS_DIR = RIME_DIR / "assets"
_ISLAND_PIX_CACHE: Dict[Tuple[str, str], Optional[QPixmap]] = {}


def get_island_scene_pixmap(width: int, height: int, dn: str, variant: str = "strip") -> Optional[QPixmap]:
    name_map = {
        "strip": "island_top" if width < 140 else "island_bar",
        "side_left": "island_side_left",
        "side_right": "island_side_right",
    }
    stem = name_map.get(variant, "island_bar")
    key = (stem, dn)
    if key not in _ISLAND_PIX_CACHE:
        p = ASSETS_DIR / f"{stem}_{dn}.png"
        if p.is_file():
            pix = QPixmap(str(p))
            if not pix.isNull():
                pix.setDevicePixelRatio(2.0)
                _ISLAND_PIX_CACHE[key] = pix
            else:
                _ISLAND_PIX_CACHE[key] = None
        else:
            _ISLAND_PIX_CACHE[key] = None
    return _ISLAND_PIX_CACHE[key]


def _send_kb_udp(msg: str) -> None:
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setblocking(False)
        s.sendto(msg.encode("utf-8"), ("127.0.0.1", KB_UDP_PORT))
        s.close()
    except Exception:
        pass


_k32_safe = ctypes.WinDLL("kernel32", use_last_error=True)
_k32_safe.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_k32_safe.OpenMutexW.restype = wintypes.HANDLE
_k32_safe.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32_safe.OpenProcess.restype = wintypes.HANDLE
_k32_safe.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_k32_safe.GetExitCodeProcess.restype = wintypes.BOOL
_k32_safe.CloseHandle.argtypes = [wintypes.HANDLE]
_k32_safe.CloseHandle.restype = wintypes.BOOL


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000, STILL_ACTIVE = 259
        h = _k32_safe.OpenProcess(0x1000, False, int(pid))
        if not h:
            return ctypes.get_last_error() == 5
        try:
            code = wintypes.DWORD(0)
            if _k32_safe.GetExitCodeProcess(h, ctypes.byref(code)):
                return code.value == 259
            return False
        finally:
            _k32_safe.CloseHandle(h)
    except Exception:
        return False


def read_mcp_live_sessions(max_stale_sec: float = 18.0) -> List[Dict]:
    """读取活跃的 MCP 会话心跳（校验 PID 存活与心跳鲜度，自动清理僵尸文件）。"""
    if not MCP_SESSIONS_DIR.exists():
        return []
    now = time.time()
    alive: List[Dict] = []
    try:
        files = list(MCP_SESSIONS_DIR.glob("pid_*.json"))
    except Exception:
        return []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            pid = int(data.get("pid", 0))
            hb = float(data.get("last_heartbeat", 0.0))
            if (now - hb) > max_stale_sec or not _is_pid_alive(pid):
                try:
                    f.unlink()
                except Exception:
                    pass
                continue
            alive.append(data)
        except Exception:
            try:
                f.unlink()
            except Exception:
                pass
    alive.sort(key=lambda d: float(d.get("connected_at", 0.0)))
    return alive


def _is_named_mutex_alive(name: str) -> bool:
    try:
        h = _k32_safe.OpenMutexW(0x00100000, False, name)
        err = ctypes.get_last_error()
        if h:
            _k32_safe.CloseHandle(h)
            return True
        if err == 5:
            return True
    except Exception:
        pass
    return False


def _is_kb_web_running() -> bool:
    return _is_named_mutex_alive("Global\\RimeXuanjinWebKeyboardMutex_v1")


def _send_hub_udp(msg: str) -> None:
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setblocking(False)
        s.sendto(msg.encode("utf-8"), ("127.0.0.1", HUB_UDP_PORT))
        s.close()
    except Exception:
        pass


def _is_hub_running() -> bool:
    return _is_named_mutex_alive("Global\\RimeXuanjinHubMutex_v1")

# ── 与 AGY 启动台 100% 一致的贴边几何与手感常量 ──────────────────────────────
EDGE_SNAP_THRESHOLD = 28
DETACH_PULL_THRESHOLD = 34
SIDE_TAB_W = 28
SIDE_TAB_H = 52
SIDE_TAB_EXPAND_H = 116
SIDE_CORNER_R = 11.0
SIDE_EAR_R = 8.0
SIDE_PAD = 14
SIDE_V_PAD = 14
SIDE_BTN_OFFSET_Y = 35.0

TOP_TAB_W = 54
TOP_TAB_H = 24
TOP_CORNER_R = 10.0
TOP_EAR_R = 7.0
TOP_H_PAD = 12
TOP_V_PAD = 12

BAR_BODY_W = 208
BAR_BODY_H = 30
BAR_RADIUS = 8.5
BAR_SHADOW_PAD = 6

# ── 纯内存合成极轻清脆机械轴音（雨滴/麻将音，零磁盘读写，~1.3KB） ───────────────
_CLICK_WAV_MAIN: Optional[bytes] = None
_CLICK_WAV_MOD: Optional[bytes] = None


def _synth_thock_wav(base_hz: float = 420.0, click_hz: float = 2150.0, dur_ms: int = 28, gain: float = 0.24) -> bytes:
    sr = 22050
    n = int(sr * dur_ms / 1000.0)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            t = i / sr
            # 1. 极短促的触底高频清脆瞬态（前 4ms）
            env_hi = math.exp(-t * 680.0)
            hi = math.sin(2.0 * math.pi * click_hz * t) * env_hi * 0.42
            # 2. 温润饱满的麻将轴体低频共振（28ms 自然衰减）
            env_lo = math.exp(-t * 145.0)
            freq_drop = base_hz * (1.0 + 0.35 * math.exp(-t * 320.0))
            lo = math.sin(2.0 * math.pi * freq_drop * t) * env_lo * 0.85
            # 3. 柔和起音包络，避免爆音
            attack = min(1.0, i / 12.0)
            val = max(-0.95, min(0.95, (hi + lo) * attack * gain))
            frames.extend(struct.pack("<h", int(val * 32767)))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def play_key_sound(is_func: bool = False) -> None:
    global _CLICK_WAV_MAIN, _CLICK_WAV_MOD
    if winsound is None:
        return
    try:
        if _CLICK_WAV_MAIN is None:
            _CLICK_WAV_MAIN = _synth_thock_wav(440.0, 2250.0, 26, 0.22)
            _CLICK_WAV_MOD = _synth_thock_wav(320.0, 1650.0, 32, 0.25)
        wav = _CLICK_WAV_MOD if is_func else _CLICK_WAV_MAIN
        winsound.PlaySound(wav, winsound.SND_MEMORY | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except Exception:
        pass


# ── Win32 底层输入注入与无焦点拦截 ─────────────────────────────────────────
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

MOD_VKS = {
    "ctrl": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
}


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
    flags = 0
    if vk in EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    if key_up:
        flags |= KEYEVENTF_KEYUP
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return inp


def send_vk_combo(vk: int, mod_names: List[str]) -> None:
    seq: List[INPUT] = []
    mod_vks = [MOD_VKS[m] for m in mod_names if m in MOD_VKS]
    for mv in mod_vks:
        seq.append(_vk_input(mv, False))
    seq.append(_vk_input(vk, False))
    seq.append(_vk_input(vk, True))
    for mv in reversed(mod_vks):
        seq.append(_vk_input(mv, True))
    _send_inputs(seq)


def send_vk_tap(vk: int) -> None:
    _send_inputs([_vk_input(vk, False), _vk_input(vk, True)])


def apply_no_activate_style(widget: QWidget) -> None:
    try:
        hwnd = int(widget.winId())
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    except Exception:
        pass


def handle_no_activate_native(event_type, message) -> Tuple[bool, int]:
    try:
        if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = MSG.from_address(int(message))
            if msg.message == WM_MOUSEACTIVATE:
                return True, MA_NOACTIVATE
    except Exception:
        pass
    return False, 0


# ── 静默隐藏微软原生语音听写悬浮白框（TextInputHost.exe） ───────────────────
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_LWA_ALPHA = 0x00000002
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_kernel32 = ctypes.windll.kernel32
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_psapi = ctypes.windll.psapi


def _get_proc_exe_name(pid: int) -> str:
    h = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        sz = wintypes.DWORD(260)
        if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
            return Path(buf.value).name.lower()
    except Exception:
        pass
    finally:
        _kernel32.CloseHandle(h)
    return ""


def suppress_ms_dictation_popup() -> int:
    """将微软原生 Win+H 弹出的白色语音听写浮窗设为完全透明且鼠标穿透，保持后台静默识别。"""
    hidden_count = 0
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, lparam):
        nonlocal hidden_count
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            exe = _get_proc_exe_name(pid.value)
            if exe not in ("textinputhost.exe", "windowsinternal.composableshell.experiences.textinput.inputapp.exe"):
                return True
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            # 微软语音听写小条通常在 140~520 x 40~220 范围内
            if 120 <= w <= 560 and 36 <= h <= 260:
                ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | _WS_EX_LAYERED | _WS_EX_TRANSPARENT)
                user32.SetLayeredWindowAttributes(hwnd, 0, 0, _LWA_ALPHA)
                hidden_count += 1
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return hidden_count


# ── 与 AGY 启动台 100% 一致的凹耳灵动岛几何路径 ───────────────────────────────
def build_side_island_paths(
    rect: QRectF,
    side: str = "right",
    radius: float = SIDE_CORNER_R,
    ear_r: float = SIDE_EAR_R,
) -> Tuple[QPainterPath, QPainterPath]:
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    r = min(radius, max(4.0, w * 0.45), max(4.0, h * 0.36))
    er = max(0.0, min(ear_r, w - r - 2.0, h * 0.25))
    c_ear = er * 0.55
    c_r = r * 0.55

    stroke = QPainterPath()
    if side == "left":
        edge_x = x
        rx = x + w
        stroke.moveTo(edge_x, y - er)
        if er > 0.5:
            stroke.cubicTo(edge_x, y - er + c_ear, edge_x + er - c_ear, y, edge_x + er, y)
        stroke.lineTo(rx - r, y)
        stroke.cubicTo(rx - r + c_r, y, rx, y + r - c_r, rx, y + r)
        stroke.lineTo(rx, y + h - r)
        stroke.cubicTo(rx, y + h - r + c_r, rx - r + c_r, y + h, rx - r, y + h)
        if er > 0.5:
            stroke.lineTo(edge_x + er, y + h)
            stroke.cubicTo(edge_x + er - c_ear, y + h, edge_x, y + h + er - c_ear, edge_x, y + h + er)
        else:
            stroke.lineTo(edge_x, y + h)
        fill = QPainterPath(stroke)
        fill.lineTo(edge_x, y - er)
        fill.closeSubpath()
        return fill, stroke

    edge_x = x + w
    stroke.moveTo(edge_x, y - er)
    if er > 0.5:
        stroke.cubicTo(edge_x, y - er + c_ear, edge_x - er + c_ear, y, edge_x - er, y)
    stroke.lineTo(x + r, y)
    stroke.cubicTo(x + r - c_r, y, x, y + r - c_r, x, y + r)
    stroke.lineTo(x, y + h - r)
    stroke.cubicTo(x, y + h - r + c_r, x + r - c_r, y + h, x + r, y + h)
    if er > 0.5:
        stroke.lineTo(edge_x - er, y + h)
        stroke.cubicTo(edge_x - er + c_ear, y + h, edge_x, y + h + er - c_ear, edge_x, y + h + er)
    else:
        stroke.lineTo(edge_x, y + h)
    fill = QPainterPath(stroke)
    fill.lineTo(edge_x, y - er)
    fill.closeSubpath()
    return fill, stroke


def build_top_island_paths(
    rect: QRectF,
    radius: float = TOP_CORNER_R,
    ear_r: float = TOP_EAR_R,
) -> Tuple[QPainterPath, QPainterPath]:
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    r = min(radius, max(4.0, h * 0.45), max(4.0, w * 0.35))
    er = max(0.0, min(ear_r, h - r - 1.5, w * 0.25))
    c_ear = er * 0.55
    c_r = r * 0.55

    edge_y = y
    by = y + h
    stroke = QPainterPath()
    stroke.moveTo(x - er, edge_y)
    if er > 0.5:
        stroke.cubicTo(x - er + c_ear, edge_y, x, edge_y + er - c_ear, x, edge_y + er)
    stroke.lineTo(x, by - r)
    stroke.cubicTo(x, by - r + c_r, x + r - c_r, by, x + r, by)
    stroke.lineTo(x + w - r, by)
    stroke.cubicTo(x + w - r + c_r, by, x + w, by - r + c_r, x + w, by - r)
    if er > 0.5:
        stroke.lineTo(x + w, edge_y + er)
        stroke.cubicTo(x + w, edge_y + er - c_ear, x + w + er - c_ear, edge_y, x + w + er, edge_y)
    else:
        stroke.lineTo(x + w, edge_y)
    fill = QPainterPath(stroke)
    fill.lineTo(x - er, edge_y)
    fill.closeSubpath()
    return fill, stroke


# ── 与 AGY 启动台顶部灵动岛 100% 一致的素玄色板（图标色相收束优化） ───────────
THEME_TOKENS = {
    "night": {
        "bg_top": "#11151B",
        "bg_bot": "#11151B",
        "border": "#D8BA77",
        "border_hi": "#F2DAA0",
        "border_alpha": 130,
        "icon": "#C4AE80",
        "icon_brand": "#E4C784",
        "icon_hover": "#F5DFA6",
        "hover_pill": (216, 186, 119, 36),
        "press_pill": (216, 186, 119, 64),
        "shadow": (0, 0, 0, 140),
        # 软键盘国潮底图护眼墨纱与哑光玄石键帽
        "kb_veil": (13, 15, 21, 158),
        "key_fill": (22, 25, 34, 206),
        "key_hover": (34, 38, 50, 224),
        "key_press": (16, 18, 26, 238),
        "key_rim": (214, 184, 118, 62),
        "key_rim_hi": (244, 217, 150, 175),
        "mod_fill": (15, 17, 24, 214),
        "mod_hover": (26, 29, 40, 228),
        "mod_rim": (214, 184, 118, 46),
        "key_fg": "#F2EAD9",
        "key_sub": "#A89B82",
        "mod_fg": "#D8BF88",
        # 高定灯带式组合键反馈（流金待命 / 朱砂鎏金锁定）
        "latch_mist": (224, 188, 108, 34),
        "latch_rim": (236, 204, 126, 220),
        "latch_bar": "#F0CF82",
        "lock_mist": (217, 91, 78, 40),
        "lock_rim": (234, 114, 96, 235),
        "lock_bar": "#E86656",
        "impact_glow": (246, 216, 138, 130),
        "impact_ring": (246, 216, 138, 210),
        "accent": "#F0CF82",
        "seal": "#E86656",
    },
    "day": {
        "bg_top": "#FDF7EF",
        "bg_bot": "#FDF7EF",
        "border": "#B58F44",
        "border_hi": "#9E782E",
        "border_alpha": 155,
        "icon": "#5D4C35",
        "icon_brand": "#A67E33",
        "icon_hover": "#966D24",
        "hover_pill": (181, 143, 68, 30),
        "press_pill": (181, 143, 68, 56),
        "shadow": (122, 106, 78, 61),
        # 软键盘国潮底图素宣轻纱与哑光宣纸键帽
        "kb_veil": (250, 245, 235, 148),
        "key_fill": (255, 252, 246, 214),
        "key_hover": (255, 249, 236, 236),
        "key_press": (240, 231, 213, 242),
        "key_rim": (176, 142, 74, 88),
        "key_rim_hi": (166, 124, 43, 195),
        "mod_fill": (243, 235, 220, 216),
        "mod_hover": (236, 226, 206, 234),
        "mod_rim": (176, 142, 74, 72),
        "key_fg": "#2C2318",
        "key_sub": "#8B7B62",
        "mod_fg": "#6A5021",
        "latch_mist": (184, 138, 46, 32),
        "latch_rim": (176, 130, 38, 225),
        "latch_bar": "#B58524",
        "lock_mist": (186, 58, 46, 34),
        "lock_rim": (186, 58, 46, 230),
        "lock_bar": "#C23D30",
        "impact_glow": (196, 148, 52, 110),
        "impact_ring": (176, 130, 38, 195),
        "accent": "#9E701C",
        "seal": "#C23D30",
    },
}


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


def read_hub_theme_and_mode() -> Tuple[str, str]:
    mode = "night"
    try:
        if HUB_CFG.exists():
            d = json.loads(HUB_CFG.read_text(encoding="utf-8"))
            mode = str(d.get("appearance_mode", "night"))
            if mode in ("day", "night"):
                return mode, mode
    except Exception:
        pass
    if mode == "follow":
        return read_windows_system_theme(), "follow"
    return "night", mode


def load_bar_state() -> Dict:
    st = {
        "x": None,
        "y": None,
        "dock_edge": None,
        "zh_mode": True,
        "zh_punct": True,
        "kb_sound": True,
    }
    try:
        if BAR_CFG.exists():
            d = json.loads(BAR_CFG.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                st.update(d)
    except Exception:
        pass
    if st.get("dock_edge") == "bottom":
        st["dock_edge"] = None
    return st


def save_bar_state(st: Dict) -> None:
    try:
        BAR_CFG.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


# ── 游戏级打击感哑光键帽（顿帧 Hitstop + 瞬态冲击波纹 + OutBack 回弹 + 高定底灯带） ──
class TactileKeyCap(QWidget):
    def __init__(
        self,
        main_lbl: str,
        sub_lbl: str = "",
        vk: int = 0,
        mod_key: str = "",
        is_func: bool = False,
        is_enter: bool = False,
        on_trigger: Optional[Callable[["TactileKeyCap"], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.main_lbl = main_lbl
        self.sub_lbl = sub_lbl
        self.vk = vk
        self.mod_key = mod_key
        self.is_func = is_func
        self.is_enter = is_enter
        self._on_trigger = on_trigger
        self._dn = "night"
        self._hovered = False
        self._pressed = False
        self._shift_preview = False
        self._mod_state = 0  # 0=off, 1=latched, 2=locked

        # 游戏打击感状态（顿帧 + 弹簧回弹 + 冲击涟漪）
        self._scale = 1.0
        self._dy = 0.0
        self._impact_t = 1.0  # 0.0=刚触发爆发, 1.0=已归于平静
        self._hitstop_timer = QTimer(self)
        self._hitstop_timer.setSingleShot(True)
        self._hitstop_timer.setInterval(32)  # 32ms 物理顿帧
        self._hitstop_timer.timeout.connect(self._start_rebound)

        self._rebound_anim = QVariantAnimation(self)
        self._rebound_anim.setDuration(155)
        self._rebound_anim.setEasingCurve(QEasingCurve.Type.OutBack)
        self._rebound_anim.valueChanged.connect(self._on_rebound_step)
        self._rebound_anim.finished.connect(self._on_rebound_done)

        self.setFixedHeight(40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_theme(self, dn: str) -> None:
        self._dn = dn
        self.update()

    def set_shift_preview(self, active: bool) -> None:
        if self._shift_preview != active:
            self._shift_preview = active
            self.update()

    def set_mod_state(self, state: int) -> None:
        if self._mod_state != state:
            self._mod_state = state
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        if self._pressed:
            self._pressed = False
            self._start_rebound()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._hitstop_timer.stop()
            self._rebound_anim.stop()
            self._pressed = True
            self._scale = 0.935
            self._dy = 1.8
            self._impact_t = 0.0
            self.update()
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            was_pressed = self._pressed
            self._pressed = False
            if was_pressed and self.rect().contains(event.position().toPoint()):
                # 触发按键 + 32ms 物理顿帧（停留在最深压感帧一瞬间再弹性回弹）
                self._impact_t = 0.0
                self.update()
                if self._on_trigger:
                    self._on_trigger(self)
                self._hitstop_timer.start()
            else:
                self._start_rebound()
            event.accept()

    def _start_rebound(self) -> None:
        self._rebound_anim.stop()
        self._rebound_anim.setStartValue(0.0)
        self._rebound_anim.setEndValue(1.0)
        self._rebound_anim.start()

    def _on_rebound_step(self, val) -> None:
        t = float(val)  # OutBack 会略微过冲到 ~1.08 再回落到 1.0
        self._scale = 0.935 + 0.065 * t
        self._dy = max(0.0, 1.8 * (1.0 - min(1.0, t)))
        self._impact_t = max(0.0, min(1.0, t))
        self.update()

    def _on_rebound_done(self) -> None:
        self._scale = 1.0
        self._dy = 0.0
        self._impact_t = 1.0
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        tk = THEME_TOKENS[self._dn]

        w, h = float(self.width()), float(self.height())
        cx, cy = w / 2.0, h / 2.0

        # 应用物理缩放与压下位移（以键帽中心为锚点，弹性回弹极丝滑）
        if abs(self._scale - 1.0) > 0.001 or self._dy > 0.01:
            p.translate(cx, cy + self._dy)
            p.scale(self._scale, self._scale)
            p.translate(-cx, -cy)

        rect = QRectF(0.75, 0.75, w - 1.5, h - 1.5)
        r = 7.0

        # 1. 哑光半透玄石/宣纸主体（透出底层国潮云纹，彻底告别硬塑料块）
        if self._pressed:
            bg = QColor(*tk["key_press"])
        elif self._hovered:
            bg = QColor(*(tk["mod_hover"] if self.is_func else tk["key_hover"]))
        else:
            bg = QColor(*(tk["mod_fill"] if self.is_func else tk["key_fill"]))

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(rect, r, r)

        # 2. 组合键轻薄雾光叠层（克制透明，不糊成一团土块）
        if self._mod_state == 1:
            p.setBrush(QColor(*tk["latch_mist"]))
            p.drawRoundedRect(rect, r, r)
        elif self._mod_state == 2:
            p.setBrush(QColor(*tk["lock_mist"]))
            p.drawRoundedRect(rect, r, r)

        # 3. 瞬态冲击金光与扩张波纹（Hitstop + Impact Flash & Ripple）
        if self._impact_t < 0.99:
            fade = max(0.0, 1.0 - self._impact_t)
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(rect, r, r)
            p.setClipPath(clip)

            # 中心瞬态流金爆发光晕
            glow_r = max(w, h) * (0.35 + 0.55 * self._impact_t)
            rg = QRadialGradient(QPointF(cx, cy), glow_r)
            gc = QColor(*tk["impact_glow"])
            gc.setAlpha(int(gc.alpha() * (fade ** 1.35)))
            rg.setColorAt(0.0, gc)
            rg.setColorAt(1.0, QColor(gc.red(), gc.green(), gc.blue(), 0))
            p.setBrush(rg)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(cx, cy), glow_r, glow_r)

            # 极细冲击涟漪环
            ring_r = 6.0 + max(w, h) * 0.52 * self._impact_t
            rc = QColor(*tk["impact_ring"])
            rc.setAlpha(int(rc.alpha() * fade))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(rc, 1.15))
            p.drawEllipse(QPointF(cx, cy), ring_r, ring_r)
            p.restore()

        # 4. 极细流金/玄玉收边（金属切角质感）
        if self._mod_state == 2:
            rim = QColor(*tk["lock_rim"])
            rim_w = 1.25
        elif self._mod_state == 1:
            rim = QColor(*tk["latch_rim"])
            rim_w = 1.2
        elif self._hovered or self._pressed or self.is_enter:
            rim = QColor(*tk["key_rim_hi"])
            rim_w = 1.05
        else:
            rim = QColor(*(tk["mod_rim"] if self.is_func else tk["key_rim"]))
            rim_w = 0.85

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(rim, rim_w))
        p.drawRoundedRect(rect, r, r)

        # 5. 顶缘极细微光丝线（增强哑光石材微棱感）
        if not self._pressed:
            sheen = QColor(255, 255, 255, 22 if self._dn == "night" else 135)
            p.setPen(QPen(sheen, 0.8))
            p.drawLine(QPointF(rect.left() + r, rect.top() + 0.9), QPointF(rect.right() - r, rect.top() + 0.9))

        # 6. 高定客制化底灯带（Underglow Indicator Bar，替代丑陋圆点与土色块）
        if self._mod_state > 0:
            bar_w = min(w - 14.0, 26.0 if self._mod_state == 2 else 16.0)
            bar_h = 2.4 if self._mod_state == 2 else 2.0
            bar_c = QColor(tk["lock_bar"] if self._mod_state == 2 else tk["latch_bar"])
            bar_rect = QRectF(cx - bar_w / 2.0, rect.bottom() - bar_h - 3.0, bar_w, bar_h)
            # 微薄灯晕
            halo = QColor(bar_c)
            halo.setAlpha(75)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawRoundedRect(bar_rect.adjusted(-2.5, -1.2, 2.5, 1.2), 2.0, 2.0)
            # 实心细灯带
            p.setBrush(bar_c)
            p.drawRoundedRect(bar_rect, 1.2, 1.2)

        # 7. 高对比丝印字符
        if self._mod_state == 2:
            fg_main = QColor(tk["lock_bar"])
        elif self._mod_state == 1 or self.is_enter:
            fg_main = QColor(tk["accent"])
        else:
            fg_main = QColor(tk["mod_fg"] if self.is_func else tk["key_fg"])
        fg_sub = QColor(tk["key_sub"])

        text_rect = rect.adjusted(0, 0, 0, -2.5 if self._mod_state > 0 else 0)
        if self.sub_lbl:
            f_sub = QFont("Microsoft YaHei UI", 8)
            f_main = QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold)
            if self._shift_preview:
                p.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.DemiBold))
                p.setPen(QColor(tk["accent"]))
                p.drawText(text_rect.adjusted(5, 2, -4, -14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, self.sub_lbl)
                p.setFont(f_sub)
                p.setPen(fg_sub)
                p.drawText(text_rect.adjusted(4, 13, -5, -2), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, self.main_lbl)
            else:
                p.setFont(f_sub)
                p.setPen(fg_sub)
                p.drawText(text_rect.adjusted(5, 2, -4, -14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, self.sub_lbl)
                p.setFont(f_main)
                p.setPen(fg_main)
                p.drawText(text_rect.adjusted(4, 11, -4, -3), Qt.AlignmentFlag.AlignCenter, self.main_lbl)
        else:
            lbl = self.main_lbl
            if len(lbl) == 1 and lbl.isalpha():
                lbl = lbl.upper() if self._shift_preview else lbl.lower()
            pt = 11 if len(lbl) == 1 else (9 if len(lbl) <= 4 else 8)
            f = QFont("Microsoft YaHei UI", pt, QFont.Weight.DemiBold if (len(lbl) <= 2 or self.is_enter) else QFont.Weight.Medium)
            p.setFont(f)
            p.setPen(fg_main)
            p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, lbl)


# ── 65% 无铬极简国潮全键盘窗口（零顶栏废话、零叉号、国潮云纹底图缓存、按需懒加载） ──
class XuanjinSoftKeyboard(QWidget):
    def __init__(
        self,
        dn: str = "night",
        sound_getter: Optional[Callable[[], bool]] = None,
        on_toggle_sound: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(None)
        self._dn = dn
        self._sound_getter = sound_getter or (lambda: True)
        self._on_toggle_sound = on_toggle_sound
        self._drag_pos: Optional[QPoint] = None
        self._bg_cache: Dict[tuple, QPixmap] = {}

        self._mod_states: Dict[str, int] = {"ctrl": 0, "shift": 0, "alt": 0, "win": 0}
        self._mod_last_click: Dict[str, float] = {}
        self._caps_on = bool(user32.GetKeyState(0x14) & 1)
        self._keys: List[TactileKeyCap] = []
        self._mod_widgets: Dict[str, List[TactileKeyCap]] = {
            "ctrl": [], "shift": [], "alt": [], "win": [], "caps": []
        }

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # 去掉顶栏后更紧凑纯粹：716 x 240
        self.setFixedSize(716, 240)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(0)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(4)
        for c in range(64):
            grid.setColumnStretch(c, 1)

        rows = [
            [
                ("Esc", "", 0x1B, 4, "", True, False),
                ("1", "!", 0x31, 4, "", False, False),
                ("2", "@", 0x32, 4, "", False, False),
                ("3", "#", 0x33, 4, "", False, False),
                ("4", "$", 0x34, 4, "", False, False),
                ("5", "%", 0x35, 4, "", False, False),
                ("6", "^", 0x36, 4, "", False, False),
                ("7", "&", 0x37, 4, "", False, False),
                ("8", "*", 0x38, 4, "", False, False),
                ("9", "(", 0x39, 4, "", False, False),
                ("0", ")", 0x30, 4, "", False, False),
                ("-", "_", 0xBD, 4, "", False, False),
                ("=", "+", 0xBB, 4, "", False, False),
                ("⌫", "", 0x08, 8, "", True, False),
                ("Del", "", 0x2E, 4, "", True, False),
            ],
            [
                ("Tab", "", 0x09, 6, "", True, False),
                ("Q", "", 0x51, 4, "", False, False),
                ("W", "", 0x57, 4, "", False, False),
                ("E", "", 0x45, 4, "", False, False),
                ("R", "", 0x52, 4, "", False, False),
                ("T", "", 0x54, 4, "", False, False),
                ("Y", "", 0x59, 4, "", False, False),
                ("U", "", 0x55, 4, "", False, False),
                ("I", "", 0x49, 4, "", False, False),
                ("O", "", 0x4F, 4, "", False, False),
                ("P", "", 0x50, 4, "", False, False),
                ("[", "{", 0xDB, 4, "", False, False),
                ("]", "}", 0xDD, 4, "", False, False),
                ("\\", "|", 0xDC, 6, "", False, False),
                ("Home", "", 0x24, 4, "", True, False),
            ],
            [
                ("Caps", "", 0x14, 7, "caps", True, False),
                ("A", "", 0x41, 4, "", False, False),
                ("S", "", 0x53, 4, "", False, False),
                ("D", "", 0x44, 4, "", False, False),
                ("F", "", 0x46, 4, "", False, False),
                ("G", "", 0x47, 4, "", False, False),
                ("H", "", 0x48, 4, "", False, False),
                ("J", "", 0x4A, 4, "", False, False),
                ("K", "", 0x4B, 4, "", False, False),
                ("L", "", 0x4C, 4, "", False, False),
                (";", ":", 0xBA, 4, "", False, False),
                ("'", '"', 0xDE, 4, "", False, False),
                ("Enter", "", 0x0D, 9, "", True, True),
                ("End", "", 0x23, 4, "", True, False),
            ],
            [
                ("Shift", "", 0x10, 9, "shift", True, False),
                ("Z", "", 0x5A, 4, "", False, False),
                ("X", "", 0x58, 4, "", False, False),
                ("C", "", 0x43, 4, "", False, False),
                ("V", "", 0x56, 4, "", False, False),
                ("B", "", 0x42, 4, "", False, False),
                ("N", "", 0x4E, 4, "", False, False),
                ("M", "", 0x4D, 4, "", False, False),
                (",", "<", 0xBC, 4, "", False, False),
                (".", ">", 0xBE, 4, "", False, False),
                ("/", "?", 0xBF, 4, "", False, False),
                ("Shift", "", 0x10, 7, "shift", True, False),
                ("↑", "", 0x26, 4, "", True, False),
                ("PgUp", "", 0x21, 4, "", True, False),
            ],
            [
                ("Ctrl", "", 0x11, 5, "ctrl", True, False),
                ("Win", "", 0x5B, 5, "win", True, False),
                ("Alt", "", 0x12, 5, "alt", True, False),
                ("空格", "", 0x20, 25, "", False, False),
                ("Alt", "", 0x12, 4, "alt", True, False),
                ("`", "~", 0xC0, 4, "", False, False),
                ("Ctrl", "", 0x11, 4, "ctrl", True, False),
                ("←", "", 0x25, 4, "", True, False),
                ("↓", "", 0x28, 4, "", True, False),
                ("→", "", 0x27, 4, "", True, False),
            ],
        ]

        for r_idx, row in enumerate(rows):
            col = 0
            for main_lbl, sub_lbl, vk, span, mod_key, is_func, is_enter in row:
                cap = TactileKeyCap(
                    main_lbl=main_lbl,
                    sub_lbl=sub_lbl,
                    vk=vk,
                    mod_key=mod_key,
                    is_func=is_func,
                    is_enter=is_enter,
                    on_trigger=self._on_key_trigger,
                    parent=self,
                )
                grid.addWidget(cap, r_idx, col, 1, span)
                self._keys.append(cap)
                if mod_key in self._mod_widgets:
                    self._mod_widgets[mod_key].append(cap)
                col += span

        root.addLayout(grid)
        self.apply_theme(dn)
        self._sync_modifier_visuals()

    def nativeEvent(self, eventType, message):
        handled, res = handle_no_activate_native(eventType, message)
        if handled:
            return True, res
        return super().nativeEvent(eventType, message)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(self)
        self._caps_on = bool(user32.GetKeyState(0x14) & 1)
        self._sync_modifier_visuals()

    def apply_theme(self, dn: str) -> None:
        self._dn = dn
        for k in self._keys:
            k.set_theme(dn)
        self.update()

    def _get_guochao_bg_pixmap(self) -> Optional[QPixmap]:
        dpr = float(self.devicePixelRatioF())
        bw = max(100, int(round((self.width() - 8) * dpr)))
        bh = max(60, int(round((self.height() - 8) * dpr)))
        key = (self._dn, bw, bh)
        cached = self._bg_cache.get(key)
        if cached is not None:
            return cached
        src_path = BG_DAY_PATH if self._dn == "day" else BG_NIGHT_PATH
        if not src_path.exists():
            return None
        raw = QPixmap(str(src_path))
        if raw.isNull():
            return None
        scaled = raw.scaled(
            bw,
            bh,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        cx = max(0, (scaled.width() - bw) // 2)
        cy = max(0, (scaled.height() - bh) // 2)
        cropped = scaled.copy(cx, cy, bw, bh)
        cropped.setDevicePixelRatio(dpr)
        self._bg_cache[key] = cropped
        return cropped

    def _on_key_trigger(self, cap: TactileKeyCap) -> None:
        if self._sound_getter():
            play_key_sound(cap.is_func)

        mk = cap.mod_key
        if mk == "caps":
            send_vk_tap(0x14)
            self._caps_on = not self._caps_on
            self._sync_modifier_visuals()
            return

        if mk in self._mod_states:
            now = time.monotonic()
            cur = self._mod_states[mk]
            last = self._mod_last_click.get(mk, 0.0)
            self._mod_last_click[mk] = now
            if cur == 0:
                self._mod_states[mk] = 1
            elif cur == 1 and (now - last) < 0.42:
                self._mod_states[mk] = 2
            else:
                self._mod_states[mk] = 0
            self._sync_modifier_visuals()
            return

        active_mods = [m for m, st in self._mod_states.items() if st > 0]
        send_vk_combo(cap.vk, active_mods)

        changed = False
        for m in list(self._mod_states.keys()):
            if self._mod_states[m] == 1:
                self._mod_states[m] = 0
                changed = True
        if changed:
            self._sync_modifier_visuals()

    def _sync_modifier_visuals(self) -> None:
        for mk, st in self._mod_states.items():
            for w in self._mod_widgets[mk]:
                w.set_mod_state(st)
        for w in self._mod_widgets["caps"]:
            w.set_mod_state(2 if self._caps_on else 0)

        for k in self._keys:
            if k.sub_lbl:
                k.set_shift_preview(self._mod_states["shift"] > 0)
            elif len(k.main_lbl) == 1 and k.main_lbl.isalpha():
                k.set_shift_preview((self._mod_states["shift"] > 0) ^ self._caps_on)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        tk = THEME_TOKENS[self._dn]
        rect = QRectF(4.0, 4.0, self.width() - 8.0, self.height() - 8.0)

        # 1. 克制底部投影
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(*tk["shadow"]))
        p.drawRoundedRect(rect.translated(0.0, 2.5), 14.0, 14.0)

        # 2. 国潮云纹贴图底板（高 DPI 预缓存，透出精致流金云韵）
        clip = QPainterPath()
        clip.addRoundedRect(rect, 13.0, 13.0)
        p.save()
        p.setClipPath(clip)
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, QColor(tk["bg_top"]))
        grad.setColorAt(1.0, QColor(tk["bg_bot"]))
        p.fillPath(clip, grad)

        bg_pix = self._get_guochao_bg_pixmap()
        if bg_pix is not None:
            p.drawPixmap(rect.topLeft(), bg_pix)
            # 轻薄护眼宣纱/墨纱，让云纹既华美又不抢字
            p.fillPath(clip, QColor(*tk["kb_veil"]))
        p.restore()

        # 3. 1px 流金单层外框收边
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(tk["border"]), 1.05))
        p.drawRoundedRect(rect, 13.0, 13.0)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # 按住键盘外缘或键隙空白即可平滑拖动，右键可快速开关音效/隐藏
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton:
            menu = QMenu(self)
            tk = THEME_TOKENS[self._dn]
            menu.setStyleSheet(
                f"QMenu {{ background: {tk['bg_top']}; color: {tk['key_fg']}; border: 1px solid {tk['border']}; "
                f"border-radius: 8px; padding: 4px; font-family: 'Microsoft YaHei UI'; font-size: 12px; }}"
                f"QMenu::item {{ padding: 6px 16px; border-radius: 5px; }}"
                f"QMenu::item:selected {{ background: {tk['bg_bot']}; color: {tk['accent']}; }}"
            )
            snd_on = self._sound_getter()
            act_snd = QAction("关闭按键音效" if snd_on else "开启按键音效", menu)
            if self._on_toggle_sound:
                act_snd.triggered.connect(self._on_toggle_sound)
            menu.addAction(act_snd)

            act_hide = QAction("收起软键盘", menu)
            act_hide.triggered.connect(self.hide)
            menu.addAction(act_hide)
            menu.exec(event.globalPosition().toPoint())
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            tgt = event.globalPosition().toPoint() - self._drag_pos
            scr = QApplication.screenAt(event.globalPosition().toPoint()) or QApplication.primaryScreen()
            if scr:
                av = scr.availableGeometry()
                nx = max(av.left(), min(tgt.x(), av.right() - self.width()))
                ny = max(av.top(), min(tgt.y(), av.bottom() - self.height() - 4))
                self.move(nx, ny)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_pos = None


class _SvgMiniWidget(QWidget):
    def __init__(self, svg_name: str, size: int = 18, parent: Optional[QWidget] = None, icon_draw_size: Optional[float] = None) -> None:
        super().__init__(parent)
        self._svg_name = svg_name
        self._color = "#E6CD96"
        self._icon_draw_size = float(icon_draw_size) if icon_draw_size is not None else None
        self._mcp_connected = False
        self._mcp_dn = "night"
        self._mcp_tick = 0
        self.setFixedSize(size, size)

    def set_color(self, color: str) -> None:
        self._color = color
        self.update()

    def set_mcp_state(self, connected: bool, dn: str, tick: int = 0) -> None:
        self._mcp_connected = bool(connected)
        self._mcp_dn = dn
        self._mcp_tick = int(tick)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        draw_s = self._icon_draw_size if self._icon_draw_size is not None else (self.width() - 1.0)
        if self._mcp_connected:
            draw_mcp_connected_aura(p, cx, cy, draw_s, self._mcp_dn, self._mcp_tick)
        rect = QRectF(cx - draw_s / 2.0, cy - draw_s / 2.0, draw_s, draw_s)
        draw_rime_svg(p, self._svg_name, rect, self._color)
        if self._mcp_connected:
            draw_mcp_connected_badge(p, cx, cy, draw_s, self._mcp_dn, self._mcp_tick)


def draw_mcp_connected_aura(
    p: QPainter,
    cx: float,
    cy: float,
    icon_size: float,
    dn: str,
    tick: int,
) -> None:
    """素玄·玉金 MCP 连接态动态光效：呼吸径向玉晕 + 双弧流星轨（含前端流光星点，约 3.4 秒/圈）。"""
    is_day = (dn == "day")
    jade = QColor("#2A846B" if is_day else "#5CC4A6")
    jade_hi = QColor("#4AB596" if is_day else "#A8F3DA")
    gold = QColor("#B58932" if is_day else "#F2DAA0")
    gold_hi = QColor("#D4A84A" if is_day else "#FFF0C2")
    # 约 2.2 秒完整呼吸周期（45ms/帧）
    breath = 0.5 + 0.5 * math.sin(tick * 0.13)

    p.save()
    # 1. 明显呼吸的玉金径向微光（无硬边、无水波纹）
    halo_r = icon_size * (0.76 + 0.08 * breath)
    grad = QRadialGradient(cx, cy, halo_r)
    c0 = QColor(jade)
    c0.setAlpha(int((42 if is_day else 52) + (56 if is_day else 74) * breath))
    c1 = QColor(gold)
    c1.setAlpha(int((20 if is_day else 24) + (28 if is_day else 36) * breath))
    c2 = QColor(jade)
    c2.setAlpha(0)
    grad.setColorAt(0.0, c0)
    grad.setColorAt(0.55, c1)
    grad.setColorAt(1.0, c2)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawEllipse(QPointF(cx, cy), halo_r, halo_r)

    # 2. 双弧流光星轨（约 3.4 秒/圈，尾段渐淡 + 前端亮星点，小尺寸下一眼可见动态流动）
    arc_r = icon_size * 0.60
    arc_rect = QRectF(cx - arc_r, cy - arc_r, arc_r * 2.0, arc_r * 2.0)
    base_deg = (tick * 4.8) % 360.0

    p.setBrush(Qt.BrushStyle.NoBrush)
    # 翠玉主弧：渐隐拖尾 + 亮前段
    jade_tail = QColor(jade)
    jade_tail.setAlpha(int(68 if is_day else 78))
    p.setPen(QPen(jade_tail, 0.85, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawArc(arc_rect, int((base_deg - 46.0) * 16), int(62 * 16))

    jade_head = QColor(jade)
    jade_head.setAlpha(int((195 if is_day else 210) + 35 * breath))
    p.setPen(QPen(jade_head, 1.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawArc(arc_rect, int(base_deg * 16), int(56 * 16))

    # 鎏金副弧（对称 180°）：渐隐拖尾 + 亮前段
    g_deg = (base_deg + 180.0) % 360.0
    gold_tail = QColor(gold)
    gold_tail.setAlpha(int(68 if is_day else 70))
    p.setPen(QPen(gold_tail, 0.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawArc(arc_rect, int((g_deg - 40.0) * 16), int(54 * 16))

    gold_head = QColor(gold)
    gold_head.setAlpha(int((185 if is_day else 198) + 35 * breath))
    p.setPen(QPen(gold_head, 1.15, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawArc(arc_rect, int(g_deg * 16), int(48 * 16))

    # 3. 弧头流光星点（Qt 角度 0° 在右侧，逆时针为正，y 轴向下取负）
    j_rad = math.radians(base_deg + 56.0)
    jx = cx + arc_r * math.cos(j_rad)
    jy = cy - arc_r * math.sin(j_rad)
    p.setPen(Qt.PenStyle.NoPen)
    j_glow = QColor(jade_hi)
    j_glow.setAlpha(135 if is_day else 155)
    p.setBrush(j_glow)
    p.drawEllipse(QPointF(jx, jy), 2.35, 2.35)
    p.setBrush(jade_hi)
    p.drawEllipse(QPointF(jx, jy), 1.15, 1.15)

    g_rad = math.radians(g_deg + 48.0)
    gx = cx + arc_r * math.cos(g_rad)
    gy = cy - arc_r * math.sin(g_rad)
    g_glow = QColor(gold_hi)
    g_glow.setAlpha(125 if is_day else 148)
    p.setBrush(g_glow)
    p.drawEllipse(QPointF(gx, gy), 2.0, 2.0)
    p.setBrush(gold_hi)
    p.drawEllipse(QPointF(gx, gy), 0.95, 0.95)
    p.restore()


def draw_mcp_connected_badge(
    p: QPainter,
    cx: float,
    cy: float,
    icon_size: float,
    dn: str,
    tick: int,
) -> None:
    """素玄·翠玉 MCP 在线微珠：余光一眼识别已连接并随心跳呼吸。"""
    is_day = (dn == "day")
    jade = QColor("#2A846B" if is_day else "#5CC4A6")
    jade_hi = QColor("#8BE2C8" if is_day else "#BAFAE4")
    breath = 0.5 + 0.5 * math.sin(tick * 0.145)
    dx = cx + icon_size * 0.44
    dy = cy - icon_size * 0.40

    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    outer = QColor(jade)
    outer.setAlpha(int((42 if is_day else 52) + 88 * breath))
    p.setBrush(outer)
    p.drawEllipse(QPointF(dx, dy), 2.6 + 1.65 * breath, 2.6 + 1.65 * breath)

    # 微小深/浅描边衬托主珠，确保在任何图标笔触或底色上都锐利清楚
    ring_c = QColor("#FDF7EF" if is_day else "#11151B")
    ring_c.setAlpha(215)
    p.setBrush(ring_c)
    p.drawEllipse(QPointF(dx, dy), 2.15, 2.15)

    p.setBrush(jade)
    p.drawEllipse(QPointF(dx, dy), 1.55, 1.55)

    p.setBrush(jade_hi)
    p.drawEllipse(QPointF(dx - 0.35, dy - 0.35), 0.55, 0.55)
    p.restore()


def _draw_micro_glow_pill(
    p: QPainter,
    rect: QRectF,
    radius: float,
    dn: str,
    active: bool,
    hovered: bool,
    pressed: bool = False,
    pulse: float = 0.0,
    hover_progress: float = 0.0,
) -> None:
    """无框纯柔光开关光效（日/夜双态独立精调）：零边框、零底块，仅以放大后的自然消散径向微光表达悬停与激活态。"""
    is_day = (dn == "day")
    g_core = QColor("#C6932E" if is_day else "#F2D488")
    t_pulse = max(0.0, min(1.0, float(pulse)))
    cx, cy = rect.center().x(), rect.center().y()

    p.save()
    if active:
        grad_r = min(rect.width(), rect.height()) * 0.88
        grad = QRadialGradient(cx, cy, grad_r)
        # 中心饱满泛金，向外平滑消散到 0（绝对无边框、无底块、无硬轮廓）
        c0 = QColor(g_core)
        c0.setAlpha(int((112 if is_day else 124) + 28 * t_pulse + (18 if hovered else 0)))
        c1 = QColor(g_core)
        c1.setAlpha(int((50 if is_day else 56) + 16 * t_pulse))
        c2 = QColor(g_core)
        c2.setAlpha(0)
        grad.setColorAt(0.0, c0)
        grad.setColorAt(0.50, c1)
        grad.setColorAt(1.0, c2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(QPointF(cx, cy), grad_r, grad_r)
    elif pressed or hovered:
        grad_r = min(rect.width(), rect.height()) * 0.78
        grad = QRadialGradient(cx, cy, grad_r)
        c0 = QColor(g_core)
        c0.setAlpha(int((96 if pressed else 68) if is_day else (106 if pressed else 74)))
        c1 = QColor(g_core)
        c1.setAlpha(int((36 if pressed else 24) if is_day else (40 if pressed else 28)))
        c2 = QColor(g_core)
        c2.setAlpha(0)
        grad.setColorAt(0.0, c0)
        grad.setColorAt(0.52, c1)
        grad.setColorAt(1.0, c2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(QPointF(cx, cy), grad_r, grad_r)

    # 悬停触发等待期间（0.7s）用轻柔圆形微光弧指示进度，触发后即消散
    hp = max(0.0, min(1.0, float(hover_progress)))
    if hp > 0.02:
        ring_r = min(rect.width(), rect.height()) * 0.48
        arc_rect = QRectF(cx - ring_r, cy - ring_r, ring_r * 2.0, ring_r * 2.0)
        arc_c = QColor("#B9892C" if is_day else "#F5DF9F")
        arc_c.setAlpha(int(135 + 90 * hp))
        pen = QPen(arc_c, 1.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(pen)
        p.drawArc(arc_rect, 90 * 16, int(-hp * 360 * 16))
    p.restore()


class _SvgActionBtn(QWidget):
    """支持全区域按住拖动防误触（移动 >= 6px 或按住 >= 260ms 自动切拖动）与同色流金激活态。"""

    def __init__(
        self,
        svg_name: str,
        tooltip: str,
        on_click: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
        icon_size: int = 15,
        bar_owner: Optional["XuanjinFloatingBar"] = None,
    ) -> None:
        super().__init__(parent)
        self._svg_name = svg_name
        self._on_click = on_click
        self._icon_size = icon_size
        self._bar = bar_owner
        self._dn = "night"
        self._hovered = False
        self._pressed = False
        self._active = False
        self._press_global: Optional[QPoint] = None
        self._dragging_bar = False
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(260)
        self._hold_timer.timeout.connect(self._on_hold_drag_start)
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_svg(self, svg_name: str) -> None:
        if self._svg_name != svg_name:
            self._svg_name = svg_name
            self.update()

    def set_active(self, active: bool) -> None:
        if self._active != active:
            self._active = active
            self.update()

    def set_theme(self, dn: str) -> None:
        self._dn = dn
        self.update()

    def _on_hold_drag_start(self) -> None:
        if self._pressed and not self._dragging_bar and self._bar is not None:
            self._dragging_bar = True
            self._pressed = False
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._bar.enter_drag_from_child()
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        if not self._dragging_bar:
            self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            gpos = event.globalPosition().toPoint()
            self._pressed = True
            self._dragging_bar = False
            self._press_global = gpos
            if self._bar is not None:
                self._bar.begin_drag_from_child(gpos)
                self._hold_timer.start()
            self.update()
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton and self._bar is not None:
            self._bar._show_context_menu(event.globalPosition().toPoint())
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (event.buttons() & Qt.MouseButton.LeftButton) and self._press_global is not None and self._bar is not None:
            cur = event.globalPosition().toPoint()
            if not self._dragging_bar and (cur - self._press_global).manhattanLength() >= 6:
                self._hold_timer.stop()
                self._dragging_bar = True
                self._pressed = False
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self._bar.enter_drag_from_child()
                self.update()
            if self._dragging_bar:
                self._bar.update_drag_from_child(cur)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._hold_timer.stop()
            was_pressed = self._pressed
            was_drag = self._dragging_bar
            self._pressed = False
            self._dragging_bar = False
            self._press_global = None
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.update()
            if was_drag and self._bar is not None:
                self._bar.end_drag_from_child()
            elif was_pressed and self.rect().contains(event.position().toPoint()) and self._on_click:
                if self._bar is not None:
                    self._bar.cancel_drag_from_child()
                self._on_click()
            elif self._bar is not None:
                self._bar.cancel_drag_from_child()
            event.accept()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tk = THEME_TOKENS[self._dn]
        rect = QRectF(1.5, 2.0, self.width() - 3.0, self.height() - 4.0)
        is_voice_on = (self._active and self._svg_name == "voice_wave" and self._bar is not None)
        pulse = 0.0
        if is_voice_on:
            tick = int(getattr(self._bar, "_dock_voice_tick", 0))
            pulse = 0.5 + 0.5 * math.sin(tick * 0.14)
        _draw_micro_glow_pill(
            p,
            rect,
            radius=6.5,
            dn=self._dn,
            active=self._active,
            hovered=self._hovered,
            pressed=self._pressed,
            pulse=pulse,
        )

        if self._active:
            col = "#8B6016" if self._dn == "day" else "#F2DAA0"
        else:
            col = tk["icon_hover"] if (self._hovered or self._pressed) else tk["icon"]
        s = float(self._icon_size)
        x = (self.width() - s) / 2.0
        y = (self.height() - s) / 2.0 + (0.5 if self._pressed else 0.0)
        draw_rime_svg(p, self._svg_name, QRectF(x, y, s, s), col)


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


class _COM_GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _make_guid(guid_str: str) -> _COM_GUID:
    import uuid
    return _COM_GUID.from_buffer_copy(uuid.UUID(guid_str).bytes_le)


_CLSID_CUIAutomation = _make_guid("FF48DBA4-60EF-4201-AA87-54103EEF594E")
_IID_IUIAutomation = _make_guid("30CBE57D-D9D0-452A-AB13-7AC5AC4825EE")
_IID_IUIAutomationTextPattern = _make_guid("32EBA289-3583-42C9-9C59-3B6D9A1E9B6A")
_IID_IUIAutomationTextPattern2 = _make_guid("506A921A-FCC9-409F-B23B-37EB74106872")
_IID_IAccessible = _make_guid("618736E0-3C3D-11CF-810C-00AA00389B71")
_UIA_TextPattern2Id = 10024
_UIA_TextPatternId = 10014
_UIA_NON_TEXT_CONTROL_TYPES = frozenset({
    50000,  # Button
    50005,  # Hyperlink
    50006,  # Image
    50007,  # ListItem
    50011,  # MenuItem
    50014,  # ScrollBar
    50019,  # TabItem
    50021,  # ToolBar
    50032,  # Window
    50037,  # TitleBar
})
_OBJID_CARET = -8
_UIA_INSTANCE: Optional[ctypes.c_void_p] = None
_UIA_INIT_DONE = False

_u32_caret = ctypes.windll.user32
_u32_caret.GetForegroundWindow.argtypes = []
_u32_caret.GetForegroundWindow.restype = wintypes.HWND
_u32_caret.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_u32_caret.GetWindowThreadProcessId.restype = wintypes.DWORD
_u32_caret.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_u32_caret.GetWindowRect.restype = wintypes.BOOL
_u32_caret.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_u32_caret.GetClientRect.restype = wintypes.BOOL
_u32_caret.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GUITHREADINFO)]
_u32_caret.GetGUIThreadInfo.restype = wintypes.BOOL
_u32_caret.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
_u32_caret.ClientToScreen.restype = wintypes.BOOL
_u32_caret.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
_u32_caret.FindWindowW.restype = wintypes.HWND
_u32_caret.IsWindowVisible.argtypes = [wintypes.HWND]
_u32_caret.IsWindowVisible.restype = wintypes.BOOL


def _com_vcall(ptr: ctypes.c_void_p, idx: int, restype, *args_spec):
    if not ptr or not ptr.value:
        raise ValueError("Null COM pointer")
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    if not vtbl or not vtbl[idx]:
        raise ValueError(f"Null COM vtable slot {idx}")
    argtypes = [a for a, _ in args_spec]
    vals = [v for _, v in args_spec]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[idx])(ptr, *vals)


def _com_release(ptr: Optional[ctypes.c_void_p]) -> None:
    if ptr and ptr.value:
        try:
            _com_vcall(ptr, 2, ctypes.c_ulong)
        except Exception:
            pass


_ole32 = ctypes.windll.ole32
_ole32.CoInitialize.argtypes = [ctypes.c_void_p]
_ole32.CoInitialize.restype = ctypes.c_long
_ole32.CoCreateInstance.argtypes = [
    ctypes.POINTER(_COM_GUID),
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(_COM_GUID),
    ctypes.POINTER(ctypes.c_void_p),
]
_ole32.CoCreateInstance.restype = ctypes.c_long

_oleaut32 = ctypes.windll.oleaut32
_oleaut32.SafeArrayGetLBound.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_long)]
_oleaut32.SafeArrayGetLBound.restype = ctypes.c_long
_oleaut32.SafeArrayGetUBound.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_long)]
_oleaut32.SafeArrayGetUBound.restype = ctypes.c_long
_oleaut32.SafeArrayAccessData.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_oleaut32.SafeArrayAccessData.restype = ctypes.c_long
_oleaut32.SafeArrayUnaccessData.argtypes = [ctypes.c_void_p]
_oleaut32.SafeArrayUnaccessData.restype = ctypes.c_long
_oleaut32.SafeArrayDestroy.argtypes = [ctypes.c_void_p]
_oleaut32.SafeArrayDestroy.restype = ctypes.c_long

_oleacc = ctypes.windll.oleacc
_oleacc.AccessibleObjectFromWindow.argtypes = [
    wintypes.HWND,
    wintypes.DWORD,
    ctypes.POINTER(_COM_GUID),
    ctypes.POINTER(ctypes.c_void_p),
]
_oleacc.AccessibleObjectFromWindow.restype = ctypes.c_long


def _get_uia_instance() -> Optional[ctypes.c_void_p]:
    global _UIA_INSTANCE, _UIA_INIT_DONE
    if _UIA_INIT_DONE:
        return _UIA_INSTANCE
    _UIA_INIT_DONE = True
    try:
        _ole32.CoInitialize(None)
        uia = ctypes.c_void_p()
        hr = _ole32.CoCreateInstance(
            ctypes.byref(_CLSID_CUIAutomation),
            None,
            1,
            ctypes.byref(_IID_IUIAutomation),
            ctypes.byref(uia),
        )
        if hr == 0 and uia.value:
            _UIA_INSTANCE = uia
    except Exception:
        _UIA_INSTANCE = None
    return _UIA_INSTANCE


def _extract_rect_from_uia_range(tr: ctypes.c_void_p) -> Optional[Tuple[float, float, float, float]]:
    """从 IUIAutomationTextRange 提取物理像素边界矩形 (left, top, width, height)。"""
    psa = ctypes.c_void_p()
    # IUIAutomationTextRange::GetBoundingRectangles = vtable index 10
    hr = _com_vcall(tr, 10, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(psa)))
    if hr != 0 or not psa.value:
        return None
    try:
        lb = ctypes.c_long(0)
        ub = ctypes.c_long(-1)
        _oleaut32.SafeArrayGetLBound(psa, 1, ctypes.byref(lb))
        _oleaut32.SafeArrayGetUBound(psa, 1, ctypes.byref(ub))
        cnt = ub.value - lb.value + 1
        if cnt >= 4:
            pdata = ctypes.c_void_p()
            if _oleaut32.SafeArrayAccessData(psa, ctypes.byref(pdata)) == 0 and pdata.value:
                try:
                    arr = ctypes.cast(pdata, ctypes.POINTER(ctypes.c_double))
                    # 从末尾向前筛选最后一个有限、非负宽且高度合理的矩形（兼容换行光标）
                    last_valid: Optional[Tuple[float, float, float, float]] = None
                    for base in range((cnt // 4) * 4 - 4, -1, -4):
                        l = float(arr[base])
                        t = float(arr[base + 1])
                        w = float(arr[base + 2])
                        h = float(arr[base + 3])
                        if not (math.isfinite(l) and math.isfinite(t) and math.isfinite(w) and math.isfinite(h)):
                            continue
                        if (abs(l) < 1.0 and abs(t) < 1.0) or w < 0.0 or h <= 2.0:
                            continue
                        cand = (l, t, w, h)
                        if w <= 80.0 and h <= 140.0:
                            return cand
                        if last_valid is None:
                            last_valid = cand
                    return last_valid
                finally:
                    _oleaut32.SafeArrayUnaccessData(psa)
    finally:
        _oleaut32.SafeArrayDestroy(psa)
    return None


def _get_uia_elem_bounds(elem: ctypes.c_void_p) -> Optional[Tuple[float, float, float, float]]:
    """读取 UIA 焦点元素的物理像素边界矩形 (left, top, width, height)。"""
    try:
        erc = wintypes.RECT()
        # IUIAutomationElement::get_CurrentBoundingRectangle = vtable index 43
        if _com_vcall(elem, 43, ctypes.c_long, (ctypes.POINTER(wintypes.RECT), ctypes.byref(erc))) == 0:
            ew = float(erc.right - erc.left)
            eh = float(erc.bottom - erc.top)
            if ew >= 20.0 and eh >= 12.0:
                return (float(erc.left), float(erc.top), ew, eh)
    except Exception:
        pass
    return None


def _get_caret_rect_uia(
    expected_pid: int = 0,
) -> Tuple[Optional[Tuple[float, float, float, float]], Optional[Tuple[float, float, float, float]], bool]:
    """一级追踪：Windows UI Automation（原生支持 Win11 记事本、Chrome/Edge、VS Code、Electron/QQ、Office、微信等）.
    返回 (caret_rect, elem_rect, rejected_inactive)。
    """
    uia = _get_uia_instance()
    if not uia:
        return (None, None, False)
    elem = ctypes.c_void_p()
    elem_rect: Optional[Tuple[float, float, float, float]] = None
    rejected_inactive = False
    try:
        # IUIAutomation::GetFocusedElement = vtable index 8
        if _com_vcall(uia, 8, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(elem))) != 0 or not elem.value:
            return (None, None, False)

        # 过滤跨进程残留焦点元素
        if expected_pid > 0:
            elem_pid = ctypes.c_int(0)
            # IUIAutomationElement::get_CurrentProcessId = vtable index 20
            if _com_vcall(elem, 20, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(elem_pid))) == 0:
                if elem_pid.value > 0 and elem_pid.value != expected_pid:
                    return (None, None, False)

        # 过滤明确非键盘焦点的瞬态节点
        has_kb_focus = wintypes.BOOL(1)
        # IUIAutomationElement::get_CurrentHasKeyboardFocus = vtable index 26
        if _com_vcall(elem, 26, ctypes.c_long, (ctypes.POINTER(wintypes.BOOL), ctypes.byref(has_kb_focus))) == 0:
            if not has_kb_focus.value:
                return (None, None, False)

        # 过滤按钮、图标、工具栏、窗口标题栏等明显非输入控件
        ctrl_type = ctypes.c_int(0)
        # IUIAutomationElement::get_CurrentControlType = vtable index 21
        if _com_vcall(elem, 21, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(ctrl_type))) == 0:
            if ctrl_type.value in _UIA_NON_TEXT_CONTROL_TYPES:
                return (None, None, False)

        elem_rect = _get_uia_elem_bounds(elem)

        # 1a. IUIAutomationElement::GetCurrentPatternAs (vtable[14]) -> TextPattern2::GetCaretRange (vtable[10])
        pat2 = ctypes.c_void_p()
        if _com_vcall(
            elem, 14, ctypes.c_long,
            (ctypes.c_int, _UIA_TextPattern2Id),
            (ctypes.POINTER(_COM_GUID), ctypes.byref(_IID_IUIAutomationTextPattern2)),
            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(pat2)),
        ) == 0 and pat2.value:
            try:
                is_active = wintypes.BOOL(0)
                tr = ctypes.c_void_p()
                hr_caret = _com_vcall(
                    pat2, 10, ctypes.c_long,
                    (ctypes.POINTER(wintypes.BOOL), ctypes.byref(is_active)),
                    (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(tr)),
                )
                if hr_caret == 0:
                    if not is_active.value:
                        # 明确告知光标非激活（典型于 QQ/Electron 回车清空重绘瞬间），不再回退同元素旧选区
                        rejected_inactive = True
                        if tr.value:
                            _com_release(tr)
                        return (None, elem_rect, True)
                    if tr.value:
                        try:
                            rc = _extract_rect_from_uia_range(tr)
                            if rc:
                                return (rc, elem_rect, False)
                        finally:
                            _com_release(tr)
            finally:
                _com_release(pat2)

        # 1b. IUIAutomationElement::GetCurrentPatternAs (vtable[14]) -> TextPattern::GetSelection (vtable[5])
        pat1 = ctypes.c_void_p()
        if _com_vcall(
            elem, 14, ctypes.c_long,
            (ctypes.c_int, _UIA_TextPatternId),
            (ctypes.POINTER(_COM_GUID), ctypes.byref(_IID_IUIAutomationTextPattern)),
            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(pat1)),
        ) == 0 and pat1.value:
            try:
                rng_arr = ctypes.c_void_p()
                if _com_vcall(pat1, 5, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(rng_arr))) == 0 and rng_arr.value:
                    try:
                        length = ctypes.c_int(0)
                        if _com_vcall(rng_arr, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(length))) == 0 and length.value > 0:
                            tr = ctypes.c_void_p()
                            if _com_vcall(rng_arr, 4, ctypes.c_long, (ctypes.c_int, 0), (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(tr))) == 0 and tr.value:
                                try:
                                    rc = _extract_rect_from_uia_range(tr)
                                    if rc:
                                        return (rc, elem_rect, False)
                                finally:
                                    _com_release(tr)
                    finally:
                        _com_release(rng_arr)
            finally:
                _com_release(pat1)
    except Exception:
        return (None, elem_rect, rejected_inactive)
    finally:
        _com_release(elem)
    return (None, elem_rect, rejected_inactive)


def _get_caret_rect_msaa(hwnd: int) -> Optional[Tuple[float, float, float, float]]:
    """二级追踪：MSAA AccessibleObjectFromWindow(OBJID_CARET)（覆盖 Firefox、Qt、WPF、传统 RichEdit）."""
    try:
        acc = ctypes.c_void_p()
        hr = _oleacc.AccessibleObjectFromWindow(
            wintypes.HWND(hwnd),
            wintypes.DWORD(_OBJID_CARET & 0xFFFFFFFF),
            ctypes.byref(_IID_IAccessible),
            ctypes.byref(acc),
        )
        if hr != 0 or not acc.value:
            return None
        try:
            class _VARIANT(ctypes.Structure):
                _fields_ = [("vt", wintypes.WORD), ("r1", wintypes.WORD), ("r2", wintypes.WORD), ("r3", wintypes.WORD), ("val", ctypes.c_longlong), ("pad", ctypes.c_longlong)]
            var_child = _VARIANT()
            var_child.vt = 3  # VT_I4 (CHILDID_SELF = 0)
            var_child.val = 0
            px, py, pw, ph = ctypes.c_long(0), ctypes.c_long(0), ctypes.c_long(0), ctypes.c_long(0)
            # IAccessible::accLocation = vtable index 22
            hr2 = _com_vcall(
                acc, 22, ctypes.c_long,
                (ctypes.POINTER(ctypes.c_long), ctypes.byref(px)),
                (ctypes.POINTER(ctypes.c_long), ctypes.byref(py)),
                (ctypes.POINTER(ctypes.c_long), ctypes.byref(pw)),
                (ctypes.POINTER(ctypes.c_long), ctypes.byref(ph)),
                (_VARIANT, var_child),
            )
            if hr2 == 0 and (px.value != 0 or py.value != 0) and ph.value > 2:
                return (float(px.value), float(py.value), float(pw.value), float(ph.value))
        finally:
            _com_release(acc)
    except Exception:
        return None
    return None


def _phys_to_qt_point(px: float, py: float) -> QPoint:
    """将 Windows 物理像素坐标精确换算为 Qt 逻辑坐标（兼容 125%/150%/200% 多屏缩放）."""
    scr = QApplication.primaryScreen()
    dpr = float(scr.devicePixelRatio()) if scr else 1.0
    if dpr <= 0.1:
        dpr = 1.0
    return QPoint(int(round(px / dpr)), int(round(py / dpr)))


def _is_valid_caret_rect(
    rc: Optional[Tuple[float, float, float, float]],
    fg_hwnd: int,
    elem_rect: Optional[Tuple[float, float, float, float]] = None,
    fg_rect: Optional[Tuple[int, int, int, int]] = None,
) -> bool:
    """严格防漂移检测：校验光标矩形是否真实有效，过滤返回全屏/零高/宽选框、飞出窗口或越出焦点输入框的假坐标。"""
    if rc is None or not fg_hwnd:
        return False
    l, t, w, h = rc
    if not (math.isfinite(l) and math.isfinite(t) and math.isfinite(w) and math.isfinite(h)):
        return False
    # 排除 (0,0) 无效坐标、负宽、非正常行高、以及把整个文本框当光标返回的超宽矩形
    if (abs(l) < 1.0 and abs(t) < 1.0) or w < 0.0 or h < 4.0 or h > 140.0 or w > 80.0:
        return False
    if elem_rect is not None:
        el, et, ew, eh = elem_rect
        if ew >= 20.0 and eh >= 12.0:
            # 焦点输入元素边界校验（挡住工具栏/时钟图标/侧边栏分割线等越界假矩形）
            if (
                l < el - 8.0
                or l > el + ew + 4.0
                or (l + w) > el + ew + 10.0
                or t < et - 4.0
                or t > et + eh + 4.0
                or (t + h) > et + eh + 16.0
            ):
                return False
    try:
        if fg_rect is not None:
            wl, wt, wr, wb = fg_rect
        else:
            wrc = wintypes.RECT()
            if not _u32_caret.GetWindowRect(wintypes.HWND(fg_hwnd), ctypes.byref(wrc)):
                return True
            wl, wt, wr, wb = int(wrc.left), int(wrc.top), int(wrc.right), int(wrc.bottom)
        margin = 24.0
        if l < wl - margin or l > wr + margin or t < wt - margin or t > wb + margin:
            return False
    except Exception:
        pass
    return True


def _is_suspicious_top_right_caret(
    rc: Tuple[float, float, float, float],
    elem_rect: Optional[Tuple[float, float, float, float]],
    prev_rc: Optional[Tuple[float, float, float, float]] = None,
) -> bool:
    """拦截 Electron/QQ 回车清空输入框后偶发的“宽输入框极端右上角”假光标跳变。
    - 仅作用于宽多行输入框（w >= 200 且 h >= 36），不影响单行搜索框/地址栏；
    - 正常逐字打字逼近右边缘（prev_rc 与当前水平距离 <= 140px）正常放行。
    """
    if elem_rect is None:
        return False
    el, et, ew, eh = elem_rect
    if ew < 200.0 or eh < 36.0:
        return False
    l, t, w, _h = rc
    anchor_x = l + max(2.0, w)
    near_right = anchor_x >= (el + ew - 28.0)
    near_top = t <= (et + 28.0)
    if not (near_right and near_top):
        return False
    if prev_rc is not None:
        pl, pt, pw, _ph = prev_rc
        prev_anchor_x = pl + max(2.0, pw)
        if abs(anchor_x - prev_anchor_x) <= 160.0 and abs(t - pt) <= 32.0:
            return False
    return True


def _get_window_rect_tuple(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    try:
        wrc = wintypes.RECT()
        if hwnd and _u32_caret.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(wrc)):
            return (int(wrc.left), int(wrc.top), int(wrc.right), int(wrc.bottom))
    except Exception:
        pass
    return None


def _rects_close(
    a: Optional[Tuple[int, int, int, int]],
    b: Optional[Tuple[int, int, int, int]],
    tol: int = 12,
) -> bool:
    if a is None or b is None:
        return False
    return all(abs(a[i] - b[i]) <= tol for i in range(4))


def _get_visible_kb_rect_qt() -> Optional[QRectF]:
    """检测素玄软键盘是否正在显示；若可见则返回其 Qt 逻辑矩形。"""
    try:
        hwnd = _u32_caret.FindWindowW(None, "XuanjinSoftKeyboardWeb")
        if hwnd and _u32_caret.IsWindowVisible(hwnd):
            wrc = wintypes.RECT()
            if _u32_caret.GetWindowRect(hwnd, ctypes.byref(wrc)):
                if (wrc.right - wrc.left) > 100 and (wrc.bottom - wrc.top) > 60:
                    tl = _phys_to_qt_point(float(wrc.left), float(wrc.top))
                    br = _phys_to_qt_point(float(wrc.right), float(wrc.bottom))
                    return QRectF(tl.x(), tl.y(), max(1, br.x() - tl.x()), max(1, br.y() - tl.y()))
    except Exception:
        pass
    return None


def _resolve_caret_anchor(
    hud_w: int = 38,
    hud_h: int = 14,
    bar_owner: Optional[QWidget] = None,
    prev_caret_rc: Optional[Tuple[float, float, float, float]] = None,
    prev_elem_rect: Optional[Tuple[float, float, float, float]] = None,
    prev_fg: int = 0,
    prev_fg_rect: Optional[Tuple[int, int, int, int]] = None,
) -> Tuple[QPoint, str, int, Optional[Tuple[int, int, int, int]], Optional[Tuple[float, float, float, float]], Optional[Tuple[float, float, float, float]]]:
    """三级防乱飘锚定策略：
    1. 第一优先级：有效真实文本光标正后方（校验 is_active、控件类型、元素边界与极端右上角异常跳变）；
    2. 第二优先级：若无法识别光标，且软键盘当前可见，则稳稳锚定在软键盘正上方居中；
    3. 第三优先级：若软键盘未打开，则稳稳锚定在素玄悬浮状态栏旁。
    """
    fg = int(_u32_caret.GetForegroundWindow() or 0)
    fg_pid = 0
    fg_rect: Optional[Tuple[int, int, int, int]] = None
    my_pid = os.getpid()
    fg_is_self = False
    if fg:
        pid = wintypes.DWORD(0)
        _u32_caret.GetWindowThreadProcessId(wintypes.HWND(fg), ctypes.byref(pid))
        fg_pid = int(pid.value)
        fg_is_self = fg_pid == my_pid
        fg_rect = _get_window_rect_tuple(fg)

    same_fg = bool(fg and prev_fg and fg == prev_fg and _rects_close(fg_rect, prev_fg_rect))
    eff_prev_rc = prev_caret_rc if same_fg else None

    # ── 第一优先级：真实文本光标（严格校验防漂移） ──
    if fg and not fg_is_self:
        rc, elem_rect, rejected_inactive = _get_caret_rect_uia(expected_pid=fg_pid)
        bound_elem = elem_rect if elem_rect is not None else (prev_elem_rect if same_fg else None)
        if not _is_valid_caret_rect(rc, fg, elem_rect=elem_rect, fg_rect=fg_rect):
            rc = None
        elif _is_suspicious_top_right_caret(rc, bound_elem, eff_prev_rc):
            rc = None
        if rc is None:
            try:
                tid = _u32_caret.GetWindowThreadProcessId(wintypes.HWND(fg), None)
                info = _GUITHREADINFO()
                info.cbSize = ctypes.sizeof(_GUITHREADINFO)
                focus_hwnd = fg
                if tid and _u32_caret.GetGUIThreadInfo(tid, ctypes.byref(info)):
                    if info.hwndCaret:
                        pt = wintypes.POINT(info.rcCaret.left, info.rcCaret.top)
                        if _u32_caret.ClientToScreen(info.hwndCaret, ctypes.byref(pt)):
                            ch = max(14, int(info.rcCaret.bottom - info.rcCaret.top))
                            cw = max(1, int(info.rcCaret.right - info.rcCaret.left))
                            cand = (float(pt.x), float(pt.y), float(cw), float(ch))
                            if _is_valid_caret_rect(cand, fg, elem_rect=elem_rect, fg_rect=fg_rect) and not _is_suspicious_top_right_caret(cand, bound_elem, eff_prev_rc):
                                rc = cand
                    if info.hwndFocus:
                        focus_hwnd = int(info.hwndFocus)
                if rc is None and not rejected_inactive:
                    cand = _get_caret_rect_msaa(focus_hwnd) or _get_caret_rect_msaa(fg)
                    if _is_valid_caret_rect(cand, fg, elem_rect=elem_rect, fg_rect=fg_rect) and not _is_suspicious_top_right_caret(cand, bound_elem, eff_prev_rc):
                        rc = cand
            except Exception:
                rc = None

        if rc is not None:
            l, t, w, h = rc
            anchor_phys_x = l + max(2.0, w)
            anchor_phys_y = t
            qpt = _phys_to_qt_point(anchor_phys_x, anchor_phys_y)
            nx = qpt.x() + 4
            ny = int(qpt.y() - hud_h + 2)
            scr = QApplication.screenAt(qpt) or QApplication.primaryScreen()
            if scr and ny < scr.availableGeometry().top() + 4:
                dpr = max(1.0, float(scr.devicePixelRatio()))
                ny = int(qpt.y() + max(14, int(round(h / dpr))) + 2)
            return (QPoint(nx, ny), "caret", fg, fg_rect, rc, elem_rect or (prev_elem_rect if same_fg else None))

    # ── 第二优先级：软键盘正上方居中 ──
    kb_rect = _get_visible_kb_rect_qt()
    if kb_rect is not None:
        nx = int(kb_rect.center().x() - hud_w * 0.5)
        ny = int(kb_rect.top() - hud_h - 8)
        scr = QApplication.screenAt(QPoint(nx, int(kb_rect.top()))) or QApplication.primaryScreen()
        if scr and ny < scr.availableGeometry().top() + 8:
            ny = int(kb_rect.bottom() + 8)
        return (QPoint(nx, ny), "keyboard", fg, fg_rect, None, None)

    # ── 第三优先级：悬浮窗（素玄状态栏）旁 ──
    if bar_owner is not None:
        bg = bar_owner.frameGeometry()
        side = getattr(bar_owner, "_dock_side", None)
        is_docked = bool(getattr(bar_owner, "_is_docked", False))
        if is_docked and side == "left":
            return (QPoint(bg.right() + 8, int(bg.center().y() - hud_h * 0.5)), "bar", fg, fg_rect, None, None)
        if is_docked and side == "right":
            return (QPoint(bg.left() - hud_w - 8, int(bg.center().y() - hud_h * 0.5)), "bar", fg, fg_rect, None, None)
        if is_docked and side == "top":
            return (QPoint(int(bg.center().x() - hud_w * 0.5), bg.bottom() + 8), "bar", fg, fg_rect, None, None)
        nx = int(bg.center().x() - hud_w * 0.5)
        ny = int(bg.top() - hud_h - 6)
        scr = QApplication.screenAt(bg.center()) or QApplication.primaryScreen()
        if scr and ny < scr.availableGeometry().top() + 8:
            ny = int(bg.bottom() + 6)
        return (QPoint(nx, ny), "bar", fg, fg_rect, None, None)

    scr = QApplication.primaryScreen()
    av = scr.availableGeometry() if scr else QRectF(0, 0, 1920, 1040).toRect()
    return (QPoint(av.center().x() - hud_w // 2, av.bottom() - hud_h - 60), "fallback", fg, fg_rect, None, None)


def _get_caret_or_anchor_pos(
    hud_w: int = 38,
    hud_h: int = 14,
    bar_owner: Optional[QWidget] = None,
) -> Tuple[QPoint, str]:
    pt, src, _fg, _fgr, _rc, _er = _resolve_caret_anchor(hud_w, hud_h, bar_owner)
    return pt, src


class VoiceCaretHud(QWidget):
    """素玄光标跟随迷你动态声纹浮标（三级防漂移锚定：光标正后方 -> 软键盘 -> 悬浮窗）."""

    def __init__(self, dn: str = "night", bar_owner: Optional[QWidget] = None) -> None:
        super().__init__(None)
        self._dn = dn
        self._bar_owner = bar_owner
        self._phase = "idle"
        self._text = ""
        self._target_lvl = 0.0
        self._bars = [0.18, 0.25, 0.32, 0.25, 0.18]
        self._tick = 0
        self._commit_wave = 0.0  # >0 时在原地锁定播放成功识别流金光波 (0 -> 1)
        self._wave_locked = False
        self._pending_hide_after_wave = False
        self._last_caret_pt: Optional[QPoint] = None
        self._last_caret_fg: int = 0
        self._last_caret_fg_rect: Optional[Tuple[int, int, int, int]] = None
        self._last_caret_rc: Optional[Tuple[float, float, float, float]] = None
        self._last_elem_rect: Optional[Tuple[float, float, float, float]] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(38, 14)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(28)
        self._anim_timer.timeout.connect(self._step_wave)

        self._track_timer = QTimer(self)
        self._track_timer.setInterval(180)
        self._track_timer.timeout.connect(self._reposition)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(1000)
        self._hide_timer.timeout.connect(self._auto_hide)

    def set_theme(self, dn: str) -> None:
        self._dn = dn
        if self.isVisible():
            self.update()

    def set_level(self, lvl: float) -> None:
        self._target_lvl = max(0.0, min(1.0, float(lvl)))

    def _clear_caret_memory(self) -> None:
        self._last_caret_pt = None
        self._last_caret_fg = 0
        self._last_caret_fg_rect = None
        self._last_caret_rc = None
        self._last_elem_rect = None

    def _reposition(self, force: bool = False) -> None:
        if self._wave_locked and not force:
            return
        pt, src, fg, fg_rect, rc, elem_rect = _resolve_caret_anchor(
            self.width(),
            self.height(),
            self._bar_owner,
            prev_caret_rc=self._last_caret_rc,
            prev_elem_rect=self._last_elem_rect,
            prev_fg=self._last_caret_fg,
            prev_fg_rect=self._last_caret_fg_rect,
        )
        if src == "caret" and rc is not None:
            self._last_caret_pt = QPoint(pt)
            self._last_caret_fg = fg
            self._last_caret_fg_rect = fg_rect
            self._last_caret_rc = rc
            self._last_elem_rect = elem_rect
        elif (
            self._last_caret_pt is not None
            and fg
            and fg == self._last_caret_fg
            and _rects_close(fg_rect, self._last_caret_fg_rect)
        ):
            # 同一窗口且未移动时（例如 QQ 回车清空输入框瞬间无有效激活光标），稳稳保持上一处有效光标位置
            pt = QPoint(self._last_caret_pt)
        elif fg != self._last_caret_fg or not _rects_close(fg_rect, self._last_caret_fg_rect):
            self._clear_caret_memory()

        scr = QApplication.screenAt(pt) or QApplication.primaryScreen()
        nx, ny = pt.x(), pt.y()
        if scr:
            av = scr.availableGeometry()
            nx = max(av.left() + 8, min(nx, av.right() - self.width() - 8))
            ny = max(av.top() + 8, min(ny, av.bottom() - self.height() - 8))
        deadzone = 1 if force else 6
        if abs(nx - self.x()) > deadzone or abs(ny - self.y()) > deadzone:
            self.move(nx, ny)

    def set_phase(self, phase: str, text: str = "") -> None:
        self._phase = phase
        self._text = text
        self._hide_timer.stop()
        if phase == "idle":
            self._commit_wave = 0.0
            self._wave_locked = False
            self._pending_hide_after_wave = False
            self._clear_caret_memory()
            self._anim_timer.stop()
            self._track_timer.stop()
            self.hide()
            return
        if not self.isVisible():
            self._reposition(force=True)
            self.show()
            apply_no_activate_style(self)
        if phase == "committed":
            # 视觉时序解耦：先原地锁死播完流金光波，光效结束瞬间再一次性跳到新文字末尾
            self._wave_locked = True
            self._track_timer.stop()
            self._commit_wave = 0.01
            self._pending_hide_after_wave = (not bool(text))
            if not self._anim_timer.isActive():
                self._anim_timer.start()
        elif phase in ("listening", "speaking", "recognizing"):
            if not self._wave_locked:
                self._reposition(force=False)
                if not self._track_timer.isActive():
                    self._track_timer.start()
            if not self._anim_timer.isActive():
                self._anim_timer.start()
        else:
            self._wave_locked = False
            self._anim_timer.stop()
            self._track_timer.stop()
            self._hide_timer.start()
        self.update()

    def _auto_hide(self) -> None:
        if self._phase in ("committed", "error", "idle"):
            self._commit_wave = 0.0
            self._wave_locked = False
            self._pending_hide_after_wave = False
            self._anim_timer.stop()
            self._track_timer.stop()
            self.hide()

    def _step_wave(self) -> None:
        self._tick += 1
        if self._commit_wave > 0.0:
            self._commit_wave += 0.055
            if self._commit_wave >= 1.0:
                # 流金光波播完：解除锁定，一次性干净跳到新文字末尾正后方
                self._commit_wave = 0.0
                self._wave_locked = False
                if self._pending_hide_after_wave:
                    self._pending_hide_after_wave = False
                    self._anim_timer.stop()
                    self._track_timer.stop()
                    self.hide()
                    return
                self._reposition(force=True)
                if self._phase in ("listening", "speaking", "recognizing", "committed"):
                    if not self._track_timer.isActive():
                        self._track_timer.start()
        if self._commit_wave > 0.0:
            # 成功识别瞬态流金律动波峰
            for i in range(5):
                center = self._commit_wave * 5.0
                dist = abs(i - center)
                peak = max(0.0, 1.0 - dist * 0.55)
                self._bars[i] = min(1.0, 0.28 + 0.72 * peak)
        elif self._phase == "recognizing":
            for i in range(5):
                v = 0.25 + 0.55 * (0.5 + 0.5 * math.sin(self._tick * 0.34 - i * 0.7))
                self._bars[i] = self._bars[i] * 0.5 + v * 0.5
        else:
            base = 0.16 + self._target_lvl * 0.84
            weights = (0.58, 0.86, 1.0, 0.84, 0.56)
            for i, w in enumerate(weights):
                ripple = 0.12 * math.sin(self._tick * 0.40 + i * 1.15)
                target = max(0.14, min(1.0, base * w + ripple * (0.35 + self._target_lvl)))
                self._bars[i] = self._bars[i] * 0.48 + target * 0.52
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tk = THEME_TOKENS[self._dn]
        w = float(self.width())
        h = float(self.height())
        r = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        path = QPainterPath()
        path.addRoundedRect(r, (h - 2.0) * 0.5, (h - 2.0) * 0.5)

        bg = QColor(tk["bg_top"])
        bg.setAlpha(238 if self._dn == "night" else 246)
        p.fillPath(path, bg)

        wave_active = self._commit_wave > 0.0
        is_recog = (self._phase == "recognizing") and not wave_active

        # ── 状态 3（已完成）：极克制的跟随光晕，衬托数据流脉冲逐柱送出 ──
        if wave_active:
            p.save()
            p.setClipPath(path)
            cx_w = -w * 0.2 + w * 1.4 * self._commit_wave
            bw = w * 0.55
            grad = QLinearGradient(cx_w - bw * 0.5, 0.0, cx_w + bw * 0.5, 0.0)
            glow = QColor(tk["border_hi"] if self._dn == "night" else tk["accent"])
            fade = math.sin(self._commit_wave * math.pi)
            c0 = QColor(glow); c0.setAlpha(0)
            c1 = QColor(glow); c1.setAlpha(int(92 * fade))
            c2 = QColor(glow); c2.setAlpha(0)
            grad.setColorAt(0.0, c0)
            grad.setColorAt(0.5, c1)
            grad.setColorAt(1.0, c2)
            p.fillRect(r, grad)
            p.restore()

        # 外框：聆听静金 / 识别呼吸微亮 / 完成柔和脉冲微亮
        if wave_active:
            fade_bd = math.sin(self._commit_wave * math.pi)
            bd = QColor(tk["border_hi"] if self._dn == "night" else tk["accent"])
            bd.setAlpha(int(165 + 75 * fade_bd))
            bw_pen = 1.05 + 0.2 * fade_bd
        elif is_recog:
            pulse = 0.5 + 0.5 * math.sin(self._tick * 0.24)
            bd = QColor(tk["border_hi"])
            bd.setAlpha(int(145 + 75 * pulse))
            bw_pen = 1.1
        else:
            hi = self._phase == "speaking"
            bd = QColor(tk["border_hi"] if hi else tk["border"])
            bd.setAlpha(190 if hi else 140)
            bw_pen = 0.95
        p.setPen(QPen(bd, bw_pen))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        cx = w * 0.5
        cy = h * 0.5
        is_day = (self._dn == "day")
        gold_main = QColor("#9E7229" if is_day else "#DFB970")
        gold_bright = QColor("#C79232" if is_day else "#FAE3A8")
        gold_core = QColor("#FFF4D6" if is_day else "#FFF9E6")
        gold_dim = QColor("#9E7229" if is_day else "#DAB876")
        gold_dim.setAlpha(74 if is_day else 66)
        t_sec = self._tick * 0.028

        if wave_active:
            # 已完成：同源 9 柱数据流脉冲（超窄 38x14 精炼比例）
            wp = self._commit_wave
            p.setPen(Qt.PenStyle.NoPen)
            n = 9
            bar_w = 1.2
            gap = 1.5
            total_w = n * bar_w + (n - 1) * gap
            start_x = (w - total_w) * 0.5
            pulse_pos = -1.4 + wp * (n + 2.8)
            tail_fade = 1.0 - max(0.0, (wp - 0.78) / 0.22) * 0.45
            for i in range(n):
                delta = i - pulse_pos
                if delta >= 0.0:
                    energy = math.exp(-(delta * delta) / 1.15)
                else:
                    energy = math.exp(-(delta * delta) / 3.4)
                bh = 2.2 + energy * 6.4 * tail_fade
                bx = start_x + i * (bar_w + gap)
                if energy > 0.72:
                    p.setBrush(gold_bright)
                    p.drawRoundedRect(QRectF(bx, cy - bh * 0.5, bar_w, bh), bar_w * 0.5, bar_w * 0.5)
                    core_h = max(1.6, bh * 0.46)
                    p.setBrush(gold_core)
                    p.drawRoundedRect(QRectF(bx, cy - core_h * 0.5, bar_w, core_h), bar_w * 0.5, bar_w * 0.5)
                elif energy > 0.35:
                    p.setBrush(gold_bright)
                    p.drawRoundedRect(QRectF(bx, cy - bh * 0.5, bar_w, bh), bar_w * 0.5, bar_w * 0.5)
                elif energy > 0.14:
                    p.setBrush(gold_main)
                    p.drawRoundedRect(QRectF(bx, cy - bh * 0.5, bar_w, bh), bar_w * 0.5, bar_w * 0.5)
                else:
                    p.setBrush(gold_dim)
                    p.drawRoundedRect(QRectF(bx, cy - bh * 0.5, bar_w, bh), bar_w * 0.5, bar_w * 0.5)
        elif is_recog:
            # 识别中：9 根超细高频解码柱 + 流金游标扫频
            p.setPen(Qt.PenStyle.NoPen)
            n = 9
            bar_w = 1.2
            gap = 1.5
            total_w = n * bar_w + (n - 1) * gap
            start_x = (w - total_w) * 0.5
            head_pos = (math.sin(t_sec * 5.6) * 0.5 + 0.5) * (n - 1)
            for i in range(n):
                dist = abs(i - head_pos)
                focus = max(0.0, 1.0 - dist / 2.2)
                jitter = 0.5 + 0.5 * math.sin(t_sec * 16.0 + i * 2.3)
                bh = 2.2 + focus * 5.2 + (1.0 - focus) * jitter * 2.4
                bx = start_x + i * (bar_w + gap)
                if focus > 0.45:
                    p.setBrush(gold_bright)
                elif focus > 0.15:
                    p.setBrush(gold_main)
                else:
                    p.setBrush(gold_dim)
                p.drawRoundedRect(QRectF(bx, cy - bh * 0.5, bar_w, bh), bar_w * 0.5, bar_w * 0.5)
        else:
            # 聆听中：居中 5 根迷你流金声纹竖条
            bar_c = QColor(gold_main)
            bar_c.setAlpha(235 if self._phase == "speaking" else 175)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bar_c)
            spacing = 4.2
            bar_w = 1.6
            start_x = cx - spacing * 2.0 - bar_w * 0.5
            for i, h_norm in enumerate(self._bars):
                bh = max(2.2, 7.6 * h_norm)
                bx = start_x + i * spacing
                p.drawRoundedRect(QRectF(bx, cy - bh * 0.5, bar_w, bh), bar_w * 0.5, bar_w * 0.5)


class VoiceToastPopup(QWidget):
    """素玄同风格轻量无焦点提示胶囊（展示额度不足/网络超时/麦克风异常/剪贴板兜底等明确人话提示）."""

    def __init__(self, dn: str = "night", owner: Optional[QWidget] = None) -> None:
        super().__init__(None)
        self._dn = dn
        self._owner = owner
        self._msg = ""
        self._is_err = True
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(4200)
        self._hide_timer.timeout.connect(self.hide)

    def set_theme(self, dn: str) -> None:
        self._dn = dn
        if self.isVisible():
            self.update()

    def show_message(self, msg: str, is_error: bool = True, duration_ms: int = 4200) -> None:
        txt = (msg or "").strip()
        if not txt:
            return
        self._msg = txt
        self._is_err = is_error
        f = QFont(self.font())
        f.setPointSize(9)
        f.setWeight(QFont.Weight.Medium)
        fm = QFontMetrics(f)
        tw = fm.horizontalAdvance(txt)
        w = max(130, min(360, tw + 34))
        h = 30
        self.setFixedSize(w, h)
        self._reposition()
        self.show()
        apply_no_activate_style(self)
        self.update()
        self._hide_timer.start(duration_ms)

    def _reposition(self) -> None:
        owner = self._owner
        scr = QApplication.primaryScreen()
        if owner is not None and owner.isVisible():
            g = owner.frameGeometry()
            scr = QApplication.screenAt(g.center()) or scr
            av = scr.availableGeometry() if scr else QRect(0, 0, 1920, 1080)
            nx = g.center().x() - self.width() // 2
            ny = g.top() - self.height() - 10
            if ny < av.top() + 8:
                ny = g.bottom() + 10
            nx = max(av.left() + 10, min(nx, av.right() - self.width() - 10))
            ny = max(av.top() + 10, min(ny, av.bottom() - self.height() - 10))
            self.move(nx, ny)
        elif scr:
            av = scr.availableGeometry()
            self.move(av.right() - self.width() - 24, av.bottom() - self.height() - 56)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tk = THEME_TOKENS[self._dn]
        w = float(self.width())
        h = float(self.height())
        r = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        path = QPainterPath()
        path.addRoundedRect(r, 12.0, 12.0)

        bg = QColor(tk["bg_top"])
        bg.setAlpha(244 if self._dn == "night" else 250)
        p.fillPath(path, bg)

        is_day = (self._dn == "day")
        if self._is_err:
            accent = QColor("#C6433A" if is_day else "#E86B61")
        else:
            accent = QColor("#9E7229" if is_day else "#DFB970")

        bd = QColor(accent)
        bd.setAlpha(210)
        p.setPen(QPen(bd, 1.05))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        # 左侧状态圆点
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        p.drawEllipse(QPointF(14.0, h * 0.5), 3.4, 3.4)

        # 提示文本
        f = QFont(self.font())
        f.setPointSize(9)
        f.setWeight(QFont.Weight.Medium)
        p.setFont(f)
        p.setPen(QColor(tk.get("key_fg", tk["icon"])))
        text_rect = QRectF(24.0, 0.0, w - 32.0, h)
        p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._msg)


class ElevationConfirmPopup(QWidget):
    """素玄·国潮鎏金无边框提权确认小弹窗（仅在管理员窗口拦截模拟输入时按需弹出）."""

    def __init__(self, dn: str, proc_name: str, on_confirm: Callable[[], None], on_dismiss: Callable[[], None]) -> None:
        super().__init__(None)
        self._dn = dn if dn in ("day", "night") else "night"
        self._proc_name = proc_name or "目标软件"
        self._on_confirm = on_confirm
        self._on_dismiss = on_dismiss
        self._drag_pos: Optional[QPoint] = None
        self._bg_pix: Optional[QPixmap] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(364)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 15, 18, 15)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(7)
        ico = _SvgMiniWidget("wolf_brush", 16, self)
        self._ico = ico
        self._title_lbl = QLabel("需要更高权限才能直接上屏")
        head.addWidget(ico)
        head.addWidget(self._title_lbl, 1)
        root.addLayout(head)

        self._body_lbl = QLabel(
            f"检测到「{self._proc_name}」以管理员身份运行，Windows 会拦截普通权限的模拟输入。\n\n"
            "点击「以管理员重启」后，将弹出一次系统权限确认框；重启完成即可让语音听写与软键盘直接打字进去，全程不会改动你的剪贴板。"
        )
        self._body_lbl.setWordWrap(True)
        root.addWidget(self._body_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self._cancel_btn = QPushButton("暂不提示")
        self._cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel_btn.setFixedHeight(30)
        self._cancel_btn.clicked.connect(self._handle_dismiss)

        self._ok_btn = QPushButton("以管理员重启")
        self._ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ok_btn.setFixedHeight(30)
        self._ok_btn.clicked.connect(self._handle_confirm)

        btn_row.addWidget(self._cancel_btn, 1)
        btn_row.addWidget(self._ok_btn, 1)
        root.addLayout(btn_row)

        self.set_theme(self._dn)
        self.adjustSize()
        scr = QApplication.primaryScreen()
        if scr:
            av = scr.availableGeometry()
            self.move(av.center().x() - self.width() // 2, av.center().y() - self.height() // 2)

    def _handle_dismiss(self) -> None:
        self.hide()
        if self._on_dismiss:
            self._on_dismiss()

    def _handle_confirm(self) -> None:
        self.hide()
        if self._on_confirm:
            self._on_confirm()

    def set_theme(self, dn: str) -> None:
        self._dn = dn if dn in ("day", "night") else "night"
        tk = THEME_TOKENS[self._dn]
        is_day = (self._dn == "day")
        gold = "#9E7229" if is_day else "#DFB970"
        fg = tk.get("key_fg", tk["icon"])
        fg_soft = "#5D5242" if is_day else "#B8AC97"
        surf = "rgba(255, 252, 246, 0.85)" if is_day else "rgba(38, 35, 31, 0.86)"
        surf_hi = "rgba(244, 232, 208, 0.95)" if is_day else "rgba(62, 54, 42, 0.95)"
        line_soft = "rgba(158, 114, 41, 0.35)" if is_day else "rgba(223, 185, 112, 0.32)"
        line_hi = "rgba(158, 114, 41, 0.72)" if is_day else "rgba(223, 185, 112, 0.76)"
        self._bg_pix = None
        self._ico.set_color(gold)
        self._title_lbl.setStyleSheet(f"color: {gold}; font-size: 13px; font-weight: bold; background: transparent;")
        self._body_lbl.setStyleSheet(f"color: {fg_soft}; font-size: 11.5px; line-height: 1.5; background: transparent;")
        self._cancel_btn.setStyleSheet(
            f"QPushButton {{ background: {surf}; color: {fg}; border: 1px solid {line_soft}; border-radius: 6px; font-size: 11.5px; }}"
            f"QPushButton:hover {{ border-color: {line_hi}; color: {gold}; background: {surf_hi}; }}"
        )
        self._ok_btn.setStyleSheet(
            f"QPushButton {{ background: {surf}; color: {gold}; border: 1px solid {line_hi}; border-radius: 6px; font-size: 11.5px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {surf_hi}; }}"
        )
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        tk = THEME_TOKENS[self._dn]
        r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        path = QPainterPath()
        path.addRoundedRect(r, 10.0, 10.0)
        if self._bg_pix is None:
            asset = RIME_DIR / "assets" / f"hub_bg_{self._dn}.png"
            if asset.is_file():
                raw = QPixmap(str(asset))
                if not raw.isNull():
                    self._bg_pix = raw
        p.save()
        p.setClipPath(path)
        p.fillPath(path, QColor("#FBF7EE" if self._dn == "day" else "#171A20"))
        if self._bg_pix is not None:
            pw, ph = self._bg_pix.width(), self._bg_pix.height()
            inset = 28
            inner_w = max(1, pw - inset * 2)
            src_h = min(max(1, ph - inset * 2), int(inner_w * (self.height() / max(1.0, float(self.width())))))
            p.drawPixmap(r, self._bg_pix, QRectF(inset, inset, inner_w, src_h))
        p.restore()
        bd = QColor("#9E7229" if self._dn == "day" else "#DFB970")
        bd.setAlpha(185)
        p.setPen(QPen(bd, 1.05))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_pos = None


# ── 素玄桌面悬浮状态栏 ───────────────────────────────────────────────────────
class XuanjinFloatingBar(QWidget):
    voice_state_sig = Signal(bool)
    voice_level_sig = Signal(float)
    voice_phase_sig = Signal(str, str)
    voice_status_sig = Signal(str)
    voice_commit_err_sig = Signal(object)
    ime_key_tap_sig = Signal(str)

    def __init__(self) -> None:
        super().__init__(None)
        self._st = load_bar_state()
        self._dn, self._appearance_mode = read_hub_theme_and_mode()
        self._kb: Optional[XuanjinSoftKeyboard] = None

        self._dock_side: Optional[str] = self._st.get("dock_edge")
        self._is_docked: bool = False
        self._temp_expanded_side: Optional[str] = None
        self._hovered: bool = False
        self._menu_open: bool = False
        self._kb_visible: bool = False
        self._side_expand_t: float = 0.0
        self._side_hover_zone: Optional[str] = None
        self._side_press_zone: Optional[str] = None
        self._side_hover_armed_zone: Optional[str] = None
        self._side_triggered_zone: Optional[str] = None
        self._side_hover_progress: float = 0.0
        self._side_last_trigger_ts: float = 0.0
        self._dock_anchor_cy: Optional[int] = None
        self._side_want_expand: bool = False
        self._pressed: bool = False
        self._moved_far: bool = False
        self._drag_origin: Optional[QPoint] = None
        self._press_global: Optional[QPoint] = None
        self._dock_start_pos: Optional[QPoint] = None
        self._dock_pull_px: float = 0.0
        self._dock_dragging_axis: bool = False
        self._pop_scale: float = 1.0

        self._side_expand_anim = QVariantAnimation(self)
        self._side_expand_anim.setDuration(170)
        self._side_expand_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._side_expand_anim.valueChanged.connect(self._on_side_expand_step)
        self._side_expand_anim.finished.connect(self._on_side_expand_done)

        self._side_collapse_timer = QTimer(self)
        self._side_collapse_timer.setSingleShot(True)
        self._side_collapse_timer.setInterval(260)
        self._side_collapse_timer.timeout.connect(self._on_side_collapse_timeout)

        # 靠边快捷开关悬停意图触发（700ms 停留触发一次，移出再进才允许下次触发，防路过误触与反复连切）
        self._side_hover_timer = QTimer(self)
        self._side_hover_timer.setSingleShot(True)
        self._side_hover_timer.setInterval(700)
        self._side_hover_timer.timeout.connect(self._on_side_hover_trigger)

        self._side_hover_anim = QVariantAnimation(self)
        self._side_hover_anim.setDuration(700)
        self._side_hover_anim.setStartValue(0.0)
        self._side_hover_anim.setEndValue(1.0)
        self._side_hover_anim.setEasingCurve(QEasingCurve.Type.OutQuad)
        self._side_hover_anim.valueChanged.connect(self._on_side_hover_progress)

        self._fuse_from_pos: Optional[QPoint] = None
        self._fuse_to_pos: Optional[QPoint] = None
        self._fuse_side: Optional[str] = None
        self._fuse_anim = QVariantAnimation(self)
        self._fuse_anim.setDuration(190)
        self._fuse_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fuse_anim.valueChanged.connect(self._on_fuse_step)
        self._fuse_anim.finished.connect(self._on_fuse_done)

        self._pop_anim = QVariantAnimation(self)
        self._pop_anim.setDuration(175)
        self._pop_anim.setEasingCurve(QEasingCurve.Type.OutBack)
        self._pop_anim.valueChanged.connect(self._on_pop_step)
        self._pop_anim.finished.connect(self._on_pop_done)

        self._recollapse_timer = QTimer(self)
        self._recollapse_timer.setSingleShot(True)
        self._recollapse_timer.setInterval(900)
        self._recollapse_timer.timeout.connect(self._on_recollapse_timeout)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._bar_inner = QWidget(self)
        self._bar_inner.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        lay = QHBoxLayout(self._bar_inner)
        lay.setContentsMargins(6, 2, 6, 2)
        lay.setSpacing(2)

        self._voice_active: bool = False
        self._dock_voice_tick: int = 0
        self._dock_voice_level: float = 0.0
        self._dock_voice_timer = QTimer(self)
        self._dock_voice_timer.setInterval(65)
        self._dock_voice_timer.timeout.connect(self._step_dock_voice_anim)

        self._mcp_connected: bool = False
        self._mcp_sessions: List[Dict] = []
        self._mcp_tick: int = 0
        self._mcp_anim_timer = QTimer(self)
        self._mcp_anim_timer.setInterval(45)
        self._mcp_anim_timer.timeout.connect(self._step_mcp_anim)

        self._voice_hud = VoiceCaretHud(self._dn, bar_owner=self)
        self._voice_toast = VoiceToastPopup(self._dn, owner=self)
        self._elev_popup: Optional[ElevationConfirmPopup] = None
        self._elev_dismissed_procs: set = set()
        self.voice_state_sig.connect(self._apply_voice_ui_state, Qt.ConnectionType.QueuedConnection)
        self.voice_level_sig.connect(self._on_voice_level, Qt.ConnectionType.QueuedConnection)
        self.voice_phase_sig.connect(self._voice_hud.set_phase, Qt.ConnectionType.QueuedConnection)
        self.voice_status_sig.connect(self._on_voice_status, Qt.ConnectionType.QueuedConnection)
        self.voice_commit_err_sig.connect(self._on_voice_commit_error, Qt.ConnectionType.QueuedConnection)
        self._voice_ctrl = VoiceDictationController(
            on_state_changed=lambda active: self.voice_state_sig.emit(bool(active)),
            on_status=lambda msg: self.voice_status_sig.emit(str(msg)),
            on_level=lambda lvl: self.voice_level_sig.emit(float(lvl)),
            on_phase=lambda phase, txt: self.voice_phase_sig.emit(str(phase), str(txt)),
            on_commit_error=lambda detail: self.voice_commit_err_sig.emit(dict(detail)),
        )

        # 小狼毫真实中英文状态双向同步（轮询真实 IME 状态 + 被动监听物理 Shift/Caps）
        self._my_pid = os.getpid()
        self._ime_live_classes: set = set()
        self._ime_last_cls: str = ""
        self._ime_toggle_seq: int = 0
        self.ime_key_tap_sig.connect(self._on_physical_lang_key_tap, Qt.ConnectionType.QueuedConnection)
        self._shift_watcher = _ShiftKeyWatcher(lambda kind: self.ime_key_tap_sig.emit(str(kind)))
        self._shift_watcher.start()
        self._ime_poll_timer = QTimer(self)
        self._ime_poll_timer.setInterval(260)
        self._ime_poll_timer.timeout.connect(self._poll_real_lang_state)
        self._ime_poll_timer.start()
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.aboutToQuit.connect(self._shutdown_ime_watcher)
        QTimer.singleShot(180, self._poll_real_lang_state)

        self._logo_handle = _SvgMiniWidget("wolf_brush", 26, self._bar_inner, icon_draw_size=15.5)
        self._logo_handle.setToolTip("按住任意位置拖动（拖至上/左/右边缘自动贴边）")
        self._logo_handle.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._logo_wrap = QWidget(self._bar_inner)
        self._logo_wrap.setFixedSize(26, 26)
        self._logo_wrap.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lw = QHBoxLayout(self._logo_wrap)
        lw.setContentsMargins(0, 0, 0, 0)
        lw.addWidget(self._logo_handle, 0, Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._logo_wrap)

        self._btn_lang = _SvgActionBtn(
            "lang_zh" if self._st.get("zh_mode", True) else "lang_en",
            "切换中英文",
            self._toggle_lang,
            self._bar_inner,
            icon_size=15,
            bar_owner=self,
        )
        self._btn_lang.setFixedSize(32, 26)
        lay.addWidget(self._btn_lang)

        self._btn_punct = _SvgActionBtn(
            "punct_zh" if self._st.get("zh_punct", True) else "punct_en",
            "切换中英文标点",
            self._toggle_punct,
            self._bar_inner,
            icon_size=15,
            bar_owner=self,
        )
        self._btn_punct.setFixedSize(32, 26)
        lay.addWidget(self._btn_punct)

        self._btn_voice = _SvgActionBtn(
            "voice_mic",
            "语音输入",
            self._toggle_voice,
            self._bar_inner,
            icon_size=15,
            bar_owner=self,
        )
        self._btn_voice.setFixedSize(32, 26)
        lay.addWidget(self._btn_voice)

        self._btn_kb = _SvgActionBtn(
            "soft_keyboard",
            "打开/隐藏 素玄软键盘",
            self.toggle_keyboard,
            self._bar_inner,
            icon_size=15,
            bar_owner=self,
        )
        self._btn_kb.setFixedSize(32, 26)
        lay.addWidget(self._btn_kb)

        self._btn_hub = _SvgActionBtn(
            "sliders",
            "打开小狼毫输入法中枢",
            self._open_hub,
            self._bar_inner,
            icon_size=14,
            bar_owner=self,
        )
        self._btn_hub.setFixedSize(32, 26)
        lay.addWidget(self._btn_hub)

        self._apply_theme_all()
        self._restore_initial_geometry()
        self._setup_realtime_sync()
        _send_kb_udp("query_state")
        _send_kb_udp(f"lang_state:{1 if self._st.get('zh_mode', True) else 0}")

    def _setup_realtime_sync(self) -> None:
        self._udp = QUdpSocket(self)
        self._udp.bind(QHostAddress.SpecialAddress.LocalHost, BAR_SYNC_PORT, QUdpSocket.BindFlag.ShareAddress)
        self._udp.readyRead.connect(self._on_udp_ready)

        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._on_watched_file_changed)
        self._watcher.directoryChanged.connect(self._on_watched_dir_changed)
        self._refresh_watched_paths()

        self._sys_theme_timer = QTimer(self)
        self._sys_theme_timer.setInterval(3000)
        self._sys_theme_timer.timeout.connect(self._poll_windows_theme)
        self._sys_theme_timer.start()

        self._mcp_poll_timer = QTimer(self)
        self._mcp_poll_timer.setInterval(2500)
        self._mcp_poll_timer.timeout.connect(self._refresh_mcp_state)
        self._mcp_poll_timer.start()
        QTimer.singleShot(120, self._refresh_mcp_state)

    def _poll_windows_theme(self) -> None:
        if self._appearance_mode != "follow":
            return
        sys_dn = read_windows_system_theme()
        if sys_dn != self._dn:
            self._dn = sys_dn
            self._apply_theme_all()
            hub_py = RIME_DIR / "rime_hub.py"
            if hub_py.exists():
                exe = str(PYTHONW_EXE if PYTHONW_EXE.exists() else sys.executable)
                subprocess.Popen([exe, str(hub_py), "--sync-theme"], cwd=str(RIME_DIR), close_fds=True)

    def _refresh_watched_paths(self) -> None:
        if RIME_DIR.exists() and str(RIME_DIR) not in self._watcher.directories():
            self._watcher.addPath(str(RIME_DIR))
        if HUB_CFG.exists() and str(HUB_CFG) not in self._watcher.files():
            self._watcher.addPath(str(HUB_CFG))

    def _on_udp_ready(self) -> None:
        while self._udp.hasPendingDatagrams():
            data, _, _ = self._udp.readDatagram(256)
            msg = bytes(data).decode("utf-8", errors="ignore").strip()
            if msg.startswith("theme:"):
                parts = msg.split(":")
                if len(parts) >= 3:
                    dn, mode = parts[1], parts[2]
                    if dn in ("day", "night"):
                        self._appearance_mode = mode
                        self._refresh_watched_paths()
                        if dn != self._dn:
                            self._dn = dn
                            self._apply_theme_all()
            elif msg == "open_kb":
                self.show_keyboard()
            elif msg == "mcp_changed":
                self._refresh_mcp_state()
            elif msg == "lang_toggle":
                self._toggle_lang()
            elif msg in ("kb_state:1", "kb_state:0"):
                vis = msg.endswith(":1")
                self._kb_visible = vis
                self._btn_kb.set_active(vis)
                if vis:
                    _send_kb_udp(f"lang_state:{1 if self._st.get('zh_mode', True) else 0}")
                self.update()
            elif msg == "voice_toggle":
                self._toggle_voice()
            elif msg == "voice_stop":
                self._voice_ctrl.stop()
            elif msg.startswith("uipi_blocked:"):
                proc_disp = msg.split(":", 1)[1].strip() or "目标软件"
                self._on_voice_commit_error({
                    "ok": False,
                    "reason": "uipi_blocked",
                    "can_elevate": True,
                    "proc_name": proc_disp,
                })
            elif msg in ("voice_state:1", "voice_state:0"):
                self._apply_voice_ui_state(msg.endswith(":1"), broadcast_kb=False)

    def _on_watched_file_changed(self, path: str) -> None:
        QTimer.singleShot(40, self._sync_theme_from_disk)

    def _on_watched_dir_changed(self, path: str) -> None:
        if KB_SIGNAL_FILE.exists():
            try:
                KB_SIGNAL_FILE.unlink()
            except Exception:
                pass
            self.show_keyboard()
        QTimer.singleShot(40, self._sync_theme_from_disk)

    def _sync_theme_from_disk(self) -> None:
        dn, mode = read_hub_theme_and_mode()
        self._appearance_mode = mode
        self._refresh_watched_paths()
        if dn != self._dn:
            self._dn = dn
            self._apply_theme_all()
            # 当中枢关闭且处于「跟随启动台」时，后台自动同步小狼毫候选框皮肤，彻底杜绝候选框变色失步
            if mode == "follow":
                hub_py = RIME_DIR / "rime_hub.py"
                if hub_py.exists():
                    exe = str(PYTHONW_EXE if PYTHONW_EXE.exists() else sys.executable)
                    subprocess.Popen([exe, str(hub_py), "--sync-theme"], cwd=str(RIME_DIR), close_fds=True)

    def _refresh_mcp_state(self) -> None:
        sessions = read_mcp_live_sessions()
        connected = bool(sessions)
        self._mcp_sessions = sessions
        changed = (connected != self._mcp_connected)
        self._mcp_connected = connected
        if connected:
            if not self._mcp_anim_timer.isActive():
                self._mcp_anim_timer.start()
        else:
            if self._mcp_anim_timer.isActive():
                self._mcp_anim_timer.stop()
            self._mcp_tick = 0
        self._sync_logo_mcp_visuals()
        if changed:
            self.update()

    def _step_mcp_anim(self) -> None:
        if not self._mcp_connected:
            self._mcp_anim_timer.stop()
            return
        self._mcp_tick += 1
        if self._is_docked:
            self.update()
        else:
            self._logo_handle.set_mcp_state(True, self._dn, self._mcp_tick)

    def _sync_logo_mcp_visuals(self) -> None:
        tk = THEME_TOKENS[self._dn]
        if self._mcp_connected:
            is_day = (self._dn == "day")
            self._logo_handle.set_color("#8C6214" if is_day else "#F6E2AC")
            self._logo_handle.set_mcp_state(True, self._dn, self._mcp_tick)
            names = [str(s.get("client_name") or "MCP 客户端") for s in self._mcp_sessions]
            label = names[0] if len(names) == 1 else f"{len(names)} 个客户端"
            self.setToolTip(f"MCP 已接入（{label}）· 按住任意位置拖动（拖至上/左/右边缘自动贴边）")
        else:
            self._logo_handle.set_color(tk.get("icon_brand", tk["icon"]))
            self._logo_handle.set_mcp_state(False, self._dn, 0)
            self.setToolTip("")

    def _apply_theme_all(self) -> None:
        tk = THEME_TOKENS[self._dn]
        self._sync_logo_mcp_visuals()
        for btn in (self._btn_lang, self._btn_punct, self._btn_voice, self._btn_kb, self._btn_hub):
            btn.set_theme(self._dn)
        self._voice_hud.set_theme(self._dn)
        if self._elev_popup is not None and self._elev_popup.isVisible():
            self._elev_popup.set_theme(self._dn)
        _send_kb_udp(f"theme:{self._dn}")
        self.update()

    def _restore_initial_geometry(self) -> None:
        scr = QApplication.primaryScreen()
        av = scr.availableGeometry() if scr else QRectF(0, 0, 1920, 1040).toRect()
        if self._dock_side in ("left", "right", "top"):
            self._enter_docked(self._dock_side, anchor_x=self._st.get("x"), anchor_y=self._st.get("y"), persist=False)
        else:
            win_w = BAR_BODY_W + BAR_SHADOW_PAD * 2
            win_h = BAR_BODY_H + BAR_SHADOW_PAD * 2
            self._is_docked = False
            self.setFixedSize(win_w, win_h)
            self._bar_inner.setGeometry(BAR_SHADOW_PAD, BAR_SHADOW_PAD, BAR_BODY_W, BAR_BODY_H)
            self._bar_inner.show()
            x = self._st.get("x")
            y = self._st.get("y")
            if x is None or y is None:
                x = av.right() - win_w - 28
                y = av.bottom() - win_h - 48
            self._move_clamped(int(x), int(y))

    def _move_clamped(self, x: int, y: int) -> None:
        scr = QApplication.screenAt(QPoint(x + self.width() // 2, y + self.height() // 2)) or QApplication.primaryScreen()
        if not scr:
            self.move(x, y)
            return
        av = scr.availableGeometry()
        nx = max(av.left() - BAR_SHADOW_PAD, min(x, av.right() - self.width() + BAR_SHADOW_PAD))
        ny = max(av.top() - BAR_SHADOW_PAD, min(y, av.bottom() - self.height() - 8))
        self.move(nx, ny)

    def _detect_edge_side(self) -> Optional[str]:
        scr = QApplication.screenAt(self.geometry().center()) or QApplication.primaryScreen()
        if not scr:
            return None
        av = scr.availableGeometry()
        dist_left = (self.x() + BAR_SHADOW_PAD) - av.left()
        dist_right = av.right() - (self.x() + self.width() - BAR_SHADOW_PAD)
        dist_top = (self.y() + BAR_SHADOW_PAD) - av.top()
        if dist_left <= EDGE_SNAP_THRESHOLD:
            return "left"
        if dist_right <= EDGE_SNAP_THRESHOLD:
            return "right"
        if dist_top <= EDGE_SNAP_THRESHOLD:
            return "top"
        return None

    def _on_fuse_step(self, val) -> None:
        t = max(0.0, min(1.0, float(val)))
        if self._fuse_from_pos is not None and self._fuse_to_pos is not None:
            nx = int(round(self._fuse_from_pos.x() + (self._fuse_to_pos.x() - self._fuse_from_pos.x()) * t))
            ny = int(round(self._fuse_from_pos.y() + (self._fuse_to_pos.y() - self._fuse_from_pos.y()) * t))
            self.move(nx, ny)
        self._pop_scale = 1.0 - 0.14 * t
        self.update()

    def _on_fuse_done(self) -> None:
        self._pop_scale = 1.0
        side = self._fuse_side
        self._fuse_from_pos = None
        self._fuse_to_pos = None
        self._fuse_side = None
        if side and not self._is_docked and not self._pressed:
            self._enter_docked(side, anchor_x=self.geometry().center().x(), anchor_y=self.geometry().center().y(), persist=True)

    def _on_pop_step(self, val) -> None:
        self._pop_scale = float(val)
        self.update()

    def _on_pop_done(self) -> None:
        self._pop_scale = 1.0
        self.update()

    def _start_fuse_to_dock(self, side: str) -> None:
        scr = QApplication.screenAt(self.geometry().center()) or QApplication.primaryScreen()
        if not scr:
            self._enter_docked(side, persist=True)
            return
        av = scr.availableGeometry()
        cx, cy = self.geometry().center().x(), self.geometry().center().y()
        if side == "left":
            to_x = av.left() - int(self.width() * 0.25)
            to_y = max(av.top(), min(cy - self.height() // 2, av.bottom() - self.height() - 8))
        elif side == "right":
            to_x = av.right() - int(self.width() * 0.75)
            to_y = max(av.top(), min(cy - self.height() // 2, av.bottom() - self.height() - 8))
        else:
            to_x = max(av.left(), min(cx - self.width() // 2, av.right() - self.width()))
            to_y = av.top() - int(self.height() * 0.25)
        self._pop_anim.stop()
        self._fuse_anim.stop()
        self._fuse_from_pos = self.pos()
        self._fuse_to_pos = QPoint(to_x, to_y)
        self._fuse_side = side
        self._fuse_anim.setStartValue(0.0)
        self._fuse_anim.setEndValue(1.0)
        self._fuse_anim.start()

    def _enter_docked(
        self,
        side: str,
        anchor_x: Optional[int] = None,
        anchor_y: Optional[int] = None,
        persist: bool = True,
    ) -> None:
        self._recollapse_timer.stop()
        self._side_collapse_timer.stop()
        self._side_expand_anim.stop()
        self._side_expand_t = 0.0
        self._side_want_expand = False
        self._side_hover_zone = None
        self._side_press_zone = None
        scr = QApplication.screenAt(self.geometry().center()) or QApplication.primaryScreen()
        av = scr.availableGeometry() if scr else QRectF(0, 0, 1920, 1040).toRect()

        self._dock_side = side
        self._is_docked = True
        self._temp_expanded_side = None
        self._dock_pull_px = 0.0
        self._dock_dragging_axis = False
        self._pop_scale = 1.0
        self._bar_inner.hide()

        if side in ("left", "right"):
            win_w = SIDE_TAB_W + SIDE_PAD
            win_h = SIDE_TAB_H + SIDE_V_PAD * 2
            self.setFixedSize(win_w, win_h)
            nx = av.x() if side == "left" else (av.x() + av.width() - win_w)
            cy = anchor_y if anchor_y is not None else (av.y() + int(av.height() * 0.56))
            ny = max(av.top() + 8, min(int(cy) - win_h // 2, av.bottom() - win_h - 12))
            self.move(nx, ny)
            self._dock_anchor_cy = self.geometry().center().y()
        else:
            win_w = TOP_TAB_W + TOP_H_PAD * 2
            win_h = TOP_TAB_H + TOP_V_PAD
            self.setFixedSize(win_w, win_h)
            cx = anchor_x if anchor_x is not None else (av.x() + av.width() // 2)
            nx = max(av.left() + 8, min(int(cx) - win_w // 2, av.right() - win_w - 8))
            self.move(nx, av.y())
            self._dock_anchor_cy = None

        if persist:
            self._st["dock_edge"] = side
            self._st["x"] = self.geometry().center().x()
            self._st["y"] = self.geometry().center().y()
            save_bar_state(self._st)
        self.update()

    def _cancel_side_hover_dwell(self, clear_triggered: bool = False) -> None:
        self._side_hover_timer.stop()
        self._side_hover_anim.stop()
        self._side_hover_armed_zone = None
        if clear_triggered:
            self._side_triggered_zone = None
        if self._side_hover_progress > 0.0:
            self._side_hover_progress = 0.0
            self.update()

    def _on_side_hover_progress(self, val) -> None:
        if self._side_hover_armed_zone in ("voice", "kb"):
            self._side_hover_progress = max(0.0, min(1.0, float(val)))
            self.update()

    def _update_side_hover_zone(self, new_zone: Optional[str]) -> None:
        if new_zone != self._side_hover_zone:
            self._side_hover_zone = new_zone
            self.setCursor(Qt.CursorShape.PointingHandCursor if new_zone else Qt.CursorShape.ArrowCursor)
            self._cancel_side_hover_dwell(clear_triggered=False)
            if self._side_triggered_zone != new_zone:
                self._side_triggered_zone = None
            if (
                self._is_docked
                and self._dock_side in ("left", "right")
                and self._side_expand_t >= 0.45
                and not self._pressed
                and not self._menu_open
                and new_zone in ("voice", "kb")
                and new_zone != self._side_triggered_zone
            ):
                self._side_hover_armed_zone = new_zone
                self._side_hover_progress = 0.0
                self._side_hover_anim.start()
                self._side_hover_timer.start()
            self.update()
        elif (
            new_zone in ("voice", "kb")
            and self._side_expand_t >= 0.45
            and self._side_hover_armed_zone is None
            and new_zone != self._side_triggered_zone
            and not self._pressed
            and not self._menu_open
        ):
            self._side_hover_armed_zone = new_zone
            self._side_hover_progress = 0.0
            self._side_hover_anim.start()
            self._side_hover_timer.start()

    def _on_side_hover_trigger(self) -> None:
        zone = self._side_hover_armed_zone
        self._side_hover_armed_zone = None
        self._side_hover_anim.stop()
        self._side_hover_progress = 0.0
        if not (self._is_docked and self._dock_side in ("left", "right")):
            self.update()
            return
        if self._pressed or self._menu_open or self._side_expand_t < 0.45:
            self.update()
            return
        if zone not in ("voice", "kb") or zone != self._side_hover_zone or zone == self._side_triggered_zone:
            self.update()
            return
        self._side_triggered_zone = zone
        self._side_last_trigger_ts = time.monotonic()
        if zone == "voice":
            self._toggle_voice()
        elif zone == "kb":
            self.toggle_keyboard()
        self.update()

    def _expand_from_dock(self, temporary: bool, cursor_global: Optional[QPoint] = None) -> None:
        self._recollapse_timer.stop()
        self._side_collapse_timer.stop()
        self._cancel_side_hover_dwell(clear_triggered=True)
        self._side_expand_anim.stop()
        self._side_expand_t = 0.0
        self._side_want_expand = False
        self._side_hover_zone = None
        self._side_press_zone = None
        prev_side = self._dock_side or "right"
        cx, cy = self.geometry().center().x(), self.geometry().center().y()
        scr = QApplication.screenAt(cursor_global or self.geometry().center()) or QApplication.primaryScreen()
        av = scr.availableGeometry() if scr else None

        self._is_docked = False
        self._dock_pull_px = 0.0
        self._dock_dragging_axis = False
        if temporary:
            self._temp_expanded_side = prev_side
        else:
            self._temp_expanded_side = None
            self._dock_side = None

        win_w = BAR_BODY_W + BAR_SHADOW_PAD * 2
        win_h = BAR_BODY_H + BAR_SHADOW_PAD * 2
        self.setFixedSize(win_w, win_h)
        self._bar_inner.setGeometry(BAR_SHADOW_PAD, BAR_SHADOW_PAD, BAR_BODY_W, BAR_BODY_H)
        self._bar_inner.show()

        if cursor_global is not None:
            bx = cursor_global.x() - win_w // 2
            by = cursor_global.y() - win_h // 2
            self._move_clamped(bx, by)
            self._drag_origin = QPoint(win_w // 2, win_h // 2)
            self._moved_far = True
        elif av is not None:
            if prev_side == "left":
                bx = av.left() + 6
                by = cy - win_h // 2
            elif prev_side == "right":
                bx = av.right() - win_w - 6
                by = cy - win_h // 2
            else:
                bx = cx - win_w // 2
                by = av.top() + 6
            self._move_clamped(bx, by)

        if not temporary:
            self._st["dock_edge"] = None
            self._st["x"] = self.x()
            self._st["y"] = self.y()
            save_bar_state(self._st)

        self._fuse_anim.stop()
        self._pop_anim.stop()
        self._pop_scale = 0.84
        self._pop_anim.setStartValue(0.84)
        self._pop_anim.setEndValue(1.0)
        self._pop_anim.start()
        self.update()

    def _on_recollapse_timeout(self) -> None:
        if self._temp_expanded_side and not self._is_docked and not self._pressed:
            if not self.frameGeometry().contains(QCursor.pos()):
                self._start_fuse_to_dock(self._temp_expanded_side)

    def _side_body_height(self) -> float:
        return float(SIDE_TAB_H) + (float(SIDE_TAB_EXPAND_H) - float(SIDE_TAB_H)) * self._side_expand_t

    def _side_card_rect(self) -> QRectF:
        pull = max(0.0, min(11.0, float(self._dock_pull_px)))
        v_stretch = 2.5 if self._dock_dragging_axis else 0.0
        body_w = float(SIDE_TAB_W) + pull
        body_h = self._side_body_height() + v_stretch
        card_x = 0.0 if self._dock_side == "left" else (float(self.width()) - body_w)
        card_y = (float(self.height()) - body_h) / 2.0
        return QRectF(card_x, card_y, body_w, body_h)

    def _resize_side_window_centered(self, win_h: int) -> None:
        if self._dock_side not in ("left", "right"):
            return
        win_w = SIDE_TAB_W + SIDE_PAD
        scr = QApplication.screenAt(self.geometry().center()) or QApplication.primaryScreen()
        av = scr.availableGeometry() if scr else QRectF(0, 0, 1920, 1040).toRect()
        cy = self._dock_anchor_cy if self._dock_anchor_cy is not None else self.geometry().center().y()
        nx = av.x() if self._dock_side == "left" else (av.x() + av.width() - win_w)
        ny = max(av.top() + 8, min(int(cy) - win_h // 2, av.bottom() - win_h - 12))
        if self.height() != win_h or self.width() != win_w:
            self.setFixedSize(win_w, win_h)
        if self.x() != nx or self.y() != ny:
            self.move(nx, ny)

    def _start_side_hover_expand(self) -> None:
        if not (self._is_docked and self._dock_side in ("left", "right")):
            return
        self._side_collapse_timer.stop()
        self._side_want_expand = True
        exp_h = SIDE_TAB_EXPAND_H + SIDE_V_PAD * 2
        if self.height() < exp_h:
            self._dock_anchor_cy = self.geometry().center().y()
            self._resize_side_window_centered(exp_h)
        if self._side_expand_t >= 0.999:
            self._side_expand_t = 1.0
            self.update()
            return
        self._side_expand_anim.stop()
        self._side_expand_anim.setDuration(max(80, int(170 * (1.0 - self._side_expand_t))))
        self._side_expand_anim.setStartValue(self._side_expand_t)
        self._side_expand_anim.setEndValue(1.0)
        self._side_expand_anim.start()

    def _start_side_hover_collapse(self) -> None:
        if not (self._is_docked and self._dock_side in ("left", "right")):
            return
        self._side_want_expand = False
        self._side_hover_zone = None
        self._cancel_side_hover_dwell(clear_triggered=True)
        if self._side_expand_t <= 0.001:
            self._side_expand_t = 0.0
            self._resize_side_window_centered(SIDE_TAB_H + SIDE_V_PAD * 2)
            self.update()
            return
        self._side_expand_anim.stop()
        self._side_expand_anim.setDuration(max(80, int(155 * self._side_expand_t)))
        self._side_expand_anim.setStartValue(self._side_expand_t)
        self._side_expand_anim.setEndValue(0.0)
        self._side_expand_anim.start()

    def _on_side_expand_step(self, val) -> None:
        self._side_expand_t = max(0.0, min(1.0, float(val)))
        self.update()

    def _on_side_expand_done(self) -> None:
        if not self._is_docked or self._dock_side not in ("left", "right"):
            return
        if not self._side_want_expand and self._side_expand_t <= 0.005:
            self._side_expand_t = 0.0
            self._resize_side_window_centered(SIDE_TAB_H + SIDE_V_PAD * 2)
        self.update()

    def _on_side_collapse_timeout(self) -> None:
        if not (self._is_docked and self._dock_side in ("left", "right")):
            return
        if self._pressed or self._menu_open:
            return
        # 以全局鼠标位置二次核验是否真的离开卡片本体
        local_pt = self.mapFromGlobal(QCursor.pos())
        card = self._side_card_rect()
        if card.adjusted(-3.0, -3.0, 3.0, 3.0).contains(QPointF(local_pt)):
            self._hovered = True
            self._side_hover_zone = self._hit_side_zone(QPointF(local_pt))
            self.update()
            return
        self._hovered = False
        self._start_side_hover_collapse()

    def _hit_side_zone(self, pos: QPointF) -> Optional[str]:
        if not (self._is_docked and self._dock_side in ("left", "right")):
            return None
        card = self._side_card_rect()
        if not card.adjusted(-4.0, -2.0, 4.0, 2.0).contains(pos):
            return None
        if self._side_expand_t < 0.45:
            return "logo"
        cy = card.center().y()
        dy = pos.y() - cy
        if dy <= -18.0:
            return "voice"
        if dy >= 18.0:
            return "kb"
        return "logo"

    def _shutdown_ime_watcher(self) -> None:
        try:
            self._ime_poll_timer.stop()
        except Exception:
            pass
        try:
            self._shift_watcher.stop()
        except Exception:
            pass

    def _apply_zh_mode(self, is_zh: bool, persist: bool = True) -> None:
        new_zh = bool(is_zh)
        old_zh = bool(self._st.get("zh_mode", True))
        self._st["zh_mode"] = new_zh
        self._btn_lang.set_svg("lang_zh" if new_zh else "lang_en")
        if new_zh != old_zh:
            if persist:
                save_bar_state(self._st)
            _send_kb_udp(f"lang_state:{1 if new_zh else 0}")

    def _poll_real_lang_state(self) -> None:
        real_zh, cls_name, _is_zh_layout = _query_foreground_ime_state(skip_pid=self._my_pid)
        if cls_name:
            self._ime_last_cls = cls_name
        if real_zh is None:
            return
        cur_zh = bool(self._st.get("zh_mode", True))
        if real_zh != cur_zh:
            if cls_name:
                self._ime_live_classes.add(cls_name)
            self._apply_zh_mode(real_zh, persist=True)

    def _verify_lang_after_action(self, seq: int, before_zh: Optional[bool], cls_name: str, is_zh_layout: bool, fallback_zh: bool, is_final: bool) -> None:
        if seq != self._ime_toggle_seq:
            return
        after_zh, cur_cls, cur_zh_layout = _query_foreground_ime_state(skip_pid=self._my_pid)
        eff_cls = cur_cls or cls_name
        if after_zh is not None and before_zh is not None and after_zh != before_zh:
            if eff_cls:
                self._ime_live_classes.add(eff_cls)
            self._apply_zh_mode(after_zh, persist=True)
            return
        if not is_final:
            return
        if after_zh is None:
            if is_zh_layout or cur_zh_layout:
                self._apply_zh_mode(fallback_zh, persist=True)
            return
        if eff_cls in self._ime_live_classes:
            self._apply_zh_mode(after_zh, persist=True)
        elif cur_zh_layout:
            # 尚未验证此窗口类是否通过 WM_IME_CONTROL 暴露切换结果时，兜底翻转一次，后续轮询仍可自动纠偏
            self._apply_zh_mode(fallback_zh, persist=True)

    def _on_physical_lang_key_tap(self, kind: str) -> None:
        cur_now, cls_name, is_zh_layout = _query_foreground_ime_state(skip_pid=self._my_pid)
        if cls_name:
            self._ime_last_cls = cls_name
        if not is_zh_layout and cur_now is False:
            return
        cur_zh = bool(self._st.get("zh_mode", True))
        # 若信号抵达主线程时小狼毫已完成切换，直接同步真实新状态并标记该窗口支持直读
        if cur_now is not None and cur_now != cur_zh:
            if cls_name:
                self._ime_live_classes.add(cls_name)
            self._apply_zh_mode(cur_now, persist=True)
            return
        self._ime_toggle_seq += 1
        seq = self._ime_toggle_seq
        ref_before = cur_now if cur_now is not None else cur_zh
        fallback_zh = not cur_zh
        QTimer.singleShot(45, lambda: self._verify_lang_after_action(seq, ref_before, cls_name, is_zh_layout, fallback_zh, False))
        QTimer.singleShot(160, lambda: self._verify_lang_after_action(seq, ref_before, cls_name, is_zh_layout, fallback_zh, True))

    def _toggle_lang(self) -> None:
        before_zh, cls_name, is_zh_layout = _query_foreground_ime_state(skip_pid=self._my_pid)
        cur_zh = bool(self._st.get("zh_mode", True))
        ref_before = before_zh if before_zh is not None else cur_zh
        fallback_zh = not ref_before
        self._ime_toggle_seq += 1
        seq = self._ime_toggle_seq
        send_vk_tap(0x10)
        QTimer.singleShot(55, lambda: self._verify_lang_after_action(seq, ref_before, cls_name, is_zh_layout, fallback_zh, False))
        QTimer.singleShot(170, lambda: self._verify_lang_after_action(seq, ref_before, cls_name, is_zh_layout, fallback_zh, True))

    def _toggle_punct(self) -> None:
        send_vk_combo(0xBE, ["ctrl"])
        self._st["zh_punct"] = not self._st.get("zh_punct", True)
        self._btn_punct.set_svg("punct_zh" if self._st["zh_punct"] else "punct_en")
        save_bar_state(self._st)

    def _on_voice_level(self, lvl: float) -> None:
        self._dock_voice_level = max(0.0, min(1.0, float(lvl)))
        self._voice_hud.set_level(self._dock_voice_level)

    def _on_voice_status(self, msg: str) -> None:
        txt = (msg or "").strip()
        if not txt or txt.startswith("已上屏"):
            return
        is_err = not ("剪贴板" in txt or "已自动轮切" in txt or "已取消管理员" in txt) or ("未改动剪贴板" in txt) or ("权限较高" in txt) or ("不完整" in txt) or ("拒绝模拟输入" in txt)
        self._voice_toast.set_theme(self._dn)
        self._voice_toast.show_message(txt, is_error=is_err, duration_ms=4800 if is_err else 4200)

    def _on_voice_commit_error(self, detail: object) -> None:
        if not isinstance(detail, dict):
            return
        if not detail.get("can_elevate") or is_current_process_elevated():
            return
        proc = str(detail.get("proc_name") or "目标软件").strip()
        if proc in self._elev_dismissed_procs:
            return
        if self._elev_popup is not None and self._elev_popup.isVisible():
            return

        def _dismiss() -> None:
            self._elev_dismissed_procs.add(proc)

        def _confirm() -> None:
            self._relaunch_bar_elevated()

        self._elev_popup = ElevationConfirmPopup(self._dn, proc, _confirm, _dismiss)
        self._elev_popup.show()
        self._elev_popup.raise_()
        self._elev_popup.activateWindow()

    def _relaunch_bar_elevated(self) -> None:
        exe = str(PYTHONW_EXE if PYTHONW_EXE.exists() else sys.executable)
        script = str(Path(__file__).resolve())
        kb_was_running = _is_kb_web_running()
        params = f'"{script}" --elevated-restart'
        if kb_was_running:
            params += " --relaunch-kb"
        try:
            rc = int(ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, str(RIME_DIR), 1))
        except Exception:
            rc = 0
        if rc > 32:
            if kb_was_running:
                try:
                    _send_kb_udp("quit")
                except Exception:
                    pass
            try:
                self._voice_ctrl.stop()
            except Exception:
                pass
            QTimer.singleShot(120, QApplication.quit)
        else:
            self._voice_toast.set_theme(self._dn)
            self._voice_toast.show_message("已取消管理员权限授权，悬浮条继续保持普通权限", is_error=False, duration_ms=4200)

    def _step_dock_voice_anim(self) -> None:
        self._dock_voice_tick += 1
        if self._is_docked or self._voice_active:
            if self._voice_active:
                self._btn_voice.update()
            self.update()
        else:
            self._dock_voice_timer.stop()

    def _apply_voice_ui_state(self, active: bool, broadcast_kb: bool = True) -> None:
        self._voice_active = bool(active)
        self._btn_voice.set_svg("voice_wave" if self._voice_active else "voice_mic")
        self._btn_voice.set_active(self._voice_active)
        if self._voice_active:
            if not self._dock_voice_timer.isActive():
                self._dock_voice_timer.start()
        else:
            self._dock_voice_timer.stop()
            self._dock_voice_level = 0.0
        self.update()
        if broadcast_kb:
            _send_kb_udp("voice_state:1" if self._voice_active else "voice_state:0")

    def _read_voice_cfg(self) -> Tuple[str, str]:
        provider, mode = "moss", "free"
        try:
            if HUB_CFG.exists():
                d = json.loads(HUB_CFG.read_text(encoding="utf-8"))
                provider = str(d.get("voice_provider") or "moss")
                mode = str(d.get("voice_mode") or "free")
        except Exception:
            pass
        return provider, mode

    def _toggle_voice(self) -> None:
        if self._voice_ctrl.is_active:
            self._voice_ctrl.stop()
            return
        provider, mode = self._read_voice_cfg()
        ok = self._voice_ctrl.start(provider=provider, mode=mode)
        if not ok:
            self._apply_voice_ui_state(False, broadcast_kb=True)

    def begin_drag_from_child(self, gpos: QPoint) -> None:
        if self._fuse_anim.state() == QVariantAnimation.State.Running:
            self._fuse_anim.stop()
            self._pop_scale = 1.0
            self._fuse_side = None
        self._press_global = gpos
        self._drag_origin = gpos - self.frameGeometry().topLeft()
        self._moved_far = False

    def enter_drag_from_child(self) -> None:
        self._pressed = True
        self._moved_far = True
        self._temp_expanded_side = None
        self.update()

    def update_drag_from_child(self, gpos: QPoint) -> None:
        if self._drag_origin is not None:
            self._temp_expanded_side = None
            tgt = gpos - self._drag_origin
            self._move_clamped(tgt.x(), tgt.y())

    def cancel_drag_from_child(self) -> None:
        self._pressed = False
        self._moved_far = False
        self._drag_origin = None
        self._press_global = None

    def end_drag_from_child(self) -> None:
        self._pressed = False
        self._drag_origin = None
        self._press_global = None
        self._moved_far = False
        self.update()
        side = self._detect_edge_side()
        if side:
            self._start_fuse_to_dock(side)
        else:
            self._dock_side = None
            self._st["dock_edge"] = None
            self._st["x"] = self.x()
            self._st["y"] = self.y()
            save_bar_state(self._st)

    def _toggle_kb_sound(self) -> None:
        self._st["kb_sound"] = not bool(self._st.get("kb_sound", True))
        save_bar_state(self._st)
        _send_kb_udp("sound:1" if self._st["kb_sound"] else "sound:0")

    def _ensure_kb(self) -> XuanjinSoftKeyboard:
        if self._kb is None:
            self._kb = XuanjinSoftKeyboard(
                self._dn,
                sound_getter=lambda: bool(self._st.get("kb_sound", True)),
                on_toggle_sound=self._toggle_kb_sound,
            )
        return self._kb

    def show_keyboard(self) -> None:
        if _is_kb_web_running():
            _send_kb_udp("show")
        elif KB_WEB_SCRIPT.exists():
            exe = str(PYTHONW_EXE if PYTHONW_EXE.exists() else sys.executable)
            subprocess.Popen([exe, str(KB_WEB_SCRIPT), "--show"], cwd=str(RIME_DIR), close_fds=True)

    def toggle_keyboard(self) -> None:
        if _is_kb_web_running():
            _send_kb_udp("toggle")
        elif KB_WEB_SCRIPT.exists():
            exe = str(PYTHONW_EXE if PYTHONW_EXE.exists() else sys.executable)
            subprocess.Popen([exe, str(KB_WEB_SCRIPT)], cwd=str(RIME_DIR), close_fds=True)

    def _open_hub(self) -> None:
        if _is_hub_running():
            _send_hub_udp("toggle")
        elif HUB_SCRIPT.exists():
            exe = str(PYTHONW_EXE if PYTHONW_EXE.exists() else sys.executable)
            subprocess.Popen([exe, str(HUB_SCRIPT)], cwd=str(RIME_DIR), close_fds=True)
        elif HUB_VBS.exists():
            subprocess.Popen(["wscript.exe", str(HUB_VBS)], close_fds=True)

    def nativeEvent(self, eventType, message):
        handled, res = handle_no_activate_native(eventType, message)
        if handled:
            return True, res
        return super().nativeEvent(eventType, message)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(self)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._recollapse_timer.stop()
        if self._is_docked and self._dock_side in ("left", "right"):
            self._start_side_hover_expand()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._side_hover_zone = None
        self._cancel_side_hover_dwell(clear_triggered=True)
        if self._temp_expanded_side and not self._is_docked and not self._pressed:
            self._recollapse_timer.start()
        elif self._is_docked and self._dock_side in ("left", "right") and not self._pressed and not self._menu_open:
            self._side_collapse_timer.start()
        self.update()
        super().leaveEvent(event)

    def event(self, ev):
        if ev.type() == QEvent.Type.HoverMove and self._is_docked and self._dock_side in ("left", "right") and not self._pressed:
            pos = ev.position()
            new_zone = self._hit_side_zone(pos)
            self._update_side_hover_zone(new_zone)
        return super().event(ev)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._fuse_anim.state() == QVariantAnimation.State.Running:
                self._fuse_anim.stop()
                self._pop_scale = 1.0
                self._fuse_side = None
            self._side_collapse_timer.stop()
            self._cancel_side_hover_dwell(clear_triggered=False)
            self._pressed = True
            self._moved_far = False
            self._dock_pull_px = 0.0
            self._dock_dragging_axis = False
            self._press_global = event.globalPosition().toPoint()
            self._dock_start_pos = self.pos()
            self._drag_origin = self._press_global - self.frameGeometry().topLeft()
            if self._is_docked and self._dock_side in ("left", "right"):
                self._side_press_zone = self._hit_side_zone(event.position())
            else:
                self._side_press_zone = None
            self.update()
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_origin is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            cur = event.globalPosition().toPoint()
            if self._press_global is not None and (cur - self._press_global).manhattanLength() >= 6:
                self._moved_far = True

            if self._is_docked and self._dock_side in ("left", "right", "top") and self._press_global is not None and self._dock_start_pos is not None:
                dx = cur.x() - self._press_global.x()
                dy = cur.y() - self._press_global.y()
                if self._dock_side == "left":
                    inward = dx
                elif self._dock_side == "right":
                    inward = -dx
                else:
                    inward = dy

                if inward >= DETACH_PULL_THRESHOLD:
                    self._expand_from_dock(temporary=False, cursor_global=cur)
                else:
                    scr = QApplication.screenAt(cur) or QApplication.primaryScreen()
                    if scr and self._moved_far:
                        av = scr.availableGeometry()
                        self._dock_dragging_axis = True
                        if self._dock_side in ("left", "right"):
                            nx = av.x() if self._dock_side == "left" else (av.x() + av.width() - self.width())
                            ny = max(av.top() + 8, min(self._dock_start_pos.y() + dy, av.bottom() - self.height() - 12))
                            self.move(nx, ny)
                        else:
                            nx = max(av.left() + 8, min(self._dock_start_pos.x() + dx, av.right() - self.width() - 8))
                            self.move(nx, av.y())
                    if inward > 4:
                        self._dock_pull_px = 10.5 * (1.0 - math.exp(-(inward - 4.0) / 14.0))
                    else:
                        self._dock_pull_px = 0.0
                    self.update()
            elif self._moved_far:
                self._temp_expanded_side = None
                tgt = cur - self._drag_origin
                self._move_clamped(tgt.x(), tgt.y())
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = False
            was_drag = self._moved_far
            self._drag_origin = None
            self._press_global = None
            self._dock_start_pos = None
            self._moved_far = False

            if self._is_docked:
                zone = self._side_press_zone
                self._side_press_zone = None
                self._dock_pull_px = 0.0
                self._dock_dragging_axis = False
                if was_drag:
                    self._dock_anchor_cy = self.geometry().center().y()
                    self._st["dock_edge"] = self._dock_side
                    self._st["x"] = self.geometry().center().x()
                    self._st["y"] = self.geometry().center().y()
                    save_bar_state(self._st)
                    self.update()
                elif self._dock_side in ("left", "right") and zone == "voice":
                    if not (zone == self._side_triggered_zone and (time.monotonic() - self._side_last_trigger_ts) < 0.65):
                        self._side_triggered_zone = zone
                        self._side_last_trigger_ts = time.monotonic()
                        self._toggle_voice()
                elif self._dock_side in ("left", "right") and zone == "kb":
                    if not (zone == self._side_triggered_zone and (time.monotonic() - self._side_last_trigger_ts) < 0.65):
                        self._side_triggered_zone = zone
                        self._side_last_trigger_ts = time.monotonic()
                        self.toggle_keyboard()
                else:
                    self._expand_from_dock(temporary=True)
            else:
                self.update()
                if was_drag:
                    side = self._detect_edge_side()
                    if side:
                        self._start_fuse_to_dock(side)
                    else:
                        self._dock_side = None
                        self._st["dock_edge"] = None
                        self._st["x"] = self.x()
                        self._st["y"] = self.y()
                        save_bar_state(self._st)
            event.accept()

    def _show_context_menu(self, gpos: QPoint) -> None:
        menu = QMenu(self)
        tk = THEME_TOKENS[self._dn]
        menu.setStyleSheet(
            f"QMenu {{ background: {tk['bg_top']}; color: {tk['key_fg']}; border: 1px solid {tk['border']}; "
            f"border-radius: 8px; padding: 4px; font-family: 'LXGW WenKai'; font-size: 12px; }}"
            f"QMenu::item {{ padding: 6px 16px; border-radius: 5px; }}"
            f"QMenu::item:selected {{ background: {tk['bg_bot']}; color: {tk['accent']}; }}"
        )
        act_kb = QAction("打开 / 收起 素玄软键盘", menu)
        act_kb.triggered.connect(self.toggle_keyboard)
        menu.addAction(act_kb)

        act_hub = QAction("打开小狼毫输入法中枢", menu)
        act_hub.triggered.connect(self._open_hub)
        menu.addAction(act_hub)

        if self._is_docked:
            act_undock = QAction("脱离贴边（自由悬浮）", menu)
            act_undock.triggered.connect(lambda: self._expand_from_dock(temporary=False))
            menu.addAction(act_undock)
        else:
            act_dock_r = QAction("靠右贴边收起", menu)
            act_dock_r.triggered.connect(lambda: self._start_fuse_to_dock("right"))
            menu.addAction(act_dock_r)

        menu.addSeparator()
        if is_current_process_elevated():
            act_elev = QAction("当前已处于管理员权限", menu)
            act_elev.setEnabled(False)
            menu.addAction(act_elev)
        else:
            act_elev = QAction("以管理员身份重启（适配管理员窗口）", menu)
            act_elev.triggered.connect(self._relaunch_bar_elevated)
            menu.addAction(act_elev)

        act_quit = QAction("退出悬浮状态栏", menu)
        act_quit.triggered.connect(lambda: (_send_kb_udp("quit"), QApplication.quit()))
        menu.addAction(act_quit)
        self._menu_open = True
        self._side_collapse_timer.stop()
        self._cancel_side_hover_dwell(clear_triggered=False)
        try:
            menu.exec(gpos)
        finally:
            self._menu_open = False
            if self._is_docked and self._dock_side in ("left", "right") and not self._pressed:
                self._side_collapse_timer.start()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        tk = THEME_TOKENS[self._dn]

        if self._is_docked and self._dock_side in ("left", "right"):
            self._paint_side_island(p, tk, self._dock_side)
            return
        if self._is_docked and self._dock_side == "top":
            self._paint_top_island(p, tk)
            return

        if abs(self._pop_scale - 1.0) > 0.004:
            cx, cy = self.width() / 2.0, self.height() / 2.0
            p.translate(cx, cy)
            p.scale(self._pop_scale, self._pop_scale)
            p.translate(-cx, -cy)

        rect = QRectF(BAR_SHADOW_PAD, BAR_SHADOW_PAD, BAR_BODY_W, BAR_BODY_H)
        r = BAR_RADIUS
        fill_path = QPainterPath()
        fill_path.addRoundedRect(rect, r, r)

        # 1. 与 AGY 启动台顶部灵动岛 100% 一致的 subtracted 硬朗微浮投影
        sh_fill = QPainterPath()
        sh_fill.addRoundedRect(rect.translated(1.4, 2.0), r, r)
        p.fillPath(sh_fill.subtracted(fill_path), QColor(*tk["shadow"]))

        # 2. 100% 复用顶部灵动岛同源「素玄丝缎 + 左主右辅描金云 + 右上洒金」离屏缓存底图
        scene_pix = get_island_scene_pixmap(BAR_BODY_W, BAR_BODY_H, self._dn, variant="strip")
        p.save()
        p.setClipPath(fill_path)
        if scene_pix is not None:
            p.drawPixmap(rect, scene_pix, QRectF(scene_pix.rect()))
        else:
            p.fillPath(fill_path, QColor(tk["bg_top"]))
        p.restore()

        # 3. 0.95px 顶部灵动岛同源流金细描边（玄 alpha 130 / 素 alpha 155）
        bd_c = QColor(tk["border_hi"] if self._hovered else tk["border"])
        bd_c.setAlpha(210 if self._hovered else int(tk.get("border_alpha", 140)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(bd_c, 0.95, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(fill_path)

    def _paint_side_island(self, p: QPainter, tk: Dict, side: str) -> None:
        t = max(0.0, min(1.0, float(self._side_expand_t)))
        pull = max(0.0, min(11.0, float(self._dock_pull_px)))
        pull_ratio = pull / 10.0
        v_stretch = 2.5 if self._dock_dragging_axis else 0.0
        body_w = float(SIDE_TAB_W) + pull
        body_h = self._side_body_height() + v_stretch
        card_x = 0.0 if side == "left" else (float(self.width()) - body_w)
        card_y = (float(self.height()) - body_h) / 2.0
        card_rect = QRectF(card_x, card_y, body_w, body_h)
        fill_path, stroke_path = build_side_island_paths(card_rect, side=side, radius=SIDE_CORNER_R, ear_r=SIDE_EAR_R)

        sh_dx = 1.2 if side == "left" else -1.2
        sh_fill = fill_path.translated(sh_dx, 1.8)
        p.save()
        p.setClipRect(QRectF(0.0, 0.0, float(self.width()), float(self.height())))
        p.fillPath(sh_fill.subtracted(fill_path), QColor(*tk["shadow"]))
        p.restore()

        # 100% 复用 AGY 启动台侧边灵动岛同源丝缎微云纹底图（拉伸时以同色丝缎底过渡防云纹拉变形）
        bounds = fill_path.boundingRect()
        scene_pix = get_island_scene_pixmap(
            int(round(bounds.width())),
            SIDE_TAB_H,
            self._dn,
            variant="side_left" if side == "left" else "side_right",
        )
        p.save()
        p.setClipPath(fill_path)
        p.fillPath(fill_path, QColor(tk["bg_top"]))
        if scene_pix is not None:
            if t <= 0.08:
                p.drawPixmap(bounds, scene_pix, QRectF(scene_pix.rect()))
            else:
                # 上下延伸时保持底图等比居中不拉伸，并用柔和上下暗/亮渐变融入同色丝缎底
                draw_h = min(bounds.height(), float(SIDE_TAB_H) + 8.0)
                mid_rect = QRectF(bounds.x(), bounds.center().y() - draw_h * 0.5, bounds.width(), draw_h)
                p.drawPixmap(mid_rect, scene_pix, QRectF(scene_pix.rect()))
                edge_col = QColor(tk["bg_top"])
                g_top = QLinearGradient(0, mid_rect.top(), 0, mid_rect.top() + 18.0)
                g_top.setColorAt(0.0, edge_col)
                g_top.setColorAt(1.0, QColor(edge_col.red(), edge_col.green(), edge_col.blue(), 0))
                p.fillRect(QRectF(bounds.x(), mid_rect.top(), bounds.width(), 18.0), g_top)
                g_bot = QLinearGradient(0, mid_rect.bottom() - 18.0, 0, mid_rect.bottom())
                g_bot.setColorAt(0.0, QColor(edge_col.red(), edge_col.green(), edge_col.blue(), 0))
                g_bot.setColorAt(1.0, edge_col)
                p.fillRect(QRectF(bounds.x(), mid_rect.bottom() - 18.0, bounds.width(), 18.0), g_bot)
        p.restore()

        if self._dock_dragging_axis or pull_ratio > 0.05:
            edge_x = card_rect.left() + 1.4 if side == "left" else card_rect.right() - 1.4
            rail_c = QColor(tk["border_hi"])
            rail_c.setAlpha(int(min(190, (80 if self._dock_dragging_axis else 0) + pull_ratio * 115)))
            p.setPen(QPen(rail_c, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(edge_x, card_rect.top() + 10.0), QPointF(edge_x, card_rect.bottom() - 10.0))

        voice_on = bool(self._voice_active)
        kb_on = bool(self._kb_visible)
        v_pulse = 0.5 + 0.5 * math.sin(self._dock_voice_tick * 0.14) if voice_on else 0.0
        is_day = (self._dn == "day")

        bd_c = QColor(tk["border_hi"] if (self._hovered or self._dock_dragging_axis or pull_ratio > 0.3 or t > 0.05) else tk["border"])
        if voice_on:
            bd_c = QColor("#B9892C" if is_day else "#DFB970")
            bd_c.setAlpha(int((142 if is_day else 132) + 34 * v_pulse))
            bd_w = 0.95
        else:
            bd_c.setAlpha(185 if (self._hovered or pull_ratio > 0.2 or t > 0.1) else int(tk.get("border_alpha", 140)))
            bd_w = 0.95 + (0.2 if pull_ratio > 0.3 else 0.0)
        p.setPen(QPen(bd_c, bd_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(stroke_path)

        cx = card_rect.center().x() + (-0.5 if side == "left" else 0.5)
        cy = card_rect.center().y()
        brand_col = tk.get("icon_brand", tk["icon"])
        idle_btn_col = tk["icon"]
        hover_col = tk["icon_hover"]
        g_soft_ico = "#7A4F0A" if is_day else "#FFF0BD"
        g_bright = QColor("#B9892C" if is_day else "#E8C97E")
        g_main = QColor("#9E7229" if is_day else "#DFB970")

        # 悬停延伸时绘制上下两个快捷开关（上：语音输入，下：软键盘）及细腻分隔线（统一鎏金双编码 + 悬停接触进度）
        if t > 0.04:
            item_alpha = max(0.0, min(1.0, (t - 0.12) / 0.78))
            offset_y = 14.0 + (SIDE_BTN_OFFSET_Y - 14.0) * t
            btn_s = 23.0
            ico_s = 14.5

            p.save()
            p.setClipPath(fill_path)
            p.setOpacity(item_alpha)

            # 细腻分段刻线（上/下）
            div_c = QColor(tk["border"])
            div_c.setAlpha(int(72 if is_day else 60))
            p.setPen(QPen(div_c, 0.85, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(cx - 6.5, cy - 17.5 * t), QPointF(cx + 6.5, cy - 17.5 * t))
            p.drawLine(QPointF(cx - 6.5, cy + 17.5 * t), QPointF(cx + 6.5, cy + 17.5 * t))

            # 上方按钮：语音输入（无框纯径向微光 + 悬停进度弧）
            v_cy = cy - offset_y
            v_rect = QRectF(cx - btn_s * 0.5, v_cy - btn_s * 0.5, btn_s, btn_s)
            v_hov = (self._side_hover_zone == "voice")
            v_hp = self._side_hover_progress if self._side_hover_armed_zone == "voice" else 0.0
            _draw_micro_glow_pill(p, v_rect, radius=6.5, dn=self._dn, active=voice_on, hovered=v_hov, pulse=v_pulse, hover_progress=v_hp)
            v_ico_col = g_soft_ico if voice_on else (hover_col if v_hov else idle_btn_col)
            v_ico_name = "voice_wave" if voice_on else "voice_mic"
            draw_rime_svg(p, v_ico_name, QRectF(cx - ico_s * 0.5, v_cy - ico_s * 0.5, ico_s, ico_s), v_ico_col)

            # 下方按钮：软键盘（无框纯径向微光 + 悬停进度弧）
            k_cy = cy + offset_y
            k_rect = QRectF(cx - btn_s * 0.5, k_cy - btn_s * 0.5, btn_s, btn_s)
            k_hov = (self._side_hover_zone == "kb")
            k_hp = self._side_hover_progress if self._side_hover_armed_zone == "kb" else 0.0
            _draw_micro_glow_pill(p, k_rect, radius=6.5, dn=self._dn, active=kb_on, hovered=k_hov, pulse=0.0, hover_progress=k_hp)
            k_ico_col = g_soft_ico if kb_on else (hover_col if k_hov else idle_btn_col)
            draw_rime_svg(p, "soft_keyboard", QRectF(cx - ico_s * 0.5, k_cy - ico_s * 0.5, ico_s, ico_s), k_ico_col)

            p.restore()

        # 中央徽标：悬停logo区域时以同源无框微光提示可展开完整悬浮条；MCP 连接时呈现玉金星轨与翠玉微珠
        logo_hov = (t > 0.35 and self._side_hover_zone == "logo")
        mcp_on = bool(self._mcp_connected)
        if mcp_on:
            icon_col = "#8C6214" if is_day else "#F6E2AC"
        else:
            icon_col = hover_col if (logo_hov or voice_on or (self._hovered and t <= 0.35)) else brand_col
        if logo_hov:
            _draw_micro_glow_pill(p, QRectF(cx - 11.5, cy - 11.5, 23.0, 23.0), radius=6.5, dn=self._dn, active=False, hovered=True)
        s = 17.5
        if mcp_on:
            draw_mcp_connected_aura(p, cx, cy, s, self._dn, self._mcp_tick)
        draw_rime_svg(p, "wolf_seal_vert", QRectF(cx - s / 2.0, cy - s / 2.0, s, s), icon_col)
        if mcp_on:
            draw_mcp_connected_badge(p, cx, cy, s, self._dn, self._mcp_tick)

        # 静止态（未悬停延伸）：语音开启时仅保留柔和微光点与轻量迷你声纹，不刺眼
        # 完整条与靠边展开态均保持完全一致的无框柔光效果
        if t < 0.25:
            idle_alpha = max(0.0, 1.0 - t / 0.25)
            p.save()
            p.setOpacity(idle_alpha)
            if voice_on:
                halo = QColor(g_bright)
                halo.setAlpha(int(26 + 30 * v_pulse))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawEllipse(QPointF(cx, cy - 15.0), 3.4 + 0.6 * v_pulse, 3.4 + 0.6 * v_pulse)
                dot_c = QColor(g_bright)
                dot_c.setAlpha(int(175 + 45 * v_pulse))
                p.setBrush(dot_c)
                p.drawEllipse(QPointF(cx, cy - 15.0), 1.45, 1.45)
                lvl = max(0.18, self._dock_voice_level)
                wave_c = QColor(g_main)
                wave_c.setAlpha(int(155 + 45 * v_pulse))
                p.setBrush(wave_c)
                for idx, wgt in enumerate((0.68, 1.0, 0.72)):
                    wave = 0.5 + 0.5 * math.sin(self._dock_voice_tick * 0.34 + idx * 1.4)
                    bh = max(2.4, min(7.4, 2.5 + (2.6 * wave + 3.2 * lvl) * wgt))
                    bx = cx - 4.5 + idx * 3.6
                    p.drawRoundedRect(QRectF(bx, cy + 15.5 - bh * 0.5, 1.8, bh), 0.9, 0.9)
            else:
                tick_c = QColor(icon_col)
                tick_c.setAlpha(100)
                p.setPen(QPen(tick_c, 0.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(cx - 3.0, cy - 15.0), QPointF(cx + 3.0, cy - 15.0))
                p.drawLine(QPointF(cx - 3.0, cy + 15.0), QPointF(cx + 3.0, cy + 15.0))
            p.restore()

    def _paint_top_island(self, p: QPainter, tk: Dict) -> None:
        pull = max(0.0, min(10.0, float(self._dock_pull_px)))
        body_w = float(TOP_TAB_W)
        body_h = float(TOP_TAB_H) + pull
        card_x = (float(self.width()) - body_w) / 2.0
        card_rect = QRectF(card_x, 0.0, body_w, body_h)
        fill_path, stroke_path = build_top_island_paths(card_rect, radius=TOP_CORNER_R, ear_r=TOP_EAR_R)

        p.save()
        p.setClipRect(QRectF(0.0, 0.0, float(self.width()), float(self.height())))
        p.fillPath(fill_path.translated(1.2, 1.8).subtracted(fill_path), QColor(*tk["shadow"]))
        p.restore()

        bounds = fill_path.boundingRect()
        scene_pix = get_island_scene_pixmap(int(round(bounds.width())), int(round(bounds.height())), self._dn, variant="strip")
        p.save()
        p.setClipPath(fill_path)
        if scene_pix is not None:
            p.drawPixmap(bounds, scene_pix, QRectF(scene_pix.rect()))
        else:
            p.fillPath(fill_path, QColor(tk["bg_top"]))
        p.restore()

        voice_on = bool(self._voice_active)
        v_pulse = 0.5 + 0.5 * math.sin(self._dock_voice_tick * 0.24) if voice_on else 0.0
        bd_c = QColor(tk["border_hi"] if (voice_on or self._hovered) else tk["border"])
        bd_c.setAlpha(int(175 + 75 * v_pulse) if voice_on else (215 if self._hovered else int(tk.get("border_alpha", 140))))
        p.setPen(QPen(bd_c, 1.2 if voice_on else 0.95, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(stroke_path)

        mcp_on = bool(self._mcp_connected)
        is_day = (self._dn == "day")
        if mcp_on:
            icon_col = "#8C6214" if is_day else "#F6E2AC"
        else:
            icon_col = tk["icon_hover"] if (self._hovered or voice_on) else tk.get("icon_brand", tk["icon"])
        s = 19.0
        if voice_on:
            g_bright = QColor("#C79232" if is_day else "#FAE3A8")
            icx = card_rect.center().x() - 9.0
            icy = card_rect.center().y()
            if mcp_on:
                draw_mcp_connected_aura(p, icx, icy, s * 0.90, self._dn, self._mcp_tick)
            draw_rime_svg(p, "wolf_brush", QRectF(icx - s / 2.0, icy - s / 2.0, s, s), icon_col)
            if mcp_on:
                draw_mcp_connected_badge(p, icx, icy, s * 0.90, self._dn, self._mcp_tick)
            lvl = max(0.18, self._dock_voice_level)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g_bright)
            for idx, wgt in enumerate((0.68, 1.0, 0.72)):
                wave = 0.5 + 0.5 * math.sin(self._dock_voice_tick * 0.42 + idx * 1.4)
                bh = max(3.0, min(9.5, 3.0 + (3.5 * wave + 4.2 * lvl) * wgt))
                bx = card_rect.center().x() + 5.0 + idx * 3.8
                p.drawRoundedRect(QRectF(bx, icy - bh * 0.5, 1.9, bh), 0.95, 0.95)
        else:
            icx = card_rect.center().x()
            icy = card_rect.center().y()
            if mcp_on:
                draw_mcp_connected_aura(p, icx, icy, s * 0.90, self._dn, self._mcp_tick)
            draw_rime_svg(p, "wolf_brush", QRectF(icx - s / 2.0, icy - s / 2.0, s, s), icon_col)
            if mcp_on:
                draw_mcp_connected_badge(p, icx, icy, s * 0.90, self._dn, self._mcp_tick)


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
        bar = XuanjinFloatingBar()
        kb = bar._ensure_kb()
        assert len(kb._keys) == 68, f"Expected 68 keys, got {len(kb._keys)}"
        wav = _synth_thock_wav()
        assert len(wav) > 500, "Sound synth failed"
        # 光标防漂移回归校验（针对 QQ/Electron 回车清空后的越界/右上角假光标）
        fake_fg_rect = (350, 135, 1356, 932)
        fake_elem = (370.0, 720.0, 800.0, 150.0)
        assert _is_valid_caret_rect((420.0, 760.0, 2.0, 20.0), 1, elem_rect=fake_elem, fg_rect=fake_fg_rect)
        assert not _is_valid_caret_rect((1170.0, 680.0, 2.0, 20.0), 1, elem_rect=fake_elem, fg_rect=fake_fg_rect)
        assert not _is_valid_caret_rect((float("nan"), 760.0, 2.0, 20.0), 1, elem_rect=fake_elem, fg_rect=fake_fg_rect)
        assert not _is_valid_caret_rect((420.0, 760.0, -3.0, 20.0), 1, elem_rect=fake_elem, fg_rect=fake_fg_rect)
        assert not _is_valid_caret_rect((420.0, 760.0, 120.0, 20.0), 1, elem_rect=fake_elem, fg_rect=fake_fg_rect)
        assert _is_suspicious_top_right_caret((1166.0, 724.0, 2.0, 20.0), fake_elem, (420.0, 760.0, 2.0, 20.0))
        assert _is_suspicious_top_right_caret((1166.0, 724.0, 2.0, 20.0), fake_elem, None)
        assert not _is_suspicious_top_right_caret((1166.0, 724.0, 2.0, 20.0), fake_elem, (1100.0, 724.0, 2.0, 20.0))
        assert not _is_suspicious_top_right_caret((1166.0, 780.0, 2.0, 20.0), fake_elem, (420.0, 780.0, 2.0, 20.0))
        assert not _is_suspicious_top_right_caret((660.0, 102.0, 2.0, 20.0), (370.0, 100.0, 300.0, 28.0), None)
        _get_caret_rect_uia(expected_pid=0)
        bar.close()
        kb.close()
        print("BAR_V4_SELF_TEST_OK")
        return 0

    _install_crash_guard("rime_bar")
    mutex_name = "Global\\RimeXuanjinFloatingBarMutex_v4"
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.CreateMutexW.restype = wintypes.HANDLE
    _elev_restart = "--elevated-restart" in sys.argv
    h = _k32.CreateMutexW(None, False, mutex_name)
    _err = ctypes.get_last_error()
    if _elev_restart and ((not h) or _err in (5, 183)):
        _deadline = time.monotonic() + 5.0
        while time.monotonic() < _deadline:
            time.sleep(0.15)
            h = _k32.CreateMutexW(None, False, mutex_name)
            _err = ctypes.get_last_error()
            if h and _err not in (5, 183):
                break
    if (not h) or _err in (5, 183):
        if "--open-kb" in sys.argv:
            try:
                import socket
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.sendto(b"open_kb", ("127.0.0.1", BAR_SYNC_PORT))
                s.close()
            except Exception:
                pass
        return 0

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    bar = XuanjinFloatingBar()
    bar.show()
    if "--relaunch-kb" in sys.argv:
        QTimer.singleShot(350, bar.show_keyboard)
    if "--open-kb" in sys.argv:
        bar.show_keyboard()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
