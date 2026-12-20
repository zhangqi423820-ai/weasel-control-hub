"""素玄 · 微软传统 5 行原生超轻量软键盘（零 Chromium 引擎、原生 PySide6 预烘焙缓存、内存仅 ~45MB、零抢焦点）.

- 100% 原生 PySide6 QPainter + 2x HiDPI 预烘焙云纹底图，彻底移除 QtWebEngine/Chromium，内存降低 95%+，静置 CPU 0%。
- 所有设置统一收口至「小狼毫输入法中枢」(rime_hub.py)，本窗体零右键设置菜单。
- 零抢焦点：WindowDoesNotAcceptFocus + WS_EX_NOACTIVATE + WM_MOUSEACTIVATE -> MA_NOACTIVATE + 硬件扫描码 SendInput。
- 5 档机械轴体与 2 档划过音效全部在内存中预合成原生 WAV，通过 Win32 winmm 零延迟播放。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import io
import json
import math
import random
import socket
import struct
import sys
import time
import wave
import winreg
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtNetwork import QHostAddress, QUdpSocket
from PySide6.QtWidgets import QApplication, QWidget

from rime_icons import draw_rime_svg

RIME_DIR = Path(__file__).resolve().parent
HUB_CFG = RIME_DIR / "hub_state.json"
BAR_CFG = RIME_DIR / "bar_state.json"
ASSETS_DIR = RIME_DIR / "assets"
BAR_SYNC_PORT = 47891
KB_UDP_PORT = 47892

# 以原 90% 视觉尺寸（767 x 234）作为新的 100% 标准基准，支持 50% ~ 150% 清晰无损缩放
BASE_W = 768
BASE_H = 236

user32 = ctypes.windll.user32
winmm = ctypes.windll.winmm

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3

SND_MEMORY = 0x0004
SND_ASYNC = 0x0001
SND_NODEFAULT = 0x0002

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


def read_hub_settings() -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "dn": "night",
        "switch": "brown",
        "hover_snd": "silk",
        "fx": "off",
        "scale_pct": 100,
    }
    try:
        if HUB_CFG.exists():
            d = json.loads(HUB_CFG.read_text(encoding="utf-8"))
            mode = str(d.get("appearance_mode", "night"))
            out["dn"] = mode if mode in ("day", "night") else read_windows_system_theme()
            sw = str(d.get("kb_switch", "brown"))
            if sw in ("brown", "blue", "red", "game", "silent"):
                out["switch"] = sw
            hs = str(d.get("kb_hover_snd", "silk"))
            if hs in ("silk", "tick", "off"):
                out["hover_snd"] = hs
            fx = str(d.get("kb_fx", "off"))
            if fx in ("off", "gold_spark", "ink_ripple"):
                out["fx"] = fx
            sc = int(d.get("kb_scale_pct", 100))
            out["scale_pct"] = max(50, min(150, sc))
    except Exception:
        pass
    return out


def load_kb_pos() -> Optional[Tuple[int, int]]:
    try:
        if BAR_CFG.exists():
            d = json.loads(BAR_CFG.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("kb_x") is not None and d.get("kb_y") is not None:
                return int(d["kb_x"]), int(d["kb_y"])
    except Exception:
        pass
    return None


def save_kb_pos(x: int, y: int) -> None:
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


# ── 原生零依赖内存 WAV 机械轴体音效合成器 ────────────────────────────────────
class MechanicalSoundBank:
    """启动时在内存预合成 5 档机械轴体与 2 档划过 WAV 缓冲，点击时经 Win32 winmm 零延迟异步播放。"""

    SR = 22050

    def __init__(self) -> None:
        self._bufs: Dict[str, bytes] = {}
        self._ready = False
        self._build_all()

    def _make_wav(self, samples: List[float]) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.SR)
            pcm = bytearray(len(samples) * 2)
            for i, s in enumerate(samples):
                v = int(max(-1.0, min(1.0, s)) * 32767)
                struct.pack_into("<h", pcm, i * 2, v)
            wf.writeframes(bytes(pcm))
        return buf.getvalue()

    def _synth(self, dur: float, layers: List[Tuple[str, float, float, float, float, float]]) -> bytes:
        """合成短促机械瞬态音效。layer=(kind, f0, f1, delay, length, gain)."""
        n = max(64, int(self.SR * dur))
        out = [0.0] * n
        rng = random.Random(42)
        for kind, f0, f1, delay, length, gain in layers:
            i0 = int(self.SR * delay)
            ln = max(12, int(self.SR * length))
            phase = 0.0
            lp = 0.0
            alpha = min(0.98, max(0.05, (2.0 * math.pi * f0) / (self.SR + 2.0 * math.pi * f0)))
            for k in range(ln):
                idx = i0 + k
                if idx >= n:
                    break
                t = k / float(ln)
                env = (k / max(1.0, self.SR * 0.0012)) if k < self.SR * 0.0012 else math.exp(-5.2 * t)
                if kind == "noise":
                    w = rng.uniform(-1.0, 1.0)
                    lp += alpha * (w - lp)
                    hp = w - lp * 0.65
                    out[idx] += hp * env * gain
                else:
                    freq = f0 * ((f1 / max(1.0, f0)) ** t)
                    phase += 2.0 * math.pi * freq / self.SR
                    val = math.sin(phase) if kind == "sine" else (2.0 / math.pi) * math.asin(math.sin(phase))
                    out[idx] += val * env * gain
        return self._make_wav(out)

    def _build_all(self) -> None:
        # 1. 茶轴：温润微段落 + 轻脆触底
        self._bufs["down_brown_s"] = self._synth(0.032, [
            ("noise", 3600, 2200, 0.0, 0.011, 0.34),
            ("tri", 420, 185, 0.002, 0.022, 0.24),
        ])
        self._bufs["down_brown_b"] = self._synth(0.036, [
            ("noise", 2600, 1600, 0.0, 0.014, 0.38),
            ("tri", 295, 130, 0.002, 0.026, 0.30),
        ])
        # 2. 青轴：清脆金属弹片双相 click + 触底
        self._bufs["down_blue_s"] = self._synth(0.030, [
            ("noise", 6200, 4200, 0.0, 0.007, 0.42),
            ("sine", 2500, 1450, 0.0, 0.009, 0.20),
            ("tri", 360, 175, 0.004, 0.018, 0.20),
        ])
        self._bufs["down_blue_b"] = self._synth(0.034, [
            ("noise", 5600, 3800, 0.0, 0.008, 0.45),
            ("sine", 2200, 1280, 0.0, 0.010, 0.22),
            ("tri", 265, 125, 0.004, 0.022, 0.26),
        ])
        # 3. 红轴：高润线性闷润低频
        self._bufs["down_red_s"] = self._synth(0.032, [
            ("noise", 1350, 900, 0.0, 0.014, 0.22),
            ("sine", 260, 128, 0.0, 0.024, 0.30),
        ])
        self._bufs["down_red_b"] = self._synth(0.036, [
            ("noise", 980, 700, 0.0, 0.016, 0.26),
            ("sine", 195, 92, 0.0, 0.028, 0.36),
        ])
        # 4. 游戏打击：低频下潜 + 晶石清脆泛音
        self._bufs["down_game_s"] = self._synth(0.042, [
            ("tri", 225, 64, 0.0, 0.032, 0.42),
            ("sine", 1320, 1880, 0.002, 0.022, 0.16),
            ("noise", 4200, 2800, 0.0, 0.010, 0.30),
        ])
        self._bufs["down_game_b"] = self._synth(0.048, [
            ("tri", 175, 48, 0.0, 0.040, 0.48),
            ("sine", 980, 1480, 0.002, 0.024, 0.18),
            ("noise", 3300, 2200, 0.0, 0.012, 0.34),
        ])
        # 5. 划过音效
        self._bufs["hover_silk"] = self._synth(0.010, [("noise", 2900, 2200, 0.0, 0.007, 0.10)])
        self._bufs["hover_tick"] = self._synth(0.010, [
            ("noise", 4800, 3600, 0.0, 0.005, 0.15),
            ("sine", 1650, 980, 0.0, 0.006, 0.07),
        ])
        self._ready = True

    def play(self, key: str) -> None:
        buf = self._bufs.get(key)
        if not buf:
            return
        try:
            winmm.PlaySoundW(buf, None, SND_MEMORY | SND_ASYNC | SND_NODEFAULT)
        except Exception:
            pass


# ── 微软传统 5 行布局矩阵 ────────────────────────────────────────────────────
KEY_ROWS: List[List[Dict[str, Any]]] = [
    [
        {"lbl": "Esc", "vk": 0x1B, "u": 1.15, "mod": True},
        {"lbl": "`", "sub": "~", "vk": 0xC0, "u": 1.0},
        {"lbl": "1", "sub": "!", "vk": 0x31, "fnLbl": "F1", "fnVk": 0x70, "u": 1.0},
        {"lbl": "2", "sub": "@", "vk": 0x32, "fnLbl": "F2", "fnVk": 0x71, "u": 1.0},
        {"lbl": "3", "sub": "#", "vk": 0x33, "fnLbl": "F3", "fnVk": 0x72, "u": 1.0},
        {"lbl": "4", "sub": "$", "vk": 0x34, "fnLbl": "F4", "fnVk": 0x73, "u": 1.0},
        {"lbl": "5", "sub": "%", "vk": 0x35, "fnLbl": "F5", "fnVk": 0x74, "u": 1.0},
        {"lbl": "6", "sub": "^", "vk": 0x36, "fnLbl": "F6", "fnVk": 0x75, "u": 1.0},
        {"lbl": "7", "sub": "&", "vk": 0x37, "fnLbl": "F7", "fnVk": 0x76, "u": 1.0},
        {"lbl": "8", "sub": "*", "vk": 0x38, "fnLbl": "F8", "fnVk": 0x77, "u": 1.0},
        {"lbl": "9", "sub": "(", "vk": 0x39, "fnLbl": "F9", "fnVk": 0x78, "u": 1.0},
        {"lbl": "0", "sub": ")", "vk": 0x30, "fnLbl": "F10", "fnVk": 0x79, "u": 1.0},
        {"lbl": "-", "sub": "_", "vk": 0xBD, "fnLbl": "F11", "fnVk": 0x7A, "u": 1.0},
        {"lbl": "=", "sub": "+", "vk": 0xBB, "fnLbl": "F12", "fnVk": 0x7B, "u": 1.0},
        {"icon": "bksp", "vk": 0x08, "u": 1.85, "mod": True, "big": True},
    ],
    [
        {"lbl": "Tab", "vk": 0x09, "u": 1.50, "mod": True, "big": True},
        {"lbl": "q", "vk": 0x51, "u": 1.0}, {"lbl": "w", "vk": 0x57, "u": 1.0}, {"lbl": "e", "vk": 0x45, "u": 1.0},
        {"lbl": "r", "vk": 0x52, "u": 1.0}, {"lbl": "t", "vk": 0x54, "u": 1.0}, {"lbl": "y", "vk": 0x59, "u": 1.0},
        {"lbl": "u", "vk": 0x55, "u": 1.0}, {"lbl": "i", "vk": 0x49, "u": 1.0}, {"lbl": "o", "vk": 0x4F, "u": 1.0},
        {"lbl": "p", "vk": 0x50, "u": 1.0},
        {"lbl": "[", "sub": "{", "vk": 0xDB, "u": 1.0},
        {"lbl": "]", "sub": "}", "vk": 0xDD, "u": 1.0},
        {"lbl": "\\", "sub": "|", "vk": 0xDC, "u": 1.20},
        {"lbl": "Del", "vk": 0x2E, "u": 1.30, "mod": True},
    ],
    [
        {"lbl": "Caps", "vk": 0x14, "u": 1.90, "mod": True, "role": "caps", "big": True},
        {"lbl": "a", "vk": 0x41, "u": 1.04}, {"lbl": "s", "vk": 0x53, "u": 1.04}, {"lbl": "d", "vk": 0x44, "u": 1.04},
        {"lbl": "f", "vk": 0x46, "u": 1.04}, {"lbl": "g", "vk": 0x47, "u": 1.04}, {"lbl": "h", "vk": 0x48, "u": 1.04},
        {"lbl": "j", "vk": 0x4A, "u": 1.04}, {"lbl": "k", "vk": 0x4B, "u": 1.04}, {"lbl": "l", "vk": 0x4C, "u": 1.04},
        {"lbl": ";", "sub": ":", "vk": 0xBA, "u": 1.04},
        {"lbl": "'", "sub": '"', "vk": 0xDE, "u": 1.04},
        {"lbl": "回车", "vk": 0x0D, "u": 2.66, "mod": True, "big": True},
    ],
    [
        {"lbl": "Shift", "vk": 0x10, "u": 2.35, "mod": True, "role": "shift", "big": True},
        {"lbl": "z", "vk": 0x5A, "u": 1.02}, {"lbl": "x", "vk": 0x58, "u": 1.02}, {"lbl": "c", "vk": 0x43, "u": 1.02},
        {"lbl": "v", "vk": 0x56, "u": 1.02}, {"lbl": "b", "vk": 0x42, "u": 1.02}, {"lbl": "n", "vk": 0x4E, "u": 1.02},
        {"lbl": "m", "vk": 0x4D, "u": 1.02},
        {"lbl": ",", "sub": "<", "vk": 0xBC, "u": 1.02},
        {"lbl": ".", "sub": ">", "vk": 0xBE, "u": 1.02},
        {"lbl": "/", "sub": "?", "vk": 0xBF, "u": 1.02},
        {"icon": "up", "vk": 0x26, "u": 1.10, "mod": True},
        {"lbl": "Shift", "vk": 0x10, "u": 2.35, "mod": True, "role": "shift", "big": True},
    ],
    [
        {"lbl": "Ctrl", "vk": 0x11, "u": 1.15, "mod": True, "role": "ctrl"},
        {"lbl": "Fn", "vk": 0, "u": 1.05, "mod": True, "role": "fn"},
        {"icon": "win", "vk": 0x5B, "u": 1.05, "mod": True, "role": "win"},
        {"lbl": "Alt", "vk": 0x12, "u": 1.05, "mod": True, "role": "alt"},
        {"icon": "mic", "vk": 0, "u": 1.05, "mod": True, "role": "voice"},
        {"lbl": "", "vk": 0x20, "u": 3.90, "space": True, "big": True},
        {"lbl": "Alt", "vk": 0x12, "u": 1.10, "mod": True, "role": "alt"},
        {"lbl": "Ctrl", "vk": 0x11, "u": 1.10, "mod": True, "role": "ctrl"},
        {"icon": "left", "vk": 0x25, "u": 1.10, "mod": True},
        {"icon": "down", "vk": 0x28, "u": 1.10, "mod": True},
        {"icon": "right", "vk": 0x27, "u": 1.10, "mod": True},
        {"lbl": "简体", "vk": 0, "u": 1.25, "mod": True, "role": "simp"},
    ],
]

THEMES = {
    "night": {
        "paper": QColor("#12161E"),
        "veil": QColor(12, 16, 23, 102),
        "border": QColor(216, 186, 119, 170),
        "key_top": QColor(28, 34, 44, 178),
        "key_bot": QColor(18, 22, 30, 198),
        "mod_top": QColor(22, 27, 36, 195),
        "mod_bot": QColor(14, 18, 25, 212),
        "key_hover": QColor(42, 49, 62, 214),
        "key_press": QColor(16, 20, 28, 232),
        "key_rim": QColor(216, 186, 119, 76),
        "key_rim_hi": QColor(242, 218, 160, 215),
        "skirt": QColor(6, 8, 12, 215),
        "fg": QColor("#F1EBDF"),
        "fg_mod": QColor("#DFC896"),
        "fg_sub": QColor("#9C907A"),
        "gold": QColor("#D8BA77"),
        "gold_hi": QColor("#F5DFAA"),
        "gold_veil": QColor(216, 186, 119, 34),
    },
    "day": {
        "paper": QColor("#FBF5EB"),
        "veil": QColor(250, 244, 233, 126),
        "border": QColor(181, 143, 68, 168),
        "key_top": QColor(255, 252, 246, 206),
        "key_bot": QColor(246, 238, 224, 218),
        "mod_top": QColor(242, 233, 217, 212),
        "mod_bot": QColor(233, 222, 203, 224),
        "key_hover": QColor(255, 249, 236, 238),
        "key_press": QColor(236, 226, 206, 244),
        "key_rim": QColor(176, 140, 70, 92),
        "key_rim_hi": QColor(168, 124, 42, 215),
        "skirt": QColor(166, 146, 112, 165),
        "fg": QColor("#2B2318"),
        "fg_mod": QColor("#6E5322"),
        "fg_sub": QColor("#8D7D63"),
        "gold": QColor("#B58F44"),
        "gold_hi": QColor("#9A6E1C"),
        "gold_veil": QColor(181, 143, 68, 34),
    },
}

SWITCH_PRESS_DEPTH = {
    "brown": 2.4,
    "blue": 2.9,
    "red": 2.1,
    "game": 3.2,
    "silent": 1.8,
}


@dataclass
class KeyCell:
    idx: int
    spec: Dict[str, Any]
    rect: QRectF = field(default_factory=QRectF)


@dataclass
class FxParticle:
    kind: str  # ring | spark
    x: float
    y: float
    vx: float = 0.0
    vy: float = 0.0
    r: float = 4.0
    max_r: float = 34.0
    size: float = 2.0
    line_w: float = 1.8
    color: QColor = field(default_factory=lambda: QColor("#F5DFAA"))
    life: float = 0.0
    max_life: float = 280.0


class XuanjinNativeKeyboard(QWidget):
    """原生 PySide6 素玄 5 行软键盘：零 Chromium、零抢焦点、预烘焙云纹底图、静置 0% CPU。"""

    def __init__(self, start_visible: bool = False) -> None:
        super().__init__(None)
        cfg = read_hub_settings()
        self._dn: str = cfg["dn"]
        self._switch: str = cfg["switch"]
        self._hover_snd: str = cfg["hover_snd"]
        self._fx_mode: str = cfg["fx"]
        self._scale_pct: int = cfg["scale_pct"]
        self._sound_enabled: bool = True

        self._fn_active: bool = False
        self._is_trad: bool = False
        self._voice_active: bool = False
        self._voice_tick: int = 0
        self._mod_states: Dict[str, int] = {"ctrl": 0, "shift": 0, "alt": 0, "win": 0, "caps": 0}
        self._last_mod_ts: Dict[str, float] = {"ctrl": 0.0, "shift": 0.0, "alt": 0.0, "win": 0.0}

        self._cells: List[KeyCell] = []
        idx = 0
        for row in KEY_ROWS:
            for spec in row:
                self._cells.append(KeyCell(idx=idx, spec=spec))
                idx += 1

        self._hover_idx: int = -1
        self._down_idx: int = -1
        self._last_hover_snd_ts: float = 0.0

        # 全域防误触拖动状态
        self._drag_active: bool = False
        self._dragging: bool = False
        self._press_global: Optional[QPoint] = None
        self._win_start_pos: Optional[QPoint] = None
        self._long_press_timer = QTimer(self)
        self._long_press_timer.setSingleShot(True)
        self._long_press_timer.setInterval(320)
        self._long_press_timer.timeout.connect(self._enter_drag_mode)

        # 预烘焙底图缓存
        self._bg_cache_key: Optional[Tuple[int, int, str, float]] = None
        self._bg_cache_pix: Optional[QPixmap] = None

        # 按需粒子与语音呼吸动画定时器（静置时完全停机，0% CPU）
        self._particles: List[FxParticle] = []
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._tick_anim)

        self._sfx = MechanicalSoundBank()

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

        self._apply_scale_geometry(reposition=False)
        self._place_initial()
        self._setup_udp()

        if start_visible:
            self.show_keyboard()

    def _apply_no_activate(self) -> None:
        try:
            hwnd = int(self.winId())
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        except Exception:
            pass

    def nativeEvent(self, eventType, message):
        try:
            if eventType == b"windows_generic_MSG" or eventType == "windows_generic_MSG":
                msg = MSG.from_address(int(message))
                if msg.message == WM_MOUSEACTIVATE:
                    return True, MA_NOACTIVATE
        except Exception:
            pass
        return super().nativeEvent(eventType, message)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_no_activate()

    def _setup_udp(self) -> None:
        self._udp = QUdpSocket(self)
        self._udp.bind(QHostAddress.SpecialAddress.LocalHost, KB_UDP_PORT, QUdpSocket.BindFlag.ShareAddress)
        self._udp.readyRead.connect(self._on_udp)

    def _on_udp(self) -> None:
        while self._udp.hasPendingDatagrams():
            data, _, _ = self._udp.readDatagram(256)
            msg = bytes(data).decode("utf-8", errors="ignore").strip()
            if msg == "show":
                self.show_keyboard()
            elif msg == "hide":
                self.hide_keyboard()
            elif msg == "toggle":
                if self.isVisible():
                    self.hide_keyboard()
                else:
                    self.show_keyboard()
            elif msg in ("theme:day", "theme:night"):
                dn = msg.split(":")[1]
                if dn != self._dn:
                    self._dn = dn
                    self._bg_cache_key = None
                    self.update()
            elif msg.startswith("switch:"):
                sw = msg.split(":", 1)[1]
                if sw in ("brown", "blue", "red", "game", "silent"):
                    self._switch = sw
            elif msg.startswith("hover_snd:"):
                hs = msg.split(":", 1)[1]
                if hs in ("silk", "tick", "off"):
                    self._hover_snd = hs
            elif msg.startswith("fx:"):
                fx = msg.split(":", 1)[1]
                if fx in ("off", "gold_spark", "ink_ripple"):
                    self._fx_mode = fx
                    if fx == "off":
                        self._particles.clear()
                        self._sync_anim_timer()
            elif msg.startswith("scale:"):
                try:
                    sc = max(50, min(150, int(msg.split(":", 1)[1])))
                    if sc != self._scale_pct:
                        self._scale_pct = sc
                        self._apply_scale_geometry(reposition=True)
                except Exception:
                    pass
            elif msg in ("sound:1", "sound:0"):
                self._sound_enabled = msg.endswith(":1")
            elif msg in ("voice_state:1", "voice_state:0"):
                self._voice_active = msg.endswith(":1")
                self._sync_anim_timer()
                self.update()

    def _apply_scale_geometry(self, reposition: bool = False) -> None:
        s = self._scale_pct / 100.0
        new_w = max(360, int(round(BASE_W * s)))
        new_h = max(112, int(round(BASE_H * s)))
        cx = self.x() + self.width() // 2
        cy = self.y() + self.height() // 2
        self.setFixedSize(new_w, new_h)
        self._bg_cache_key = None
        self._rebuild_key_rects()
        if reposition:
            nx, ny = self._clamp_pos(cx - new_w // 2, cy - new_h // 2)
            self.move(nx, ny)
            save_kb_pos(nx, ny)
        self.update()

    def _rebuild_key_rects(self) -> None:
        s = self._scale_pct / 100.0
        pad_x = 10.0 * s
        pad_y = 9.0 * s
        gap_x = 4.2 * s
        gap_y = 4.8 * s
        inner_w = float(self.width()) - pad_x * 2.0
        inner_h = float(self.height()) - pad_y * 2.0
        row_h = (inner_h - gap_y * 4.0) / 5.0

        cell_idx = 0
        for r_i, row in enumerate(KEY_ROWS):
            total_u = sum(float(k["u"]) for k in row)
            avail_w = inner_w - gap_x * (len(row) - 1)
            unit_w = avail_w / total_u
            x = pad_x
            y = pad_y + r_i * (row_h + gap_y)
            for k in row:
                kw = unit_w * float(k["u"])
                self._cells[cell_idx].rect = QRectF(x, y, kw, row_h)
                x += kw + gap_x
                cell_idx += 1

    def _clamp_pos(self, x: int, y: int) -> Tuple[int, int]:
        scr = QApplication.screenAt(QPoint(x + self.width() // 2, y + self.height() // 2)) or QApplication.primaryScreen()
        if not scr:
            return x, y
        av = scr.availableGeometry()
        nx = max(av.left() - self.width() + 64, min(x, av.right() - 64))
        ny = max(av.top(), min(y, av.bottom() - 40))
        return nx, ny

    def _place_initial(self) -> None:
        saved = load_kb_pos()
        if saved is not None:
            nx, ny = self._clamp_pos(saved[0], saved[1])
            self.move(nx, ny)
            return
        scr = QApplication.primaryScreen()
        av = scr.availableGeometry() if scr else QRectF(0, 0, 1920, 1040).toRect()
        x = av.left() + (av.width() - self.width()) // 2
        y = av.bottom() - self.height() - 42
        self.move(x, y)

    def show_keyboard(self) -> None:
        cfg = read_hub_settings()
        if cfg["dn"] != self._dn:
            self._dn = cfg["dn"]
            self._bg_cache_key = None
        self._switch = cfg["switch"]
        self._hover_snd = cfg["hover_snd"]
        self._fx_mode = cfg["fx"]
        if cfg["scale_pct"] != self._scale_pct:
            self._scale_pct = cfg["scale_pct"]
            self._apply_scale_geometry(reposition=False)
        saved = load_kb_pos()
        if saved is not None:
            nx, ny = self._clamp_pos(saved[0], saved[1])
            self.move(nx, ny)
        self.show()
        self.raise_()
        self._apply_no_activate()
        self.update()

    def hide_keyboard(self) -> None:
        save_kb_pos(self.x(), self.y())
        self._particles.clear()
        self._hover_idx = -1
        self._down_idx = -1
        self._anim_timer.stop()
        self.hide()

    def _sync_anim_timer(self) -> None:
        need = bool(self._particles) or self._voice_active
        if need and not self._anim_timer.isActive():
            self._anim_timer.start()
        elif not need and self._anim_timer.isActive():
            self._anim_timer.stop()

    def _spawn_fx(self, cell: KeyCell) -> None:
        if self._fx_mode == "off":
            return
        cx = cell.rect.center().x()
        cy = cell.rect.center().y()
        s = self._scale_pct / 100.0
        big = bool(cell.spec.get("big"))
        is_day = self._dn == "day"

        if self._fx_mode == "gold_spark":
            c_ring = QColor(176, 122, 28) if is_day else QColor(248, 222, 148)
            self._particles.append(FxParticle(
                kind="ring", x=cx, y=cy, r=6 * s, max_r=(44 if big else 32) * s,
                line_w=2.0 * s, color=c_ring, max_life=280.0,
            ))
            cnt = 12 if big else 8
            c_sp = QColor(168, 112, 24) if is_day else QColor(255, 232, 168)
            for i in range(cnt):
                ang = (2.0 * math.pi * i) / cnt + random.uniform(-0.22, 0.22)
                spd = random.uniform(1.4, 2.8) * s
                self._particles.append(FxParticle(
                    kind="spark", x=cx, y=cy,
                    vx=math.cos(ang) * spd, vy=math.sin(ang) * spd - 0.3 * s,
                    size=random.uniform(1.6, 3.0) * s, color=c_sp,
                    max_life=random.uniform(240.0, 360.0),
                ))
        elif self._fx_mode == "ink_ripple":
            c1 = QColor(72, 54, 30) if is_day else QColor(236, 206, 132)
            c2 = QColor(181, 138, 52) if is_day else QColor(252, 232, 172)
            self._particles.append(FxParticle(
                kind="ring", x=cx, y=cy, r=5 * s, max_r=(46 if big else 35) * s,
                line_w=2.1 * s, color=c1, max_life=320.0,
            ))
            self._particles.append(FxParticle(
                kind="ring", x=cx, y=cy, r=3 * s, max_r=(32 if big else 22) * s,
                line_w=1.2 * s, color=c2, max_life=240.0,
            ))
        self._sync_anim_timer()

    def _tick_anim(self) -> None:
        if self._voice_active:
            self._voice_tick += 1
        if self._particles:
            alive: List[FxParticle] = []
            for pt in self._particles:
                pt.life += 16.0
                if pt.life < pt.max_life:
                    if pt.kind == "spark":
                        pt.x += pt.vx
                        pt.y += pt.vy
                        pt.vx *= 0.94
                        pt.vy = pt.vy * 0.94 + 0.05
                    alive.append(pt)
            self._particles = alive
        self._sync_anim_timer()
        self.update()

    def _hit_test(self, pos: QPointF) -> int:
        for cell in self._cells:
            if cell.rect.contains(pos):
                return cell.idx
        return -1

    def _enter_drag_mode(self) -> None:
        if self._dragging:
            return
        self._dragging = True
        self._down_idx = -1
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.update()

    def _play_down_sound(self, big: bool) -> None:
        if not self._sound_enabled or self._switch == "silent":
            return
        self._sfx.play(f"down_{self._switch}_{'b' if big else 's'}")

    def _trigger_key(self, cell: KeyCell) -> None:
        spec = cell.spec
        role = spec.get("role")
        if role == "voice":
            _send_bar_udp("voice_toggle")
            return
        if role == "fn":
            self._fn_active = not self._fn_active
            self.update()
            return
        if role == "simp":
            self._is_trad = not self._is_trad
            send_vk_combo(0x46, ["ctrl", "shift"])
            self.update()
            return
        if role == "caps":
            send_vk_combo(0x14, [])
            self._mod_states["caps"] = 0 if self._mod_states["caps"] else 1
            self.update()
            return
        if role in ("ctrl", "shift", "alt", "win"):
            now = time.monotonic()
            prev = self._mod_states[role]
            if prev == 1 and (now - self._last_mod_ts[role]) < 0.42:
                self._mod_states[role] = 2  # 双击锁定
            elif prev > 0:
                self._mod_states[role] = 0
            else:
                self._mod_states[role] = 1  # 单击预按
            self._last_mod_ts[role] = now
            self.update()
            return

        vk = int(spec.get("fnVk") if (self._fn_active and spec.get("fnVk")) else spec.get("vk", 0))
        if vk <= 0:
            return
        active_mods = [m for m in ("ctrl", "shift", "alt", "win") if self._mod_states[m] > 0]
        send_vk_combo(vk, active_mods)
        # 释放单次预按修饰键
        changed = False
        for m in ("ctrl", "shift", "alt", "win"):
            if self._mod_states[m] == 1:
                self._mod_states[m] = 0
                changed = True
        if changed:
            self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        idx = self._hit_test(event.position())
        self._drag_active = True
        self._dragging = False
        self._press_global = event.globalPosition().toPoint()
        self._win_start_pos = self.pos()

        if idx >= 0:
            self._down_idx = idx
            cell = self._cells[idx]
            self._play_down_sound(bool(cell.spec.get("big")))
            self._spawn_fx(cell)
            self._long_press_timer.start()
            self.update()
        else:
            self._enter_drag_mode()
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_active and (event.buttons() & Qt.MouseButton.LeftButton):
            cur = event.globalPosition().toPoint()
            if not self._dragging and self._press_global is not None:
                if (cur - self._press_global).manhattanLength() >= 7:
                    self._long_press_timer.stop()
                    self._enter_drag_mode()
            if self._dragging and self._press_global is not None and self._win_start_pos is not None:
                delta = cur - self._press_global
                nx, ny = self._clamp_pos(self._win_start_pos.x() + delta.x(), self._win_start_pos.y() + delta.y())
                self.move(nx, ny)
            event.accept()
            return

        idx = self._hit_test(event.position())
        if idx != self._hover_idx:
            self._hover_idx = idx
            if idx >= 0 and self._sound_enabled and self._hover_snd != "off":
                now = time.monotonic()
                if now - self._last_hover_snd_ts >= 0.028:
                    self._last_hover_snd_ts = now
                    self._sfx.play(f"hover_{self._hover_snd}")
            self.setCursor(Qt.CursorShape.PointingHandCursor if idx >= 0 else Qt.CursorShape.OpenHandCursor)
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._long_press_timer.stop()
        was_dragging = self._dragging
        down = self._down_idx
        self._drag_active = False
        self._dragging = False
        self._down_idx = -1
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._hover_idx >= 0 else Qt.CursorShape.ArrowCursor)
        if was_dragging:
            save_kb_pos(self.x(), self.y())
        elif down >= 0:
            self._trigger_key(self._cells[down])
        self.update()
        event.accept()

    def leaveEvent(self, event) -> None:
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        super().leaveEvent(event)

    def _ensure_bg_cache(self) -> QPixmap:
        dpr = float(self.devicePixelRatioF())
        key = (self.width(), self.height(), self._dn, dpr)
        if self._bg_cache_key == key and self._bg_cache_pix is not None:
            return self._bg_cache_pix

        pix = QPixmap(int(round(self.width() * dpr)), int(round(self.height() * dpr)))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent)

        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        s = self._scale_pct / 100.0
        rad = 11.5 * s
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, rad, rad)

        tk = THEMES[self._dn]
        p.save()
        p.setClipPath(path)
        p.fillPath(path, tk["paper"])

        art_path = ASSETS_DIR / f"island_kb_{self._dn}.png"
        if art_path.is_file():
            art = QPixmap(str(art_path))
            if not art.isNull():
                # 104% 满出血全景云纹铺满底盘，不留边缘白缝
                bw = rect.width() * 1.04
                bh = rect.height() * 1.04
                bx = rect.left() - (bw - rect.width()) * 0.5
                by = rect.top() - (bh - rect.height()) * 0.5
                p.drawPixmap(QRectF(bx, by, bw, bh), art, QRectF(0, 0, art.width(), art.height()))
        p.fillPath(path, tk["veil"])
        p.restore()

        p.setPen(QPen(tk["border"], 1.1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.end()

        self._bg_cache_key = key
        self._bg_cache_pix = pix
        return pix

    def _draw_key_icon(self, p: QPainter, icon: str, rect: QRectF, col: QColor, s: float) -> None:
        p.save()
        cx, cy = rect.center().x(), rect.center().y()
        if icon == "bksp":
            w = min(rect.width() * 0.48, 28.0 * s)
            p.setPen(QPen(col, max(1.1, 1.45 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(cx + w * 0.5, cy), QPointF(cx - w * 0.5, cy))
            p.drawLine(QPointF(cx - w * 0.5 + 5.0 * s, cy - 4.0 * s), QPointF(cx - w * 0.5, cy))
            p.drawLine(QPointF(cx - w * 0.5 + 5.0 * s, cy + 4.0 * s), QPointF(cx - w * 0.5, cy))
        elif icon == "win":
            sz = 10.5 * s
            gap = 1.3 * s
            cell = (sz - gap) * 0.5
            x0, y0 = cx - sz * 0.5, cy - sz * 0.5
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            for dx in (0.0, cell + gap):
                for dy in (0.0, cell + gap):
                    p.drawRoundedRect(QRectF(x0 + dx, y0 + dy, cell, cell), 0.7 * s, 0.7 * s)
        elif icon == "mic":
            ico_sz = 14.0 * s
            if self._voice_active:
                # 跃动流金声波（零红色）
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(col)
                for i, phase_off in enumerate((0.0, 1.4, 2.8)):
                    h_norm = 0.42 + 0.58 * (0.5 + 0.5 * math.sin(self._voice_tick * 0.22 + phase_off))
                    bh = 12.0 * s * h_norm
                    bx = cx + (i - 1) * 4.2 * s - 1.1 * s
                    p.drawRoundedRect(QRectF(bx, cy - bh * 0.5, 2.2 * s, bh), 1.0 * s, 1.0 * s)
            else:
                draw_rime_svg(p, "voice_mic", QRectF(cx - ico_sz * 0.5, cy - ico_sz * 0.5, ico_sz, ico_sz), col)
        elif icon in ("up", "down", "left", "right"):
            d = 3.8 * s
            p.setPen(QPen(col, max(1.1, 1.5 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            if icon == "up":
                p.drawPolyline([QPointF(cx - d, cy + d * 0.5), QPointF(cx, cy - d * 0.6), QPointF(cx + d, cy + d * 0.5)])
            elif icon == "down":
                p.drawPolyline([QPointF(cx - d, cy - d * 0.5), QPointF(cx, cy + d * 0.6), QPointF(cx + d, cy - d * 0.5)])
            elif icon == "left":
                p.drawPolyline([QPointF(cx + d * 0.5, cy - d), QPointF(cx - d * 0.6, cy), QPointF(cx + d * 0.5, cy + d)])
            else:
                p.drawPolyline([QPointF(cx - d * 0.5, cy - d), QPointF(cx + d * 0.6, cy), QPointF(cx - d * 0.5, cy + d)])
        p.restore()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.drawPixmap(0, 0, self._ensure_bg_cache())

        tk = THEMES[self._dn]
        s = self._scale_pct / 100.0
        rad = 6.2 * s
        press_dy = SWITCH_PRESS_DEPTH.get(self._switch, 2.4) * s
        shift_on = self._mod_states["shift"] > 0
        upper_alpha = shift_on ^ (self._mod_states["caps"] > 0)

        f_main = QFont("LXGW WenKai", max(7, int(round(10.5 * s))))
        f_main.setWeight(QFont.Weight.DemiBold)
        f_mod = QFont("LXGW WenKai", max(6, int(round(8.8 * s))))
        f_mod.setWeight(QFont.Weight.DemiBold)
        f_sub = QFont("LXGW WenKai", max(6, int(round(7.4 * s))))

        for cell in self._cells:
            spec = cell.spec
            role = spec.get("role")
            is_mod = bool(spec.get("mod"))
            is_down = cell.idx == self._down_idx
            is_hover = cell.idx == self._hover_idx and not self._dragging

            held_state = self._mod_states.get(role, 0) if role in ("ctrl", "shift", "alt", "win") else 0
            toggle_on = (
                (role == "caps" and self._mod_states["caps"] > 0)
                or (role == "fn" and self._fn_active)
                or (role == "simp" and self._is_trad)
            )
            voice_on = role == "voice" and self._voice_active
            depressed = is_down or held_state > 0

            r = QRectF(cell.rect)
            dy = press_dy if depressed else (-0.4 * s if is_hover else 0.0)
            kr = QRectF(r.left(), r.top() + dy, r.width(), r.height() - 2.2 * s)

            # 立体键帽底部裙边
            if not depressed:
                skirt_r = QRectF(kr.left(), kr.top() + 2.2 * s, kr.width(), kr.height())
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(tk["skirt"])
                p.drawRoundedRect(skirt_r, rad, rad)

            # 键帽表面渐变
            kp = QPainterPath()
            kp.addRoundedRect(kr, rad, rad)
            if depressed:
                p.fillPath(kp, tk["key_press"])
            elif is_hover:
                p.fillPath(kp, tk["key_hover"])
            else:
                grad = QLinearGradient(kr.topLeft(), kr.bottomLeft())
                grad.setColorAt(0.0, tk["mod_top"] if is_mod else tk["key_top"])
                grad.setColorAt(1.0, tk["mod_bot"] if is_mod else tk["key_bot"])
                p.fillPath(kp, grad)

            if held_state == 2 or toggle_on or voice_on:
                p.fillPath(kp, tk["gold_veil"])

            # 描边
            if voice_on or held_state == 2:
                rim_c = tk["gold_hi"]
                rim_w = 1.35
            elif is_hover or depressed or held_state == 1 or toggle_on:
                rim_c = tk["key_rim_hi"]
                rim_w = 1.15
            else:
                rim_c = tk["key_rim"]
                rim_w = 0.85
            p.setPen(QPen(rim_c, rim_w))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(kp)

            # 底部鎏金状态灯
            if held_state > 0 or toggle_on or voice_on:
                led_w = (22.0 if (held_state == 2 or voice_on) else 14.0) * s
                led_h = 2.0 * s
                lx = kr.center().x() - led_w * 0.5
                ly = kr.bottom() - 4.0 * s
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(tk["gold_hi"] if (held_state == 2 or voice_on) else tk["gold"])
                p.drawRoundedRect(QRectF(lx, ly, led_w, led_h), 1.0 * s, 1.0 * s)

            # 图标或字符
            fg_col = tk["gold_hi"] if (held_state > 0 or toggle_on or voice_on) else (tk["fg_mod"] if is_mod else tk["fg"])
            if spec.get("icon"):
                self._draw_key_icon(p, spec["icon"], kr, fg_col, s)
            else:
                if role == "simp":
                    lbl = "繁体" if self._is_trad else "简体"
                elif self._fn_active and spec.get("fnLbl"):
                    lbl = spec["fnLbl"]
                else:
                    lbl = str(spec.get("lbl", ""))
                    if len(lbl) == 1 and lbl.isalpha():
                        lbl = lbl.upper() if upper_alpha else lbl.lower()

                sub = spec.get("sub") if not (self._fn_active and spec.get("fnLbl")) else None
                if sub:
                    # 上标符号 + 下标主字符
                    p.setFont(f_sub)
                    p.setPen(fg_col if shift_on else tk["fg_sub"])
                    p.drawText(QRectF(kr.left(), kr.top() + 2.0 * s, kr.width(), kr.height() * 0.44), Qt.AlignmentFlag.AlignCenter, sub)
                    p.setFont(f_main)
                    p.setPen(tk["fg_sub"] if shift_on else fg_col)
                    p.drawText(QRectF(kr.left(), kr.top() + kr.height() * 0.40, kr.width(), kr.height() * 0.54), Qt.AlignmentFlag.AlignCenter, lbl)
                elif lbl:
                    p.setFont(f_mod if is_mod else f_main)
                    p.setPen(fg_col)
                    p.drawText(kr, Qt.AlignmentFlag.AlignCenter, lbl)

        # 打击特效粒子层（仅在激活且有粒子时绘制）
        if self._particles:
            for pt in self._particles:
                prog = pt.life / max(1.0, pt.max_life)
                a = max(0, min(255, int((1.0 - prog) * 225)))
                c = QColor(pt.color)
                c.setAlpha(a)
                if pt.kind == "ring":
                    rr = pt.r + (pt.max_r - pt.r) * (1.0 - (1.0 - prog) ** 2)
                    p.setPen(QPen(c, max(0.6, pt.line_w * (1.0 - prog * 0.6))))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawEllipse(QPointF(pt.x, pt.y), rr, rr)
                else:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(c)
                    sz = max(0.8, pt.size * (1.0 - prog * 0.5))
                    p.drawEllipse(QPointF(pt.x, pt.y), sz, sz)


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    start_show = "--show" in sys.argv
    kb = XuanjinNativeKeyboard(start_visible=start_show)
    _ = kb
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
