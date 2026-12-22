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
import math
import os
# 禁用 QtWebEngine 的 D3D11/GPU 合成，根治透明无边框窗口在 N 卡下持续泄漏数 GB 专用显存并与截屏冲突的问题
if not os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS"):
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu --disable-gpu-compositing"
import socket
import sys
import time
import winreg
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from PySide6.QtCore import (
    QAbstractNativeEventFilter,
    QEasingCurve,
    QFile,
    QIODevice,
    QObject,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    Slot,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtNetwork import QHostAddress, QUdpSocket
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineScript
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from rime_icons import draw_rime_svg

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
        "kb_scale_pct": 100,        # 50 ~ 150 等比缩放百分比
        "kb_auto_collapse_sec": 3,  # 0=关闭自动收缩，3~60 秒无交互原地缩起为横向胶囊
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
                if d.get("kb_auto_collapse_sec") is not None:
                    sec = int(d["kb_auto_collapse_sec"])
                    prefs["kb_auto_collapse_sec"] = 0 if sec <= 0 else max(3, min(60, sec))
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


MINI_CAP_W = 68
MINI_CAP_H = 28
MINI_CAP_R = 11.0
MINI_CAP_PAD = 12
_CAPSULE_PIX_CACHE: Dict[str, Optional[QPixmap]] = {}


def _get_capsule_bg_pixmap(dn: str) -> Optional[QPixmap]:
    if dn in _CAPSULE_PIX_CACHE:
        return _CAPSULE_PIX_CACHE[dn]
    for name in (f"island_bar_{dn}.png", f"island_top_{dn}.png"):
        p = ASSETS_DIR / name
        if p.is_file():
            pm = QPixmap(str(p))
            if not pm.isNull():
                _CAPSULE_PIX_CACHE[dn] = pm
                return pm
    _CAPSULE_PIX_CACHE[dn] = None
    return None


def _draw_mini_capsule_body(
    p: QPainter,
    rect: QRectF,
    dn: str,
    voice_on: bool,
    voice_tick: int = 0,
    hovered: bool = False,
    dwell_progress: float = 0.0,
) -> None:
    """绘制与贴边悬浮条 100% 同源的横向「素玄丝缎 + 鎏金云纹」小胶囊（零抢焦点、语音微光印记）。"""
    is_day = (dn == "day")
    r = MINI_CAP_R
    fill_path = QPainterPath()
    fill_path.addRoundedRect(rect, r, r)

    # 柔和微浮阴影
    sh_col = QColor(90, 74, 48, 34) if is_day else QColor(0, 0, 0, 88)
    sh_fill = QPainterPath()
    sh_fill.addRoundedRect(rect.translated(0.8, 1.8), r, r)
    p.fillPath(sh_fill.subtracted(fill_path), sh_col)

    # 同源丝缎云纹底图
    bg_pix = _get_capsule_bg_pixmap(dn)
    base_col = QColor("#F6EFE2" if is_day else "#11151B")
    p.save()
    p.setClipPath(fill_path)
    p.fillPath(fill_path, base_col)
    if bg_pix is not None:
        p.drawPixmap(rect, bg_pix, QRectF(bg_pix.rect()))
    # 语音活跃态：无框柔和径向鎏金微光（从中心向四周自然消散）
    v_pulse = (0.5 + 0.5 * math.sin(voice_tick * 0.14)) if voice_on else 0.0
    if voice_on:
        g_core = QColor("#C6932E" if is_day else "#F0D185")
        cx, cy = rect.center().x(), rect.center().y()
        grad = QRadialGradient(cx, cy, rect.width() * 0.56)
        c0 = QColor(g_core)
        c0.setAlpha(int((42 if is_day else 38) + 20 * v_pulse))
        c1 = QColor(g_core)
        c1.setAlpha(int((16 if is_day else 14) + 8 * v_pulse))
        c2 = QColor(g_core)
        c2.setAlpha(0)
        grad.setColorAt(0.0, c0)
        grad.setColorAt(0.55, c1)
        grad.setColorAt(1.0, c2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawRect(rect)
    elif hovered:
        fog = QColor("#C6932E" if is_day else "#F0D185")
        fog.setAlpha(18 if is_day else 16)
        p.fillRect(rect, fog)
    p.restore()

    # 细腻 0.9px 流金描边（语音时仅温和提亮，不粗闪）
    bd_c = QColor("#B9892C" if is_day else "#DFB970")
    if voice_on:
        bd_c.setAlpha(int((155 if is_day else 148) + 34 * v_pulse))
    elif hovered:
        bd_c.setAlpha(195 if is_day else 188)
    else:
        bd_c.setAlpha(142 if is_day else 128)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(bd_c, 0.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawPath(fill_path)

    # 悬停 0.5s 展开进度微光描边
    hp = max(0.0, min(1.0, float(dwell_progress)))
    if hp > 0.02:
        prog_c = QColor("#9E701C" if is_day else "#F6E2AE")
        prog_c.setAlpha(int(115 + 100 * hp))
        pen = QPen(prog_c, 1.15, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        total_len = fill_path.length()
        if total_len > 1.0:
            w_f = max(0.01, pen.widthF())
            pen.setDashPattern([max(1.0, hp * total_len / w_f), max(1.0, total_len / w_f + 4.0)])
        p.setPen(pen)
        p.drawPath(fill_path)

    # 图标与语音动态微声纹
    cx, cy = rect.center().x(), rect.center().y()
    ico_col = "#8B6016" if (voice_on and is_day) else ("#F4DFAA" if voice_on else ("#5E4926" if is_day else "#DFB970"))
    if voice_on:
        # 左侧精致键盘图标 + 右侧 3 根轻缓呼吸迷你声纹条（余光一眼辨识语音活跃）
        ico_s = 14.5
        draw_rime_svg(p, "soft_keyboard", QRectF(cx - 17.5, cy - ico_s * 0.5, ico_s, ico_s), ico_col)
        wave_c = QColor("#A97822" if is_day else "#EED085")
        wave_c.setAlpha(int(172 + 52 * v_pulse))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(wave_c)
        for idx, wgt in enumerate((0.62, 1.0, 0.72)):
            wave = 0.5 + 0.5 * math.sin(voice_tick * 0.28 + idx * 1.35)
            bh = 3.8 + 7.2 * wgt * (0.45 + 0.55 * wave)
            bx = cx + 3.5 + idx * 4.2
            p.drawRoundedRect(QRectF(bx, cy - bh * 0.5, 2.1, bh), 1.05, 1.05)
    else:
        ico_s = 16.0
        draw_rime_svg(p, "soft_keyboard", QRectF(cx - ico_s * 0.5, cy - ico_s * 0.5, ico_s, ico_s), ico_col)


def _ease_in_out_cubic(t: float) -> float:
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def _ease_out_quart(t: float) -> float:
    return 1.0 - ((1.0 - t) ** 4)


def _ease_in_cubic(t: float) -> float:
    return t * t * t


class KbScrollMorphOverlay(QWidget):
    """原生 60fps「云卷云舒」双窗过渡层：1:1 零畸变横向羽化卷轴展开/收拢，无重影无闪烁。"""

    def __init__(self, owner: "WebKeyboardWindow") -> None:
        super().__init__(None)
        self._owner = owner
        self._snap: Optional[QPixmap] = None
        self._mode: str = "collapse"  # collapse | expand
        self._t: float = 0.0
        self._on_done = None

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

        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._anim.valueChanged.connect(self._on_step)
        self._anim.finished.connect(self._on_finished)

    def play(self, mode: str, snap: Optional[QPixmap], geom_x: int, geom_y: int, w: int, h: int, on_done) -> None:
        self._anim.stop()
        self._mode = mode
        self._snap = snap
        self._on_done = on_done
        self._t = 0.0
        self.setFixedSize(w, h)
        self.move(geom_x, geom_y)
        self._anim.setDuration(380 if mode == "collapse" else 420)
        self.show()
        self.raise_()
        try:
            hwnd = int(self.winId())
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT)
            user32.SetWindowPos(
                wintypes.HWND(hwnd), wintypes.HWND(-1),
                0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010,
            )
        except Exception:
            pass
        self._anim.start()

    def stop_silent(self) -> None:
        self._anim.stop()
        self._on_done = None
        self.hide()

    def _on_step(self, val) -> None:
        self._t = max(0.0, min(1.0, float(val)))
        self.update()

    def _on_finished(self) -> None:
        cb = self._on_done
        self._on_done = None
        if cb:
            cb()

    def _draw_crisp_scroll_keyboard(
        self,
        p: QPainter,
        snap: QPixmap,
        w: float,
        h: float,
        clip_w: float,
        clip_h: float,
        dn: str,
        opacity: float = 1.0,
    ) -> None:
        """清晰锐利的圆角细金边卷轴裁切（零雾化、零虚化、1:1 零压扁畸变）。"""
        if opacity <= 0.01 or clip_w <= 2.0 or clip_h <= 2.0:
            return
        is_day = (dn == "day")
        cx, cy = w * 0.5, h * 0.5
        dst_clip = QRectF(cx - clip_w * 0.5, cy - clip_h * 0.5, clip_w, clip_h)
        rad = min(10.5, clip_h * 0.42, clip_w * 0.42)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(dst_clip, rad, rad)

        # 键盘本体 1:1 居中绘制（每个键帽全程高清无畸变）
        p.save()
        p.setOpacity(opacity)
        p.setClipPath(clip_path)
        p.drawPixmap(QRectF(0.0, 0.0, w, h), snap, QRectF(snap.rect()))
        p.restore()

        # 与键盘外框 100% 同源的 1px 清晰鎏金收口边框
        rim_c = QColor("#B9892C" if is_day else "#E8C97E")
        rim_c.setAlpha(int((175 if is_day else 168) * opacity))
        p.save()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(rim_c, 1.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(clip_path.translated(0.0, 0.0))
        p.restore()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        w, h = float(self.width()), float(self.height())
        cx, cy = w * 0.5, h * 0.5
        dn = self._owner._dn
        t = self._t
        cap_w, cap_h = float(MINI_CAP_W), float(MINI_CAP_H)

        if self._mode == "collapse":
            # 1:1 清晰细金框从满幅平稳合拢至胶囊尺寸 (0.00 -> 0.80)，再利落无缝切入胶囊 (0.76 -> 1.00)
            p_fold = _ease_in_out_cubic(min(1.0, t / 0.82))
            cw = w + (cap_w - w) * p_fold
            ch = h + (cap_h - h) * p_fold
            kb_op = 1.0 if t < 0.72 else max(0.0, 1.0 - (t - 0.72) / 0.22)
            cap_op = 0.0 if t < 0.72 else min(1.0, (t - 0.72) / 0.22)
            cap_sc = 1.0
        else:
            # 横向胶囊清晰接力至 1:1 细金框 (0.00 -> 0.20)，再利落向四周舒展展开至完整键盘 (0.12 -> 1.00)
            cap_op = max(0.0, 1.0 - t / 0.22)
            cap_sc = 1.0
            p_open = _ease_out_quart(max(0.0, (t - 0.10) / 0.90))
            cw = cap_w + (w - cap_w) * p_open
            ch = cap_h + (h - cap_h) * p_open
            kb_op = 0.0 if t < 0.08 else min(1.0, (t - 0.08) / 0.18)

        if self._snap is not None and not self._snap.isNull() and kb_op > 0.01:
            self._draw_crisp_scroll_keyboard(p, self._snap, w, h, cw, ch, dn, opacity=kb_op)

        if cap_op > 0.01:
            p.save()
            p.setOpacity(cap_op)
            p.translate(cx, cy)
            p.scale(cap_sc, cap_sc)
            cap_rect = QRectF(-cap_w * 0.5, -cap_h * 0.5, cap_w, cap_h)
            _draw_mini_capsule_body(
                p,
                cap_rect,
                dn=dn,
                voice_on=self._owner._voice_active,
                voice_tick=self._owner._mini._voice_tick,
                hovered=False,
                dwell_progress=0.0,
            )
            p.restore()


class KbMiniCapsule(QWidget):
    """独立轻量原生横向「素玄丝缎」软键盘小胶囊（零抢焦点、可拖动、悬停 0.5s 自然展开）。"""

    def __init__(self, owner: "WebKeyboardWindow") -> None:
        super().__init__(None)
        self._owner = owner
        self._hovered = False
        self._dwell_progress = 0.0
        self._voice_tick = 0
        self._dragging = False
        self._press_active = False
        self._press_gpos: Optional[QPoint] = None
        self._last_gpos: Optional[QPoint] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(MINI_CAP_W + MINI_CAP_PAD * 2, MINI_CAP_H + MINI_CAP_PAD * 2)

        self._dwell_timer = QTimer(self)
        self._dwell_timer.setSingleShot(True)
        self._dwell_timer.setInterval(500)
        self._dwell_timer.timeout.connect(self._on_dwell_fire)

        self._dwell_anim = QVariantAnimation(self)
        self._dwell_anim.setDuration(500)
        self._dwell_anim.setStartValue(0.0)
        self._dwell_anim.setEndValue(1.0)
        self._dwell_anim.setEasingCurve(QEasingCurve.Type.OutQuad)
        self._dwell_anim.valueChanged.connect(self._on_dwell_step)

        self._voice_timer = QTimer(self)
        self._voice_timer.setInterval(45)
        self._voice_timer.timeout.connect(self._on_voice_step)

    def sync_voice_anim(self) -> None:
        if self.isVisible() and self._owner._voice_active:
            if not self._voice_timer.isActive():
                self._voice_timer.start()
        else:
            self._voice_timer.stop()
        self.update()

    def _on_voice_step(self) -> None:
        if not (self.isVisible() and self._owner._voice_active):
            self._voice_timer.stop()
            return
        self._voice_tick += 1
        self.update()

    def _cancel_dwell(self) -> None:
        self._dwell_timer.stop()
        self._dwell_anim.stop()
        if self._dwell_progress > 0.0:
            self._dwell_progress = 0.0
            self.update()

    def _on_dwell_step(self, val) -> None:
        self._dwell_progress = max(0.0, min(1.0, float(val)))
        self.update()

    def _on_dwell_fire(self) -> None:
        self._dwell_anim.stop()
        self._dwell_progress = 0.0
        if self.isVisible() and self._hovered and not self._press_active and not self._dragging:
            self._owner.expand_from_mini()
        else:
            self.update()

    def place_centered(self, cx: int, cy: int) -> None:
        nx = cx - self.width() // 2
        ny = cy - self.height() // 2
        scr = QApplication.screenAt(QPoint(cx, cy)) or QApplication.primaryScreen()
        if scr:
            av = scr.availableGeometry()
            nx = max(av.left(), min(nx, av.right() - self.width()))
            ny = max(av.top(), min(ny, av.bottom() - self.height() - 4))
        self.move(nx, ny)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        try:
            hwnd = int(self.winId())
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
            user32.SetWindowPos(
                wintypes.HWND(hwnd), wintypes.HWND(-1),
                0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010,
            )
        except Exception:
            pass
        self.sync_voice_anim()

    def hideEvent(self, event) -> None:
        self._cancel_dwell()
        self._voice_timer.stop()
        self._hovered = False
        super().hideEvent(event)

    def nativeEvent(self, eventType, message):
        try:
            if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = MSG.from_address(int(message))
                if msg.message == WM_MOUSEACTIVATE:
                    return True, MA_NOACTIVATE
        except Exception:
            pass
        return super().nativeEvent(eventType, message)

    def enterEvent(self, event) -> None:
        self._hovered = True
        if not self._press_active and not self._dragging:
            self._cancel_dwell()
            self._dwell_anim.start()
            self._dwell_timer.start()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._cancel_dwell()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._cancel_dwell()
            self._press_active = True
            self._dragging = False
            g = event.globalPosition().toPoint()
            self._press_gpos = g
            self._last_gpos = g
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._press_active and (event.buttons() & Qt.MouseButton.LeftButton) and self._press_gpos and self._last_gpos:
            cur = event.globalPosition().toPoint()
            if not self._dragging and (cur - self._press_gpos).manhattanLength() >= 6:
                self._dragging = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._dragging:
                dx = cur.x() - self._last_gpos.x()
                dy = cur.y() - self._last_gpos.y()
                self._last_gpos = cur
                nx = self.x() + dx
                ny = self.y() + dy
                scr = QApplication.screenAt(QPoint(nx + self.width() // 2, ny + self.height() // 2)) or QApplication.primaryScreen()
                if scr:
                    av = scr.availableGeometry()
                    nx = max(av.left(), min(nx, av.right() - self.width()))
                    ny = max(av.top(), min(ny, av.bottom() - self.height() - 4))
                self.move(nx, ny)
                self._owner._center_anchor = (nx + self.width() // 2, ny + self.height() // 2)
                self._owner._save_pos_timer.start()
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            was_drag = self._dragging
            self._press_active = False
            self._dragging = False
            self._press_gpos = None
            self._last_gpos = None
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            if not was_drag:
                self._owner.expand_from_mini()
            event.accept()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = QRectF(float(MINI_CAP_PAD), float(MINI_CAP_PAD), float(MINI_CAP_W), float(MINI_CAP_H))
        _draw_mini_capsule_body(
            p,
            rect,
            dn=self._owner._dn,
            voice_on=self._owner._voice_active,
            voice_tick=self._voice_tick,
            hovered=self._hovered,
            dwell_progress=self._dwell_progress,
        )


class KeyboardBridge(QObject):
    def __init__(self, win: "WebKeyboardWindow") -> None:
        super().__init__(win)
        self._win = win

    @Slot()
    def onReady(self) -> None:
        self._win.push_initial_state()

    def _check_fg_uipi_and_notify(self) -> None:
        now = time.monotonic()
        if now - getattr(self, "_last_uipi_check_ts", 0.0) < 1.2:
            return
        self._last_uipi_check_ts = now
        try:
            from rime_voice import _get_foreground_target_info
            info = _get_foreground_target_info()
            if info.get("target_elevated") is True and not info.get("self_elevated"):
                pid = int(info.get("pid") or 0)
                if pid != getattr(self, "_last_uipi_pid", 0) or (now - getattr(self, "_last_uipi_notify_ts", 0.0) >= 8.0):
                    self._last_uipi_pid = pid
                    self._last_uipi_notify_ts = now
                    disp = str(info.get("display_name") or info.get("proc_name") or "目标软件")
                    _send_bar_udp(f"uipi_blocked:{disp}")
        except Exception:
            pass

    @Slot(int)
    def sendTap(self, vk: int) -> None:
        self._win.ensure_target_focus()
        self._check_fg_uipi_and_notify()
        send_vk_tap(int(vk))

    @Slot(int, str)
    def sendCombo(self, vk: int, mods_csv: str) -> None:
        mods = [m.strip() for m in mods_csv.split(",") if m.strip()]
        self._win.ensure_target_focus()
        self._check_fg_uipi_and_notify()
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

    @Slot(bool)
    def setHovered(self, hovered: bool) -> None:
        self._win.set_hovered(bool(hovered))

    @Slot(bool)
    def setDragging(self, dragging: bool) -> None:
        self._win.set_dragging(bool(dragging))

    @Slot()
    def notifyActivity(self) -> None:
        self._win.notify_activity()

    @Slot()
    def onCollapseAnimDone(self) -> None:
        self._win.finish_collapse_resize()

    @Slot()
    def onExpandAnimDone(self) -> None:
        self._win.finish_expand_state()

    @Slot()
    def requestExpand(self) -> None:
        self._win.expand_from_mini()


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
        self._auto_collapse_sec = int(self._prefs.get("kb_auto_collapse_sec", 3))
        self._collapsed = False
        self._animating = False
        self._hovered = False
        self._dragging = False
        self._center_anchor: Optional[Tuple[int, int]] = None
        self._cached_snap: Optional[QPixmap] = None
        self._snap_dirty: bool = True

        self._save_pos_timer = QTimer(self)
        self._save_pos_timer.setSingleShot(True)
        self._save_pos_timer.setInterval(260)
        self._save_pos_timer.timeout.connect(self._persist_position)

        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.timeout.connect(self._on_idle_timeout)

        self._idle_hint_timer = QTimer(self)
        self._idle_hint_timer.setSingleShot(True)
        self._idle_hint_timer.timeout.connect(self._on_idle_hint_timeout)
        self._idle_hint_lead_ms: int = 1650

        self._mini = KbMiniCapsule(self)
        self._morph = KbScrollMorphOverlay(self)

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

    def _full_size(self) -> Tuple[int, int]:
        eff_zoom = 0.90 * (self._scale_pct / 100.0)
        return (int(round(780 * eff_zoom)), int(round(242 * eff_zoom)))

    def _current_center(self) -> Tuple[int, int]:
        if self._center_anchor is not None:
            return self._center_anchor
        return (self.x() + self.width() // 2, self.y() + self.height() // 2)

    def _clamped_full_pos(self, cx: int, cy: int) -> Tuple[int, int]:
        fw, fh = self._full_size()
        scr = QApplication.screenAt(QPoint(cx, cy)) or QApplication.primaryScreen()
        nx = cx - fw // 2
        ny = cy - fh // 2
        if scr:
            av = scr.availableGeometry()
            nx = max(av.left(), min(nx, av.right() - fw))
            ny = max(av.top(), min(ny, av.bottom() - fh - 4))
        return nx, ny

    def _place_centered(self, nw: int, nh: int, cx: int, cy: int) -> None:
        if self.width() != nw or self.height() != nh:
            self.setFixedSize(nw, nh)
        nx, ny = self._clamped_full_pos(cx, cy)
        self.move(nx, ny)

    def _persist_position(self) -> None:
        if self._collapsed:
            cx, cy = self._current_center()
            nx, ny = self._clamped_full_pos(cx, cy)
            _save_kb_pos(nx, ny)
        else:
            _save_kb_pos(self.x(), self.y())

    def set_auto_collapse_sec(self, sec: int) -> None:
        val = 0 if int(sec) <= 0 else max(3, min(60, int(sec)))
        self._auto_collapse_sec = val
        self._prefs["kb_auto_collapse_sec"] = val
        if val <= 0:
            self._idle_timer.stop()
            if self._collapsed:
                self.expand_from_mini()
        else:
            self._reset_idle_timer()

    def set_hovered(self, hovered: bool) -> None:
        self._hovered = bool(hovered)
        if self._hovered:
            self._idle_timer.stop()
        else:
            self._reset_idle_timer()

    def set_dragging(self, dragging: bool) -> None:
        self._dragging = bool(dragging)
        if self._dragging:
            self._idle_timer.stop()
        else:
            self._reset_idle_timer()

    def notify_activity(self) -> None:
        self._reset_idle_timer()

    def _cancel_idle_hint(self) -> None:
        self._idle_hint_timer.stop()
        if self._js_ready:
            self._view.page().runJavaScript("window.__cancelIdleHint && window.__cancelIdleHint();")

    def _on_idle_hint_timeout(self) -> None:
        if (
            self._auto_collapse_sec <= 0
            or self._collapsed
            or self._animating
            or self._hovered
            or self._dragging
            or not self.isVisible()
        ):
            return
        if self.frameGeometry().contains(QCursor.pos()):
            self._reset_idle_timer()
            return
        if self._js_ready:
            self._view.page().runJavaScript(
                f"window.__startIdleHint && window.__startIdleHint({int(self._idle_hint_lead_ms)});"
            )

    def _reset_idle_timer(self) -> None:
        self._idle_timer.stop()
        self._cancel_idle_hint()
        # 注意：语音输入不算交互时间，鼠标离开后照常倒计时自动收缩！
        if (
            self._auto_collapse_sec <= 0
            or self._collapsed
            or self._animating
            or self._hovered
            or self._dragging
            or not self.isVisible()
        ):
            return
        total_ms = self._auto_collapse_sec * 1000
        lead_ms = min(1800, max(900, int(total_ms * 0.55)))
        self._idle_hint_lead_ms = lead_ms
        delay_ms = max(120, total_ms - lead_ms)
        self._idle_hint_timer.setInterval(delay_ms)
        self._idle_hint_timer.start()
        self._idle_timer.setInterval(total_ms)
        self._idle_timer.start()

    def _on_idle_timeout(self) -> None:
        if (
            self._auto_collapse_sec <= 0
            or self._collapsed
            or self._animating
            or self._hovered
            or self._dragging
            or not self.isVisible()
        ):
            return
        # 双重核验真实鼠标位置，防止偶发丢失 pointerleave 导致误缩起
        if self.frameGeometry().contains(QCursor.pos()):
            self._reset_idle_timer()
            return
        self.start_collapse_to_mini()

    def _capture_snapshot(self) -> Optional[QPixmap]:
        try:
            if self.isVisible() and self.width() > 100 and self.height() > 60:
                pm = self._view.grab()
                if not pm.isNull():
                    self._cached_snap = pm
                    self._snap_dirty = False
                    return pm
        except Exception:
            pass
        return self._cached_snap

    def start_collapse_to_mini(self) -> None:
        if self._collapsed or self._animating or not self.isVisible():
            return
        self._idle_timer.stop()
        self._cancel_idle_hint()
        self._animating = True
        fw, fh = self.width(), self.height()
        gx, gy = self.x(), self.y()
        cx, cy = gx + fw // 2, gy + fh // 2
        self._center_anchor = (cx, cy)
        snap = self._capture_snapshot()
        # 先让原生 60fps 过渡层接管当前帧，再隐藏网页窗口（零卡顿、零尺寸重建）
        self._morph.play("collapse", snap, gx, gy, fw, fh, self._on_collapse_morph_done)
        self._collapsed = True
        self.hide()

    def _on_collapse_morph_done(self) -> None:
        self._animating = False
        cx, cy = self._current_center()
        self._mini.place_centered(cx, cy)
        self._mini.show()
        self._mini.raise_()
        self._mini.sync_voice_anim()
        self._morph.hide()

    def finish_collapse_resize(self) -> None:
        """兼容旧调用：直接切入原生横向小胶囊态。"""
        self._morph.stop_silent()
        self._collapsed = True
        self._animating = False
        cx, cy = self._current_center()
        self._center_anchor = (cx, cy)
        self.hide()
        self._mini.place_centered(cx, cy)
        self._mini.show()
        self._mini.sync_voice_anim()

    def expand_from_mini(self) -> None:
        if not self._collapsed or self._animating:
            return
        self._idle_timer.stop()
        self._animating = True
        cx, cy = self._current_center()
        fw, fh = self._full_size()
        nx, ny = self._clamped_full_pos(cx, cy)
        self._center_anchor = (nx + fw // 2, ny + fh // 2)
        self.move(nx, ny)
        snap = self._cached_snap
        self._mini.hide()
        # 若收缩期间主题/语言变过，先使用柔和云雾底图过渡，落地瞬间切换最新真实网页窗口
        use_snap = snap if (snap is not None and not self._snap_dirty) else None
        self._morph.play("expand", use_snap, nx, ny, fw, fh, self._on_expand_morph_done)

    def _on_expand_morph_done(self) -> None:
        self._collapsed = False
        self._animating = False
        self.show()
        self.raise_()
        self._apply_no_activate()
        # 延迟约 1-2 帧撤下过渡层，确保网页底层已完全合成，彻底消除瞬间闪烁
        QTimer.singleShot(30, lambda: (self._morph.hide() if (not self._animating and not self._collapsed) else None))
        self._hovered = self.frameGeometry().contains(QCursor.pos())
        self._reset_idle_timer()

    def finish_expand_state(self) -> None:
        self._morph.stop_silent()
        self._on_expand_morph_done()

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
        self._reset_idle_timer()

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
        cx, cy = self._current_center()
        self._scale_pct = pct
        self._prefs["kb_scale_pct"] = pct
        eff_zoom = 0.90 * (pct / 100.0)
        fw, fh = self._full_size()
        self._view.setZoomFactor(eff_zoom)
        self._place_centered(fw, fh, cx, cy)
        self._center_anchor = (self.x() + self.width() // 2, self.y() + self.height() // 2)
        self._snap_dirty = True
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
        self._center_anchor = (nx + self.width() // 2, ny + self.height() // 2)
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
            self._mini.sync_voice_anim()
            if self._js_ready:
                self._view.page().runJavaScript(f"window.__setVoice && window.__setVoice({str(self._voice_active).lower()});")

    def hide_all(self) -> None:
        """显式关闭/隐藏软键盘及迷你胶囊（绝不连带关闭悬浮条里的语音输入）。"""
        self._idle_timer.stop()
        self._cancel_idle_hint()
        self._save_pos_timer.stop()
        self._morph.stop_silent()
        was_collapsed = self._collapsed or self._mini.isVisible()
        if was_collapsed:
            nx, ny = self._clamped_full_pos(*self._current_center())
            self.move(nx, ny)
        self._persist_position()
        self._animating = False
        self._collapsed = False
        self._mini.hide()
        self.hide()
        # 收缩态时主窗已隐藏，self.hide() 不会触发 hideEvent，必须主动通知悬浮条熄灭软键盘状态
        _send_bar_udp("kb_state:0")

    def hideEvent(self, event) -> None:
        self._idle_timer.stop()
        self._idle_hint_timer.stop()
        self._persist_position()
        if not self._collapsed and not self._animating:
            _send_bar_udp("kb_state:0")
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._idle_timer.stop()
        self._morph.stop_silent()
        self._mini.hide()
        self._persist_position()
        _send_bar_udp("kb_state:0")
        super().closeEvent(event)

    def _on_udp(self) -> None:
        while self._udp.hasPendingDatagrams():
            data, _, _ = self._udp.readDatagram(256)
            msg = bytes(data).decode("utf-8", errors="ignore").strip()
            if msg == "toggle":
                if self.isVisible() or self._collapsed or self._mini.isVisible() or self._animating:
                    self.hide_all()
                else:
                    self.show()
                    self.raise_()
                    self._apply_no_activate()
            elif msg == "show":
                if self._collapsed or self._mini.isVisible():
                    self.expand_from_mini()
                else:
                    self.show()
                    self.raise_()
                    self._apply_no_activate()
            elif msg == "hide":
                self.hide_all()
            elif msg == "collapse":
                self.start_collapse_to_mini()
            elif msg == "expand":
                self.expand_from_mini()
            elif msg == "quit":
                QApplication.quit()
            elif msg.startswith("theme:"):
                dn = msg.split(":", 1)[1].strip()
                if dn in ("day", "night") and dn != self._dn:
                    self._dn = dn
                    self._snap_dirty = True
                    self._push_theme()
                    self._mini.update()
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
            elif msg.startswith("auto_collapse:"):
                try:
                    sec = int(msg.split(":", 1)[1].strip())
                    self.set_auto_collapse_sec(sec)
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
                _send_bar_udp("kb_state:1" if (self.isVisible() or self._collapsed or self._mini.isVisible() or self._animating) else "kb_state:0")
            elif msg.startswith("lang_state:"):
                zh = msg.endswith(":1")
                self._zh_mode = zh
                self._snap_dirty = True
                if self._js_ready:
                    self._view.page().runJavaScript(f"window.__setLang && window.__setLang({str(zh).lower()});")
            elif msg.startswith("voice_state:"):
                # 仅同步来自悬浮条的录音状态展示（语音不阻断自动收缩计时）
                st = msg.endswith("1")
                self._voice_active = st
                self._mini.sync_voice_anim()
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
