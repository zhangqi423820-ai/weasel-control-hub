"""Weasel Control Hub (小狼毫输入法中枢) — Standalone Open-Source Edition.

A modern, persistent, zero-lag PySide6 control hub for Rime Weasel (小狼毫) & rime-ice (雾凇拼音).
- Auto-detects Rime user directory & Weasel installation path on Windows 10/11
- Auto-follows Windows light/dark theme (or optional AGY Launcher theme if configured)
- Dynamically resolves <schema>.schema.yaml switch indices (zero switch-index bugs)
- High-DPI background pixmap cache + 60fps smooth wheel scroll + debounced async deploy
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

try:
    import winreg
except ImportError:
    winreg = None

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from xuanjin_ui import draw_svg_on_painter, paint_xuanjin_card


def detect_rime_user_dir() -> Path:
    """Auto-detect Rime user directory: env RIME_USER_DIR -> Registry -> %APPDATA%\\Rime."""
    env_dir = os.environ.get("RIME_USER_DIR", "").strip()
    if env_dir:
        p = Path(env_dir)
        if p.exists():
            return p
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Rime\Weasel") as k:
                val, _ = winreg.QueryValueEx(k, "RimeUserDir")
                if val and Path(val).exists():
                    return Path(val)
        except OSError:
            pass
    return Path(os.environ.get("APPDATA", str(Path.home()))) / "Rime"


def detect_weasel_dir() -> Path:
    """Auto-detect Weasel installation directory from Registry or Program Files."""
    if winreg is not None:
        for reg_path in (r"SOFTWARE\WOW6432Node\Rime\Weasel", r"SOFTWARE\Rime\Weasel"):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, reg_path) as k:
                    val, _ = winreg.QueryValueEx(k, "WeaselRoot")
                    if val and (Path(val) / "WeaselDeployer.exe").exists():
                        return Path(val)
            except OSError:
                pass
    for base in (Path(r"C:\Program Files\Rime"), Path(r"C:\Program Files (x86)\Rime")):
        if base.exists():
            cands = sorted(base.glob("weasel-*"), reverse=True)
            for c in cands:
                if (c / "WeaselDeployer.exe").exists():
                    return c
    return Path(r"C:\Program Files\Rime\weasel-0.18.0")


RIME_DIR = detect_rime_user_dir()
WEASEL_DIR = detect_weasel_dir()
WEASEL_DEPLOYER = WEASEL_DIR / "WeaselDeployer.exe"
WEASEL_SERVER = WEASEL_DIR / "WeaselServer.exe"

HUB_CFG = RIME_DIR / "hub_state.json"
WEASEL_YAML = RIME_DIR / "weasel.custom.yaml"
DEFAULT_YAML = RIME_DIR / "default.custom.yaml"
CUSTOM_PHRASE = RIME_DIR / "custom_phrase.txt"

OPTIONAL_AGY_CFG = Path(os.environ["AGY_LAUNCHER_CONFIG"]) if os.environ.get("AGY_LAUNCHER_CONFIG") else None

PALETTES = {
    "day": {
        "ink": "#26211A",
        "ink_soft": "#5C5140",
        "ink_muted": "#8A7E68",
        "gold": "#B58F44",
        "gold_hi": "#D4B36A",
        "gold_dim": "#DFCFA9",
        "seal": "#B8342A",
        "paper": "#FDF7EF",
        "surface": "rgba(255, 253, 249, 232)",
        "surface_alt": "rgba(246, 239, 226, 224)",
        "surface_hover": "rgba(240, 232, 215, 242)",
        "divider": "#E5D8B8",
        "scroll": "#C29F56",
    },
    "night": {
        "ink": "#EFEAE0",
        "ink_soft": "#D8C6A0",
        "ink_muted": "#9E927B",
        "gold": "#D8BA77",
        "gold_hi": "#F2DAA0",
        "gold_dim": "#5A4D33",
        "seal": "#E05A4D",
        "paper": "#11151B",
        "surface": "rgba(23, 28, 36, 232)",
        "surface_alt": "rgba(28, 34, 44, 224)",
        "surface_hover": "rgba(38, 45, 58, 242)",
        "divider": "#3F3727",
        "scroll": "#CEB47A",
    },
}

SKIN_NAMES = {
    "gold": "素玄·鎏金",
    "seal": "素玄·朱砂",
    "ink": "素玄·浓墨",
}

SCHEMAS = [
    ("rime_ice", "雾凇全拼（推荐）"),
    ("double_pinyin_flypy", "小鹤双拼"),
    ("double_pinyin", "自然码双拼"),
    ("double_pinyin_mspy", "微软双拼"),
    ("double_pinyin_sogou", "搜狗双拼"),
]

SHIFT_MODES = [
    ("commit_code", "提交已输入编码"),
    ("clear", "清除已输入编码"),
    ("commit_text", "上屏汉字并切英文"),
]

FONTS = [
    ("LXGW WenKai", "霞鹜文楷"),
    ("Microsoft YaHei UI", "微软雅黑"),
    ("SimSun", "宋体"),
    ("KaiTi", "楷体"),
]

DEFAULT_STATE = {
    "appearance_mode": "follow",
    "highlight_style": "gold",
    "horizontal": True,
    "page_size": 7,
    "font_face": "LXGW WenKai",
    "font_point": 16,
    "opacity_pct": 100,
    "corner_radius": 10,
    "schema": "rime_ice",
    "shift_action": "commit_code",
    "emoji_enabled": True,
    "traditional": False,
    "ascii_punct": False,
    "full_shape": False,
    "inline_preedit": True,
    "always_on_top": False,
}


def read_system_theme() -> Tuple[str, str]:
    """Read theme from optional AGY Launcher config or Windows 10/11 system dark mode."""
    if OPTIONAL_AGY_CFG and OPTIONAL_AGY_CFG.exists():
        try:
            data = json.loads(OPTIONAL_AGY_CFG.read_text(encoding="utf-8"))
            s = data.get("settings", {})
            t = "day" if s.get("theme", "night") == "day" else "night"
            f = s.get("ui_font", "Microsoft YaHei UI") or "Microsoft YaHei UI"
            return t, f
        except Exception:
            pass
    if winreg is not None:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as k:
                light, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
                return ("day" if int(light) == 1 else "night"), "Microsoft YaHei UI"
        except OSError:
            pass
    return "night", "Microsoft YaHei UI"


def load_state() -> Dict:
    st = dict(DEFAULT_STATE)
    try:
        if HUB_CFG.exists():
            saved = json.loads(HUB_CFG.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                st.update(saved)
    except Exception:
        pass
    return st


def save_state(st: Dict) -> None:
    RIME_DIR.mkdir(parents=True, exist_ok=True)
    HUB_CFG.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def resolve_day_night(st: Dict) -> str:
    mode = st.get("appearance_mode", "follow")
    if mode in ("day", "night"):
        return mode
    return read_system_theme()[0]


def hex_to_argb(hex_rgb: str, alpha_pct: int = 100) -> str:
    h = hex_rgb.lstrip("#")
    a = max(0, min(255, int(round(255 * alpha_pct / 100.0))))
    return f"0x{a:02X}{h.upper()}"


def parse_schema_switch_indices(schema_id: str) -> Dict[str, int]:
    """Dynamically resolve switch indices from <schema_id>.schema.yaml."""
    fallback = {
        "ascii_mode": 0,
        "ascii_punct": 1,
        "traditionalization": 2,
        "emoji": 3,
        "full_shape": 4,
    }
    schema_path = RIME_DIR / f"{schema_id}.schema.yaml"
    if not schema_path.exists():
        return fallback
    try:
        lines = schema_path.read_text(encoding="utf-8").splitlines()
        in_sw = False
        idx = -1
        found: Dict[str, int] = {}
        for line in lines:
            if re.match(r"^switches:\s*$", line):
                in_sw = True
                continue
            if in_sw:
                if line and not line[0].isspace() and not line.startswith("#"):
                    break
                m = re.match(r"^\s*-\s+name:\s*([a-zA-Z0-9_]+)", line)
                if m:
                    idx += 1
                    found[m.group(1)] = idx
        if found:
            return found
    except Exception:
        pass
    return fallback


def build_rime_configs(st: Dict) -> None:
    RIME_DIR.mkdir(parents=True, exist_ok=True)
    dn = resolve_day_night(st)
    hl = st.get("highlight_style", "gold")
    alpha = int(st.get("opacity_pct", 100))
    font_face = st.get("font_face", "LXGW WenKai")
    font_str = f"{font_face}, Microsoft YaHei UI" if font_face != "Microsoft YaHei UI" else "Microsoft YaHei UI"
    font_pt = int(st.get("font_point", 16))
    radius = int(st.get("corner_radius", 10))
    horiz = "true" if st.get("horizontal", True) else "false"
    inline_pre = "true" if st.get("inline_preedit", True) else "false"

    if dn == "day":
        back = hex_to_argb("#FDF7EF", alpha)
        border = "0xFFE5D8B8"
        shadow = "0x267A6A4E"
        text = "0xFF26211A"
        label = "0xFF8A7E68"
        comment = "0xFF5C5140"
        if hl == "seal":
            hl_bg, hl_fg, hl_lbl = "0xFFB8342A", "0xFFFDF7EF", "0xFFF6EFE2"
        elif hl == "ink":
            hl_bg, hl_fg, hl_lbl = "0xFF141414", "0xFFFAF9F5", "0xFFE05A4D"
        else:
            hl_bg, hl_fg, hl_lbl = "0xFFB58F44", "0xFFFFFFFF", "0xFFFDF7EF"
    else:
        back = hex_to_argb("#11151B", alpha)
        border = "0xFF5A4D33"
        shadow = "0x55020203"
        text = "0xFFEFEAE0"
        label = "0xFF9E927B"
        comment = "0xFFD8C6A0"
        if hl == "seal":
            hl_bg, hl_fg, hl_lbl = "0xFFB4362C", "0xFFFDF7EF", "0xFFF2DAA0"
        elif hl == "ink":
            hl_bg, hl_fg, hl_lbl = "0xFFEFECE2", "0xFF11151B", "0xFFB4362C"
        else:
            hl_bg, hl_fg, hl_lbl = "0xFFD8BA77", "0xFF0B0C0F", "0xFFB4362C"

    skin_label = SKIN_NAMES.get(hl, "素玄·鎏金")
    weasel_yaml = f"""patch:
  style:
    color_scheme: xuanjin_active
    color_scheme_dark: xuanjin_active
    horizontal: {horiz}
    inline_preedit: {inline_pre}
    display_tray_icon: false
    font_face: "{font_str}"
    label_font_face: "{font_str}"
    comment_font_face: "{font_str}"
    font_point: {font_pt}
    label_font_point: {max(9, font_pt - 3)}
    comment_font_point: {max(9, font_pt - 3)}
    label_format: "%s"
    layout:
      min_width: 110
      border_width: 1
      margin_x: 12
      margin_y: 8
      spacing: 10
      candidate_spacing: 14
      hilite_spacing: 6
      hilite_padding_x: 10
      hilite_padding_y: 4
      corner_radius: {radius}
      round_corner: {max(0, radius - 4)}
      shadow_radius: 6
      shadow_offset_x: 0
      shadow_offset_y: 2

  preset_color_schemes:
    xuanjin_active:
      name: "{skin_label}"
      color_format: argb
      back_color: {back}
      border_color: {border}
      shadow_color: {shadow}
      text_color: {text}
      hilited_text_color: {text}
      hilited_back_color: 0x00000000
      candidate_text_color: {text}
      label_color: {label}
      comment_text_color: {comment}
      hilited_candidate_text_color: {hl_fg}
      hilited_candidate_back_color: {hl_bg}
      hilited_label_color: {hl_lbl}
      hilited_comment_text_color: {hl_lbl}
      nextpage_color: {label}
      prevpage_color: {label}
"""
    WEASEL_YAML.write_text(weasel_yaml, encoding="utf-8")

    schema = st.get("schema", "rime_ice")
    page_size = int(st.get("page_size", 7))
    shift_act = st.get("shift_action", "commit_code")
    default_yaml = f"""patch:
  schema_list:
    - schema: {schema}
  menu/page_size: {page_size}
  ascii_composer/switch_key/Shift_L: {shift_act}
  ascii_composer/switch_key/Shift_R: {shift_act}
"""
    DEFAULT_YAML.write_text(default_yaml, encoding="utf-8")

    sw_map = parse_schema_switch_indices(schema)
    punct_val = 1 if st.get("ascii_punct", False) else 0
    trad_val = 1 if st.get("traditional", False) else 0
    emoji_val = 1 if st.get("emoji_enabled", True) else 0
    full_val = 1 if st.get("full_shape", False) else 0

    sw_lines = []
    for name, val in (
        ("ascii_punct", punct_val),
        ("traditionalization", trad_val),
        ("emoji", emoji_val),
        ("full_shape", full_val),
    ):
        if name in sw_map:
            sw_lines.append(f"  switches/@{sw_map[name]}/reset: {val}")

    schema_custom_yaml = (
        "patch:\n"
        "  translator/enable_completion: true\n"
        "  translator/spelling_hints: 0\n"
        + "\n".join(sw_lines)
        + "\n"
    )
    (RIME_DIR / f"{schema}.custom.yaml").write_text(schema_custom_yaml, encoding="utf-8")


def run_weasel_cmd_async(arg: str) -> None:
    if WEASEL_DEPLOYER.exists():
        subprocess.Popen([str(WEASEL_DEPLOYER), arg], creationflags=subprocess.CREATE_NO_WINDOW)


def run_weasel_deploy_sync() -> bool:
    if not WEASEL_DEPLOYER.exists():
        return False
    try:
        res = subprocess.run(
            [str(WEASEL_DEPLOYER), "/deploy"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=20,
        )
        return res.returncode == 0
    except Exception:
        return False


def restart_weasel_server() -> None:
    subprocess.Popen(
        [
            "powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
            f"Stop-Process -Name WeaselServer -Force -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 400; Start-Process '{WEASEL_SERVER}'",
        ],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def open_touch_keyboard() -> None:
    tabtip = Path(r"C:\Program Files\Common Files\microsoft shared\ink\TabTip.exe")
    if tabtip.exists():
        subprocess.Popen([str(tabtip)])
    else:
        subprocess.Popen(["osk.exe"])


def _parse_rgba(s: str) -> QColor:
    if s.startswith("rgba("):
        parts = [int(x.strip()) for x in s[5:-1].split(",")]
        return QColor(parts[0], parts[1], parts[2], parts[3])
    return QColor(s)


class SmoothScrollArea(QScrollArea):
    """60fps damped smooth-scrolling area."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._target_y: float = 0.0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._step_scroll)

    def wheelEvent(self, event):
        sb = self.verticalScrollBar()
        if sb.maximum() <= 0:
            event.ignore()
            return
        delta = event.angleDelta().y()
        if delta == 0:
            event.ignore()
            return
        if not self._anim_timer.isActive():
            self._target_y = float(sb.value())
        step = -delta * 0.52
        self._target_y = max(0.0, min(float(sb.maximum()), self._target_y + step))
        if not self._anim_timer.isActive():
            self._anim_timer.start()
        event.accept()

    def _step_scroll(self) -> None:
        sb = self.verticalScrollBar()
        cur = float(sb.value())
        diff = self._target_y - cur
        if abs(diff) < 0.8:
            sb.setValue(int(round(self._target_y)))
            self._anim_timer.stop()
            return
        sb.setValue(int(round(cur + diff * 0.28)))


class SvgIconWidget(QWidget):
    def __init__(self, icon_name: str, size: int = 15):
        super().__init__()
        self._icon_name = icon_name
        self._color = QColor("#D8BA77")
        self.setFixedSize(size, size)

    def set_icon(self, icon_name: str) -> None:
        self._icon_name = icon_name
        self.update()

    def set_color(self, color_hex: str) -> None:
        self._color = QColor(color_hex)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_svg_on_painter(p, self._icon_name, QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), self._color)


class SvgIconButton(QPushButton):
    def __init__(self, icon_name: str, tooltip: str, size: int = 26):
        super().__init__()
        self._icon_name = icon_name
        self._icon_color = QColor("#CEB888")
        self._hover_color = QColor("#D8BA77")
        self._hovered = False
        self.setToolTip(tooltip)
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_icon(self, icon_name: str) -> None:
        self._icon_name = icon_name
        self.update()

    def set_colors(self, pal: Dict, active: bool = False) -> None:
        self._icon_color = QColor(pal["gold"] if active else pal["ink_soft"])
        self._hover_color = QColor(pal["gold"])
        bd = pal["gold"] if active else pal["divider"]
        self.setStyleSheet(
            f"QPushButton {{ background: {pal['surface']}; border: 1px solid {bd}; border-radius: 7px; }}"
            f"QPushButton:hover {{ border-color: {pal['gold']}; background: {pal['surface_hover']}; }}"
        )
        self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pad = 6.0
        r = QRectF(pad, pad, self.width() - pad * 2, self.height() - pad * 2)
        draw_svg_on_painter(p, self._icon_name, r, self._hover_color if self._hovered else self._icon_color)


class AgyPopupList(QWidget):
    def __init__(self, parent_win, options: List[Tuple[str, str]], current_val, pal: Dict, ui_font: str, on_pick: Callable):
        super().__init__(parent_win, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._pal = pal
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(3)
        for val, label in options:
            b = QPushButton(label)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(30)
            if val == current_val:
                b.setStyleSheet(
                    f"QPushButton {{ background: {pal['surface_hover']}; color: {pal['gold']}; border: 1px solid {pal['gold']}; "
                    f"border-radius: 6px; text-align: left; padding: 0 10px; font-family: '{ui_font}'; font-size: 12px; font-weight: bold; }}"
                )
            else:
                b.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {pal['ink']}; border: 1px solid transparent; "
                    f"border-radius: 6px; text-align: left; padding: 0 10px; font-family: '{ui_font}'; font-size: 12px; }}"
                    f"QPushButton:hover {{ background: {pal['surface_hover']}; color: {pal['gold']}; }}"
                )
            b.clicked.connect(lambda checked=False, v=val: (self.close(), on_pick(v)))
            lay.addWidget(b)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        path = QPainterPath()
        path.addRoundedRect(r, 9, 9)
        p.fillPath(path, QColor(self._pal["paper"]))
        bd = QColor(self._pal["gold"])
        bd.setAlpha(128)
        p.setPen(QPen(bd, 1.0))
        p.drawPath(path)


class AgyDropdownButton(QPushButton):
    def __init__(self, options: List[Tuple[str, str]], current_val, on_change: Callable):
        super().__init__()
        self._options = options
        self._value = current_val
        self._on_change = on_change
        self._pal = PALETTES["night"]
        self._ui_font = "Microsoft YaHei UI"
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(30)
        self.setMinimumWidth(198)
        self.clicked.connect(self._open_popup)
        self._sync_text()

    def _sync_text(self) -> None:
        lbl = next((l for v, l in self._options if v == self._value), str(self._value))
        self.setText(f"   {lbl}")

    def apply_style(self, pal: Dict, ui_font: str) -> None:
        self._pal = pal
        self._ui_font = ui_font
        self.setStyleSheet(
            f"QPushButton {{ background: {pal['surface']}; color: {pal['ink']}; border: 1px solid {pal['divider']}; "
            f"border-radius: 7px; text-align: center; padding: 0 18px 0 22px; font-family: '{ui_font}'; font-size: 12px; }}"
            f"QPushButton:hover {{ border-color: {pal['gold']}; background: {pal['surface_hover']}; }}"
        )
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_svg_on_painter(p, "chevron_down", QRectF(10, 9, 12, 12), QColor(self._pal["ink_soft"]))

    def _open_popup(self) -> None:
        pop = AgyPopupList(self.window(), self._options, self._value, self._pal, self._ui_font, self._pick)
        pop.setFixedWidth(self.width())
        pop.move(self.mapToGlobal(QPoint(0, self.height() + 4)))
        pop.show()
        self._active_popup = pop

    def _pick(self, val) -> None:
        self._value = val
        self._sync_text()
        self._on_change(val)


class AgyToggleRow(QWidget):
    def __init__(self, icon_name: str, label_text: str, checked: bool, on_toggle: Callable):
        super().__init__()
        self._checked = checked
        self._on_toggle = on_toggle
        self._pal = PALETTES["night"]
        self._ui_font = "Microsoft YaHei UI"
        self._hovered = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(34)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 12, 0)
        lay.setSpacing(8)

        self.ico = SvgIconWidget(icon_name, 14)
        self.lbl = QLabel(label_text)
        self.dot = QWidget()
        self.dot.setFixedSize(7, 7)
        self.val = QLabel("")

        lay.addWidget(self.ico)
        lay.addWidget(self.lbl)
        lay.addStretch()
        lay.addWidget(self.dot)
        lay.addWidget(self.val)

    def set_checked(self, checked: bool) -> None:
        self._checked = checked
        self.refresh()

    def apply_style(self, pal: Dict, ui_font: str) -> None:
        self._pal = pal
        self._ui_font = ui_font
        self.refresh()

    def refresh(self) -> None:
        p = self._pal
        self.ico.set_color(p["gold"])
        self.lbl.setStyleSheet(f"color: {p['ink']}; font-family: '{self._ui_font}'; font-size: 12px; background: transparent;")
        if self._checked:
            self.dot.setVisible(True)
            self.dot.setStyleSheet(f"background: {p['seal']}; border-radius: 3px;")
            self.val.setText("已开启")
            self.val.setStyleSheet(f"color: {p['seal']}; font-family: '{self._ui_font}'; font-size: 11px; font-weight: bold; background: transparent;")
        else:
            self.dot.setVisible(False)
            self.val.setText("未开启")
            self.val.setStyleSheet(f"color: {p['ink_muted']}; font-family: '{self._ui_font}'; font-size: 11px; background: transparent;")
        self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(r, 7, 7)
        bg = self._pal["surface_hover"] if self._hovered else self._pal["surface"]
        p.fillPath(path, _parse_rgba(bg))
        bd = QColor(self._pal["gold"] if self._hovered else self._pal["divider"])
        bd.setAlpha(180 if self._hovered else 120)
        p.setPen(QPen(bd, 1.0))
        p.drawPath(path)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._checked = not self._checked
            self.refresh()
            self._on_toggle(self._checked)


class AgyActionButton(QPushButton):
    def __init__(self, icon_name: str, text: str, on_click: Callable):
        super().__init__(f"    {text}")
        self._icon_name = icon_name
        self._pal = PALETTES["night"]
        self._hovered = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(34)
        self.clicked.connect(on_click)

    def apply_style(self, pal: Dict, ui_font: str) -> None:
        self._pal = pal
        self.setStyleSheet(
            f"QPushButton {{ background: {pal['surface']}; color: {pal['ink']}; border: 1px solid {pal['divider']}; "
            f"border-radius: 8px; text-align: left; padding-left: 26px; font-family: '{ui_font}'; font-size: 12px; }}"
            f"QPushButton:hover {{ border-color: {pal['gold']}; color: {pal['gold']}; background: {pal['surface_hover']}; }}"
        )
        self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QColor(self._pal["gold"] if self._hovered else self._pal["ink_soft"])
        draw_svg_on_painter(p, self._icon_name, QRectF(10, 10, 14, 14), c)


class RimeHubWindow(QWidget):
    deploy_finished = Signal(bool, str)

    def __init__(self):
        super().__init__()
        self.state = load_state()
        self.dn, self.ui_font = read_system_theme()
        self.dn = resolve_day_night(self.state)
        self._drag_pos = None

        self._bg_cache_key: Optional[Tuple[int, int, str, float]] = None
        self._bg_cache_pix: Optional[QPixmap] = None

        self._deploy_lock = threading.Lock()
        self._deploy_running = False
        self._deploy_queued = False

        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
        if self.state.get("always_on_top", False):
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("小狼毫输入法中枢")
        self.setFixedSize(424, 720)

        self._deploy_timer = QTimer(self)
        self._deploy_timer.setSingleShot(True)
        self._deploy_timer.timeout.connect(self._trigger_async_deploy)
        self.deploy_finished.connect(self._on_deploy_finished)

        self._sync_timer = QTimer(self)
        self._sync_timer.timeout.connect(self._poll_system_theme)
        self._sync_timer.start(2500)

        self._row_icons: List[SvgIconWidget] = []
        self._row_labels: List[QLabel] = []
        self._val_labels: List[QLabel] = []
        self._sec_labels: List[QLabel] = []
        self._dividers: List[QFrame] = []
        self._sliders: List[QSlider] = []
        self._dropdowns: List[AgyDropdownButton] = []
        self._toggles: List[AgyToggleRow] = []
        self._action_btns: List[AgyActionButton] = []
        self._seg_groups: Dict[str, List[QPushButton]] = {}

        self._build_ui()
        self.apply_theme_styles()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 15)
        outer.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.logo_ico = SvgIconWidget("launcher_logo", 18)
        self.title_lbl = QLabel("小狼毫输入法中枢")
        self.status_pill = QLabel("跟随 · 玄")
        self.status_pill.setFixedHeight(22)

        self.pin_btn = SvgIconButton("pin_filled" if self.state["always_on_top"] else "pin", "窗口始终置顶")
        self.pin_btn.clicked.connect(self._toggle_topmost)

        self.deploy_btn = SvgIconButton("refresh", "立即重新部署小狼毫")
        self.deploy_btn.clicked.connect(self._force_deploy)

        self.close_btn = SvgIconButton("close", "关闭控制中枢")
        self.close_btn.clicked.connect(self.close)

        hdr.addWidget(self.logo_ico)
        hdr.addWidget(self.title_lbl)
        hdr.addWidget(self.status_pill)
        hdr.addStretch()
        hdr.addWidget(self.pin_btn)
        hdr.addWidget(self.deploy_btn)
        hdr.addWidget(self.close_btn)
        outer.addLayout(hdr)

        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("scrollBody")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 2, 8, 10)
        bl.setSpacing(9)
        self.scroll.setWidget(body)
        outer.addWidget(self.scroll, 1)

        self._add_section_header(bl, "候选框皮肤与样式")

        self._add_segmented_row(
            bl, "moon", "主题模式", "appearance_mode",
            [("follow", "跟随"), ("day", "素"), ("night", "玄")],
            lambda v: self._set_state("appearance_mode", v, immediate=True),
        )
        self._add_segmented_row(
            bl, "palette", "候选皮肤", "highlight_style",
            [("gold", "鎏金"), ("seal", "朱砂"), ("ink", "浓墨")],
            lambda v: self._set_state("highlight_style", v),
        )
        self._add_segmented_row(
            bl, "panel", "候选排版", "horizontal",
            [(True, "横排"), (False, "竖排")],
            lambda v: self._set_state("horizontal", v),
        )
        self._add_segmented_row(
            bl, "size", "每页词数", "page_size",
            [(5, "5 词"), (7, "7 词"), (9, "9 词")],
            lambda v: self._set_state("page_size", v),
        )

        self.font_dd = self._add_dropdown_row(
            bl, "edit", "候选字体", FONTS, self.state["font_face"],
            lambda v: self._set_state("font_face", v),
        )
        self.size_sl, self.size_val = self._add_slider_row(
            bl, "size", "字体大小", 11, 22, self.state["font_point"], "pt",
            lambda v: self._set_state("font_point", v, from_slider=True),
        )
        self.op_sl, self.op_val = self._add_slider_row(
            bl, "sliders", "背景透明", 65, 100, self.state["opacity_pct"], "%",
            lambda v: self._set_state("opacity_pct", v, from_slider=True),
        )
        self.rad_sl, self.rad_val = self._add_slider_row(
            bl, "dock", "窗口圆角", 0, 16, self.state["corner_radius"], "px",
            lambda v: self._set_state("corner_radius", v, from_slider=True),
        )

        self._add_divider(bl)
        self._add_section_header(bl, "输入行为与状态")

        self.schema_dd = self._add_dropdown_row(
            bl, "layers", "输入方案", SCHEMAS, self.state["schema"],
            lambda v: self._set_state("schema", v),
        )
        self.shift_dd = self._add_dropdown_row(
            bl, "settings", "Shift 键", SHIFT_MODES, self.state["shift_action"],
            lambda v: self._set_state("shift_action", v),
        )

        self._add_segmented_row(
            bl, "edit", "标点符号", "ascii_punct",
            [(False, "中"), (True, "英")],
            lambda v: self._set_state("ascii_punct", v),
        )
        self._add_segmented_row(
            bl, "layers", "字形输出", "traditional",
            [(False, "简"), (True, "繁")],
            lambda v: self._set_state("traditional", v),
        )
        self._add_segmented_row(
            bl, "size", "字符形态", "full_shape",
            [(False, "半角"), (True, "全角")],
            lambda v: self._set_state("full_shape", v),
        )
        self._add_segmented_row(
            bl, "panel", "拼音显示", "inline_preedit",
            [(True, "内嵌"), (False, "浮窗")],
            lambda v: self._set_state("inline_preedit", v),
        )

        self.emoji_toggle = AgyToggleRow(
            "palette", "候选 Emoji 表情", bool(self.state.get("emoji_enabled", True)),
            lambda v: self._set_state("emoji_enabled", v),
        )
        self._toggles.append(self.emoji_toggle)
        bl.addWidget(self.emoji_toggle)

        self._add_divider(bl)
        self._add_section_header(bl, "中枢设置与小狼毫工具")

        self.topmost_toggle = AgyToggleRow(
            "pin", "窗口始终置顶", bool(self.state.get("always_on_top", False)),
            self._on_topmost_toggle,
        )
        self._toggles.append(self.topmost_toggle)
        bl.addWidget(self.topmost_toggle)

        grid = QGridLayout()
        grid.setSpacing(8)
        actions = [
            ("dock", "26 键触摸键盘", open_touch_keyboard),
            ("edit", "编辑快捷短语", self._open_custom_phrase),
            ("cat_book", "用户词典管理", lambda: run_weasel_cmd_async("/dict")),
            ("refresh", "用户资料同步", lambda: run_weasel_cmd_async("/sync")),
            ("restart", "重启算法服务", restart_weasel_server),
            ("folder", "打开配置目录", lambda: os.startfile(str(RIME_DIR))),
        ]
        for idx, (ico, label, fn) in enumerate(actions):
            btn = AgyActionButton(ico, label, fn)
            self._action_btns.append(btn)
            grid.addWidget(btn, idx // 2, idx % 2)
        bl.addLayout(grid)

        self.foot_lbl = QLabel("就绪 · 修改后自动静默部署，仅点右上角关闭")
        self.foot_lbl.setFixedHeight(26)
        self.foot_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(self.foot_lbl)

    def _open_custom_phrase(self) -> None:
        RIME_DIR.mkdir(parents=True, exist_ok=True)
        if not CUSTOM_PHRASE.exists():
            CUSTOM_PHRASE.write_text("# Rime custom_phrase.txt\n", encoding="utf-8")
        os.startfile(str(CUSTOM_PHRASE))

    def _add_divider(self, parent_layout) -> None:
        div = QFrame()
        div.setFixedHeight(1)
        parent_layout.addWidget(div)
        self._dividers.append(div)

    def _add_section_header(self, parent_layout, title: str) -> None:
        lbl = QLabel(title)
        lbl.setFixedHeight(24)
        parent_layout.addWidget(lbl)
        self._sec_labels.append(lbl)

    def _add_segmented_row(self, parent_layout, ico_name, title, state_key, options, callback):
        row = QHBoxLayout()
        row.setSpacing(6)
        iw = SvgIconWidget(ico_name, 14)
        tl = QLabel(title)
        tl.setFixedWidth(64)
        row.addWidget(iw)
        row.addWidget(tl)
        row.addStretch()
        btns: List[QPushButton] = []
        min_w = 58 if len(options) == 3 else 74
        for val, text in options:
            b = QPushButton(text)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(28)
            b.setMinimumWidth(min_w)
            b.setProperty("seg_val", val)
            b.clicked.connect(lambda checked=False, v=val, k=state_key, cb=callback: (cb(v), self._refresh_segment_group(k)))
            row.addWidget(b)
            btns.append(b)
        parent_layout.addLayout(row)
        self._row_icons.append(iw)
        self._row_labels.append(tl)
        self._seg_groups[state_key] = btns
        return btns

    def _add_dropdown_row(self, parent_layout, ico_name, title, options, current, callback):
        row = QHBoxLayout()
        row.setSpacing(6)
        iw = SvgIconWidget(ico_name, 14)
        tl = QLabel(title)
        tl.setFixedWidth(64)
        dd = AgyDropdownButton(options, current, callback)
        row.addWidget(iw)
        row.addWidget(tl)
        row.addStretch()
        row.addWidget(dd)
        parent_layout.addLayout(row)
        self._row_icons.append(iw)
        self._row_labels.append(tl)
        self._dropdowns.append(dd)
        return dd

    def _add_slider_row(self, parent_layout, ico_name, title, lo, hi, current, suffix, callback):
        row = QHBoxLayout()
        row.setSpacing(6)
        iw = SvgIconWidget(ico_name, 14)
        tl = QLabel(title)
        tl.setFixedWidth(64)
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(lo, hi)
        sl.setValue(int(current))
        vl = QLabel(f"{current}{suffix}")
        vl.setFixedWidth(42)
        vl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        sl.valueChanged.connect(lambda v, l=vl, s=suffix, fn=callback: (l.setText(f"{v}{s}"), fn(v)))
        row.addWidget(iw)
        row.addWidget(tl)
        row.addWidget(sl, 1)
        row.addWidget(vl)
        parent_layout.addLayout(row)
        self._row_icons.append(iw)
        self._row_labels.append(tl)
        self._val_labels.append(vl)
        self._sliders.append(sl)
        return sl, vl

    def _on_topmost_toggle(self, val: bool) -> None:
        self.state["always_on_top"] = val
        save_state(self.state)
        self._apply_topmost_flag(val)

    def _toggle_topmost(self) -> None:
        new_val = not bool(self.state.get("always_on_top", False))
        self.state["always_on_top"] = new_val
        save_state(self.state)
        self.topmost_toggle.set_checked(new_val)
        self._apply_topmost_flag(new_val)

    def _apply_topmost_flag(self, topmost: bool) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
        if topmost:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.pin_btn.set_icon("pin_filled" if topmost else "pin")
        self.pin_btn.set_colors(PALETTES[self.dn], active=topmost)
        self.show()
        self.foot_lbl.setText("已开启窗口始终置顶" if topmost else "已取消窗口置顶")

    def _set_state(self, key: str, val, immediate: bool = False, from_slider: bool = False) -> None:
        if self.state.get(key) == val:
            return
        self.state[key] = val
        if not from_slider:
            new_dn = resolve_day_night(self.state)
            if new_dn != self.dn:
                self.dn = new_dn
                self.apply_theme_styles()
            elif key == "appearance_mode":
                self._update_status_pill()
        self.foot_lbl.setText("已记录更改，后台静默部署中...")
        self._deploy_timer.start(120 if immediate else 400)

    def _trigger_async_deploy(self) -> None:
        snapshot = dict(self.state)
        with self._deploy_lock:
            if self._deploy_running:
                self._deploy_queued = True
                return
            self._deploy_running = True
            self._deploy_queued = False
        threading.Thread(target=self._deploy_worker, args=(snapshot,), daemon=True).start()

    def _deploy_worker(self, snapshot: Dict) -> None:
        ok = False
        try:
            save_state(snapshot)
            build_rime_configs(snapshot)
            ok = run_weasel_deploy_sync()
        except Exception:
            ok = False

        dn_txt = "素" if resolve_day_night(snapshot) == "day" else "玄"
        skin_txt = SKIN_NAMES.get(snapshot.get("highlight_style", "gold"), "素玄·鎏金")
        punct_txt = "英标" if snapshot.get("ascii_punct") else "中标"
        summary = f"已生效 · {dn_txt} · {skin_txt} · {punct_txt} · {snapshot['font_point']}pt"
        self.deploy_finished.emit(ok, summary)

        rerun = False
        with self._deploy_lock:
            if self._deploy_queued:
                self._deploy_queued = False
                rerun = True
            else:
                self._deploy_running = False
        if rerun:
            self._deploy_worker(dict(self.state))

    def _on_deploy_finished(self, ok: bool, summary: str) -> None:
        self._update_status_pill()
        self.foot_lbl.setText(summary if ok else "配置已写入（未检测到小狼毫部署器）")

    def _force_deploy(self) -> None:
        self.foot_lbl.setText("正在手动重新部署小狼毫...")
        self._deploy_timer.start(10)

    def _poll_system_theme(self) -> None:
        if self.state.get("appearance_mode", "follow") != "follow":
            return
        sys_dn, sys_font = read_system_theme()
        if sys_dn != self.dn or sys_font != self.ui_font:
            self.dn = sys_dn
            self.ui_font = sys_font
            self.apply_theme_styles()
            self._deploy_timer.start(100)

    def _update_status_pill(self) -> None:
        dn_txt = "素" if self.dn == "day" else "玄"
        mode_txt = "跟随" if self.state["appearance_mode"] == "follow" else "手动"
        self.status_pill.setText(f"{mode_txt} · {dn_txt}")

    def _refresh_segment_group(self, state_key: str) -> None:
        btns = self._seg_groups.get(state_key)
        if not btns:
            return
        p = PALETTES[self.dn]
        f = self.ui_font
        active = self.state.get(state_key)
        css_on = (
            f"QPushButton {{ background: {p['surface']}; color: {p['gold']}; border: 1.5px solid {p['gold']}; "
            f"border-radius: 7px; padding: 0 10px; font-family: '{f}'; font-size: 12px; font-weight: bold; }}"
        )
        css_off = (
            f"QPushButton {{ background: {p['surface_alt']}; color: {p['ink_soft']}; border: 1px solid {p['divider']}; "
            f"border-radius: 7px; padding: 0 10px; font-family: '{f}'; font-size: 12px; }}"
            f"QPushButton:hover {{ border-color: {p['gold']}; color: {p['ink']}; }}"
        )
        for b in btns:
            b.setStyleSheet(css_on if b.property("seg_val") == active else css_off)

    def _refresh_all_segments(self) -> None:
        for key in self._seg_groups:
            self._refresh_segment_group(key)

    def _ensure_bg_cache(self) -> QPixmap:
        dpr = float(self.devicePixelRatioF())
        key = (self.width(), self.height(), self.dn, dpr)
        if self._bg_cache_key == key and self._bg_cache_pix is not None:
            return self._bg_cache_pix
        pix = QPixmap(int(round(self.width() * dpr)), int(round(self.height() * dpr)))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        paint_xuanjin_card(p, self.width(), self.height(), theme=self.dn, radius=10.0)
        p.end()
        self._bg_cache_key = key
        self._bg_cache_pix = pix
        return pix

    def apply_theme_styles(self) -> None:
        p = PALETTES[self.dn]
        f = self.ui_font
        self._bg_cache_key = None

        self.logo_ico.set_color(p["gold"])
        self.title_lbl.setStyleSheet(f"color: {p['gold']}; font-family: '{f}'; font-size: 14px; font-weight: bold; background: transparent;")
        self._update_status_pill()
        self.status_pill.setStyleSheet(
            f"color: {p['ink_soft']}; background: {p['surface']}; border: 1px solid {p['divider']}; "
            f"border-radius: 9px; padding: 0 8px; font-family: '{f}'; font-size: 10px;"
        )

        self.pin_btn.set_colors(p, active=bool(self.state.get("always_on_top", False)))
        self.deploy_btn.set_colors(p)
        self.close_btn.set_colors(p)

        self.scroll.setStyleSheet(
            f"QScrollArea {{ background: transparent; }}"
            f"QWidget#scrollBody {{ background: transparent; }}"
            f"QScrollBar:vertical {{ background: transparent; width: 4px; margin: 2px 0; }}"
            f"QScrollBar::handle:vertical {{ background: {p['scroll']}; border-radius: 2px; min-height: 28px; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}"
            f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}"
        )

        sec_css = (
            f"color: {p['gold']}; background: {p['surface']}; border: 1px solid {p['divider']}; "
            f"border-radius: 6px; padding: 2px 8px; font-family: '{f}'; font-size: 11px; font-weight: bold;"
        )
        for slbl in self._sec_labels:
            slbl.setStyleSheet(sec_css)

        for div in self._dividers:
            div.setStyleSheet(f"background: {p['divider']};")

        for iw in self._row_icons:
            iw.set_color(p["gold"])
        for tl in self._row_labels:
            tl.setStyleSheet(f"color: {p['ink']}; font-family: '{f}'; font-size: 12px; background: transparent;")
        for vl in self._val_labels:
            vl.setStyleSheet(f"color: {p['ink_soft']}; font-family: '{f}'; font-size: 11px; background: transparent;")

        for dd in self._dropdowns:
            dd.apply_style(p, f)

        sl_css = (
            f"QSlider::groove:horizontal {{ height: 2px; background: {p['divider']}; border-radius: 1px; }}"
            f"QSlider::sub-page:horizontal {{ background: {p['gold']}; border-radius: 1px; }}"
            f"QSlider::handle:horizontal {{ background: {p['paper']}; border: 2px solid {p['gold']}; width: 11px; height: 11px; margin: -5px 0; border-radius: 6px; }}"
        )
        for sl in self._sliders:
            sl.setStyleSheet(sl_css)

        for t in self._toggles:
            t.apply_style(p, f)

        for b in self._action_btns:
            b.apply_style(p, f)

        self.foot_lbl.setStyleSheet(
            f"color: {p['ink_soft']}; background: {p['surface']}; border: 1px solid {p['divider']}; "
            f"border-radius: 7px; font-family: '{f}'; font-size: 11px;"
        )
        self._refresh_all_segments()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._ensure_bg_cache())

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None


def main() -> None:
    app = QApplication(sys.argv)
    win = RimeHubWindow()
    geo = app.primaryScreen().availableGeometry()
    win.move(geo.center().x() - win.width() // 2, geo.center().y() - win.height() // 2)
    win.show()

    if "--self-test" in sys.argv:
        assets_dir = Path(__file__).resolve().parent / "assets"
        assets_dir.mkdir(parents=True, exist_ok=True)

        def _run_test():
            win.state["appearance_mode"] = "day"
            win.state["highlight_style"] = "gold"
            win.dn = "day"
            win.apply_theme_styles()
            win.grab().save(str(assets_dir / "xuanjin_preview_day.png"))
            win.state["appearance_mode"] = "night"
            win.state["highlight_style"] = "gold"
            win.dn = "night"
            win.apply_theme_styles()
            win.grab().save(str(assets_dir / "xuanjin_preview_night.png"))
            app.quit()

        QTimer.singleShot(250, _run_test)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
