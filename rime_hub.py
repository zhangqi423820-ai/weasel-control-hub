"""小狼毫输入法中枢 v4 — 100% 独立运行「素玄 · 国潮鎏金」视觉系统（零外部依赖、预烘焙 2x 底图、全项核验）."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import winreg
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtNetwork import QHostAddress, QUdpSocket
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from rime_icons import draw_rime_svg
from rime_voice import (
    ASR_PRESETS,
    ASR_PRESET_MAP,
    PROXY_MODES,
    MicLevelTester,
    get_provider_key_group,
    get_provider_key_presets,
    list_audio_input_devices,
    load_voice_secrets,
    save_voice_secrets,
    test_asr_connection,
)


def _draw_any_svg(painter: QPainter, name: str, rect: QRectF, color: QColor) -> None:
    draw_rime_svg(painter, name, rect, color)


def _detect_rime_user_dir(script_dir: Path) -> Path:
    """自动探测小狼毫用户配置目录：若脚本就在 Rime 用户目录中则直接复用，否则读注册表/APPDATA。"""
    if (script_dir / "default.yaml").exists() or (script_dir / "weasel.yaml").exists():
        return script_dir
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Rime\Weasel") as k:
            val, _ = winreg.QueryValueEx(k, "RimeUserDir")
            if val and Path(val).exists():
                return Path(val)
    except Exception:
        pass
    appdata = os.environ.get("APPDATA")
    if appdata:
        cand = Path(appdata) / "Rime"
        if cand.exists():
            return cand
    return script_dir


def _detect_weasel_install_dir() -> Path:
    """自动探测小狼毫安装目录（兼容任意版本号与安装盘符）。"""
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for sub in (r"Software\Rime\Weasel", r"Software\WOW6432Node\Rime\Weasel"):
            try:
                with winreg.OpenKey(root, sub) as k:
                    val, _ = winreg.QueryValueEx(k, "WeaselRoot")
                    if val and (Path(val) / "WeaselDeployer.exe").exists():
                        return Path(val)
            except Exception:
                pass
    for base in (Path(r"C:\Program Files\Rime"), Path(r"C:\Program Files (x86)\Rime"), Path(r"D:\Program Files\Rime")):
        if base.exists():
            cands = sorted(base.glob("weasel-*"), reverse=True)
            for c in cands:
                if (c / "WeaselDeployer.exe").exists():
                    return c
    return Path(r"C:\Program Files\Rime\weasel-0.18.0")


RIME_DIR = Path(__file__).resolve().parent
RIME_USER_DIR = _detect_rime_user_dir(RIME_DIR)
ASSETS_DIR = RIME_DIR / "assets"
HUB_CFG = RIME_DIR / "hub_state.json"
WEASEL_YAML = RIME_USER_DIR / "weasel.custom.yaml"
DEFAULT_YAML = RIME_USER_DIR / "default.custom.yaml"
CUSTOM_PHRASE = RIME_USER_DIR / "custom_phrase.txt"

WEASEL_DIR = _detect_weasel_install_dir()
WEASEL_DEPLOYER = WEASEL_DIR / "WeaselDeployer.exe"
WEASEL_SERVER = WEASEL_DIR / "WeaselServer.exe"
WEASEL_SETUP = WEASEL_DIR / "WeaselSetup.exe"
AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_REG_NAME = "RimeXuanjinBar"

PALETTES = {
    "day": {
        "ink": "#26211A",
        "ink_soft": "#5C5140",
        "ink_muted": "#8A7E68",
        "gold": "#B58F44",
        "gold_hi": "#D4B36A",
        "gold_dim": "#DFCFA9",
        "seal": "#B8342A",
        "jade": "#2F866E",
        "jade_hi": "#46A388",
        "jade_bg": "rgba(47, 134, 110, 0.10)",
        "jade_bd": "rgba(47, 134, 110, 0.42)",
        "paper": "#FDF7EF",
        "surface": "rgba(255, 253, 249, 232)",
        "surface_alt": "rgba(246, 239, 226, 224)",
        "surface_hover": "rgba(240, 232, 215, 242)",
        "divider": "#E5D8B8",
        "line_soft": "rgba(181, 143, 68, 0.24)",
        "line_active": "rgba(181, 143, 68, 0.78)",
        "sel_bg": "rgba(181, 143, 68, 0.12)",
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
        "jade": "#5CC4A6",
        "jade_hi": "#8EE0C6",
        "jade_bg": "rgba(92, 196, 166, 0.12)",
        "jade_bd": "rgba(92, 196, 166, 0.44)",
        "paper": "#11151B",
        "surface": "rgba(23, 28, 36, 232)",
        "surface_alt": "rgba(28, 34, 44, 224)",
        "surface_hover": "rgba(38, 45, 58, 242)",
        "divider": "#3F3727",
        "line_soft": "rgba(216, 186, 119, 0.18)",
        "line_active": "rgba(216, 186, 119, 0.76)",
        "sel_bg": "rgba(216, 186, 119, 0.13)",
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

CAPS_MODES = [
    ("clear", "清除编码并切大写"),
    ("commit_code", "提交编码并切大写"),
    ("commit_text", "上屏汉字并切大写"),
    ("noop", "禁用 Caps 切英文"),
]

FONTS = [
    ("LXGW WenKai", "霞鹜文楷"),
    ("Microsoft YaHei UI", "微软雅黑"),
    ("SimSun", "宋体"),
    ("KaiTi", "楷体"),
]

DEFAULT_STATE = {
    "appearance_mode": "night",
    "highlight_style": "gold",
    "horizontal": True,
    "page_size": 7,
    "font_face": "LXGW WenKai",
    "font_point": 16,
    "opacity_pct": 100,
    "corner_radius": 10,
    "schema": "rime_ice",
    "enabled_schemas": ["rime_ice"],
    "shift_action": "commit_code",
    "caps_action": "clear",
    "emoji_enabled": True,
    "traditional": False,
    "ascii_punct": False,
    "full_shape": False,
    "inline_preedit": True,
    "enable_user_dict": True,
    "display_tray_icon": False,
    "ascii_apps": [],
    "kb_switch": "brown",
    "kb_hover_snd": "silk",
    "kb_fx": "off",
    "kb_scale_pct": 100,
    "kb_auto_collapse_sec": 3,
    "voice_provider": "moss",
    "voice_mode": "free",
    "autostart": True,
    "always_on_top": True,
}


BAR_SYNC_PORT = 47891
HUB_UDP_PORT = 47893
MCP_SESSIONS_DIR = RIME_DIR / "mcp_sessions"
MCP_SERVER_KEY = "weasel-control-hub"

MCP_TOOL_SUMMARIES: List[Tuple[str, str]] = [
    ("get_hub_status", "查看中枢当前外观、输入开关、语音引擎、热词与代理状态"),
    ("update_rime_settings", "调整日夜主题、皮肤、字体字号、每页词数、方案、软键盘参数并部署"),
    ("list_custom_phrases", "浏览或搜索快捷短语（custom_phrase.txt）"),
    ("upsert_custom_phrase", "新增或修改快捷短语并自动部署"),
    ("delete_custom_phrase", "按编码或内容删除快捷短语"),
    ("manage_ascii_apps", "管理自动切换英文的应用白名单"),
    ("update_voice_hotwords", "查看或增删语音识别自定义热词"),
    ("configure_voice_asr", "切换语音引擎、识别模式、网络代理策略与断句阈值"),
    ("test_voice_connection", "用静音片段实测当前语音接口连通性"),
    ("deploy_or_restart_weasel", "触发重新部署、重启算法服务或用户资料同步"),
    ("get_voice_logs", "读取脱敏后的最近语音错误日志"),
]

_k32_mcp = ctypes.WinDLL("kernel32", use_last_error=True)
_k32_mcp.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32_mcp.OpenProcess.restype = wintypes.HANDLE
_k32_mcp.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_k32_mcp.GetExitCodeProcess.restype = wintypes.BOOL
_k32_mcp.CloseHandle.argtypes = [wintypes.HANDLE]
_k32_mcp.CloseHandle.restype = wintypes.BOOL


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        h = _k32_mcp.OpenProcess(0x1000, False, int(pid))
        if not h:
            return ctypes.get_last_error() == 5
        try:
            code = wintypes.DWORD(0)
            if _k32_mcp.GetExitCodeProcess(h, ctypes.byref(code)):
                return code.value == 259
            return False
        finally:
            _k32_mcp.CloseHandle(h)
    except Exception:
        return False


def read_mcp_live_sessions(max_stale_sec: float = 18.0) -> List[Dict]:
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


def _detect_python_console_exe() -> str:
    cur = Path(sys.executable)
    if cur.name.lower() == "pythonw.exe":
        cand = cur.with_name("python.exe")
        if cand.exists():
            return str(cand)
    return str(cur)


def _build_mcp_server_entry() -> Dict:
    return {
        "command": _detect_python_console_exe(),
        "args": [str(RIME_DIR / "rime_mcp.py")],
        "env": {"PYTHONUTF8": "1"},
    }


def _build_mcp_snippet_json() -> str:
    return json.dumps({"mcpServers": {MCP_SERVER_KEY: _build_mcp_server_entry()}}, ensure_ascii=False, indent=2)


def _build_mcp_ai_prompt() -> str:
    entry = _build_mcp_server_entry()
    return (
        f"请帮我把本地小狼毫控制中枢 MCP（名称 {MCP_SERVER_KEY}）接入你的 MCP 配置中，"
        f"使用 stdio 模式，不要改动我原有的其他 MCP 服务。具体参数：\n"
        f"- command：{entry['command']}\n"
        f"- args：[{json.dumps(entry['args'][0], ensure_ascii=False)}]\n"
        f"- env：{{\"PYTHONUTF8\": \"1\"}}\n"
        f"接入前请先备份原配置文件，写完后告诉我如何刷新生效。"
    )


def _detect_mcp_clients() -> List[Dict]:
    home = Path.home()
    appdata = Path(os.environ.get("APPDATA") or str(home / "AppData" / "Roaming"))
    specs = [
        ("antigravity", "Antigravity", home / ".gemini" / "config" / "mcp_config.json", home / ".gemini"),
        ("claude", "Claude Desktop", appdata / "Claude" / "claude_desktop_config.json", appdata / "Claude"),
        ("cursor", "Cursor", home / ".cursor" / "mcp.json", home / ".cursor"),
        ("windsurf", "Windsurf", home / ".codeium" / "windsurf" / "mcp_config.json", home / ".codeium" / "windsurf"),
    ]
    expected_script = str((RIME_DIR / "rime_mcp.py").resolve()).lower()
    results: List[Dict] = []
    for cid, name, cfg_path, root_dir in specs:
        root_exists = root_dir.exists()
        file_exists = cfg_path.exists()
        status = "missing"
        if root_exists or file_exists:
            status = "unconfigured"
            if file_exists:
                try:
                    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
                    servers = raw.get("mcpServers") if isinstance(raw, dict) else None
                    entry = servers.get(MCP_SERVER_KEY) if isinstance(servers, dict) else None
                    if isinstance(entry, dict):
                        args = entry.get("args") or []
                        cur_arg = str(args[0]).strip().lower() if args else ""
                        if cur_arg and Path(cur_arg).resolve().as_posix().lower() == Path(expected_script).resolve().as_posix().lower():
                            status = "configured"
                        else:
                            status = "outdated"
                except Exception:
                    status = "invalid_json"
        results.append({
            "id": cid,
            "name": name,
            "config_path": cfg_path,
            "root_dir": root_dir,
            "root_exists": root_exists,
            "file_exists": file_exists,
            "status": status,
        })
    return results


def _write_mcp_client_config(client: Dict, remove: bool = False) -> Tuple[bool, str]:
    cfg_path: Path = client["config_path"]
    name: str = client["name"]
    try:
        if cfg_path.exists():
            raw_text = cfg_path.read_text(encoding="utf-8")
            try:
                data = json.loads(raw_text) if raw_text.strip() else {}
            except Exception:
                return False, f"{name} 的原配置文件格式有误，为避免损坏未做修改"
            if not isinstance(data, dict):
                return False, f"{name} 的原配置文件结构异常，未做修改"
            bak_path = cfg_path.with_name(cfg_path.name + ".bak")
            bak_path.write_bytes(cfg_path.read_bytes())
        else:
            if remove:
                return True, f"{name} 尚未接入，无需移除"
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            data = {}

        servers = data.get("mcpServers")
        if not isinstance(servers, dict):
            servers = {}
            data["mcpServers"] = servers

        if remove:
            if MCP_SERVER_KEY not in servers:
                return True, f"{name} 当前未包含 {MCP_SERVER_KEY}"
            del servers[MCP_SERVER_KEY]
        else:
            servers[MCP_SERVER_KEY] = _build_mcp_server_entry()

        tmp_path = cfg_path.with_name(cfg_path.name + ".tmp")
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, cfg_path)
        if remove:
            return True, f"已从 {name} 移除（原配置已备份为 .bak）"
        return True, f"已写入 {name} 配置（已自动备份 .bak），请刷新或重启 {name} 生效"
    except Exception as exc:
        return False, f"写入 {name} 失败：{exc}"


def _get_mcp_overview() -> Dict:
    live = read_mcp_live_sessions()
    clients = _detect_mcp_clients()
    configured = [c for c in clients if c["status"] == "configured"]
    if live:
        state = "connected"
    elif configured:
        state = "configured"
    else:
        state = "disconnected"
    return {
        "state": state,
        "live_sessions": live,
        "clients": clients,
        "configured_clients": configured,
    }


def _run_mcp_self_test() -> Tuple[bool, str]:
    script = RIME_DIR / "rime_mcp.py"
    if not script.exists():
        return False, "未找到同目录下的 rime_mcp.py 脚本"
    py_exe = _detect_python_console_exe()
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    payload = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "hub-selftest", "version": "1.0"}}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
    ]) + "\n"
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [py_exe, str(script)],
            input=payload,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            timeout=12,
            creationflags=creation_flags,
        )
        if proc.returncode != 0:
            err = (proc.stderr or "").strip().splitlines()
            return False, f"接口启动异常：{err[-1] if err else f'退出码 {proc.returncode}'}"
        lines = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
        tools = lines[-1].get("result", {}).get("tools", []) if lines else []
        if not tools:
            return False, "接口已启动，但未返回可用工具列表"
        return True, f"自检通过 · 握手与心跳正常，共 {len(tools)} 项工具可用"
    except subprocess.TimeoutExpired:
        return False, "自检超时（12 秒），请检查 Python 环境"
    except Exception as exc:
        return False, f"自检失败：{exc}"


def read_windows_system_theme() -> str:
    """读取 Windows 11 系统浅色/深色主题（AppsUseLightTheme）。"""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as k:
            val, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
            return "day" if int(val) == 1 else "night"
    except Exception:
        return "night"


def get_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ) as k:
            val, _ = winreg.QueryValueEx(k, AUTOSTART_REG_NAME)
            return bool(str(val).strip())
    except Exception:
        return False


def set_autostart_enabled(enabled: bool) -> None:
    """管理当前用户的 Windows 开机自启注册表项。"""
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw if pyw.exists() else Path(sys.executable))
    bar_script = str(RIME_DIR / "rime_bar.py")
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_SET_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, AUTOSTART_REG_NAME, 0, winreg.REG_SZ, f'"{exe}" "{bar_script}"')
            else:
                try:
                    winreg.DeleteValue(k, AUTOSTART_REG_NAME)
                except FileNotFoundError:
                    pass
    except Exception:
        pass


def notify_bar_theme_sync(dn: str, mode: str) -> None:
    """毫秒级 UDP 实时通知悬浮状态栏与软键盘同步主题，消除轮询延迟与闪烁。"""
    try:
        import socket
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        sock.sendto(f"theme:{dn}:{mode}".encode("utf-8"), ("127.0.0.1", BAR_SYNC_PORT))
        sock.close()
    except Exception:
        pass


def load_state() -> Dict:
    st = dict(DEFAULT_STATE)
    try:
        if HUB_CFG.exists():
            saved = json.loads(HUB_CFG.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                st.update(saved)
    except Exception:
        pass
    if st.get("voice_mode") not in ("free", "click"):
        st["voice_mode"] = "free"
    try:
        sc = max(50, min(150, int(st.get("kb_scale_pct", 100))))
        st["kb_scale_pct"] = 50 + int(round((sc - 50) / 5.0)) * 5
    except Exception:
        st["kb_scale_pct"] = 100
    try:
        ac = int(st.get("kb_auto_collapse_sec", 3))
        st["kb_auto_collapse_sec"] = 0 if ac <= 0 else max(3, min(60, ac))
    except Exception:
        st["kb_auto_collapse_sec"] = 3
    return st


def save_state(st: Dict) -> None:
    HUB_CFG.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def resolve_day_night(st: Dict) -> str:
    mode = st.get("appearance_mode", "night")
    if mode in ("day", "night"):
        return mode
    return read_windows_system_theme()


def hex_to_argb(hex_rgb: str, alpha_pct: int = 100) -> str:
    h = hex_rgb.lstrip("#")
    a = max(0, min(255, int(round(255 * alpha_pct / 100.0))))
    return f"0x{a:02X}{h.upper()}"


def parse_schema_switch_indices(schema_id: str) -> Dict[str, int]:
    """从 <schema_id>.schema.yaml 动态解析 switches 索引，彻底避免索引错位。"""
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
    dn = resolve_day_night(st)
    hl = st.get("highlight_style", "gold")
    alpha = int(st.get("opacity_pct", 100))
    font_face = st.get("font_face", "LXGW WenKai")
    font_str = f"{font_face}, Microsoft YaHei UI" if font_face != "Microsoft YaHei UI" else "Microsoft YaHei UI"
    font_pt = int(st.get("font_point", 16))
    radius = int(st.get("corner_radius", 10))
    horiz = "true" if st.get("horizontal", True) else "false"
    inline_pre = "true" if st.get("inline_preedit", True) else "false"
    tray_ico = "true" if st.get("display_tray_icon", False) else "false"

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
    display_tray_icon: {tray_ico}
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
      name: "素玄 {skin_label}"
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
    raw_apps = st.get("ascii_apps") or []
    clean_apps: List[str] = []
    seen_apps = set()
    for a in raw_apps:
        name = str(a).strip().lower()
        if not name:
            continue
        if not name.endswith(".exe"):
            name += ".exe"
        if name not in seen_apps:
            seen_apps.add(name)
            clean_apps.append(name)
    if clean_apps:
        app_lines = ["\n  app_options:"]
        for exe_name in clean_apps:
            safe_exe = exe_name.replace('"', "")
            app_lines.append(f'    "{safe_exe}":')
            app_lines.append("      ascii_mode: true")
        weasel_yaml += "\n".join(app_lines) + "\n"

    WEASEL_YAML.write_text(weasel_yaml, encoding="utf-8")

    schema = str(st.get("schema", "rime_ice"))
    raw_enabled = st.get("enabled_schemas") or [schema]
    valid_ids = {sid for sid, _ in SCHEMAS}
    enabled_list: List[str] = []
    for sid in [schema, *raw_enabled]:
        s_str = str(sid).strip()
        if s_str in valid_ids and s_str not in enabled_list:
            enabled_list.append(s_str)
    if not enabled_list:
        enabled_list = ["rime_ice"]

    page_size = int(st.get("page_size", 7))
    shift_act = str(st.get("shift_action", "commit_code"))
    caps_act = str(st.get("caps_action", "clear"))
    schema_yaml_lines = "\n".join(f"    - schema: {sid}" for sid in enabled_list)
    default_yaml = f"""patch:
  schema_list:
{schema_yaml_lines}
  menu/page_size: {page_size}
  ascii_composer/switch_key/Shift_L: {shift_act}
  ascii_composer/switch_key/Shift_R: {shift_act}
  ascii_composer/switch_key/Caps_Lock: {caps_act}
"""
    DEFAULT_YAML.write_text(default_yaml, encoding="utf-8")

    punct_val = 1 if st.get("ascii_punct", False) else 0
    trad_val = 1 if st.get("traditional", False) else 0
    emoji_val = 1 if st.get("emoji_enabled", True) else 0
    full_val = 1 if st.get("full_shape", False) else 0
    user_dict_str = "true" if st.get("enable_user_dict", True) else "false"

    for sid in enabled_list:
        sw_map = parse_schema_switch_indices(sid)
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
            f"  translator/enable_user_dict: {user_dict_str}\n"
            "  translator/spelling_hints: 0\n"
            + "\n".join(sw_lines)
            + "\n"
        )
        (RIME_DIR / f"{sid}.custom.yaml").write_text(schema_custom_yaml, encoding="utf-8")


def open_weasel_setup() -> None:
    if WEASEL_SETUP.exists():
        subprocess.Popen([str(WEASEL_SETUP)])


def open_weasel_logs() -> None:
    temp_dir = Path(os.environ.get("TEMP") or os.environ.get("TMP") or str(Path.home()))
    try:
        logs = sorted(
            [p for p in temp_dir.glob("rime.weasel.*") if p.is_file()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if logs:
            os.startfile(str(logs[0]))
            return
    except Exception:
        pass
    try:
        os.startfile(str(temp_dir))
    except Exception:
        pass


def _get_installation_yaml_path() -> Path:
    return RIME_USER_DIR / "installation.yaml"


def read_weasel_sync_dir() -> Path:
    """读取 installation.yaml 中的 sync_dir，未配置时回退至默认 sync 目录。"""
    inst = _get_installation_yaml_path()
    default_dir = RIME_USER_DIR / "sync"
    if not inst.exists():
        return default_dir
    try:
        for line in inst.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = re.match(r'^\s*sync_dir\s*:\s*(.+?)\s*$', line)
            if m:
                raw = m.group(1).strip().strip('"').strip("'")
                raw = raw.replace("\\\\", "\\")
                if raw:
                    return Path(raw)
    except Exception:
        pass
    return default_dir


def write_weasel_sync_dir(new_dir: str) -> Path:
    """原子更新 installation.yaml 中的 sync_dir（保留全部原有字段，适配网盘同步目录）。"""
    cleaned = str(Path(new_dir.strip()))
    yaml_escaped = cleaned.replace("\\", "\\\\")
    inst = _get_installation_yaml_path()
    lines: List[str] = []
    if inst.exists():
        lines = inst.read_text(encoding="utf-8", errors="ignore").splitlines()
    replaced = False
    new_lines: List[str] = []
    for line in lines:
        if re.match(r'^\s*sync_dir\s*:', line):
            new_lines.append(f'sync_dir: "{yaml_escaped}"')
            replaced = True
        else:
            new_lines.append(line)
    if not replaced:
        new_lines.append(f'sync_dir: "{yaml_escaped}"')
    tmp = inst.with_suffix(".yaml.tmp")
    tmp.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    os.replace(tmp, inst)
    return Path(cleaned)


def run_weasel_sync_blocking() -> Tuple[bool, str]:
    """同步执行小狼毫 /sync 并返回明确状态，供界面给出进度与完成反馈。"""
    if not WEASEL_DEPLOYER.exists():
        return False, "未找到小狼毫部署程序"
    try:
        res = subprocess.run(
            [str(WEASEL_DEPLOYER), "/sync"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=30,
        )
        if res.returncode == 0:
            return True, "同步完成"
        return False, f"同步返回异常代码（{res.returncode}）"
    except subprocess.TimeoutExpired:
        return False, "同步超时，请稍后重试"
    except Exception as e:
        return False, f"同步失败：{e}"


def _list_running_user_exes() -> List[str]:
    """扫描当前本机正在运行的常见应用与游戏进程名（过滤系统后台噪声，便于一键加白名单）."""
    ignore = {
        "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "services.exe",
        "lsass.exe", "svchost.exe", "fontdrvhost.exe", "dwm.exe", "sihost.exe",
        "taskhostw.exe", "explorer.exe", "ctfmon.exe", "conhost.exe", "dllhost.exe",
        "runtimebroker.exe", "searchhost.exe", "startmenuexperiencehost.exe",
        "shellexperiencehost.exe", "textinputhost.exe", "securityhealthsystray.exe",
        "securityhealthservice.exe", "spoolsv.exe", "msmpeng.exe", "nissrv.exe",
        "audiodg.exe", "wmiprvse.exe", "weaselserver.exe", "python.exe", "pythonw.exe",
        "tasklist.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe",
    }
    found: List[str] = []
    seen = set()
    try:
        out = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=3,
        ).decode("gbk", errors="ignore")
        for line in out.splitlines():
            parts = [p.strip().strip('"') for p in line.split(",")]
            if not parts:
                continue
            exe = parts[0].strip().lower()
            if exe.endswith(".exe") and exe not in ignore and exe not in seen:
                seen.add(exe)
                found.append(exe)
    except Exception:
        pass
    found.sort()
    return found


def _parse_custom_phrases(path: Path) -> Tuple[List[str], List[Tuple[str, str, str]]]:
    """解析 Rime custom_phrase.txt，无损保留文件头注释与 Tab 分隔短语条目。"""
    headers: List[str] = []
    entries: List[Tuple[str, str, str]] = []
    if not path.exists():
        headers = [
            "# Rime table",
            "# coding: utf-8",
            "#@/db_name\tcustom_phrase.txt",
            "#@/db_type\ttabledb",
            "# 此行之后不能写注释",
        ]
        return headers, entries
    in_header = True
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = raw.strip()
        if in_header and (s == "" or s.startswith("#")):
            headers.append(raw)
            continue
        in_header = False
        if not s or s.startswith("#"):
            continue
        parts = raw.split("\t")
        if len(parts) >= 2:
            text = parts[0].strip()
            code = parts[1].strip()
            weight = parts[2].strip() if len(parts) >= 3 else ""
            if text and code:
                entries.append((text, code, weight))
    return headers, entries


def _save_custom_phrases(path: Path, headers: List[str], entries: List[Tuple[str, str, str]]) -> None:
    """原子写回 custom_phrase.txt，确保 Rime 格式严格兼容。"""
    lines = list(headers)
    if lines and lines[-1].strip() != "":
        lines.append("")
    for text, code, weight in entries:
        t = text.replace("\t", " ").strip()
        c = code.replace("\t", "").strip()
        w = weight.replace("\t", "").strip()
        if not t or not c:
            continue
        lines.append(f"{t}\t{c}\t{w}" if w else f"{t}\t{c}")
    tmp = path.with_suffix(".txt.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)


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
    """打开自绘素玄软键盘（优先唤醒常驻状态栏，未运行时直接拉起）。"""
    sig = RIME_DIR / ".open_kb_signal"
    bar_py = RIME_DIR / "rime_bar.py"
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*rime_bar.py*' }).Count"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=3,
        ).decode("utf-8", errors="ignore").strip()
        if out.isdigit() and int(out) > 0:
            sig.write_text("1", encoding="utf-8")
            return
    except Exception:
        pass
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw if pyw.exists() else Path(sys.executable))
    subprocess.Popen([exe, str(bar_py), "--keyboard"], creationflags=subprocess.CREATE_NO_WINDOW)


def _parse_rgba(s: str) -> QColor:
    if s.startswith("rgba("):
        parts = [int(x.strip()) for x in s[5:-1].split(",")]
        return QColor(parts[0], parts[1], parts[2], parts[3])
    return QColor(s)


def notify_kb_setting(msg: str) -> None:
    """毫秒级通过本地 UDP 47892 将轴体/语音引擎热同步到素玄软键盘。"""
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setblocking(False)
        s.sendto(msg.encode("utf-8"), ("127.0.0.1", 47892))
        s.close()
    except Exception:
        pass


class SmoothScrollArea(QScrollArea):
    """60fps 阻尼惯性平滑滚轮区域，彻底消除半透明窗口滚轮顿挫感。"""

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
        _draw_any_svg(p, self._icon_name, QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), self._color)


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
        bd = pal["line_active"] if active else pal["line_soft"]
        self.setStyleSheet(
            f"QPushButton {{ background: {pal['surface']}; border: 1px solid {bd}; border-radius: 6px; }}"
            f"QPushButton:hover {{ border-color: {pal['line_active']}; background: {pal['surface_hover']}; }}"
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
        draw_rime_svg(p, self._icon_name, r, self._hover_color if self._hovered else self._icon_color)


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
                    f"QPushButton {{ background: {pal['surface_hover']}; color: {pal['gold']}; border: 1px solid {pal['line_active']}; "
                    f"border-radius: 6px; text-align: left; padding: 0 10px; font-family: '{ui_font}'; font-size: 12px; font-weight: 500; }}"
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
        self.setFixedHeight(28)
        self.setMinimumWidth(198)
        self.clicked.connect(self._open_popup)
        self._sync_text()

    def _sync_text(self) -> None:
        lbl = next((l for v, l in self._options if v == self._value), str(self._value))
        max_w = max(80, self.width() - 36) if self.width() > 60 else 220
        disp = self.fontMetrics().elidedText(lbl, Qt.TextElideMode.ElideRight, max_w)
        self.setText(f"   {disp}")
        self.setToolTip(lbl)

    def set_options(self, options: List[Tuple[str, str]], current_val) -> None:
        self._options = list(options)
        self._value = current_val
        self._sync_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_text()

    def apply_style(self, pal: Dict, ui_font: str) -> None:
        self._pal = pal
        self._ui_font = ui_font
        self.setStyleSheet(
            f"QPushButton {{ background: {pal['surface']}; color: {pal['ink']}; border: 1px solid {pal['line_soft']}; "
            f"border-radius: 6px; text-align: center; padding: 0 18px 0 22px; font-family: '{ui_font}'; font-size: 12px; }}"
            f"QPushButton:hover {{ border-color: {pal['line_active']}; background: {pal['surface_hover']}; }}"
        )
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_rime_svg(p, "chevron_down", QRectF(10, 9, 12, 12), QColor(self._pal["ink_soft"]))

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
    """明确开关语义控件：红点「已开启」/ 柔灰「未开启」，专用于二元开关项（如 Emoji 候选、窗口置顶）。"""

    def __init__(self, icon_name: str, label_text: str, checked: bool, on_toggle: Callable):
        super().__init__()
        self._checked = checked
        self._on_toggle = on_toggle
        self._pal = PALETTES["night"]
        self._ui_font = "Microsoft YaHei UI"
        self._hovered = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(31)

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
        path.addRoundedRect(r, 6, 6)
        bg = self._pal["surface_hover"] if self._hovered else self._pal["surface"]
        p.fillPath(path, _parse_rgba(bg))
        bd = QColor(self._pal["gold"] if self._hovered else self._pal["gold"])
        bd.setAlpha(155 if self._hovered else 54)
        p.setPen(QPen(bd, 0.9))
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
        self.setFixedHeight(31)
        self.clicked.connect(on_click)

    def apply_style(self, pal: Dict, ui_font: str) -> None:
        self._pal = pal
        self.setStyleSheet(
            f"QPushButton {{ background: {pal['surface']}; color: {pal['ink']}; border: 1px solid {pal['line_soft']}; "
            f"border-radius: 6px; text-align: left; padding-left: 26px; font-family: '{ui_font}'; font-size: 12px; }}"
            f"QPushButton:hover {{ border-color: {pal['line_active']}; color: {pal['gold']}; background: {pal['surface_hover']}; }}"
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
        _draw_any_svg(p, self._icon_name, QRectF(10, 10, 14, 14), c)


class InkBrushSlider(QSlider):
    """素玄水墨枯笔滑块：纤细基准线 + 两端微锚点 + 可选刻度段落吸附 + 飞白枯笔墨迹 + 精致菱形锚点。"""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        step_size: int = 1,
        show_ticks: bool = False,
    ) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._pal = PALETTES["night"]
        self._dn = "night"
        self._hovered = False
        self._pressed = False
        self._step_size = max(1, int(step_size))
        self._show_ticks = bool(show_ticks)
        self.setSingleStep(self._step_size)
        self.setPageStep(self._step_size * 2)
        self.setFixedHeight(22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def apply_style(self, pal: Dict, dn: str) -> None:
        self._pal = pal
        self._dn = dn
        self.update()

    def _track_bounds(self) -> Tuple[float, float, float]:
        pad = 9.0
        x0 = pad
        x1 = max(x0 + 1.0, float(self.width()) - pad)
        cy = float(self.height()) * 0.5
        return x0, x1, cy

    def _snap_val(self, raw: float) -> int:
        lo, hi = self.minimum(), self.maximum()
        step = self._step_size
        if step > 1:
            snapped = lo + int(round((raw - lo) / float(step))) * step
        else:
            snapped = int(round(raw))
        return max(lo, min(hi, snapped))

    def _value_from_x(self, px: float) -> int:
        x0, x1, _ = self._track_bounds()
        ratio = max(0.0, min(1.0, (px - x0) / (x1 - x0)))
        lo, hi = self.minimum(), self.maximum()
        return self._snap_val(lo + ratio * (hi - lo))

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta != 0:
            step = self._step_size if delta > 0 else -self._step_size
            self.setValue(self._snap_val(self.value() + step))
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.setValue(self._value_from_x(event.position().x()))
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._pressed and (event.buttons() & Qt.MouseButton.LeftButton):
            self.setValue(self._value_from_x(event.position().x()))
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = False
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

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
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        x0, x1, cy = self._track_bounds()
        span = x1 - x0
        lo, hi = self.minimum(), self.maximum()
        ratio = 0.0 if hi <= lo else max(0.0, min(1.0, (self.value() - lo) / float(hi - lo)))
        hx = x0 + span * ratio

        disabled = not self.isEnabled()
        alpha_mul = 0.36 if disabled else 1.0

        # 1. 纤细基准线 + 段落刻度 / 两端微锚点
        base_c = QColor(self._pal["divider"])
        base_c.setAlpha(int(195 * alpha_mul))
        p.setPen(QPen(base_c, 1.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(x0, cy), QPointF(x1, cy))

        if self._show_ticks and self._step_size > 1 and hi > lo:
            mid_val = (lo + hi) // 2
            cur_val = self.value()
            v = lo
            while v <= hi:
                tx = x0 + span * ((v - lo) / float(hi - lo))
                is_major = v in (lo, mid_val, hi)
                half_h = 3.6 if is_major else 1.9
                tc = QColor(self._pal["gold"] if (is_major or v <= cur_val) else self._pal["divider"])
                tc.setAlpha(int((165 if is_major else (118 if v <= cur_val else 96)) * alpha_mul))
                p.setPen(QPen(tc, 1.15 if is_major else 0.85, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(tx, cy - half_h), QPointF(tx, cy + half_h))
                v += self._step_size
        else:
            tick_c = QColor(self._pal["gold"])
            tick_c.setAlpha(int(115 * alpha_mul))
            p.setPen(QPen(tick_c, 1.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(x0, cy - 2.6), QPointF(x0, cy + 2.6))
            p.drawLine(QPointF(x1, cy - 2.6), QPointF(x1, cy + 2.6))

        # 2. 水墨枯笔 / 飞白笔触（已选段：主笔锋渐收 + 上下干擦飞白丝）
        active_len = hx - x0
        if active_len > 1.5:
            if self._dn == "day":
                ink_main = QColor("#3B3124")
                ink_wisp = QColor("#B58F44")
            else:
                ink_main = QColor("#D8BA77")
                ink_wisp = QColor("#F2DAA0")

            # 主枯笔：分段绘制以形成自然顿笔起势与行笔收锋
            segs = max(6, int(active_len / 5.5))
            for i in range(segs):
                t0 = i / float(segs)
                t1 = (i + 1) / float(segs)
                sx0 = x0 + active_len * t0
                sx1 = x0 + active_len * t1
                # 起笔微顿(2.1px) -> 中段行笔 -> 末端略收(1.2px)，夹杂极细微起伏
                w = (2.15 - 0.85 * t0) + (0.22 if (i % 3 == 0) else -0.14)
                a = int((220 - 45 * t0 - (28 if i % 4 == 2 else 0)) * alpha_mul)
                c = QColor(ink_main)
                c.setAlpha(max(50, min(255, a)))
                p.setPen(QPen(c, max(0.85, w), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                y_off = 0.25 if (i % 2 == 0) else -0.2
                p.drawLine(QPointF(sx0, cy + y_off * 0.4), QPointF(sx1, cy - y_off * 0.35))

            # 上下飞白干擦笔毛丝（确定性断续短丝，还原宣纸枯笔飞白质感）
            bristle_c = QColor(ink_wisp)
            bristle_c.setAlpha(int(148 * alpha_mul))
            p.setPen(QPen(bristle_c, 0.72, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            cursor = x0 + 2.0
            idx = 0
            while cursor < hx - 3.0:
                dash = 4.2 + (idx % 3) * 2.4
                gap = 2.6 + ((idx + 1) % 3) * 1.9
                ex = min(hx - 1.5, cursor + dash)
                if ex > cursor + 0.8:
                    dy = -1.55 if (idx % 2 == 0) else 1.55
                    p.drawLine(QPointF(cursor, cy + dy), QPointF(ex, cy + dy * 0.85))
                cursor += dash + gap
                idx += 1

        # 3. 精致菱形锚点（悬停/拖动微光 + 纸底描金菱形 + 实心锚核）
        r = 5.3 if (self._hovered or self._pressed) else 4.6
        if (self._hovered or self._pressed) and not disabled:
            halo_c = QColor(self._pal["gold"])
            halo_c.setAlpha(68 if self._pressed else 42)
            p.setPen(QPen(halo_c, 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            halo = QPolygonF([
                QPointF(hx, cy - (r + 2.4)),
                QPointF(hx + (r + 2.4), cy),
                QPointF(hx, cy + (r + 2.4)),
                QPointF(hx - (r + 2.4), cy),
            ])
            p.drawPolygon(halo)

        diamond = QPolygonF([
            QPointF(hx, cy - r),
            QPointF(hx + r, cy),
            QPointF(hx, cy + r),
            QPointF(hx - r, cy),
        ])
        fill_c = QColor(self._pal["paper"])
        fill_c.setAlpha(int(245 * alpha_mul))
        rim_c = QColor(self._pal["gold_hi"] if (self._hovered or self._pressed) else self._pal["gold"])
        rim_c.setAlpha(int(235 * alpha_mul))
        p.setBrush(fill_c)
        p.setPen(QPen(rim_c, 1.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.MiterJoin))
        p.drawPolygon(diamond)

        core_r = 1.9 if (self._hovered or self._pressed) else 1.6
        core_c = QColor(self._pal["ink"] if self._dn == "day" else self._pal["gold_hi"])
        core_c.setAlpha(int(235 * alpha_mul))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(core_c)
        p.drawEllipse(QPointF(hx, cy), core_r, core_r)


class MicMeterWidget(QWidget):
    """素玄实时麦克风拾音能量条（含金色阈值标尺，用户一眼看清静音底噪与人声跨线状态）."""

    MAX_RMS = 0.060

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._pal = PALETTES["night"]
        self._dn = "night"
        self._rms = 0.0
        self._peak = 0.0
        self._threshold = 0.012
        self._active = False
        self.setFixedHeight(22)

    def apply_style(self, pal: Dict, dn: str) -> None:
        self._pal = pal
        self._dn = dn
        self.update()

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        if not self._active:
            self._rms = 0.0
            self._peak = 0.0
        self.update()

    def set_threshold(self, thr: float) -> None:
        self._threshold = max(0.001, min(self.MAX_RMS, float(thr)))
        self.update()

    def set_rms(self, rms: float) -> None:
        v = max(0.0, float(rms))
        self._rms = v
        self._peak = max(v, self._peak * 0.88)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        bar_rect = QRectF(1.0, 4.0, max(10.0, w - 2.0), h - 8.0)

        # 底槽
        bg_path = QPainterPath()
        bg_path.addRoundedRect(bar_rect, 4.0, 4.0)
        p.fillPath(bg_path, _parse_rgba(self._pal["surface_alt"]))
        bd = QColor(self._pal["gold"])
        bd.setAlpha(72)
        p.setPen(QPen(bd, 0.9))
        p.drawPath(bg_path)

        # 能量柱
        ratio = min(1.0, self._rms / self.MAX_RMS)
        if self._active and ratio > 0.005:
            fw = max(3.0, (bar_rect.width() - 2.0) * ratio)
            fill_r = QRectF(bar_rect.left() + 1.0, bar_rect.top() + 1.0, fw, bar_rect.height() - 2.0)
            above = self._rms >= self._threshold
            if above:
                fc = QColor(self._pal["gold_hi"] if self._dn == "night" else self._pal["gold"])
                fc.setAlpha(225)
            else:
                fc = QColor(self._pal["ink_muted"])
                fc.setAlpha(155)
            fp = QPainterPath()
            fp.addRoundedRect(fill_r, 3.0, 3.0)
            p.fillPath(fp, fc)

        # 峰值微线
        if self._active and self._peak > 0.001:
            pr = min(1.0, self._peak / self.MAX_RMS)
            px = bar_rect.left() + 1.0 + (bar_rect.width() - 2.0) * pr
            pc = QColor(self._pal["gold_hi"] if self._peak >= self._threshold else self._pal["ink_soft"])
            pc.setAlpha(175)
            p.setPen(QPen(pc, 1.2))
            p.drawLine(QPointF(px, bar_rect.top() + 1.5), QPointF(px, bar_rect.bottom() - 1.5))

        # 拾音阈值竖向金线标尺 + 顶菱形
        tr = max(0.0, min(1.0, self._threshold / self.MAX_RMS))
        tx = bar_rect.left() + 1.0 + (bar_rect.width() - 2.0) * tr
        tc = QColor(self._pal["gold_hi"] if self._dn == "night" else "#9E701C")
        tc.setAlpha(235)
        p.setPen(QPen(tc, 1.4))
        p.drawLine(QPointF(tx, 2.0), QPointF(tx, h - 2.0))
        cap = QPolygonF([
            QPointF(tx, 0.5),
            QPointF(tx + 2.8, 3.2),
            QPointF(tx, 5.8),
            QPointF(tx - 2.8, 3.2),
        ])
        p.setBrush(tc)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(cap)


class VoiceSettingsDialog(QDialog):
    """素玄语音识别自定义设置弹窗（国潮云纹底图 + 水墨枯笔滑块 + 实时试麦能量条与底噪自动校准）."""

    test_done = Signal(bool, str)
    rms_ready = Signal(float)

    def __init__(self, parent: QWidget, provider: str, dn: str, pal: Dict, ui_font: str) -> None:
        super().__init__(parent)
        self._provider = provider if provider in ASR_PRESET_MAP else "moss"
        self._key_group = get_provider_key_group(self._provider)
        self._dn = dn
        self._pal = pal
        self._ui_font = ui_font
        self._drag_pos: Optional[QPoint] = None
        self._sec = load_voice_secrets()
        self._key_presets, self._active_preset_id = get_provider_key_presets(self._sec, self._provider)
        self._preset_btns: List[QPushButton] = []
        self._preset = ASR_PRESET_MAP[self._provider]
        self._bg_pix: Optional[QPixmap] = None
        self._sec_labels: List[QLabel] = []
        self._row_icons: List[SvgIconWidget] = []
        self._labels: List[QLabel] = []
        self._val_labels: List[QLabel] = []
        self._ink_sliders: List[InkBrushSlider] = []
        self._selected_device = str(self._sec.get("input_device_name") or "").strip()
        raw_pm = str(self._sec.get("proxy_mode") or "auto").strip().lower()
        self._proxy_mode = raw_pm if any(m[0] == raw_pm for m in PROXY_MODES) else "auto"
        self._mic_tester = MicLevelTester(lambda r: self.rms_ready.emit(r), device_name=self._selected_device)
        self._calibrating = False
        self._calib_samples: List[float] = []
        self._calib_timer = QTimer(self)
        self._calib_timer.setSingleShot(True)
        self._calib_timer.timeout.connect(self._finish_auto_calib)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedWidth(420)

        self.test_done.connect(self._on_test_done)
        self.rms_ready.connect(self._on_mic_rms)
        self._build_ui()
        self._apply_styles()

    def _add_sec(self, lay: QVBoxLayout, title: str) -> None:
        lbl = QLabel(title)
        lbl.setFixedHeight(22)
        lay.addWidget(lbl)
        self._sec_labels.append(lbl)

    def _add_ink_slider_row(
        self,
        lay: QVBoxLayout,
        ico_name: str,
        title: str,
        lo: int,
        hi: int,
        val: int,
        fmt: Callable[[int], str],
    ) -> Tuple[InkBrushSlider, QLabel]:
        row = QHBoxLayout()
        row.setSpacing(6)
        iw = SvgIconWidget(ico_name, 14)
        tl = QLabel(title)
        tl.setFixedWidth(84)
        sl = InkBrushSlider()
        sl.setRange(lo, hi)
        sl.setValue(max(lo, min(hi, int(val))))
        vl = QLabel(fmt(sl.value()))
        vl.setFixedWidth(48)
        vl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        sl.valueChanged.connect(lambda v, l=vl, fn=fmt: l.setText(fn(v)))
        row.addWidget(iw)
        row.addWidget(tl)
        row.addWidget(sl, 1)
        row.addWidget(vl)
        lay.addLayout(row)
        self._row_icons.append(iw)
        self._labels.append(tl)
        self._val_labels.append(vl)
        self._ink_sliders.append(sl)
        return sl, vl

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(9)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self._ico = SvgIconWidget("voice_mic", 17)
        self._title = QLabel(f"语音自定义 · {self._preset['label']}")
        self._close_btn = SvgIconButton("close", "关闭")
        self._close_btn.clicked.connect(self.reject)
        hdr.addWidget(self._ico)
        hdr.addWidget(self._title)
        hdr.addStretch()
        hdr.addWidget(self._close_btn)
        root.addLayout(hdr)

        # 分区一：接口凭证与多密钥预设管理
        self._add_sec(root, "接口与凭证（支持多 Key 预设一键切换）")

        preset_bar = QHBoxLayout()
        preset_bar.setSpacing(6)
        self._preset_pill_wrap = QWidget()
        self._preset_pill_wrap.setStyleSheet("background: transparent;")
        self._preset_pill_lay = QHBoxLayout(self._preset_pill_wrap)
        self._preset_pill_lay.setContentsMargins(0, 0, 0, 0)
        self._preset_pill_lay.setSpacing(5)
        self.add_preset_btn = QPushButton("+ 新增")
        self.add_preset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_preset_btn.setFixedSize(54, 26)
        self.add_preset_btn.clicked.connect(self._add_key_preset)
        self.del_preset_btn = QPushButton("删除")
        self.del_preset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.del_preset_btn.setFixedSize(44, 26)
        self.del_preset_btn.clicked.connect(self._delete_key_preset)
        preset_bar.addWidget(self._preset_pill_wrap, 1)
        preset_bar.addWidget(self.add_preset_btn)
        preset_bar.addWidget(self.del_preset_btn)
        root.addLayout(preset_bar)

        n_row = QHBoxLayout()
        n_row.setSpacing(6)
        n_ico = SvgIconWidget("edit", 14)
        n_lbl = QLabel("预设名称")
        n_lbl.setFixedWidth(64)
        self._row_icons.append(n_ico)
        self._labels.append(n_lbl)
        self.preset_name_edit = QLineEdit()
        self.preset_name_edit.setPlaceholderText("例如：MOSS01、备用号")
        self.preset_name_edit.setFixedHeight(28)
        self.preset_name_edit.textEdited.connect(self._on_preset_name_edited)
        n_row.addWidget(n_ico)
        n_row.addWidget(n_lbl)
        n_row.addWidget(self.preset_name_edit, 1)
        root.addLayout(n_row)

        k_row = QHBoxLayout()
        k_row.setSpacing(6)
        k_ico = SvgIconWidget("settings", 14)
        k_lbl = QLabel("API Key")
        k_lbl.setFixedWidth(64)
        self._row_icons.append(k_ico)
        self._labels.append(k_lbl)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("仅存本机，不上传开源仓库")
        self.key_edit.setFixedHeight(29)
        self.key_edit.textEdited.connect(self._on_preset_key_edited)
        self.eye_btn = QPushButton("显示")
        self.eye_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.eye_btn.setFixedSize(48, 29)
        self.eye_btn.clicked.connect(self._toggle_key_vis)
        k_row.addWidget(k_ico)
        k_row.addWidget(k_lbl)
        k_row.addWidget(self.key_edit, 1)
        k_row.addWidget(self.eye_btn)
        root.addLayout(k_row)

        self._rebuild_preset_pills()
        self._load_active_preset_to_inputs()

        u_row = QHBoxLayout()
        u_row.setSpacing(6)
        u_ico = SvgIconWidget("layers", 14)
        u_lbl = QLabel("接口地址")
        u_lbl.setFixedWidth(64)
        self._row_icons.append(u_ico)
        self._labels.append(u_lbl)
        self.url_edit = QLineEdit(
            str(self._sec.get("custom_url", "")) if self._provider == "custom" else self._preset["base_url"]
        )
        self.url_edit.setReadOnly(self._provider != "custom")
        self.url_edit.setPlaceholderText("https://.../v1/audio/transcriptions")
        self.url_edit.setFixedHeight(28)
        u_row.addWidget(u_ico)
        u_row.addWidget(u_lbl)
        u_row.addWidget(self.url_edit, 1)
        root.addLayout(u_row)

        m_row = QHBoxLayout()
        m_row.setSpacing(6)
        m_ico = SvgIconWidget("edit", 14)
        m_lbl = QLabel("模型名称")
        m_lbl.setFixedWidth(64)
        self._row_icons.append(m_ico)
        self._labels.append(m_lbl)
        self.model_edit = QLineEdit(
            str(self._sec.get("custom_model", "whisper-1")) if self._provider == "custom" else self._preset["model"]
        )
        self.model_edit.setReadOnly(self._provider != "custom")
        self.model_edit.setFixedHeight(28)
        m_row.addWidget(m_ico)
        m_row.addWidget(m_lbl)
        m_row.addWidget(self.model_edit, 1)
        root.addLayout(m_row)

        p_row = QHBoxLayout()
        p_row.setSpacing(6)
        p_ico = SvgIconWidget("sliders", 14)
        p_lbl = QLabel("网络代理")
        p_lbl.setFixedWidth(64)
        self._row_icons.append(p_ico)
        self._labels.append(p_lbl)
        self.proxy_combo = AgyDropdownButton(PROXY_MODES, self._proxy_mode, self._on_proxy_mode_changed)
        self.proxy_combo.setMinimumWidth(0)
        p_row.addWidget(p_ico)
        p_row.addWidget(p_lbl)
        p_row.addWidget(self.proxy_combo, 1)
        root.addLayout(p_row)

        self._div = QFrame()
        self._div.setFixedHeight(1)
        root.addWidget(self._div)

        # 分区二：实时试麦与断句习惯
        self._add_sec(root, "实时试麦与断句习惯")

        dev_row = QHBoxLayout()
        dev_row.setSpacing(6)
        dev_ico = SvgIconWidget("voice_mic", 14)
        dev_lbl = QLabel("输入音源")
        dev_lbl.setFixedWidth(64)
        self._row_icons.append(dev_ico)
        self._labels.append(dev_lbl)
        self.dev_combo = AgyDropdownButton(self._build_input_device_options(), self._selected_device, self._on_input_device_changed)
        self.dev_combo.setMinimumWidth(0)
        self.dev_refresh_btn = QPushButton("刷新")
        self.dev_refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dev_refresh_btn.setFixedSize(48, 28)
        self.dev_refresh_btn.clicked.connect(self._refresh_input_devices)
        dev_row.addWidget(dev_ico)
        dev_row.addWidget(dev_lbl)
        dev_row.addWidget(self.dev_combo, 1)
        dev_row.addWidget(self.dev_refresh_btn)
        root.addLayout(dev_row)

        meter_row = QHBoxLayout()
        meter_row.setSpacing(8)
        self.mic_meter = MicMeterWidget()
        self.mic_val_lbl = QLabel("未监听")
        self.mic_val_lbl.setFixedWidth(86)
        self.mic_val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._val_labels.append(self.mic_val_lbl)
        meter_row.addWidget(self.mic_meter, 1)
        meter_row.addWidget(self.mic_val_lbl)
        root.addLayout(meter_row)

        mic_btn_row = QHBoxLayout()
        mic_btn_row.setSpacing(8)
        self.mic_test_btn = QPushButton("开始试麦")
        self.mic_test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_test_btn.setFixedHeight(28)
        self.mic_test_btn.clicked.connect(self._toggle_mic_test)

        self.calib_btn = QPushButton("自动校准底噪")
        self.calib_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.calib_btn.setFixedHeight(28)
        self.calib_btn.clicked.connect(self._start_auto_calib)

        mic_btn_row.addWidget(self.mic_test_btn, 1)
        mic_btn_row.addWidget(self.calib_btn, 1)
        root.addLayout(mic_btn_row)

        vad_int = int(round(float(self._sec.get("vad_threshold", 0.012)) * 1000))
        self.vad_sl, _ = self._add_ink_slider_row(
            root, "sliders", "拾音阈值", 2, 60, vad_int, lambda v: f"{v / 1000.0:.3f}",
        )
        self.mic_meter.set_threshold(self.vad_sl.value() / 1000.0)
        self.vad_sl.valueChanged.connect(lambda v: self.mic_meter.set_threshold(v / 1000.0))

        sil_int = int(round(float(self._sec.get("silence_cut_sec", 1.2)) * 10))
        self.sil_cut_sl, _ = self._add_ink_slider_row(
            root, "voice_wave", "停顿断句间隔", 6, 40, sil_int, lambda v: f"{v / 10.0:.1f}s",
        )

        hw_row = QHBoxLayout()
        hw_row.setSpacing(6)
        hw_ico = SvgIconWidget("cat_book", 14)
        hw_lbl = QLabel("自定义热词")
        hw_lbl.setFixedWidth(64)
        self._row_icons.append(hw_ico)
        self._labels.append(hw_lbl)
        self.hotwords_edit = QLineEdit(str(self._sec.get("hotwords", "")))
        self.hotwords_edit.setPlaceholderText("顿号分隔，如：金丹、炼气化神、元婴、三花聚顶")
        self.hotwords_edit.setFixedHeight(28)
        hw_row.addWidget(hw_ico)
        hw_row.addWidget(hw_lbl)
        hw_row.addWidget(self.hotwords_edit, 1)
        root.addLayout(hw_row)

        self.status_lbl = QLabel("静音时能量留在金线左侧 · 说话时跨过金线即可自动断句上屏")
        self.status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_lbl.setFixedHeight(25)
        root.addWidget(self.status_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.test_btn = QPushButton("测试连通")
        self.test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_btn.setFixedHeight(31)
        self.test_btn.clicked.connect(self._run_test)

        self.save_btn = QPushButton("保存设置")
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.setFixedHeight(31)
        self.save_btn.clicked.connect(self._save_and_close)

        btn_row.addWidget(self.test_btn, 1)
        btn_row.addWidget(self.save_btn, 1)
        root.addLayout(btn_row)

    def _build_input_device_options(self) -> List[Tuple[str, str]]:
        opts: List[Tuple[str, str]] = [("", "跟随系统默认")]
        found_saved = (self._selected_device == "")
        for d in list_audio_input_devices():
            nm = str(d.get("name") or "").strip()
            if nm and not any(v == nm for v, _ in opts):
                opts.append((nm, nm))
                if nm == self._selected_device:
                    found_saved = True
        if not found_saved and self._selected_device:
            opts.append((self._selected_device, f"{self._selected_device}（未连接）"))
        return opts

    def _refresh_input_devices(self) -> None:
        opts = self._build_input_device_options()
        self.dev_combo.set_options(opts, self._selected_device)
        count = max(0, len(opts) - 1)
        self.status_lbl.setText(f"已刷新输入音源列表，共检测到 {count} 个设备")

    def _on_proxy_mode_changed(self, mode: str) -> None:
        self._proxy_mode = str(mode or "auto").strip().lower()
        hints = {
            "auto": "智能分流：国内接口直连、海外接口走系统代理（点测试连通可立即验证）",
            "direct": "强制直连：所有语音接口忽略系统代理直接连接",
            "system": "跟随系统代理：统一走 Windows 当前系统代理",
        }
        if hasattr(self, "status_lbl"):
            self.status_lbl.setText(hints.get(self._proxy_mode, "已切换网络代理策略"))

    def _on_input_device_changed(self, dev_name: str) -> None:
        self._selected_device = str(dev_name or "").strip()
        self._mic_tester.set_device_name(self._selected_device)
        label = self._selected_device or "跟随系统默认"
        if self._mic_tester.is_running:
            self._mic_tester.stop()
            QTimer.singleShot(90, lambda: self._restart_mic_tester_for_device(label, 5))
        else:
            self.status_lbl.setText(f"已选择音源：{label}（点保存设置后正式生效）")

    def _restart_mic_tester_for_device(self, label: str, retries: int = 5) -> None:
        if not self.isVisible():
            return
        if self._mic_tester.is_running and retries > 0:
            QTimer.singleShot(70, lambda: self._restart_mic_tester_for_device(label, retries - 1))
            return
        self._mic_tester.start(device_name=self._selected_device)
        self.mic_meter.set_active(True)
        self.mic_test_btn.setText("停止试麦")
        self.status_lbl.setText(f"已切换试麦音源：{label}")

    def _stop_mic_tester(self) -> None:
        self._calibrating = False
        self._calib_timer.stop()
        self._mic_tester.stop()
        self.mic_meter.set_active(False)
        self.mic_test_btn.setText("开始试麦")
        self.calib_btn.setEnabled(True)
        self.mic_val_lbl.setText("未监听")

    def _toggle_mic_test(self) -> None:
        if self._mic_tester.is_running:
            self._stop_mic_tester()
            self.status_lbl.setText("已停止试麦并释放麦克风")
            return
        self._mic_tester.start(device_name=self._selected_device)
        self.mic_meter.set_active(True)
        self.mic_test_btn.setText("停止试麦")
        self.status_lbl.setText("正在试麦：请正常说话观察能量条是否稳定跨过金线")

    def _start_auto_calib(self) -> None:
        self._calib_samples.clear()
        self._calibrating = True
        self.calib_btn.setEnabled(False)
        if not self._mic_tester.is_running:
            self._mic_tester.start(device_name=self._selected_device)
            self.mic_meter.set_active(True)
            self.mic_test_btn.setText("停止试麦")
        self.status_lbl.setText("请保持安静 1.5 秒，正在自动测量环境底噪...")
        self._calib_timer.start(1500)

    def _finish_auto_calib(self) -> None:
        self._calibrating = False
        self.calib_btn.setEnabled(True)
        if not self._calib_samples:
            self.status_lbl.setText("未采到麦克风信号，请检查所选输入音源")
            return
        avg_r = sum(self._calib_samples) / float(len(self._calib_samples))
        max_r = max(self._calib_samples)
        rec = max(0.004, min(0.045, max(max_r * 1.45, avg_r * 1.85, avg_r + 0.004)))
        rec_int = max(2, min(60, int(round(rec * 1000))))
        self.vad_sl.setValue(rec_int)
        self.status_lbl.setText(f"校准完成 · 环境底噪 {avg_r:.3f}，已自动设为阈值 {rec_int / 1000.0:.3f}")

    def _on_mic_rms(self, rms: float) -> None:
        if not self._mic_tester.is_running:
            return
        self.mic_meter.set_rms(rms)
        thr = self.vad_sl.value() / 1000.0
        state_txt = "拾音" if rms >= thr else "静音"
        self.mic_val_lbl.setText(f"{rms:.3f} · {state_txt}")
        if self._calibrating:
            self._calib_samples.append(rms)

    def _current_preset_item(self) -> Dict[str, str]:
        for item in self._key_presets:
            if item["id"] == self._active_preset_id:
                return item
        self._active_preset_id = self._key_presets[0]["id"]
        return self._key_presets[0]

    def _rebuild_preset_pills(self) -> None:
        while self._preset_pill_lay.count():
            child = self._preset_pill_lay.takeAt(0)
            w = child.widget()
            if w is not None:
                w.deleteLater()
        self._preset_btns.clear()
        for item in self._key_presets:
            btn = QPushButton(item["name"])
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(26)
            btn.setProperty("preset_id", item["id"])
            btn.clicked.connect(lambda _chk=False, pid=item["id"]: self._select_key_preset(pid))
            self._preset_pill_lay.addWidget(btn)
            self._preset_btns.append(btn)
        self._preset_pill_lay.addStretch(1)
        self._style_preset_pills()

    def _style_preset_pills(self) -> None:
        p = self._pal
        f = self._ui_font
        pill_on = (
            f"QPushButton {{ background: {p['surface_hover']}; color: {p['gold']}; border: 1px solid {p['line_active']}; "
            f"border-radius: 6px; padding: 0 9px; font-family: '{f}'; font-size: 11px; font-weight: 600; }}"
        )
        pill_off = (
            f"QPushButton {{ background: {p['surface']}; color: {p['ink_soft']}; border: 1px solid {p['line_soft']}; "
            f"border-radius: 6px; padding: 0 9px; font-family: '{f}'; font-size: 11px; }}"
            f"QPushButton:hover {{ border-color: {p['line_active']}; color: {p['ink']}; background: {p['surface_hover']}; }}"
        )
        for btn in self._preset_btns:
            is_cur = (btn.property("preset_id") == self._active_preset_id)
            btn.setStyleSheet(pill_on if is_cur else pill_off)

    def _load_active_preset_to_inputs(self) -> None:
        item = self._current_preset_item()
        self.preset_name_edit.blockSignals(True)
        self.key_edit.blockSignals(True)
        self.preset_name_edit.setText(item["name"])
        self.key_edit.setText(item["key"])
        self.preset_name_edit.blockSignals(False)
        self.key_edit.blockSignals(False)

    def _select_key_preset(self, preset_id: str) -> None:
        if preset_id == self._active_preset_id:
            return
        self._active_preset_id = preset_id
        self._load_active_preset_to_inputs()
        self._style_preset_pills()
        cur = self._current_preset_item()
        if hasattr(self, "status_lbl"):
            self.status_lbl.setText(f"已切换至预设 · {cur['name']}（点保存设置立即生效）")

    def _on_preset_name_edited(self, text: str) -> None:
        cur = self._current_preset_item()
        clean = text.strip() or "未命名"
        cur["name"] = clean
        for btn in self._preset_btns:
            if btn.property("preset_id") == cur["id"]:
                btn.setText(clean)
                break

    def _on_preset_key_edited(self, text: str) -> None:
        cur = self._current_preset_item()
        cur["key"] = text.strip()

    def _add_key_preset(self) -> None:
        idx = len(self._key_presets) + 1
        prefix = self._key_group.upper() if self._key_group != "custom" else "KEY"
        existing_names = {p["name"] for p in self._key_presets}
        name = f"{prefix}{idx:02d}"
        while name in existing_names:
            idx += 1
            name = f"{prefix}{idx:02d}"
        new_id = f"{self._key_group}_{idx}_{int(os.getpid())}"
        self._key_presets.append({"id": new_id, "name": name, "key": ""})
        self._active_preset_id = new_id
        self._rebuild_preset_pills()
        self._load_active_preset_to_inputs()
        self.key_edit.setFocus()
        if hasattr(self, "status_lbl"):
            self.status_lbl.setText(f"已新建预设 · {name}，请填入 API Key 后保存")

    def _delete_key_preset(self) -> None:
        if len(self._key_presets) <= 1:
            self._key_presets[0]["key"] = ""
            self._load_active_preset_to_inputs()
            if hasattr(self, "status_lbl"):
                self.status_lbl.setText("已清空唯一预设的 API Key")
            return
        removed = self._current_preset_item()
        self._key_presets = [p for p in self._key_presets if p["id"] != self._active_preset_id]
        self._active_preset_id = self._key_presets[0]["id"]
        self._rebuild_preset_pills()
        self._load_active_preset_to_inputs()
        if hasattr(self, "status_lbl"):
            self.status_lbl.setText(f"已删除预设 · {removed['name']}")

    def _toggle_key_vis(self) -> None:
        is_pwd = self.key_edit.echoMode() == QLineEdit.EchoMode.Password
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Normal if is_pwd else QLineEdit.EchoMode.Password)
        self.eye_btn.setText("隐藏" if is_pwd else "显示")

    def _collect_and_save(self) -> None:
        cur = self._current_preset_item()
        cur["name"] = self.preset_name_edit.text().strip() or cur["name"] or "默认密钥"
        cur["key"] = self.key_edit.text().strip()

        sec = load_voice_secrets()
        keys = dict(sec.get("keys") or {})
        keys[self._key_group] = cur["key"]
        key_presets = dict(sec.get("key_presets") or {})
        key_presets[self._key_group] = [dict(p) for p in self._key_presets]
        active_map = dict(sec.get("active_key_preset") or {})
        active_map[self._key_group] = self._active_preset_id

        sec["provider"] = self._provider
        sec["keys"] = keys
        sec["key_presets"] = key_presets
        sec["active_key_preset"] = active_map
        if self._provider == "custom":
            sec["custom_url"] = self.url_edit.text().strip()
            sec["custom_model"] = self.model_edit.text().strip() or "whisper-1"
        sec["vad_threshold"] = round(self.vad_sl.value() / 1000.0, 4)
        sec["silence_cut_sec"] = round(self.sil_cut_sl.value() / 10.0, 2)
        sec["hotwords"] = self.hotwords_edit.text().strip()
        sec["input_device_name"] = self._selected_device
        sec["proxy_mode"] = self._proxy_mode
        sec["auto_punct"] = True
        save_voice_secrets(sec)

    def _run_test(self) -> None:
        self._collect_and_save()
        self.test_btn.setEnabled(False)
        self.status_lbl.setText("正在测试语音接口连通性...")

        def _worker():
            ok, msg = test_asr_connection(self._provider)
            self.test_done.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_test_done(self, ok: bool, msg: str) -> None:
        self.test_btn.setEnabled(True)
        self.status_lbl.setText(f"测试通过 · {msg}" if ok else f"连接失败 · {msg[:44]}")

    def _save_and_close(self) -> None:
        self._stop_mic_tester()
        self._collect_and_save()
        self.accept()

    def reject(self) -> None:
        self._stop_mic_tester()
        super().reject()

    def closeEvent(self, event) -> None:
        self._stop_mic_tester()
        super().closeEvent(event)

    def _apply_styles(self) -> None:
        p = self._pal
        f = self._ui_font
        self._ico.set_color(p["gold"])
        self._close_btn.set_colors(p)
        self._title.setStyleSheet(f"color: {p['gold']}; font-family: '{f}'; font-size: 13px; font-weight: bold; background: transparent;")
        sec_css = (
            f"color: {p['gold']}; background: transparent; border: none; border-left: 2px solid {p['gold']}; "
            f"padding: 0 0 0 7px; font-family: '{f}'; font-size: 12px; font-weight: 500;"
        )
        for s in self._sec_labels:
            s.setStyleSheet(sec_css)
        self._div.setStyleSheet(f"background: {p['divider']};")
        for iw in self._row_icons:
            iw.set_color(p["gold"])
        for l in self._labels:
            l.setStyleSheet(f"color: {p['ink']}; font-family: '{f}'; font-size: 12px; background: transparent;")
        for vl in self._val_labels:
            vl.setStyleSheet(f"color: {p['ink_soft']}; font-family: '{f}'; font-size: 11px; background: transparent;")
        for sl in self._ink_sliders:
            sl.apply_style(p, self._dn)
        self.mic_meter.apply_style(p, self._dn)
        edit_css = (
            f"QLineEdit {{ background: {p['surface']}; color: {p['ink']}; border: 1px solid {p['line_soft']}; "
            f"border-radius: 6px; padding: 0 8px; font-family: '{f}'; font-size: 12px; }}"
            f"QLineEdit:focus {{ border-color: {p['line_active']}; }}"
            f"QLineEdit:read-only {{ color: {p['ink_muted']}; background: {p['surface_alt']}; }}"
        )
        for w in (self.preset_name_edit, self.key_edit, self.url_edit, self.model_edit, self.hotwords_edit):
            w.setStyleSheet(edit_css)
        btn_sub = (
            f"QPushButton {{ background: {p['surface']}; color: {p['ink']}; border: 1px solid {p['line_soft']}; "
            f"border-radius: 6px; font-family: '{f}'; font-size: 12px; }}"
            f"QPushButton:hover {{ border-color: {p['line_active']}; color: {p['gold']}; background: {p['surface_hover']}; }}"
        )
        btn_pri = (
            f"QPushButton {{ background: {p['surface']}; color: {p['gold']}; border: 1px solid {p['line_active']}; "
            f"border-radius: 6px; font-family: '{f}'; font-size: 12px; font-weight: 500; }}"
            f"QPushButton:hover {{ background: {p['surface_hover']}; }}"
        )
        self.add_preset_btn.setStyleSheet(btn_sub)
        self.del_preset_btn.setStyleSheet(btn_sub)
        self._style_preset_pills()
        self.eye_btn.setStyleSheet(btn_sub)
        self.proxy_combo.apply_style(p, f)
        self.dev_combo.apply_style(p, f)
        self.dev_refresh_btn.setStyleSheet(btn_sub)
        self.mic_test_btn.setStyleSheet(btn_sub)
        self.calib_btn.setStyleSheet(btn_sub)
        self.test_btn.setStyleSheet(btn_sub)
        self.save_btn.setStyleSheet(btn_pri)
        self.status_lbl.setStyleSheet(
            f"color: {p['ink_soft']}; background: {p['surface']}; border: 1px solid {p['divider']}; "
            f"border-radius: 7px; font-family: '{f}'; font-size: 11px;"
        )

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        path = QPainterPath()
        path.addRoundedRect(r, 10.0, 10.0)

        if self._bg_pix is None:
            asset = ASSETS_DIR / f"hub_bg_{self._dn}.png"
            if asset.is_file():
                raw = QPixmap(str(asset))
                if not raw.isNull():
                    self._bg_pix = raw

        painter.save()
        painter.setClipPath(path)
        if self._bg_pix is not None:
            # 裁剪云纹底图与弹窗等比贴合，100% 统一国潮素玄视觉
            src_h = min(self._bg_pix.height(), int(self._bg_pix.width() * (self.height() / max(1.0, float(self.width())))))
            painter.drawPixmap(r, self._bg_pix, QRectF(0, 0, self._bg_pix.width(), src_h))
        else:
            painter.fillPath(path, QColor(self._pal["paper"]))
        painter.restore()

        bd = QColor(self._pal["gold"])
        bd.setAlpha(155)
        painter.setPen(QPen(bd, 1.0))
        painter.drawPath(path)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None


class _XuanjinSubDialog(QDialog):
    """素玄·国潮鎏金无边框子弹窗基类（全套自定义标题栏、云纹底图与流金细框，零原生割裂感）."""

    def __init__(self, parent: QWidget, title: str, icon_name: str, dn: str, pal: Dict, ui_font: str, width: int = 420) -> None:
        super().__init__(parent)
        self._dn = dn
        self._pal = pal
        self._ui_font = ui_font
        self._drag_pos: Optional[QPoint] = None
        self._bg_pix: Optional[QPixmap] = None
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedWidth(width)

        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(18, 16, 18, 16)
        self._outer.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self._ico = SvgIconWidget(icon_name, 17)
        self._ico.set_color(pal["gold"])
        self._title_lbl = QLabel(title)
        self._title_lbl.setStyleSheet(
            f'color: {pal["ink"]}; font-family: "{ui_font}", "Microsoft YaHei UI"; '
            f'font-size: 14px; font-weight: 700; background: transparent;'
        )
        self._close_btn = SvgIconButton("close", "关闭")
        self._close_btn.set_colors(pal)
        self._close_btn.clicked.connect(self.reject)
        hdr.addWidget(self._ico)
        hdr.addWidget(self._title_lbl)
        hdr.addStretch()
        hdr.addWidget(self._close_btn)
        self._outer.addLayout(hdr)

    def _input_qss(self) -> str:
        p = self._pal
        return (
            f'QLineEdit {{ background: {p["surface"]}; color: {p["ink"]}; '
            f'border: 1px solid {p["line_soft"]}; border-radius: 7px; '
            f'padding: 5px 9px; font-family: "{self._ui_font}", "Microsoft YaHei UI"; font-size: 12px; }}'
            f'QLineEdit:focus {{ border: 1px solid {p["line_active"]}; }}'
        )

    def _btn_qss(self, primary: bool = False) -> str:
        p = self._pal
        if primary:
            fg = "#11151B" if self._dn == "night" else "#FDF7EF"
            return (
                f'QPushButton {{ background: {p["gold"]}; color: {fg}; border: none; border-radius: 7px; '
                f'padding: 6px 14px; font-family: "{self._ui_font}", "Microsoft YaHei UI"; '
                f'font-size: 12px; font-weight: 700; }}'
                f'QPushButton:hover {{ background: {p["gold_hi"]}; }}'
            )
        return (
            f'QPushButton {{ background: {p["surface"]}; color: {p["ink"]}; '
            f'border: 1px solid {p["line_soft"]}; border-radius: 7px; padding: 5px 10px; '
            f'font-family: "{self._ui_font}", "Microsoft YaHei UI"; font-size: 11.5px; }}'
            f'QPushButton:hover {{ background: {p["surface_hover"]}; border-color: {p["line_active"]}; color: {p["gold"]}; }}'
        )

    def _scroll_qss(self) -> str:
        p = self._pal
        return (
            f'QScrollArea {{ background: transparent; border: none; }}'
            f'QWidget#subListBody {{ background: transparent; }}'
            f'QScrollBar:vertical {{ background: transparent; width: 6px; margin: 2px 0; }}'
            f'QScrollBar::handle:vertical {{ background: {p["scroll"]}; border-radius: 3px; min-height: 24px; }}'
            f'QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}'
        )

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 14.0, 14.0)
        painter.setClipPath(path)
        bg_path = RIME_DIR / "assets" / (f"bg_xuanjin_{self._dn}.png")
        if self._bg_pix is None and bg_path.exists():
            self._bg_pix = QPixmap(str(bg_path))
        if self._bg_pix and not self._bg_pix.isNull():
            painter.drawPixmap(self.rect(), self._bg_pix)
        else:
            painter.fillPath(path, QColor(self._pal["paper"]))
        painter.setClipping(False)
        bd = QColor(self._pal["gold"])
        bd.setAlpha(155)
        painter.setPen(QPen(bd, 1.0))
        painter.drawPath(path)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None


class SchemaManagerDialog(_XuanjinSubDialog):
    """多输入方案共存管理弹窗（启用多个方案后，打字时可用 Ctrl+` 或 F4 随时切换）."""

    def __init__(self, parent: QWidget, primary_schema: str, enabled: List[str], dn: str, pal: Dict, ui_font: str) -> None:
        super().__init__(parent, "多方案共存管理", "layers", dn, pal, ui_font, width=380)
        self._primary = primary_schema
        self._selected = set(enabled or [primary_schema])
        self._selected.add(primary_schema)
        self._rows: Dict[str, AgyToggleRow] = {}

        hint = QLabel("勾选需要同时启用的输入方案；打字时按 Ctrl+` 或 F4 即可随时切换。")
        hint.setWordWrap(True)
        hint.setStyleSheet(
            f'color: {pal["ink_muted"]}; font-family: "{ui_font}", "Microsoft YaHei UI"; '
            f'font-size: 11.5px; background: transparent;'
        )
        self._outer.addWidget(hint)

        for sid, label in SCHEMAS:
            title = f"{label}（当前主方案）" if sid == primary_schema else label
            row = AgyToggleRow("layers", title, sid in self._selected, lambda v, s=sid: self._on_toggle(s, v))
            row.apply_style(pal, ui_font)
            self._rows[sid] = row
            self._outer.addWidget(row)

        foot = QHBoxLayout()
        foot.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(self._btn_qss(False))
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存并部署")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(self._btn_qss(True))
        save_btn.clicked.connect(self.accept)
        foot.addWidget(cancel_btn)
        foot.addWidget(save_btn)
        self._outer.addLayout(foot)

    def _on_toggle(self, sid: str, checked: bool) -> None:
        if sid == self._primary and not checked:
            self._rows[sid].set_checked(True)
            return
        if checked:
            self._selected.add(sid)
        else:
            self._selected.discard(sid)

    def result_schemas(self) -> List[str]:
        ordered = [self._primary]
        for sid, _ in SCHEMAS:
            if sid in self._selected and sid not in ordered:
                ordered.append(sid)
        return ordered


class AppWhitelistDialog(_XuanjinSubDialog):
    """游戏与软件自动英文白名单弹窗（写入 weasel.custom.yaml app_options，切到对应程序自动英文防卡输入法）."""

    def __init__(self, parent: QWidget, apps: List[str], dn: str, pal: Dict, ui_font: str) -> None:
        super().__init__(parent, "游戏与软件自动英文白名单", "settings", dn, pal, ui_font, width=440)
        self._apps: List[str] = []
        for a in apps or []:
            s = str(a).strip().lower()
            if s and s not in self._apps:
                self._apps.append(s)

        hint = QLabel("加入白名单的程序（如游戏、终端、编辑器）切换到前台时，小狼毫会自动切回英文状态，避免打字或按快捷键卡中文。")
        hint.setWordWrap(True)
        hint.setStyleSheet(
            f'color: {pal["ink_muted"]}; font-family: "{ui_font}", "Microsoft YaHei UI"; '
            f'font-size: 11.5px; background: transparent;'
        )
        self._outer.addWidget(hint)

        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self._inp = QLineEdit()
        self._inp.setPlaceholderText("输入进程名，如 league of legends.exe")
        self._inp.setStyleSheet(self._input_qss())
        self._inp.returnPressed.connect(self._add_from_input)
        add_btn = QPushButton("添加")
        add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_btn.setStyleSheet(self._btn_qss(True))
        add_btn.clicked.connect(self._add_from_input)
        add_row.addWidget(self._inp, 1)
        add_row.addWidget(add_btn)
        self._outer.addLayout(add_row)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(6)
        for preset_exe in ("cmd.exe", "powershell.exe", "windowsterminal.exe", "code.exe"):
            pb = QPushButton(f"+ {preset_exe.replace('.exe', '')}")
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setStyleSheet(self._btn_qss(False))
            pb.clicked.connect(lambda checked=False, e=preset_exe: self._add_exe(e))
            quick_row.addWidget(pb)
        scan_btn = QPushButton("扫描运行中")
        scan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        scan_btn.setStyleSheet(self._btn_qss(False))
        scan_btn.clicked.connect(self._scan_running)
        quick_row.addWidget(scan_btn)
        self._outer.addLayout(quick_row)

        self._scan_box = QWidget()
        self._scan_box.setVisible(False)
        self._scan_lay = QVBoxLayout(self._scan_box)
        self._scan_lay.setContentsMargins(0, 2, 0, 2)
        self._scan_lay.setSpacing(4)
        self._outer.addWidget(self._scan_box)

        self._scroll = SmoothScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFixedHeight(200)
        self._scroll.setStyleSheet(self._scroll_qss())
        self._list_body = QWidget()
        self._list_body.setObjectName("subListBody")
        self._list_lay = QVBoxLayout(self._list_body)
        self._list_lay.setContentsMargins(0, 2, 4, 2)
        self._list_lay.setSpacing(6)
        self._scroll.setWidget(self._list_body)
        self._outer.addWidget(self._scroll)

        foot = QHBoxLayout()
        self._cnt_lbl = QLabel("")
        self._cnt_lbl.setStyleSheet(
            f'color: {pal["ink_muted"]}; font-family: "{ui_font}", "Microsoft YaHei UI"; '
            f'font-size: 11px; background: transparent;'
        )
        foot.addWidget(self._cnt_lbl)
        foot.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(self._btn_qss(False))
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存并部署")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(self._btn_qss(True))
        save_btn.clicked.connect(self.accept)
        foot.addWidget(cancel_btn)
        foot.addWidget(save_btn)
        self._outer.addLayout(foot)

        self._rebuild_list()

    def _add_from_input(self) -> None:
        raw = self._inp.text().strip()
        if raw:
            self._add_exe(raw)
            self._inp.clear()

    def _add_exe(self, name: str) -> None:
        exe = name.strip().lower()
        if not exe:
            return
        if not exe.endswith(".exe"):
            exe += ".exe"
        if exe not in self._apps:
            self._apps.append(exe)
            self._rebuild_list()

    def _remove_exe(self, exe: str) -> None:
        self._apps = [x for x in self._apps if x != exe]
        self._rebuild_list()

    def _scan_running(self) -> None:
        while self._scan_lay.count():
            item = self._scan_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        running = [e for e in _list_running_user_exes() if e not in self._apps][:12]
        if not running:
            lbl = QLabel("未发现可添加的新运行程序")
            lbl.setStyleSheet(f'color: {self._pal["ink_muted"]}; font-size: 11px; background: transparent;')
            self._scan_lay.addWidget(lbl)
        else:
            lbl = QLabel("点击下方当前运行程序即可加入白名单：")
            lbl.setStyleSheet(f'color: {self._pal["gold"]}; font-size: 11px; background: transparent;')
            self._scan_lay.addWidget(lbl)
            grid = QGridLayout()
            grid.setSpacing(4)
            for idx, exe in enumerate(running):
                b = QPushButton(f"+ {exe}")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.setStyleSheet(self._btn_qss(False))
                b.clicked.connect(lambda checked=False, e=exe, btn=b: (self._add_exe(e), btn.setEnabled(False)))
                grid.addWidget(b, idx // 3, idx % 3)
            wrap = QWidget()
            wrap.setLayout(grid)
            self._scan_lay.addWidget(wrap)
        self._scan_box.setVisible(True)
        self.adjustSize()

    def _rebuild_list(self) -> None:
        while self._list_lay.count():
            item = self._list_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        p = self._pal
        if not self._apps:
            empty = QLabel("当前白名单为空，可在上方输入进程名或点击“扫描运行中”添加")
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(f'color: {p["ink_muted"]}; font-size: 11.5px; padding: 28px 8px; background: transparent;')
            self._list_lay.addWidget(empty)
        else:
            for exe in self._apps:
                row_w = QWidget()
                row_w.setStyleSheet(
                    f'background: {p["surface"]}; border: 1px solid {p["line_soft"]}; border-radius: 8px;'
                )
                rl = QHBoxLayout(row_w)
                rl.setContentsMargins(10, 5, 8, 5)
                lbl = QLabel(exe)
                lbl.setStyleSheet(
                    f'color: {p["ink"]}; border: none; background: transparent; '
                    f'font-family: "{self._ui_font}", "Microsoft YaHei UI"; font-size: 12px;'
                )
                del_b = QPushButton("移除")
                del_b.setCursor(Qt.CursorShape.PointingHandCursor)
                del_b.setStyleSheet(
                    f'QPushButton {{ background: transparent; color: {p["seal"]}; border: none; font-size: 11.5px; padding: 2px 6px; }}'
                    f'QPushButton:hover {{ text-decoration: underline; }}'
                )
                del_b.clicked.connect(lambda checked=False, e=exe: self._remove_exe(e))
                rl.addWidget(lbl, 1)
                rl.addWidget(del_b)
                self._list_lay.addWidget(row_w)
        self._list_lay.addStretch()
        self._cnt_lbl.setText(f"共 {len(self._apps)} 项自动英文规则")

    def result_apps(self) -> List[str]:
        return list(self._apps)


class CustomPhraseDialog(_XuanjinSubDialog):
    """快捷短语可视化管理弹窗（直接增删改 custom_phrase.txt，保存后自动部署生效）."""

    def __init__(self, parent: QWidget, dn: str, pal: Dict, ui_font: str) -> None:
        super().__init__(parent, "快捷短语可视化管理", "edit", dn, pal, ui_font, width=460)
        self._headers, self._entries = _parse_custom_phrases(CUSTOM_PHRASE)
        self._saved = False

        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self._code_inp = QLineEdit()
        self._code_inp.setPlaceholderText("编码（如 yx）")
        self._code_inp.setFixedWidth(98)
        self._code_inp.setStyleSheet(self._input_qss())
        self._text_inp = QLineEdit()
        self._text_inp.setPlaceholderText("短语内容（如常用邮箱、地址、口头禅）")
        self._text_inp.setStyleSheet(self._input_qss())
        self._weight_inp = QLineEdit()
        self._weight_inp.setPlaceholderText("权重")
        self._weight_inp.setFixedWidth(54)
        self._weight_inp.setStyleSheet(self._input_qss())
        add_btn = QPushButton("添加")
        add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_btn.setStyleSheet(self._btn_qss(True))
        add_btn.clicked.connect(self._add_entry)
        self._text_inp.returnPressed.connect(self._add_entry)
        add_row.addWidget(self._code_inp)
        add_row.addWidget(self._text_inp, 1)
        add_row.addWidget(self._weight_inp)
        add_row.addWidget(add_btn)
        self._outer.addLayout(add_row)

        self._search_inp = QLineEdit()
        self._search_inp.setPlaceholderText("筛选已有编码或短语...")
        self._search_inp.setStyleSheet(self._input_qss())
        self._search_inp.textChanged.connect(self._rebuild_list)
        self._outer.addWidget(self._search_inp)

        self._scroll = SmoothScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFixedHeight(240)
        self._scroll.setStyleSheet(self._scroll_qss())
        self._list_body = QWidget()
        self._list_body.setObjectName("subListBody")
        self._list_lay = QVBoxLayout(self._list_body)
        self._list_lay.setContentsMargins(0, 2, 4, 2)
        self._list_lay.setSpacing(5)
        self._scroll.setWidget(self._list_body)
        self._outer.addWidget(self._scroll)

        foot = QHBoxLayout()
        raw_btn = QPushButton("用文本打开")
        raw_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        raw_btn.setStyleSheet(self._btn_qss(False))
        raw_btn.clicked.connect(lambda: os.startfile(str(CUSTOM_PHRASE)) if CUSTOM_PHRASE.exists() else None)
        foot.addWidget(raw_btn)
        self._cnt_lbl = QLabel("")
        self._cnt_lbl.setStyleSheet(f'color: {pal["ink_muted"]}; font-size: 11px; background: transparent;')
        foot.addWidget(self._cnt_lbl)
        foot.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(self._btn_qss(False))
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存并部署")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(self._btn_qss(True))
        save_btn.clicked.connect(self._save_and_close)
        foot.addWidget(cancel_btn)
        foot.addWidget(save_btn)
        self._outer.addLayout(foot)

        self._rebuild_list()

    def _add_entry(self) -> None:
        code = self._code_inp.text().strip()
        text = self._text_inp.text().strip()
        weight = self._weight_inp.text().strip()
        if not code or not text:
            return
        self._entries.insert(0, (text, code, weight))
        self._code_inp.clear()
        self._text_inp.clear()
        self._weight_inp.clear()
        self._rebuild_list()

    def _delete_entry(self, idx: int) -> None:
        if 0 <= idx < len(self._entries):
            self._entries.pop(idx)
            self._rebuild_list()

    def _rebuild_list(self) -> None:
        while self._list_lay.count():
            item = self._list_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        q = self._search_inp.text().strip().lower()
        p = self._pal
        shown = 0
        for idx, (text, code, weight) in enumerate(self._entries):
            if q and (q not in text.lower()) and (q not in code.lower()):
                continue
            shown += 1
            row_w = QWidget()
            row_w.setStyleSheet(
                f'background: {p["surface"]}; border: 1px solid {p["line_soft"]}; border-radius: 8px;'
            )
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(9, 5, 8, 5)
            rl.setSpacing(8)
            c_lbl = QLabel(code)
            c_lbl.setFixedWidth(74)
            c_lbl.setStyleSheet(
                f'color: {p["gold"]}; border: none; background: transparent; '
                f'font-family: "Consolas", "{self._ui_font}"; font-size: 11.5px; font-weight: 700;'
            )
            t_lbl = QLabel(text)
            t_lbl.setStyleSheet(
                f'color: {p["ink"]}; border: none; background: transparent; '
                f'font-family: "{self._ui_font}", "Microsoft YaHei UI"; font-size: 12px;'
            )
            rl.addWidget(c_lbl)
            rl.addWidget(t_lbl, 1)
            if weight:
                w_lbl = QLabel(f"#{weight}")
                w_lbl.setStyleSheet(f'color: {p["ink_muted"]}; border: none; background: transparent; font-size: 11px;')
                rl.addWidget(w_lbl)
            del_b = QPushButton("删除")
            del_b.setCursor(Qt.CursorShape.PointingHandCursor)
            del_b.setStyleSheet(
                f'QPushButton {{ background: transparent; color: {p["seal"]}; border: none; font-size: 11.5px; padding: 2px 5px; }}'
                f'QPushButton:hover {{ text-decoration: underline; }}'
            )
            del_b.clicked.connect(lambda checked=False, i=idx: self._delete_entry(i))
            rl.addWidget(del_b)
            self._list_lay.addWidget(row_w)
        self._list_lay.addStretch()
        self._cnt_lbl.setText(f"共 {len(self._entries)} 条（显示 {shown} 条）")

    def _save_and_close(self) -> None:
        _save_custom_phrases(CUSTOM_PHRASE, self._headers, self._entries)
        self._saved = True
        self.accept()


class McpStatusBanner(QWidget):
    """中枢顶部 MCP 实时状态与傻瓜式接入助手入口横条（零边框嵌套、日夜双态精调）。"""

    clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._state = "disconnected"
        self._label_text = "MCP 未接入 · 可让 AI 直接控制小狼毫"
        self._btn_text = "MCP 接入助手"
        self._pal = PALETTES["night"]
        self._dn = "night"
        self._ui_font = "LXGW WenKai"
        self._hovered = False
        self._pulse = 0.0

    def set_overview(self, overview: Dict) -> None:
        st = overview.get("state", "disconnected")
        self._state = st
        live = overview.get("live_sessions") or []
        cfg = overview.get("configured_clients") or []
        if st == "connected":
            names = [str(s.get("client_name") or "MCP 客户端") for s in live]
            cname = names[0] if len(names) == 1 else f"{len(names)} 个客户端"
            self._label_text = f"MCP 已接入 · {cname}"
            self._btn_text = "连接详情"
        elif st == "configured":
            cname = "、".join(c["name"] for c in cfg[:2])
            self._label_text = f"已写入 {cname} · 重启客户端生效"
            self._btn_text = "MCP 助手"
        else:
            self._label_text = "MCP 未接入 · 点击开启 AI 联动"
            self._btn_text = "一键接入"
        self.update()

    def apply_style(self, pal: Dict, dn: str, ui_font: str) -> None:
        self._pal = pal
        self._dn = dn
        self._ui_font = ui_font
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pal = self._pal
        is_day = (self._dn == "day")
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 8.5, 8.5)

        if self._state == "connected":
            bg = QColor(47, 134, 110, 28 if not self._hovered else 42) if is_day else QColor(92, 196, 166, 28 if not self._hovered else 42)
            bd = QColor(47, 134, 110, 128 if not self._hovered else 175) if is_day else QColor(92, 196, 166, 128 if not self._hovered else 178)
            dot_c = QColor(pal["jade"])
            txt_c = QColor(pal["jade"] if is_day else pal["jade_hi"])
        elif self._state == "configured":
            bg = QColor(181, 143, 68, 22 if not self._hovered else 36) if is_day else QColor(216, 186, 119, 22 if not self._hovered else 36)
            bd = QColor(181, 143, 68, 108 if not self._hovered else 156) if is_day else QColor(216, 186, 119, 102 if not self._hovered else 155)
            dot_c = QColor(pal["gold"])
            txt_c = QColor(pal["ink_soft"])
        else:
            bg = QColor(255, 253, 249, 210 if not self._hovered else 235) if is_day else QColor(23, 28, 36, 210 if not self._hovered else 235)
            bd = QColor(181, 143, 68, 86 if not self._hovered else 156) if is_day else QColor(216, 186, 119, 76 if not self._hovered else 148)
            dot_c = QColor(pal["ink_muted"])
            txt_c = QColor(pal["ink_soft"])

        p.fillPath(path, bg)
        p.setPen(QPen(bd, 0.95))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        # 左侧指示微珠（已连接时带柔和玉晕）
        dot_x, dot_y = 14.0, self.height() / 2.0
        p.setPen(Qt.PenStyle.NoPen)
        if self._state == "connected":
            halo = QColor(dot_c)
            halo.setAlpha(72)
            p.setBrush(halo)
            p.drawEllipse(QPointF(dot_x, dot_y), 5.6, 5.6)
        p.setBrush(dot_c)
        p.drawEllipse(QPointF(dot_x, dot_y), 3.0, 3.0)

        # 左侧大白话状态文字
        font = p.font()
        font.setFamily(self._ui_font)
        font.setPixelSize(11)
        p.setFont(font)
        p.setPen(txt_c)

        btn_w = 78.0 if self._state == "disconnected" else 68.0
        btn_h = 20.0
        btn_rect = QRectF(self.width() - btn_w - 7.0, (self.height() - btn_h) / 2.0, btn_w, btn_h)

        text_rect = QRectF(25.0, 0.0, max(60.0, btn_rect.left() - 32.0), float(self.height()))
        elided = p.fontMetrics().elidedText(self._label_text, Qt.TextElideMode.ElideRight, int(text_rect.width()))
        p.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)

        # 右侧「MCP 接入助手」轻按钮（未接入态鎏金实底强化引导，已接入态精致细框）
        bp = QPainterPath()
        bp.addRoundedRect(btn_rect, 6.0, 6.0)
        if self._state == "disconnected":
            bfill = QColor(pal["gold_hi"] if self._hovered else pal["gold"])
            bfg = QColor("#FDF7EF" if is_day else "#11151B")
            p.fillPath(bp, bfill)
        else:
            bfill = QColor(255, 253, 249, 195) if is_day else QColor(28, 34, 44, 195)
            bbd = QColor(pal["jade"] if self._state == "connected" else pal["gold"])
            bbd.setAlpha(155 if self._hovered else 118)
            p.fillPath(bp, bfill)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(bbd, 0.85))
            p.drawPath(bp)
            bfg = QColor(pal["jade"] if (self._state == "connected" and is_day) else (pal["jade_hi"] if self._state == "connected" else pal["gold"]))

        ico_s = 11.0
        ico_x = btn_rect.left() + 7.5
        ico_y = btn_rect.center().y() - ico_s / 2.0
        draw_rime_svg(p, "mcp_link", QRectF(ico_x, ico_y, ico_s, ico_s), bfg.name())

        bfont = p.font()
        bfont.setFamily(self._ui_font)
        bfont.setPixelSize(10)
        bfont.setBold(True)
        p.setFont(bfont)
        p.setPen(bfg)
        p.drawText(
            QRectF(ico_x + ico_s + 2.5, btn_rect.top(), btn_rect.right() - (ico_x + ico_s + 4.5), btn_rect.height()),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter),
            self._btn_text,
        )


class McpSetupDialog(_XuanjinSubDialog):
    """傻瓜式 MCP 接入助手：一键检测客户端、一键写入（自动备份）、一键复制配置/话术与接口自检。"""

    def __init__(self, parent: QWidget, dn: str, pal: Dict, ui_font: str) -> None:
        super().__init__(parent, "MCP 接入助手", "mcp_link", dn, pal, ui_font, width=456)
        self._test_done_sig = None
        self._client_rows_box = QVBoxLayout()
        self._client_rows_box.setSpacing(6)

        # ── 顶部实时连接状态卡 ──
        self._status_card = QFrame()
        self._status_card.setObjectName("mcpStatusCard")
        sc_lay = QVBoxLayout(self._status_card)
        sc_lay.setContentsMargins(12, 10, 12, 10)
        sc_lay.setSpacing(4)
        top_row = QHBoxLayout()
        top_row.setSpacing(7)
        self._st_dot = QFrame()
        self._st_dot.setFixedSize(8, 8)
        self._st_title = QLabel("")
        self._st_title.setStyleSheet(f'color: {pal["ink"]}; font-family: "{ui_font}"; font-size: 12.5px; font-weight: 700; background: transparent; border: none;')
        top_row.addWidget(self._st_dot)
        top_row.addWidget(self._st_title)
        top_row.addStretch()
        self._refresh_btn = QPushButton("刷新")
        self._refresh_btn.setFixedHeight(22)
        self._refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._refresh_btn.setStyleSheet(self._btn_qss(False))
        self._refresh_btn.clicked.connect(self._refresh_all)
        top_row.addWidget(self._refresh_btn)
        sc_lay.addLayout(top_row)

        self._st_desc = QLabel("")
        self._st_desc.setWordWrap(True)
        self._st_desc.setStyleSheet(f'color: {pal["ink_soft"]}; font-family: "{ui_font}"; font-size: 11px; background: transparent; border: none;')
        sc_lay.addWidget(self._st_desc)
        self._outer.addWidget(self._status_card)

        # ── 分区一：常见 AI 客户端一键接入 ──
        sec1 = QLabel("第一步 · 选择你的 AI 客户端一键接入")
        sec1.setStyleSheet(f'color: {pal["gold"]}; font-family: "{ui_font}"; font-size: 11.5px; font-weight: 700; background: transparent;')
        self._outer.addWidget(sec1)
        self._outer.addLayout(self._client_rows_box)

        # ── 分区二：傻瓜式通用快捷操作 ──
        sec2 = QLabel("第二步 · 其他客户端或自检")
        sec2.setStyleSheet(f'color: {pal["gold"]}; font-family: "{ui_font}"; font-size: 11.5px; font-weight: 700; background: transparent; margin-top: 2px;')
        self._outer.addWidget(sec2)

        qrow = QHBoxLayout()
        qrow.setSpacing(7)
        self._copy_json_btn = QPushButton("复制配置 JSON")
        self._copy_json_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy_json_btn.setStyleSheet(self._btn_qss(False))
        self._copy_json_btn.clicked.connect(self._copy_config_json)

        self._copy_prompt_btn = QPushButton("复制给 AI 的话术")
        self._copy_prompt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy_prompt_btn.setStyleSheet(self._btn_qss(True))
        self._copy_prompt_btn.clicked.connect(self._copy_ai_prompt)

        self._test_btn = QPushButton("自检接口")
        self._test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._test_btn.setStyleSheet(self._btn_qss(False))
        self._test_btn.clicked.connect(self._run_self_test)

        qrow.addWidget(self._copy_json_btn)
        qrow.addWidget(self._copy_prompt_btn)
        qrow.addWidget(self._test_btn)
        self._outer.addLayout(qrow)

        # ── L3 可折叠详情区（默认收起，保持界面简洁） ──
        tog_row = QHBoxLayout()
        tog_row.setSpacing(8)
        self._tog_json_btn = QPushButton("展开配置预览")
        self._tog_json_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tog_json_btn.setStyleSheet(
            f'QPushButton {{ background: transparent; color: {pal["ink_muted"]}; border: none; '
            f'font-family: "{ui_font}"; font-size: 10.5px; padding: 2px 0; }}'
            f'QPushButton:hover {{ color: {pal["gold"]}; }}'
        )
        self._tog_json_btn.clicked.connect(lambda: self._toggle_drawer("json"))

        self._tog_tools_btn = QPushButton("查看 11 项可用能力")
        self._tog_tools_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tog_tools_btn.setStyleSheet(self._tog_json_btn.styleSheet())
        self._tog_tools_btn.clicked.connect(lambda: self._toggle_drawer("tools"))

        tog_row.addWidget(self._tog_json_btn)
        tog_row.addWidget(QLabel("·"))
        tog_row.itemAt(1).widget().setStyleSheet(f'color: {pal["ink_muted"]}; background: transparent;')
        tog_row.addWidget(self._tog_tools_btn)
        tog_row.addStretch()
        self._outer.addLayout(tog_row)

        self._drawer_box = QPlainTextEdit()
        self._drawer_box.setReadOnly(True)
        self._drawer_box.setFixedHeight(124)
        self._drawer_box.setVisible(False)
        self._drawer_box.setStyleSheet(
            f'QPlainTextEdit {{ background: {pal["surface"]}; color: {pal["ink_soft"]}; '
            f'border: 1px solid {pal["line_soft"]}; border-radius: 7px; padding: 7px 9px; '
            f'font-family: "Consolas", "{ui_font}"; font-size: 10.5px; }}'
        )
        self._outer.addWidget(self._drawer_box)
        self._drawer_mode = ""

        # ── 底部提示条 ──
        self._foot = QLabel("提示：写入前自动备份原配置（.bak），绝不触碰其他服务或任何密钥。")
        self._foot.setWordWrap(True)
        self._foot.setStyleSheet(
            f'color: {pal["ink_soft"]}; background: {pal["surface"]}; border: 1px solid {pal["divider"]}; '
            f'border-radius: 7px; padding: 6px 10px; font-family: "{ui_font}"; font-size: 10.5px;'
        )
        self._outer.addWidget(self._foot)

        self._refresh_all()

    def _toggle_drawer(self, mode: str) -> None:
        if self._drawer_mode == mode and self._drawer_box.isVisible():
            self._drawer_box.setVisible(False)
            self._drawer_mode = ""
            self._tog_json_btn.setText("展开配置预览")
            self._tog_tools_btn.setText("查看 11 项可用能力")
            self.adjustSize()
            return
        self._drawer_mode = mode
        if mode == "json":
            self._drawer_box.setPlainText(_build_mcp_snippet_json())
            self._tog_json_btn.setText("收起配置预览")
            self._tog_tools_btn.setText("查看 11 项可用能力")
        else:
            lines = [f"· {desc}  ({name})" for name, desc in MCP_TOOL_SUMMARIES]
            self._drawer_box.setPlainText("\n".join(lines))
            self._tog_tools_btn.setText("收起 11 项可用能力")
            self._tog_json_btn.setText("展开配置预览")
        self._drawer_box.setVisible(True)
        self.adjustSize()

    def _clear_client_rows(self) -> None:
        while self._client_rows_box.count():
            item = self._client_rows_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _refresh_all(self) -> None:
        pal = self._pal
        ov = _get_mcp_overview()
        st = ov["state"]
        live = ov["live_sessions"]
        cfg = ov["configured_clients"]

        if st == "connected":
            self._status_card.setStyleSheet(
                f'QFrame#mcpStatusCard {{ background: {pal["jade_bg"]}; border: 1px solid {pal["jade_bd"]}; border-radius: 9px; }}'
            )
            self._st_dot.setStyleSheet(f'background: {pal["jade"]}; border-radius: 4px; border: none;')
            parts = []
            for s in live:
                cn = str(s.get("client_name") or "MCP 客户端")
                calls = int(s.get("tool_calls", 0))
                parts.append(f"{cn}（已调用 {calls} 次）")
            self._st_title.setText(f"MCP 已接入 · {len(live)} 个在线会话")
            self._st_desc.setText("实时连接中：" + "；".join(parts) + "。悬浮条与灵动岛的小狼毫图标右上角已亮起翠玉呼吸微珠。")
        elif st == "configured":
            self._status_card.setStyleSheet(
                f'QFrame#mcpStatusCard {{ background: {pal["sel_bg"]}; border: 1px solid {pal["line_active"]}; border-radius: 9px; }}'
            )
            self._st_dot.setStyleSheet(f'background: {pal["gold"]}; border-radius: 4px; border: none;')
            cnames = "、".join(c["name"] for c in cfg)
            self._st_title.setText(f"已写入 {cnames}，等待客户端连接")
            self._st_desc.setText("配置已就绪！请重启或刷新对应的 AI 客户端，连上后此处和悬浮条图标会自动亮起翠玉星环。")
        else:
            self._status_card.setStyleSheet(
                f'QFrame#mcpStatusCard {{ background: {pal["surface"]}; border: 1px solid {pal["divider"]}; border-radius: 9px; }}'
            )
            self._st_dot.setStyleSheet(f'background: {pal["ink_muted"]}; border-radius: 4px; border: none;')
            self._st_title.setText("尚未接入 MCP")
            self._st_desc.setText("在下方点一次「一键接入」，或直接复制话术发给任意 AI 助手即可搞定（无需手动查路径）。")

        self._clear_client_rows()
        for c in ov["clients"]:
            row = QFrame()
            row.setObjectName("mcpClientRow")
            row.setStyleSheet(
                f'QFrame#mcpClientRow {{ background: {pal["surface"]}; border: 1px solid {pal["line_soft"]}; border-radius: 8px; }}'
            )
            rl = QHBoxLayout(row)
            rl.setContentsMargins(11, 7, 9, 7)
            rl.setSpacing(8)

            name_lbl = QLabel(c["name"])
            name_lbl.setStyleSheet(f'color: {pal["ink"]}; font-family: "{self._ui_font}"; font-size: 12px; font-weight: 600; background: transparent; border: none;')

            cst = c["status"]
            if cst == "configured":
                badge_txt, badge_col = "已写入", pal["jade"]
            elif cst == "outdated":
                badge_txt, badge_col = "路径待更新", pal["gold"]
            elif cst == "invalid_json":
                badge_txt, badge_col = "原配置异常", pal["seal"]
            elif cst == "unconfigured":
                badge_txt, badge_col = "未接入", pal["ink_muted"]
            else:
                badge_txt, badge_col = "未检测到", pal["ink_muted"]

            badge = QLabel(badge_txt)
            badge.setStyleSheet(
                f'color: {badge_col}; background: transparent; border: 1px solid {badge_col}; '
                f'border-radius: 6px; padding: 1px 6px; font-family: "{self._ui_font}"; font-size: 10px;'
            )
            rl.addWidget(name_lbl)
            rl.addWidget(badge)
            rl.addStretch()

            if cst == "configured":
                rm_btn = QPushButton("移除")
                rm_btn.setFixedHeight(24)
                rm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                rm_btn.setStyleSheet(self._btn_qss(False))
                rm_btn.clicked.connect(lambda _=False, cc=c: self._apply_client(cc, remove=True))
                rl.addWidget(rm_btn)
            elif cst in ("unconfigured", "outdated"):
                act_btn = QPushButton("更新路径" if cst == "outdated" else "一键接入")
                act_btn.setFixedHeight(24)
                act_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                act_btn.setStyleSheet(self._btn_qss(True))
                act_btn.clicked.connect(lambda _=False, cc=c: self._apply_client(cc, remove=False))
                rl.addWidget(act_btn)
            elif cst == "missing":
                hint_lbl = QLabel("未安装")
                hint_lbl.setStyleSheet(f'color: {pal["ink_muted"]}; font-family: "{self._ui_font}"; font-size: 10.5px; background: transparent; border: none;')
                rl.addWidget(hint_lbl)
            self._client_rows_box.addWidget(row)

        self.adjustSize()

    def _apply_client(self, client: Dict, remove: bool) -> None:
        ok, msg = _write_mcp_client_config(client, remove=remove)
        self._set_foot(msg, ok=ok)
        self._refresh_all()

    def _copy_config_json(self) -> None:
        QApplication.clipboard().setText(_build_mcp_snippet_json())
        self._set_foot("已复制通用配置 JSON（已填好本机真实路径），直接粘贴到任意支持 MCP 的客户端即可。", ok=True)

    def _copy_ai_prompt(self) -> None:
        QApplication.clipboard().setText(_build_mcp_ai_prompt())
        self._set_foot("已复制给 AI 的接入话术！直接发给你正在用的 AI 助手，它会帮你一键接好。", ok=True)

    def _run_self_test(self) -> None:
        self._test_btn.setEnabled(False)
        self._test_btn.setText("自检中…")
        self._set_foot("正在本地实测 stdio 握手与工具列表...", ok=True)
        QApplication.processEvents()
        ok, msg = _run_mcp_self_test()
        self._test_btn.setEnabled(True)
        self._test_btn.setText("自检接口")
        self._set_foot(msg, ok=ok)

    def _set_foot(self, msg: str, ok: bool = True) -> None:
        pal = self._pal
        col = pal["jade"] if (ok and self._dn == "day") else (pal["jade_hi"] if ok else pal["seal"])
        bd = pal["jade_bd"] if ok else pal["seal"]
        self._foot.setText(msg)
        self._foot.setStyleSheet(
            f'color: {col}; background: {pal["surface"]}; border: 1px solid {bd}; '
            f'border-radius: 7px; padding: 6px 10px; font-family: "{self._ui_font}"; font-size: 10.5px;'
        )


class UserSyncDialog(_XuanjinSubDialog):
    """用户资料同步弹窗（支持自定义网盘同步目录、实时进度反馈、查看上次同步状态与一键打开备份目录）."""

    sync_done = Signal(bool, str)

    def __init__(self, parent: QWidget, dn: str, pal: Dict, ui_font: str) -> None:
        super().__init__(parent, "用户资料同步与备份", "refresh", dn, pal, ui_font, width=440)
        self._syncing = False
        self._did_sync = False
        self.sync_done.connect(self._on_sync_done)

        hint = QLabel("将个人词频、自造词与自定义配置备份到同步目录；若把目录指向网盘文件夹，即可在多台电脑间合并词库。")
        hint.setWordWrap(True)
        hint.setStyleSheet(
            f'color: {pal["ink_muted"]}; font-family: "{ui_font}", "Microsoft YaHei UI"; '
            f'font-size: 11.5px; background: transparent;'
        )
        self._outer.addWidget(hint)

        dir_lbl = QLabel("同步备份目录")
        dir_lbl.setStyleSheet(
            f'color: {pal["gold"]}; font-family: "{ui_font}", "Microsoft YaHei UI"; '
            f'font-size: 11.5px; font-weight: 700; background: transparent;'
        )
        self._outer.addWidget(dir_lbl)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(6)
        self._dir_inp = QLineEdit(str(read_weasel_sync_dir()))
        self._dir_inp.setStyleSheet(self._input_qss())
        browse_btn = QPushButton("选择目录")
        browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        browse_btn.setStyleSheet(self._btn_qss(False))
        browse_btn.clicked.connect(self._browse_dir)
        dir_row.addWidget(self._dir_inp, 1)
        dir_row.addWidget(browse_btn)
        self._outer.addLayout(dir_row)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet(
            f'color: {pal["ink_soft"]}; background: {pal["surface"]}; '
            f'border: 1px solid {pal["line_soft"]}; border-radius: 8px; padding: 8px 10px; '
            f'font-family: "{ui_font}", "Microsoft YaHei UI"; font-size: 11.5px;'
        )
        self._outer.addWidget(self._status_lbl)

        foot = QHBoxLayout()
        foot.setSpacing(6)
        open_btn = QPushButton("打开备份目录")
        open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_btn.setStyleSheet(self._btn_qss(False))
        open_btn.clicked.connect(self._open_sync_folder)
        foot.addWidget(open_btn)
        foot.addStretch()
        close_btn = QPushButton("关闭")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(self._btn_qss(False))
        close_btn.clicked.connect(self.accept)
        self._sync_btn = QPushButton("立即同步")
        self._sync_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._sync_btn.setStyleSheet(self._btn_qss(True))
        self._sync_btn.clicked.connect(self._start_sync)
        foot.addWidget(close_btn)
        foot.addWidget(self._sync_btn)
        self._outer.addLayout(foot)

        self._refresh_sync_info()

    def _refresh_sync_info(self, prefix: str = "") -> None:
        from datetime import datetime
        d = Path(self._dir_inp.text().strip() or str(read_weasel_sync_dir()))
        if d.exists():
            files = [p for p in d.rglob("*") if p.is_file()]
            if files:
                latest = max(p.stat().st_mtime for p in files)
                ts = datetime.fromtimestamp(latest).strftime("%Y-%m-%d %H:%M:%S")
                info = f"已备份 {len(files)} 个文件 · 最近同步：{ts}"
            else:
                info = "同步目录已就绪，尚未生成备份文件"
        else:
            info = "同步目录尚未创建，点击“立即同步”将自动创建并导出"
        self._status_lbl.setText(f"{prefix}\n{info}" if prefix else info)

    def _browse_dir(self) -> None:
        cur = self._dir_inp.text().strip()
        start_dir = cur if cur and Path(cur).exists() else str(RIME_USER_DIR)
        chosen = QFileDialog.getExistingDirectory(self, "选择小狼毫用户资料同步目录", start_dir)
        if chosen:
            self._dir_inp.setText(str(Path(chosen)))
            self._refresh_sync_info("已选择新目录（点击“立即同步”后保存并导出）")

    def _open_sync_folder(self) -> None:
        d = Path(self._dir_inp.text().strip() or str(read_weasel_sync_dir()))
        try:
            d.mkdir(parents=True, exist_ok=True)
            os.startfile(str(d))
        except Exception:
            pass

    def _start_sync(self) -> None:
        if self._syncing:
            return
        raw_dir = self._dir_inp.text().strip()
        if raw_dir:
            try:
                Path(raw_dir).mkdir(parents=True, exist_ok=True)
                write_weasel_sync_dir(raw_dir)
            except Exception as e:
                self._status_lbl.setText(f"保存同步目录失败：{e}")
                return
        self._syncing = True
        self._sync_btn.setEnabled(False)
        self._sync_btn.setText("同步中…")
        self._status_lbl.setText("正在后台同步个人词库与自定义配置，请稍候…")

        def _worker() -> None:
            ok, msg = run_weasel_sync_blocking()
            self.sync_done.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_sync_done(self, ok: bool, msg: str) -> None:
        self._syncing = False
        self._sync_btn.setEnabled(True)
        self._sync_btn.setText("立即同步")
        if ok:
            self._did_sync = True
            self._refresh_sync_info("同步成功 · 个人词库与配置已更新至备份目录")
        else:
            self._status_lbl.setText(msg)


class RimeHubWindow(QWidget):
    deploy_finished = Signal(bool, str)

    def __init__(self):
        super().__init__()
        self.state = load_state()
        self.ui_font = str(self.state.get("font_face", "LXGW WenKai"))
        self.dn = resolve_day_night(self.state)
        self._drag_pos = None

        # 开机自启默认开启：首次启动自动写入当前用户 Run 注册表项
        if bool(self.state.get("autostart", True)) and not get_autostart_enabled():
            set_autostart_enabled(True)

        # 背景底图缓存（直接加载预烘焙 2x HiDPI 素玄底图，零 numpy 依赖、低内存）
        self._bg_cache_key: Optional[Tuple[int, int, str, float]] = None
        self._bg_cache_pix: Optional[QPixmap] = None

        # 后台异步部署状态控制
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
        self._last_mcp_state: Optional[str] = None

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

        self._udp = QUdpSocket(self)
        self._udp.bind(QHostAddress.SpecialAddress.LocalHost, HUB_UDP_PORT, QUdpSocket.BindFlag.ShareAddress)
        self._udp.readyRead.connect(self._on_hub_udp)

    def _on_hub_udp(self) -> None:
        while self._udp.hasPendingDatagrams():
            data, _, _ = self._udp.readDatagram(128)
            msg = bytes(data).decode("utf-8", errors="ignore").strip()
            if msg == "toggle":
                if self.isVisible():
                    self.close()
                else:
                    self.showNormal()
                    self.raise_()
                    self.activateWindow()
            elif msg == "show":
                self.showNormal()
                self.raise_()
                self.activateWindow()
            elif msg == "mcp_changed":
                self._refresh_mcp_banner()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 15)
        outer.setSpacing(10)

        # 顶部标题栏
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.logo_ico = SvgIconWidget("wolf_brush", 19)
        self.title_lbl = QLabel("小狼毫输入法中枢")
        self.status_pill = QLabel("独立 · 玄")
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

        # 顶部 MCP 实时状态与傻瓜式接入助手横条
        self.mcp_banner = McpStatusBanner(self)
        self.mcp_banner.clicked.connect(self._open_mcp_assistant)
        outer.addWidget(self.mcp_banner)
        self._refresh_mcp_banner()

        # 平滑滚动主区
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

        # ── 分区一：候选框皮肤与样式 ──
        self._add_section_header(bl, "候选框皮肤与样式")

        self._add_segmented_row(
            bl, "moon", "主题模式", "appearance_mode",
            [("follow", "跟随系统"), ("day", "素"), ("night", "玄")],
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

        # ── 分区二：输入行为与状态 ──
        self._add_divider(bl)
        self._add_section_header(bl, "输入行为与状态")

        self.schema_dd = self._add_dropdown_row(
            bl, "layers", "输入方案", SCHEMAS, self.state["schema"],
            lambda v: self._set_state("schema", v),
        )
        self.multi_schema_btn = AgyActionButton("layers", "多方案共存管理", self._open_schema_manager)
        self._action_btns.append(self.multi_schema_btn)
        bl.addWidget(self.multi_schema_btn)

        self.shift_dd = self._add_dropdown_row(
            bl, "settings", "Shift 键", SHIFT_MODES, self.state["shift_action"],
            lambda v: self._set_state("shift_action", v),
        )
        self.caps_dd = self._add_dropdown_row(
            bl, "settings", "Caps 键", CAPS_MODES, self.state.get("caps_action", "clear"),
            lambda v: self._set_state("caps_action", v),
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

        self.user_dict_toggle = AgyToggleRow(
            "cat_book", "自动造词与词频记忆", bool(self.state.get("enable_user_dict", True)),
            lambda v: self._set_state("enable_user_dict", v),
        )
        self._toggles.append(self.user_dict_toggle)
        bl.addWidget(self.user_dict_toggle)

        self.app_wl_btn = AgyActionButton("settings", "游戏与软件自动英文白名单", self._open_app_whitelist)
        self._action_btns.append(self.app_wl_btn)
        bl.addWidget(self.app_wl_btn)

        # ── 分区三：软键盘与语音 ──
        self._add_divider(bl)
        self._add_section_header(bl, "软键盘与语音")

        self._add_segmented_row(
            bl, "soft_keyboard", "键盘轴体", "kb_switch",
            [("brown", "茶轴"), ("blue", "青轴"), ("red", "红轴"), ("game", "游戏打击"), ("silent", "静音")],
            lambda v: self._set_kb_state("kb_switch", v),
        )
        self._add_segmented_row(
            bl, "sliders", "划过音效", "kb_hover_snd",
            [("silk", "丝滑轻拂"), ("tick", "清脆拨动"), ("off", "关闭")],
            lambda v: self._set_kb_state("kb_hover_snd", v),
        )
        self._add_segmented_row(
            bl, "palette", "打击特效", "kb_fx",
            [("off", "关闭"), ("gold_spark", "流金火花"), ("ink_ripple", "墨韵波纹")],
            lambda v: self._set_kb_state("kb_fx", v),
        )
        self.kb_scale_sl, self.kb_scale_val = self._add_slider_row(
            bl, "size", "键盘大小", 50, 150, int(self.state.get("kb_scale_pct", 100)), "%",
            lambda v: self._set_kb_state("kb_scale_pct", int(v)),
            step_size=5, show_ticks=True,
        )
        self.kb_collapse_sl, self.kb_collapse_val = self._add_slider_row(
            bl, "dock", "自动收缩", 0, 60, int(self.state.get("kb_auto_collapse_sec", 3)), "秒",
            lambda v: self._set_kb_state("kb_auto_collapse_sec", 0 if int(v) < 3 else int(v)),
            step_size=1, show_ticks=False,
            fmt=lambda v: "关闭" if int(v) < 3 else f"{int(v)}秒",
        )
        self.voice_dd = self._add_dropdown_row(
            bl, "voice_mic", "语音接口",
            [(p["id"], p["label"]) for p in ASR_PRESETS],
            self.state.get("voice_provider", "moss"),
            lambda v: self._set_kb_state("voice_provider", v),
        )
        self._add_segmented_row(
            bl, "voice_wave", "识别模式", "voice_mode",
            [("free", "自由输入"), ("click", "点击输入")],
            lambda v: self._set_kb_state("voice_mode", v),
        )
        self.voice_cfg_btn = AgyActionButton("settings", "语音参数自定义", self._open_voice_settings)
        self._action_btns.append(self.voice_cfg_btn)
        bl.addWidget(self.voice_cfg_btn)

        # ── 分区四：中枢设置与小狼毫工具 ──
        self._add_divider(bl)
        self._add_section_header(bl, "中枢设置与小狼毫工具")

        self.autostart_toggle = AgyToggleRow(
            "power", "开机自动启动", bool(self.state.get("autostart", True)),
            self._on_autostart_toggle,
        )
        self._toggles.append(self.autostart_toggle)
        bl.addWidget(self.autostart_toggle)

        self.topmost_toggle = AgyToggleRow(
            "pin", "窗口始终置顶", bool(self.state.get("always_on_top", False)),
            self._on_topmost_toggle,
        )
        self._toggles.append(self.topmost_toggle)
        bl.addWidget(self.topmost_toggle)

        self.tray_ico_toggle = AgyToggleRow(
            "dock", "显示小狼毫托盘图标", bool(self.state.get("display_tray_icon", False)),
            lambda v: self._set_state("display_tray_icon", v),
        )
        self._toggles.append(self.tray_ico_toggle)
        bl.addWidget(self.tray_ico_toggle)

        grid = QGridLayout()
        grid.setSpacing(8)
        actions = [
            ("soft_keyboard", "素玄软键盘", open_touch_keyboard),
            ("edit", "快捷短语管理", self._open_custom_phrases),
            ("cat_book", "用户词典管理", lambda: run_weasel_cmd_async("/dict")),
            ("refresh", "用户资料同步", self._open_user_sync),
            ("restart", "重启算法服务", self._on_restart_weasel),
            ("folder", "打开 DIY 目录", lambda: os.startfile(str(RIME_DIR))),
            ("settings", "安装修复向导", open_weasel_setup),
            ("sliders", "查看运行日志", open_weasel_logs),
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
        min_w = 42 if len(options) >= 5 else (52 if len(options) == 4 else (58 if len(options) == 3 else 74))
        for val, text in options:
            b = QPushButton(text)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(26)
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

    def _add_slider_row(
        self, parent_layout, ico_name, title, lo, hi, current, suffix, callback,
        step_size: int = 1, show_ticks: bool = False, fmt=None,
    ):
        row = QHBoxLayout()
        row.setSpacing(6)
        iw = SvgIconWidget(ico_name, 14)
        tl = QLabel(title)
        tl.setFixedWidth(64)
        sl = InkBrushSlider(step_size=step_size, show_ticks=show_ticks)
        sl.setRange(lo, hi)
        sl.setValue(int(current))
        _fmt = fmt if fmt is not None else (lambda v, s=suffix: f"{v}{s}")
        vl = QLabel(_fmt(current))
        vl.setFixedWidth(42)
        vl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        sl.valueChanged.connect(lambda v, l=vl, f=_fmt, fn=callback: (l.setText(f(v)), fn(v)))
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

    def _on_autostart_toggle(self, val: bool) -> None:
        self.state["autostart"] = bool(val)
        save_state(self.state)
        set_autostart_enabled(bool(val))
        self.foot_lbl.setText("已开启开机自动启动" if val else "已关闭开机自动启动")

    def _open_voice_settings(self) -> None:
        provider = str(self.state.get("voice_provider", "moss"))
        dlg = VoiceSettingsDialog(self, provider, self.dn, PALETTES[self.dn], self.ui_font)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.foot_lbl.setText("已保存语音识别自定义参数，立即生效")

    def _open_schema_manager(self) -> None:
        primary = str(self.state.get("schema", "rime_ice"))
        enabled = list(self.state.get("enabled_schemas") or [primary])
        dlg = SchemaManagerDialog(self, primary, enabled, self.dn, PALETTES[self.dn], self.ui_font)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_list = dlg.result_schemas()
            self.state["enabled_schemas"] = new_list
            self.foot_lbl.setText(f"已更新多方案共存（共 {len(new_list)} 个方案），正在静默部署...")
            self._deploy_timer.start(120)

    def _open_app_whitelist(self) -> None:
        apps = list(self.state.get("ascii_apps") or [])
        dlg = AppWhitelistDialog(self, apps, self.dn, PALETTES[self.dn], self.ui_font)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_apps = dlg.result_apps()
            self.state["ascii_apps"] = new_apps
            self.foot_lbl.setText(f"已更新自动英文白名单（共 {len(new_apps)} 项），正在静默部署...")
            self._deploy_timer.start(120)

    def _open_custom_phrases(self) -> None:
        dlg = CustomPhraseDialog(self, self.dn, PALETTES[self.dn], self.ui_font)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.foot_lbl.setText("已保存快捷短语，正在静默部署生效...")
            self._deploy_timer.start(120)

    def _open_user_sync(self) -> None:
        dlg = UserSyncDialog(self, self.dn, PALETTES[self.dn], self.ui_font)
        dlg.exec()
        if dlg._did_sync:
            self.foot_lbl.setText("用户资料同步完成，个人词库与配置已备份")

    def _open_mcp_assistant(self) -> None:
        dlg = McpSetupDialog(self, self.dn, PALETTES[self.dn], self.ui_font)
        dlg.exec()
        self._refresh_mcp_banner()

    def _refresh_mcp_banner(self) -> None:
        if not hasattr(self, "mcp_banner"):
            return
        ov = _get_mcp_overview()
        self._last_mcp_state = ov["state"]
        self.mcp_banner.set_overview(ov)

    def _on_restart_weasel(self) -> None:
        self.foot_lbl.setText("正在重启小狼毫算法服务…")
        restart_weasel_server()
        QTimer.singleShot(1300, lambda: self.foot_lbl.setText("小狼毫算法服务已重启完成"))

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

    def _set_kb_state(self, key: str, val: str) -> None:
        if self.state.get(key) == val:
            return
        self.state[key] = val
        try:
            save_state(self.state)
        except Exception:
            pass
        if key == "kb_switch":
            notify_kb_setting(f"switch:{val}")
            names = {"brown": "茶轴", "blue": "青轴", "red": "红轴", "game": "游戏打击", "silent": "静音"}
            self.foot_lbl.setText(f"已切换软键盘轴体 · {names.get(val, val)}")
        elif key == "kb_hover_snd":
            notify_kb_setting(f"hover_snd:{val}")
            names = {"silk": "丝滑轻拂", "tick": "清脆拨动", "off": "关闭"}
            self.foot_lbl.setText(f"已切换划过音效 · {names.get(val, val)}")
        elif key == "kb_fx":
            notify_kb_setting(f"fx:{val}")
            names = {"off": "关闭", "gold_spark": "流金火花", "ink_ripple": "墨韵波纹"}
            self.foot_lbl.setText(f"已切换打击特效 · {names.get(val, val)}")
        elif key == "kb_scale_pct":
            notify_kb_setting(f"scale:{val}")
            self.foot_lbl.setText(f"已调整软键盘大小 · {val}%")
        elif key == "kb_auto_collapse_sec":
            sec = 0 if int(val) <= 0 else max(3, min(60, int(val)))
            notify_kb_setting(f"auto_collapse:{sec}")
            self.foot_lbl.setText("已关闭软键盘自动收缩" if sec <= 0 else f"软键盘空闲自动收缩 · {sec}秒")
        elif key == "voice_provider":
            label = ASR_PRESET_MAP.get(val, {}).get("label", val)
            self.foot_lbl.setText(f"已切换语音接口 · {label}")
        elif key == "voice_mode":
            names = {"free": "自由输入", "click": "点击输入"}
            self.foot_lbl.setText(f"已切换识别模式 · {names.get(val, val)}")

    def _set_state(self, key: str, val, immediate: bool = False, from_slider: bool = False) -> None:
        if self.state.get(key) == val:
            return
        self.state[key] = val
        if key == "font_face":
            self.ui_font = str(val)
            self.apply_theme_styles()
        if not from_slider:
            new_dn = resolve_day_night(self.state)
            if new_dn != self.dn:
                self.dn = new_dn
                self.apply_theme_styles()
            elif key == "appearance_mode":
                self._update_status_pill()
            if key == "appearance_mode":
                try:
                    save_state(self.state)
                except Exception:
                    pass
                notify_bar_theme_sync(self.dn, str(self.state.get("appearance_mode", "night")))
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
        self.foot_lbl.setText(summary if ok else "配置已写入（若未生效请点右上角刷新）")

    def _force_deploy(self) -> None:
        self.foot_lbl.setText("正在手动重新部署小狼毫...")
        self._deploy_timer.start(10)

    def _poll_system_theme(self) -> None:
        self._refresh_mcp_banner()
        if self.state.get("appearance_mode", "night") != "follow":
            return
        sys_dn = read_windows_system_theme()
        if sys_dn != self.dn:
            self.dn = sys_dn
            self.apply_theme_styles()
            notify_bar_theme_sync(self.dn, "follow")
            self._deploy_timer.start(100)

    def _update_status_pill(self) -> None:
        dn_txt = "素" if self.dn == "day" else "玄"
        mode_txt = "跟随" if self.state["appearance_mode"] == "follow" else "独立"
        self.status_pill.setText(f"{mode_txt} · {dn_txt}")

    def _refresh_segment_group(self, state_key: str) -> None:
        btns = self._seg_groups.get(state_key)
        if not btns:
            return
        p = PALETTES[self.dn]
        f = self.ui_font
        active = self.state.get(state_key)
        pad_x = 4 if len(btns) >= 5 else (6 if len(btns) == 4 else 10)
        css_on = (
            f"QPushButton {{ background: {p['surface']}; color: {p['gold']}; border: 1px solid {p['line_active']}; "
            f"border-radius: 6px; padding: 0 {pad_x}px; font-family: '{f}'; font-size: 12px; font-weight: 500; }}"
        )
        css_off = (
            f"QPushButton {{ background: {p['surface_alt']}; color: {p['ink_soft']}; border: 1px solid {p['line_soft']}; "
            f"border-radius: 6px; padding: 0 {pad_x}px; font-family: '{f}'; font-size: 12px; }}"
            f"QPushButton:hover {{ border-color: {p['line_active']}; color: {p['ink']}; }}"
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
        asset = ASSETS_DIR / f"hub_bg_{self.dn}.png"
        if asset.is_file():
            raw = QPixmap(str(asset))
            if not raw.isNull():
                raw.setDevicePixelRatio(2.0)
                self._bg_cache_key = key
                self._bg_cache_pix = raw
                return raw
        pix = QPixmap(int(round(self.width() * dpr)), int(round(self.height() * dpr)))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 10.0, 10.0)
        p.fillPath(path, QColor(PALETTES[self.dn]["paper"]))
        bd = QColor(PALETTES[self.dn]["gold"])
        bd.setAlpha(145)
        p.setPen(QPen(bd, 1.0))
        p.drawPath(path)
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
            f"color: {p['ink_soft']}; background: transparent; border: 1px solid {p['line_soft']}; "
            f"border-radius: 9px; padding: 0 8px; font-family: '{f}'; font-size: 10px;"
        )

        self.pin_btn.set_colors(p, active=bool(self.state.get("always_on_top", False)))
        self.deploy_btn.set_colors(p)
        self.close_btn.set_colors(p)
        if hasattr(self, "mcp_banner"):
            self.mcp_banner.apply_style(p, self.dn, f)
            self._refresh_mcp_banner()

        self.scroll.setStyleSheet(
            f"QScrollArea {{ background: transparent; }}"
            f"QWidget#scrollBody {{ background: transparent; }}"
            f"QScrollBar:vertical {{ background: transparent; width: 4px; margin: 2px 0; }}"
            f"QScrollBar::handle:vertical {{ background: {p['scroll']}; border-radius: 2px; min-height: 28px; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}"
            f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}"
        )

        sec_css = (
            f"color: {p['gold']}; background: transparent; border: none; border-left: 2px solid {p['gold']}; "
            f"padding: 0 0 0 7px; font-family: '{f}'; font-size: 12px; font-weight: 500;"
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

        for sl in self._sliders:
            sl.apply_style(p, self.dn)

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


def main() -> None:
    if "--sync-theme" in sys.argv:
        st = load_state()
        build_rime_configs(st)
        run_weasel_deploy_sync()
        sys.exit(0)

    if "--self-test" not in sys.argv:
        _install_crash_guard("rime_hub")
        mutex_name = "Global\\RimeXuanjinHubMutex_v1"
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        _k32.CreateMutexW.restype = wintypes.HANDLE
        _mutex = _k32.CreateMutexW(None, False, mutex_name)
        _err = ctypes.get_last_error()
        if (not _mutex) or _err in (5, 183):
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                cmd = b"toggle" if "--toggle" in sys.argv else b"show"
                s.sendto(cmd, ("127.0.0.1", HUB_UDP_PORT))
                s.close()
            except Exception:
                pass
            sys.exit(0)

    app = QApplication(sys.argv)
    win = RimeHubWindow()
    geo = app.primaryScreen().availableGeometry()
    win.move(geo.center().x() - win.width() // 2, geo.center().y() - win.height() // 2)
    win.show()

    if "--self-test" in sys.argv:
        def _run_test():
            win.dn = "day"
            win.apply_theme_styles()
            win.grab().save(str(RIME_DIR / "_verify_day.png"))
            win.dn = "night"
            win.apply_theme_styles()
            win.grab().save(str(RIME_DIR / "_verify_night.png"))
            save_state(win.state)
            build_rime_configs(win.state)
            app.quit()

        QTimer.singleShot(250, _run_test)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
