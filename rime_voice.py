"""素玄语音识别引擎 — 独立零依赖（原生 WinMM 16kHz 录音 + 主流云端 ASR 预设 + 自动语音/长文本识别 + Unicode 直出上屏）.

特性：
- 零第三方音频库依赖：直接使用 Windows 原生 winmm.dll (waveIn) 录制 16kHz 16bit 单声道 PCM，空闲 0 内存占用。
- 预留主流语音 API 预设：MOSS 模思语音 / 硅基流动 SenseVoice / Groq Whisper / OpenAI / 阿里云通义 / 自定义 OpenAI 兼容端口。
- 双识别模式：
  1. auto（自动语音识别）：实时能量 VAD 监测，开口后停顿 1.2s 自动截断识别并上屏，自动结束。
  2. long（长文本识别）：持续长录音，每逢自然停顿（>= 1.6s）或单段满 26s 自动切片异步识别并流式上屏，手动点停收尾最后一段。
- 安全开源设计：API Key 仅保存在本地 voice_secrets.json（不进入代码与开源仓库）。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import io
import json
import math
import os
import queue
import re
import struct
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent
SECRETS_PATH = BASE_DIR / "voice_secrets.json"

# ── 主流语音识别 API 预设（均采用标准 OpenAI /v1/audio/transcriptions multipart 协议） ──
ASR_PRESETS: List[Dict[str, str]] = [
    {
        "id": "moss",
        "label": "MOSS 模思语音",
        "base_url": "https://api.mosi.cn/v1/audio/transcriptions",
        "model": "moss-transcribe-diarize-pro",
    },
    {
        "id": "siliconflow",
        "label": "硅基流动 SenseVoice（免费）",
        "base_url": "https://api.siliconflow.cn/v1/audio/transcriptions",
        "model": "FunAudioLLM/SenseVoiceSmall",
        "key_group": "siliconflow",
    },
    {
        "id": "siliconflow_tele",
        "label": "硅基流动 TeleSpeech（免费抗噪）",
        "base_url": "https://api.siliconflow.cn/v1/audio/transcriptions",
        "model": "TeleAI/TeleSpeechASR",
        "key_group": "siliconflow",
    },
    {
        "id": "groq",
        "label": "Groq Whisper",
        "base_url": "https://api.groq.com/openai/v1/audio/transcriptions",
        "model": "whisper-large-v3-turbo",
    },
    {
        "id": "openai",
        "label": "OpenAI Whisper",
        "base_url": "https://api.openai.com/v1/audio/transcriptions",
        "model": "gpt-4o-mini-transcribe",
    },
    {
        "id": "dashscope",
        "label": "阿里云通义 ASR",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/audio/transcriptions",
        "model": "qwen3-asr-flash",
    },
    {
        "id": "custom",
        "label": "自定义兼容端口",
        "base_url": "",
        "model": "whisper-1",
    },
]

ASR_PRESET_MAP: Dict[str, Dict[str, str]] = {p["id"]: p for p in ASR_PRESETS}

PROXY_MODES: List[Tuple[str, str]] = [
    ("auto", "智能分流（国内直连）"),
    ("direct", "强制直连（忽略代理）"),
    ("system", "跟随系统代理"),
]
_VALID_PROXY_MODES = {m[0] for m in PROXY_MODES}


def load_voice_secrets() -> Dict[str, Any]:
    default: Dict[str, Any] = {
        "provider": "moss",
        "keys": {},
        "key_presets": {},
        "active_key_preset": {},
        "custom_url": "",
        "custom_model": "whisper-1",
        "proxy_mode": "auto",
        "vad_threshold": 0.012,
        "silence_cut_sec": 1.2,
        "hotwords": "",
        "auto_punct": True,
        "input_device_name": "",
    }
    try:
        if SECRETS_PATH.exists():
            d = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                default.update(d)
                if not isinstance(default.get("keys"), dict):
                    default["keys"] = {}
                if not isinstance(default.get("key_presets"), dict):
                    default["key_presets"] = {}
                if not isinstance(default.get("active_key_preset"), dict):
                    default["active_key_preset"] = {}
                # 兼容旧字段迁移
                if "silence_cut_sec" not in d and "long_silence_sec" in d:
                    default["silence_cut_sec"] = float(d["long_silence_sec"])
    except Exception:
        pass
    return default


def get_provider_key_group(provider: str) -> str:
    """获取厂商对应的密钥分组 ID（同平台多模型共享同一组 API Key，避免重复填写）。"""
    pid = (provider or "moss").strip().lower()
    preset = ASR_PRESET_MAP.get(pid)
    if preset and preset.get("key_group"):
        return str(preset["key_group"]).strip().lower()
    return pid


def get_provider_key_presets(sec: Dict[str, Any], provider: str) -> Tuple[List[Dict[str, str]], str]:
    """获取指定厂商的 API Key 预设列表与当前激活预设 ID（自动兼容迁移旧版单 Key 配置）。"""
    gid = get_provider_key_group(provider)
    raw_list = (sec.get("key_presets") or {}).get(gid)
    presets: List[Dict[str, str]] = []
    if isinstance(raw_list, list):
        for idx, item in enumerate(raw_list):
            if isinstance(item, dict):
                item_id = str(item.get("id") or f"{gid}_{idx + 1}").strip()
                item_name = str(item.get("name") or f"预设{idx + 1:02d}").strip()
                item_key = str(item.get("key") or "").strip()
                presets.append({"id": item_id, "name": item_name, "key": item_key})
    if not presets:
        legacy_key = str((sec.get("keys") or {}).get(gid) or "").strip()
        default_name = f"{gid.upper()}01" if gid != "custom" else "默认密钥"
        presets.append({"id": f"{gid}_1", "name": default_name, "key": legacy_key})
    active_id = str((sec.get("active_key_preset") or {}).get(gid) or "").strip()
    if not any(p["id"] == active_id for p in presets):
        active_id = presets[0]["id"]
    return presets, active_id


def save_voice_secrets(data: Dict[str, Any]) -> None:
    try:
        tmp = SECRETS_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(SECRETS_PATH)
    except Exception:
        pass


def resolve_asr_config(provider: Optional[str] = None) -> Dict[str, str]:
    sec = load_voice_secrets()
    pid = (provider or sec.get("provider") or "moss").strip().lower()
    if pid not in ASR_PRESET_MAP:
        pid = "moss"
    preset = ASR_PRESET_MAP[pid]
    if pid == "custom":
        base_url = str(sec.get("custom_url") or "").strip()
        model = str(sec.get("custom_model") or "whisper-1").strip()
    else:
        base_url = preset["base_url"]
        model = preset["model"]
    gid = get_provider_key_group(pid)
    presets, active_id = get_provider_key_presets(sec, pid)
    active_item = next((p for p in presets if p["id"] == active_id), presets[0])
    api_key = str(active_item.get("key") or (sec.get("keys") or {}).get(gid) or "").strip()
    hotwords = str(sec.get("hotwords") or "").strip()
    auto_punct = bool(sec.get("auto_punct", True))
    prompt_parts: List[str] = []
    if auto_punct:
        prompt_parts.append("请使用规范简体中文标点符号（逗号、句号、问号、感叹号），短句和短语也请自然断句并补全标点。")
    if hotwords:
        prompt_parts.append(f"常见专有名词与热词：{hotwords}。")
    proxy_mode = str(sec.get("proxy_mode") or "auto").strip().lower()
    if proxy_mode not in _VALID_PROXY_MODES:
        proxy_mode = "auto"
    return {
        "provider": pid,
        "label": preset["label"],
        "preset_name": active_item.get("name", ""),
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
        "proxy_mode": proxy_mode,
        "prompt": " ".join(prompt_parts).strip(),
    }


# ── Win32 Unicode 文本直接注入（不占用剪贴板，支持任意中英文与标点） ────────────
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
_INPUT_KEYBOARD = 1
_KEYEVENTF_UNICODE = 0x0004
_KEYEVENTF_KEYUP = 0x0002
_WM_CHAR = 0x0102
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_ELEVATION_CLASS = 20
_ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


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


class _TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]


_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_user32.GetAsyncKeyState.restype = ctypes.c_short
_user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GUITHREADINFO)]
_user32.GetGUIThreadInfo.restype = wintypes.BOOL
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PostMessageW.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.GetCurrentProcess.argtypes = []
_kernel32.GetCurrentProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_advapi32.OpenProcessToken.restype = wintypes.BOOL
_advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
_advapi32.GetTokenInformation.restype = wintypes.BOOL


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_U(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_U)]


def _copy_to_clipboard_win32(text: str) -> bool:
    """纯 Win32 写入剪贴板（零第三方依赖），用于管理员权限窗口拦截 SendInput 时的自动兜底。"""
    if not text:
        return False
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    k32 = ctypes.windll.kernel32
    u32 = ctypes.windll.user32
    k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k32.GlobalAlloc.restype = wintypes.HGLOBAL
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalLock.restype = wintypes.LPVOID
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalUnlock.restype = wintypes.BOOL
    k32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    k32.GlobalFree.restype = wintypes.HGLOBAL
    u32.OpenClipboard.argtypes = [wintypes.HWND]
    u32.OpenClipboard.restype = wintypes.BOOL
    u32.EmptyClipboard.argtypes = []
    u32.EmptyClipboard.restype = wintypes.BOOL
    u32.CloseClipboard.argtypes = []
    u32.CloseClipboard.restype = wintypes.BOOL
    u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    u32.SetClipboardData.restype = wintypes.HANDLE
    data = (text + "\x00").encode("utf-16-le")
    if not u32.OpenClipboard(None):
        return False
    try:
        u32.EmptyClipboard()
        hmem = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            return False
        ptr = k32.GlobalLock(hmem)
        if not ptr:
            k32.GlobalFree(hmem)
            return False
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            k32.GlobalUnlock(hmem)
        if not u32.SetClipboardData(CF_UNICODETEXT, hmem):
            k32.GlobalFree(hmem)
            return False
        return True
    except Exception:
        return False
    finally:
        u32.CloseClipboard()


_user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
_user32.SendInput.restype = wintypes.UINT


def is_current_process_elevated() -> bool:
    """检查当前进程是否以管理员权限运行."""
    tok = wintypes.HANDLE()
    if not _advapi32.OpenProcessToken(_kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(tok)):
        return False
    try:
        elev = _TOKEN_ELEVATION()
        ret_len = wintypes.DWORD(0)
        if _advapi32.GetTokenInformation(tok, _TOKEN_ELEVATION_CLASS, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(ret_len)):
            return bool(elev.TokenIsElevated)
        return False
    finally:
        _kernel32.CloseHandle(tok)


def _query_process_elevation_and_name(pid: int) -> Tuple[Optional[bool], str]:
    """返回 (是否管理员权限或None未知, 进程可执行文件名)."""
    if not pid:
        return None, ""
    ctypes.set_last_error(0)
    hproc = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not hproc:
        err = ctypes.get_last_error()
        # 自身非管理员且目标连 LIMITED_INFORMATION 都拒绝访问时，视作权限受限
        return (True if err == 5 and not is_current_process_elevated() else None), ""
    try:
        proc_name = ""
        buf = ctypes.create_unicode_buffer(512)
        sz = wintypes.DWORD(512)
        if _kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(sz)):
            proc_name = os.path.basename(buf.value)
        elevated: Optional[bool] = None
        tok = wintypes.HANDLE()
        ctypes.set_last_error(0)
        if _advapi32.OpenProcessToken(hproc, _TOKEN_QUERY, ctypes.byref(tok)):
            try:
                elev = _TOKEN_ELEVATION()
                ret_len = wintypes.DWORD(0)
                if _advapi32.GetTokenInformation(tok, _TOKEN_ELEVATION_CLASS, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(ret_len)):
                    elevated = bool(elev.TokenIsElevated)
            finally:
                _kernel32.CloseHandle(tok)
        else:
            tok_err = ctypes.get_last_error()
            # Windows 11 下 OpenProcess(LIMITED) 常能成功拿到进程名，但 OpenProcessToken 对管理员进程会返回 ERROR_ACCESS_DENIED (5)
            if tok_err == 5 and not is_current_process_elevated():
                elevated = True
        return elevated, proc_name
    finally:
        _kernel32.CloseHandle(hproc)


def _get_window_class(hwnd: int) -> str:
    if not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    n = int(_user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256))
    return buf.value[:n] if n > 0 else ""


def _get_focus_hwnd_for_window(hwnd: int) -> Tuple[int, str]:
    if not hwnd:
        return 0, ""
    tid = int(_user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), None))
    if tid:
        gti = _GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(_GUITHREADINFO)
        if _user32.GetGUIThreadInfo(tid, ctypes.byref(gti)) and gti.hwndFocus:
            fhwnd = int(gti.hwndFocus)
            return fhwnd, _get_window_class(fhwnd)
    return int(hwnd), _get_window_class(hwnd)


def _get_pressed_modifiers() -> List[str]:
    checks = ((0x11, "Ctrl"), (0x12, "Alt"), (0x10, "Shift"), (0x5B, "LWin"), (0x5C, "RWin"))
    down: List[str] = []
    for vk, label in checks:
        if int(_user32.GetAsyncKeyState(vk)) & 0x8000:
            down.append(label)
    return down


def _get_window_title(hwnd: int) -> str:
    if not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(128)
    n = int(_user32.GetWindowTextW(wintypes.HWND(hwnd), buf, 128))
    return buf.value[:n].strip() if n > 0 else ""


def _get_foreground_target_info() -> Dict[str, Any]:
    fg = int(_user32.GetForegroundWindow() or 0)
    pid_val = wintypes.DWORD(0)
    if fg:
        _user32.GetWindowThreadProcessId(wintypes.HWND(fg), ctypes.byref(pid_val))
    pid = int(pid_val.value)
    self_elev = is_current_process_elevated()
    tgt_elev, proc_name = _query_process_elevation_and_name(pid)
    focus_hwnd, focus_cls = _get_focus_hwnd_for_window(fg)
    title = _get_window_title(fg)
    pname = proc_name or "未知程序"
    if pname.lower() in ("pythonw.exe", "python.exe", "electron.exe") and title:
        display_name = f"{title[:28]}（{pname}）"
    else:
        display_name = pname
    return {
        "hwnd": fg,
        "focus_hwnd": focus_hwnd,
        "pid": pid,
        "proc_name": pname,
        "display_name": display_name,
        "window_title": title[:40],
        "class_name": focus_cls or _get_window_class(fg) or "未知窗口",
        "self_elevated": self_elev,
        "target_elevated": tgt_elev,
        "mods_down": _get_pressed_modifiers(),
    }


def _is_standard_wm_char_class(class_name: str) -> bool:
    cls = (class_name or "").strip().lower()
    if not cls:
        return False
    return cls in ("edit", "scintilla", "richedit", "richedit20w", "richedit20a", "richedit50w") or cls.startswith("richedit")


def _try_wm_char_fallback(focus_hwnd: int, text: str) -> bool:
    """零剪贴板兜底：仅对标准 Win32 编辑框直投 UTF-16 WM_CHAR 消息."""
    if not focus_hwnd or not text:
        return False
    raw_u16 = text.encode("utf-16-le")
    units = struct.unpack(f"<{len(raw_u16) // 2}H", raw_u16)
    posted = 0
    for u in units:
        if u == 0x000D:
            continue
        ch = 0x000D if u == 0x000A else u
        ctypes.set_last_error(0)
        if _user32.PostMessageW(wintypes.HWND(focus_hwnd), _WM_CHAR, ch, 1):
            posted += 1
        else:
            return False
    return posted > 0


def _log_commit_diag(reason: str, info: Dict[str, Any], char_len: int, expected: int, sent: int, last_err: int, extra: str = "") -> None:
    """向 voice_error.log 写入分类上屏排查日志（绝不记录用户语音原文，仅记录元数据）."""
    proc = str(info.get("proc_name") or "未知程序")
    cls = str(info.get("class_name") or "未知窗口")
    se = info.get("self_elevated")
    te = info.get("target_elevated")
    mods = ",".join(info.get("mods_down") or []) or "none"
    tail = f" note={extra}" if extra else ""
    _log_voice_error(
        f"commit_diag reason={reason} proc={proc} class={cls} self_elev={se} target_elev={te} "
        f"chars={char_len} expected={expected} sent={sent} last_err={last_err} mods={mods}{tail}"
    )


def _build_unicode_event_groups(text: str) -> List[List[_INPUT]]:
    """按字符（含 UTF-16 代理对）拆分 KEYEVENTF_UNICODE 按下/抬起事件组，便于分小批稳定注入."""
    raw_u16 = text.encode("utf-16-le")
    units = struct.unpack(f"<{len(raw_u16) // 2}H", raw_u16)
    groups: List[List[_INPUT]] = []
    i = 0
    while i < len(units):
        u = units[i]
        if u == 0x000D:
            i += 1
            continue
        if u == 0x000A:
            groups.append([
                _INPUT(type=_INPUT_KEYBOARD, u=_INPUT_U(ki=_KEYBDINPUT(wVk=0x0D, wScan=0, dwFlags=0, time=0, dwExtraInfo=0))),
                _INPUT(type=_INPUT_KEYBOARD, u=_INPUT_U(ki=_KEYBDINPUT(wVk=0x0D, wScan=0, dwFlags=_KEYEVENTF_KEYUP, time=0, dwExtraInfo=0))),
            ])
            i += 1
            continue
        if 0xD800 <= u <= 0xDBFF and i + 1 < len(units) and 0xDC00 <= units[i + 1] <= 0xDFFF:
            u2 = units[i + 1]
            groups.append([
                _INPUT(type=_INPUT_KEYBOARD, u=_INPUT_U(ki=_KEYBDINPUT(wVk=0, wScan=u, dwFlags=_KEYEVENTF_UNICODE, time=0, dwExtraInfo=0))),
                _INPUT(type=_INPUT_KEYBOARD, u=_INPUT_U(ki=_KEYBDINPUT(wVk=0, wScan=u, dwFlags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP, time=0, dwExtraInfo=0))),
                _INPUT(type=_INPUT_KEYBOARD, u=_INPUT_U(ki=_KEYBDINPUT(wVk=0, wScan=u2, dwFlags=_KEYEVENTF_UNICODE, time=0, dwExtraInfo=0))),
                _INPUT(type=_INPUT_KEYBOARD, u=_INPUT_U(ki=_KEYBDINPUT(wVk=0, wScan=u2, dwFlags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP, time=0, dwExtraInfo=0))),
            ])
            i += 2
            continue
        groups.append([
            _INPUT(type=_INPUT_KEYBOARD, u=_INPUT_U(ki=_KEYBDINPUT(wVk=0, wScan=u, dwFlags=_KEYEVENTF_UNICODE, time=0, dwExtraInfo=0))),
            _INPUT(type=_INPUT_KEYBOARD, u=_INPUT_U(ki=_KEYBDINPUT(wVk=0, wScan=u, dwFlags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP, time=0, dwExtraInfo=0))),
        ])
        i += 1
    return groups


def type_unicode_text(text: str, return_detail: bool = False):
    """零剪贴板高兼容文字上屏：小批次微间隔直打 + 修饰键等待 + 标准控件 WM_CHAR 兜底 + 分类诊断日志.

    绝不修改或覆盖系统剪贴板（保护用户已复制的图片/富文本/文件）。
    """
    def _ret(ok: bool, reason: str, message: str, info: Dict[str, Any], expected: int = 0, sent: int = 0, last_err: int = 0, can_elevate: bool = False):
        detail = {
            "ok": ok,
            "reason": reason,
            "message": message,
            "proc_name": str(info.get("display_name") or info.get("proc_name") or "未知程序"),
            "raw_proc_name": str(info.get("proc_name") or "未知程序"),
            "class_name": str(info.get("class_name") or "未知窗口"),
            "expected": expected,
            "sent": sent,
            "last_error": last_err,
            "can_elevate": bool(can_elevate),
            "self_elevated": bool(info.get("self_elevated")),
            "target_elevated": info.get("target_elevated"),
        }
        return detail if return_detail else ok

    if not text:
        return _ret(True, "empty", "", {})

    info = _get_foreground_target_info()
    char_len = len(text)
    if not info.get("hwnd"):
        _log_commit_diag("no_focus_window", info, char_len, 0, 0, 0)
        return _ret(False, "no_focus_window", "未检测到输入焦点窗口（未改动剪贴板）", info)

    if info.get("target_elevated") is True and not info.get("self_elevated"):
        disp = str(info.get("display_name") or info.get("proc_name") or "未知程序")
        _log_commit_diag("uipi_blocked", info, char_len, 0, 0, 5, extra=f"target_elevated_before_send title={info.get('window_title') or ''}")
        return _ret(
            False,
            "uipi_blocked",
            f"「{disp}」权限较高，系统拦截了模拟输入（未改动剪贴板）",
            info,
            last_err=5,
            can_elevate=True,
        )

    wait_rounds = 0
    while info.get("mods_down") and wait_rounds < 8:
        time.sleep(0.02)
        info["mods_down"] = _get_pressed_modifiers()
        wait_rounds += 1
    if info.get("mods_down"):
        _log_commit_diag("modifier_held", info, char_len, 0, 0, 0, extra="sent_anyway_after_wait")

    groups = _build_unicode_event_groups(text)
    if not groups:
        return _ret(True, "empty", "", info)

    expected_total = sum(len(g) for g in groups)
    sent_total = 0
    last_err = 0
    batch_chars = 6
    for i in range(0, len(groups), batch_chars):
        batch: List[_INPUT] = []
        for g in groups[i : i + batch_chars]:
            batch.extend(g)
        arr = (_INPUT * len(batch))(*batch)
        ctypes.set_last_error(0)
        sent = int(_user32.SendInput(len(batch), arr, ctypes.sizeof(_INPUT)))
        if sent < len(batch):
            err_now = ctypes.get_last_error()
            if err_now:
                last_err = err_now
        sent_total += sent
        if i + batch_chars < len(groups):
            time.sleep(0.0015)

    if sent_total == expected_total:
        return _ret(True, "ok", "", info, expected=expected_total, sent=sent_total, last_err=0)

    if sent_total == 0:
        if _is_standard_wm_char_class(str(info.get("class_name") or "")) and info.get("target_elevated") is not True:
            if _try_wm_char_fallback(int(info.get("focus_hwnd") or 0), text):
                _log_commit_diag("wm_char_fallback_ok", info, char_len, expected_total, 0, last_err)
                return _ret(True, "wm_char_fallback_ok", "", info, expected=expected_total, sent=0, last_err=last_err)
        if last_err == 5 and not info.get("self_elevated"):
            _log_commit_diag("uipi_blocked", info, char_len, expected_total, 0, last_err)
            return _ret(
                False,
                "uipi_blocked",
                f"「{info['proc_name']}」权限较高，系统拦截了模拟输入（未改动剪贴板）",
                info,
                expected=expected_total,
                sent=0,
                last_err=last_err,
                can_elevate=True,
            )
        if info.get("self_elevated"):
            _log_commit_diag("kernel_or_secure_blocked", info, char_len, expected_total, 0, last_err)
            return _ret(
                False,
                "kernel_or_secure_blocked",
                f"「{info['proc_name']}」拒绝模拟输入（可能为系统安全界面或反作弊保护）",
                info,
                expected=expected_total,
                sent=0,
                last_err=last_err,
                can_elevate=False,
            )
        _log_commit_diag("sendinput_blocked", info, char_len, expected_total, 0, last_err)
        return _ret(
            False,
            "sendinput_blocked",
            f"「{info['proc_name']}」未接收模拟输入，已记入诊断日志（未改动剪贴板）",
            info,
            expected=expected_total,
            sent=0,
            last_err=last_err,
            can_elevate=False,
        )

    _log_commit_diag("partial_drop", info, char_len, expected_total, sent_total, last_err)
    return _ret(
        False,
        "partial_drop",
        f"「{info['proc_name']}」文字上屏不完整（{sent_total}/{expected_total}），已记入日志",
        info,
        expected=expected_total,
        sent=sent_total,
        last_err=last_err,
        can_elevate=False,
    )


def _log_voice_error(msg: str) -> None:
    """记录语音识别异常到本地日志（不随开源仓库上传），便于排查上游报错。"""
    try:
        log_path = BASE_DIR / "voice_error.log"
        if log_path.exists() and log_path.stat().st_size > 200_000:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
            log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with log_path.open("a", encoding="utf-8") as fp:
            fp.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def _classify_asr_http_error(code: int, detail: str, label: str) -> Tuple[str, bool]:
    """将常见上游 ASR HTTP 报错翻译为人话提示，并返回是否值得自动重试。"""
    low = (detail or "").lower()
    if code == 402 or any(k in low for k in ("insufficient", "quota", "balance", "credit", "billing", "arrearage", "余额", "欠费", "额度")):
        return f"{label} 额度或余额不足，请充值或切换语音接口", False
    if code == 401:
        return f"{label} API Key 无效或已过期，请在设置中核对", False
    if code == 403:
        return f"{label} 账号无权限或被限制访问（HTTP 403）", False
    if code == 429:
        return f"{label} 请求过快触发限流，请稍后再试", True
    if code in (400, 404, 422):
        if any(k in low for k in ("too short", "empty", "duration", "audio", "过短", "无声")):
            return "录音过短或未检测到有效人声", False
        return f"{label} 模型名或接口地址配置有误（HTTP {code}）", False
    if code in (500, 502, 503, 504):
        return f"{label} 云端服务临时繁忙（HTTP {code}）", True
    return f"{label} 上游接口报错（HTTP {code}）", False


def _classify_asr_network_error(exc: Exception, label: str) -> Tuple[str, bool]:
    low = str(exc).lower()
    if isinstance(exc, TimeoutError) or "timed out" in low or "timeout" in low:
        return f"{label} 网络请求超时，请检查网络或代理", True
    if "ssl" in low or "certificate" in low or "eof occurred" in low:
        return f"{label} 安全连接失败，请检查网络或代理设置", True
    if any(k in low for k in ("refused", "getaddrinfo", "name or service", "unreachable", "reset")):
        return f"无法连接 {label}，请检查网络或代理", True
    return f"{label} 请求异常：{str(exc)[:50]}", False


# ── 标准 OpenAI /v1/audio/transcriptions Multipart 上传 ──────────────────────
def pcm_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _build_multipart(fields: Dict[str, str], file_field: str, filename: str, mime: str, file_bytes: bytes) -> Tuple[bytes, str]:
    boundary = f"----XuanjinASR{uuid.uuid4().hex}"
    parts: List[bytes] = []
    for k, v in fields.items():
        if v is None or v == "":
            continue
        parts.append(f"--{boundary}\r\n".encode("utf-8"))
        parts.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode("utf-8"))
        parts.append(f"{v}\r\n".encode("utf-8"))
    parts.append(f"--{boundary}\r\n".encode("utf-8"))
    parts.append(f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'.encode("utf-8"))
    parts.append(f"Content-Type: {mime}\r\n\r\n".encode("utf-8"))
    parts.append(file_bytes)
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _is_rotatable_key_error(code: int, detail: str) -> bool:
    """判断是否属于当前账号/Key 级别的失败（额度耗尽、密钥失效、限流、无权限），适合自动轮切下一个预设 Key。"""
    low = (detail or "").lower()
    if code in (401, 402, 403, 429):
        return True
    if any(k in low for k in ("insufficient", "quota", "balance", "credit", "billing", "arrearage", "余额", "欠费", "额度")):
        return True
    return False


def _short_rotate_reason(code: int, detail: str) -> str:
    low = (detail or "").lower()
    if code == 402 or any(k in low for k in ("insufficient", "quota", "balance", "credit", "billing", "arrearage", "余额", "欠费", "额度")):
        return "额度不足"
    if code == 401:
        return "密钥无效"
    if code == 403:
        return "账号受限"
    if code == 429:
        return "触发限流"
    return f"异常(HTTP {code})"


_ASR_TAG_RE = re.compile(r"<\|[^|<>]{1,32}\|>")
_ASR_EMPTY_PUNCT_RE = re.compile(r"^[\s.,!?;:，。！？；：、…—\-~·'\"`]+$")


def _clean_asr_text(text: str) -> str:
    """清洗上游 ASR 透传的控制标签（如 SenseVoice 的 <|zh|><|NEUTRAL|><|Speech|>）与静音孤立标点。"""
    cleaned = _ASR_TAG_RE.sub("", str(text or ""))
    cleaned = re.sub(r"[\r\n\t]+", " ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    if not cleaned or _ASR_EMPTY_PUNCT_RE.match(cleaned):
        return ""
    return cleaned


_DOMESTIC_ASR_GROUPS = {"moss", "siliconflow", "dashscope"}
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_NET_FAIL_LOCK = threading.Lock()
_NET_FAIL_STREAK: Dict[str, int] = {}
_NET_FAIL_HINT_THRESHOLD = 2


def _record_net_result(provider_group: str, net_failed: bool) -> int:
    """记录指定厂商分组的连续网络异常次数（成功即清零），返回最新连续失败次数。"""
    gid = str(provider_group or "default").strip().lower()
    with _NET_FAIL_LOCK:
        if not net_failed:
            _NET_FAIL_STREAK[gid] = 0
            return 0
        cnt = _NET_FAIL_STREAK.get(gid, 0) + 1
        _NET_FAIL_STREAK[gid] = cnt
        return cnt


def should_use_direct_connection(provider: str, proxy_mode: Optional[str] = None) -> bool:
    """根据用户选择的网络代理策略与当前厂商，判断是否绕过系统代理直连。"""
    mode = str(proxy_mode or "auto").strip().lower()
    if mode == "direct":
        return True
    if mode == "system":
        return False
    return get_provider_key_group(provider) in _DOMESTIC_ASR_GROUPS


def _post_transcribe_once(
    base_url: str,
    body: bytes,
    content_type: str,
    api_key: str,
    provider: str,
    label: str,
    timeout: float,
    proxy_mode: str = "auto",
) -> Tuple[bool, str, bool, str]:
    """执行单 Key 的识别请求（含临时网络/5xx 1次自动重试；支持智能分流/强制直连/跟随系统代理）。
    返回: (ok, text_or_friendly_err, rotatable_key_err, short_reason)
    """
    headers = {
        "Content-Type": content_type,
        "Accept": "application/json",
        "User-Agent": "WeaselControlHub-ASR/1.0",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    gid = get_provider_key_group(provider)
    use_direct = should_use_direct_connection(provider, proxy_mode)
    last_err = ""
    last_rotatable = False
    last_short = ""
    for attempt in range(2):
        req = urllib.request.Request(base_url, data=body, headers=headers, method="POST")
        try:
            open_fn = _DIRECT_OPENER.open if use_direct else urllib.request.urlopen
            with open_fn(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            _record_net_result(gid, False)
            try:
                parsed = json.loads(raw)
                text = str(parsed.get("text") or parsed.get("transcript") or "").strip()
            except json.JSONDecodeError:
                text = raw.strip()
            return True, _clean_asr_text(text), False, ""
        except urllib.error.HTTPError as he:
            _record_net_result(gid, False)
            detail = ""
            try:
                detail = he.read().decode("utf-8", errors="replace")[:260]
            except Exception:
                detail = str(he)
            code = int(he.code)
            friendly, retryable = _classify_asr_http_error(code, detail, label)
            _log_voice_error(f"provider={provider} attempt={attempt + 1} HTTP {code}: {detail}")
            last_err = friendly
            last_rotatable = _is_rotatable_key_error(code, detail)
            last_short = _short_rotate_reason(code, detail)
            if retryable and attempt == 0:
                time.sleep(0.6)
                continue
            return False, friendly, last_rotatable, last_short
        except Exception as exc:
            friendly, retryable = _classify_asr_network_error(exc, label)
            _log_voice_error(f"provider={provider} attempt={attempt + 1} EXC: {exc}")
            last_err = friendly
            if retryable and attempt == 0:
                time.sleep(0.6)
                continue
            streak = _record_net_result(gid, True)
            if streak >= _NET_FAIL_HINT_THRESHOLD and not use_direct:
                friendly = f"{friendly}。已连续 {streak} 次连接异常，建议到语音设置将「网络代理」切换为「智能分流」或「强制直连」"
            return False, friendly, False, ""
    return False, last_err or "语音识别失败", last_rotatable, last_short


def transcribe_wav_bytes(
    wav_bytes: bytes,
    provider: Optional[str] = None,
    timeout: float = 35.0,
    allow_rotate: bool = True,
    on_rotate: Optional[Callable[[str], None]] = None,
) -> Tuple[bool, str]:
    cfg = resolve_asr_config(provider)
    pid = cfg["provider"]
    base_url = cfg["base_url"]
    model = cfg["model"]
    api_key = cfg["api_key"]
    if not base_url:
        return False, "未配置语音识别 API 地址"
    if not api_key and pid != "custom":
        return False, f"未配置 {cfg['label']} API Key"

    gid = get_provider_key_group(pid)
    if gid == "siliconflow":
        # 硅基流动音频转写端点仅接受 model + file，额外字段（prompt/language/response_format）可能被拒绝
        fields: Dict[str, str] = {"model": model}
    else:
        fields = {"model": model, "response_format": "json", "language": "zh"}
        if cfg.get("prompt"):
            fields["prompt"] = cfg["prompt"]
    body, content_type = _build_multipart(fields, "file", "speech.wav", "audio/wav", wav_bytes)

    sec = load_voice_secrets()
    presets, active_id = get_provider_key_presets(sec, pid)
    # 构造轮切顺序：当前激活预设优先，其余有 Key 的预设依次跟进
    ordered: List[Dict[str, str]] = []
    cur_idx = next((i for i, p in enumerate(presets) if p["id"] == active_id), 0)
    for offset in range(len(presets)):
        cand = presets[(cur_idx + offset) % len(presets)]
        if cand.get("key") or pid == "custom":
            ordered.append(cand)
    if not ordered:
        ordered = [{"id": active_id, "name": cfg.get("preset_name") or pid.upper(), "key": api_key}]

    proxy_mode = cfg.get("proxy_mode", "auto")
    first_item = ordered[0]
    ok, res_txt, rotatable, first_reason = _post_transcribe_once(
        base_url, body, content_type, first_item["key"], pid, cfg["label"], timeout, proxy_mode
    )
    if ok or (not allow_rotate) or (not rotatable) or len(ordered) <= 1:
        return ok, res_txt

    # 触发自动轮切：依次尝试剩余预设，首个成功即持久化为新默认预设并提示用户
    tried_names = [first_item["name"]]
    for cand in ordered[1:]:
        tried_names.append(cand["name"])
        ok2, res_txt2, _rot2, _rsn2 = _post_transcribe_once(
            base_url, body, content_type, cand["key"], pid, cfg["label"], timeout, proxy_mode
        )
        if ok2:
            try:
                latest_sec = load_voice_secrets()
                latest_sec.setdefault("active_key_preset", {})[gid] = cand["id"]
                latest_sec.setdefault("keys", {})[gid] = cand["key"]
                save_voice_secrets(latest_sec)
            except Exception:
                pass
            notice = f"{first_item['name']} {first_reason}，已自动轮切至 {cand['name']}"
            _log_voice_error(f"auto_rotate: {notice}")
            if on_rotate:
                try:
                    on_rotate(notice)
                except Exception:
                    pass
            return True, res_txt2

    all_names = "/".join(tried_names)
    return False, f"全部 {cfg['label']} 密钥预设均不可用（{all_names}），请充值或更换接口"


def test_asr_connection(provider: Optional[str] = None) -> Tuple[bool, str]:
    """用 0.6s 静音 WAV 测试当前选中预设的语音 API 连通性（不触发自动轮切，精确检验当前 Key）。"""
    wav = pcm_to_wav_bytes(b"\x00\x00" * 9600, sample_rate=16000)
    ok, msg = transcribe_wav_bytes(wav, provider=provider, timeout=18.0, allow_rotate=False)
    if ok:
        return True, "连接成功"
    return False, msg


# ── 原生 WinMM 16kHz 16-bit 单声道麦克风录音器（零依赖） ─────────────────────
_winmm = ctypes.WinDLL("winmm", use_last_error=True)
_WAVE_MAPPER = 0xFFFFFFFF
_WAVE_FORMAT_PCM = 1
_CALLBACK_NULL = 0x00000000
_WHDR_DONE = 0x00000001


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class _WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_char_p),
        ("dwBufferLength", wintypes.DWORD),
        ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", _ULONG_PTR),
        ("dwFlags", wintypes.DWORD),
        ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", _ULONG_PTR),
    ]


class _WAVEINCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.DWORD),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
    ]


_winmm.waveInGetNumDevs.argtypes = []
_winmm.waveInGetNumDevs.restype = wintypes.UINT
_winmm.waveInGetDevCapsW.argtypes = [wintypes.UINT, ctypes.POINTER(_WAVEINCAPSW), wintypes.UINT]
_winmm.waveInGetDevCapsW.restype = wintypes.UINT
_winmm.waveInOpen.argtypes = [
    ctypes.POINTER(wintypes.HANDLE),
    wintypes.UINT,
    ctypes.POINTER(_WAVEFORMATEX),
    _ULONG_PTR,
    _ULONG_PTR,
    wintypes.DWORD,
]
_winmm.waveInOpen.restype = wintypes.UINT
_winmm.waveInPrepareHeader.argtypes = [wintypes.HANDLE, ctypes.POINTER(_WAVEHDR), wintypes.UINT]
_winmm.waveInPrepareHeader.restype = wintypes.UINT
_winmm.waveInAddBuffer.argtypes = [wintypes.HANDLE, ctypes.POINTER(_WAVEHDR), wintypes.UINT]
_winmm.waveInAddBuffer.restype = wintypes.UINT
_winmm.waveInStart.argtypes = [wintypes.HANDLE]
_winmm.waveInStart.restype = wintypes.UINT
_winmm.waveInStop.argtypes = [wintypes.HANDLE]
_winmm.waveInStop.restype = wintypes.UINT
_winmm.waveInReset.argtypes = [wintypes.HANDLE]
_winmm.waveInReset.restype = wintypes.UINT
_winmm.waveInUnprepareHeader.argtypes = [wintypes.HANDLE, ctypes.POINTER(_WAVEHDR), wintypes.UINT]
_winmm.waveInUnprepareHeader.restype = wintypes.UINT
_winmm.waveInClose.argtypes = [wintypes.HANDLE]
_winmm.waveInClose.restype = wintypes.UINT


def _pcm_rms(chunk: bytes) -> float:
    """去除直流偏置（DC Offset）+ 一阶高通预加重滤除主机风扇/50Hz低频底噪后的真实人声能量（0..1）."""
    n = len(chunk) // 2
    if n <= 1:
        return 0.0
    samples = struct.unpack(f"<{n}h", chunk[: n * 2])
    mean = sum(samples) / float(n)
    acc = 0.0
    prev = samples[0] - mean
    for s in samples[1:]:
        cur = s - mean
        hp = cur - 0.94 * prev
        prev = cur
        acc += hp * hp
    return math.sqrt(acc / (n - 1)) / 32768.0


def list_audio_input_devices() -> List[Dict[str, Any]]:
    """枚举当前系统所有 WinMM 录音输入设备（零第三方依赖）."""
    devs: List[Dict[str, Any]] = []
    try:
        cnt = int(_winmm.waveInGetNumDevs())
        for idx in range(max(0, cnt)):
            caps = _WAVEINCAPSW()
            if _winmm.waveInGetDevCapsW(idx, ctypes.byref(caps), ctypes.sizeof(_WAVEINCAPSW)) == 0:
                name = str(caps.szPname or "").strip() or f"输入设备 {idx + 1}"
                devs.append({"id": idx, "name": name})
    except Exception:
        pass
    return devs


def resolve_input_device_id(preferred_name: str) -> Tuple[int, str, bool]:
    """根据设备名解析 WinMM 设备 ID；返回 (dev_id, 展示名, 是否发生了缺失回退)."""
    want = str(preferred_name or "").strip()
    if not want:
        return _WAVE_MAPPER, "跟随系统默认", False
    devs = list_audio_input_devices()
    for d in devs:
        if d["name"] == want:
            return int(d["id"]), d["name"], False
    return _WAVE_MAPPER, want, True


class MicLevelTester:
    """供中枢语音自定义弹窗使用的轻量实时试麦监听与底噪自动校准器（停止即完全释放麦克风）."""

    def __init__(self, on_rms: Callable[[float], None], device_name: str = "") -> None:
        self._on_rms = on_rms
        self._device_name = str(device_name or "").strip()
        self._stop_ev = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def set_device_name(self, device_name: str) -> None:
        self._device_name = str(device_name or "").strip()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, device_name: Optional[str] = None) -> bool:
        if device_name is not None:
            self._device_name = str(device_name).strip()
        if self.is_running:
            return True
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_ev.set()

    def _loop(self) -> None:
        sr = 16000
        chunk_bytes = 3200  # 100ms
        num_bufs = 4
        wfx = _WAVEFORMATEX(_WAVE_FORMAT_PCM, 1, sr, sr * 2, 2, 16, 0)
        hwi = wintypes.HANDLE()
        dev_id, _, _ = resolve_input_device_id(self._device_name)
        res = _winmm.waveInOpen(ctypes.byref(hwi), dev_id, ctypes.byref(wfx), 0, 0, _CALLBACK_NULL)
        if res != 0 and dev_id != _WAVE_MAPPER:
            res = _winmm.waveInOpen(ctypes.byref(hwi), _WAVE_MAPPER, ctypes.byref(wfx), 0, 0, _CALLBACK_NULL)
        if res != 0:
            return
        raw_bufs = [ctypes.create_string_buffer(chunk_bytes) for _ in range(num_bufs)]
        hdrs = [_WAVEHDR() for _ in range(num_bufs)]
        for i in range(num_bufs):
            hdrs[i].lpData = ctypes.cast(raw_bufs[i], ctypes.c_char_p)
            hdrs[i].dwBufferLength = chunk_bytes
            _winmm.waveInPrepareHeader(hwi, ctypes.byref(hdrs[i]), ctypes.sizeof(_WAVEHDR))
            _winmm.waveInAddBuffer(hwi, ctypes.byref(hdrs[i]), ctypes.sizeof(_WAVEHDR))
        _winmm.waveInStart(hwi)
        try:
            while not self._stop_ev.is_set():
                got = False
                for i in range(num_bufs):
                    if hdrs[i].dwFlags & _WHDR_DONE:
                        got = True
                        n = int(hdrs[i].dwBytesRecorded)
                        if n > 0:
                            rms = _pcm_rms(raw_bufs[i].raw[:n])
                            try:
                                self._on_rms(rms)
                            except Exception:
                                pass
                        hdrs[i].dwFlags &= ~_WHDR_DONE
                        hdrs[i].dwBytesRecorded = 0
                        _winmm.waveInAddBuffer(hwi, ctypes.byref(hdrs[i]), ctypes.sizeof(_WAVEHDR))
                if not got:
                    time.sleep(0.02)
        finally:
            try:
                _winmm.waveInStop(hwi)
                _winmm.waveInReset(hwi)
                for i in range(num_bufs):
                    _winmm.waveInUnprepareHeader(hwi, ctypes.byref(hdrs[i]), ctypes.sizeof(_WAVEHDR))
                _winmm.waveInClose(hwi)
            except Exception:
                pass


class StreamingASRAdapter:
    """WebSocket 实时流式语音识别扩展基类（预留接口，供后续接入阿里云通义/火山/讯飞流式逐字上屏）."""

    def connect(self, cfg: Dict[str, str], on_partial: Callable[[str], None], on_final: Callable[[str], None]) -> bool:
        raise NotImplementedError

    def send_pcm_chunk(self, pcm_16k_mono: bytes) -> None:
        raise NotImplementedError

    def finish(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


class VoiceDictationController:
    """支持「自由输入 (free)」与「点击输入 (click)」的后台非阻塞语音控制器（固定手动阈值 VAD + 实时声纹电平/阶段回调）."""

    def __init__(
        self,
        on_state_changed: Optional[Callable[[bool], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
        on_level: Optional[Callable[[float], None]] = None,
        on_phase: Optional[Callable[[str, str], None]] = None,
        on_commit_error: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self._on_state = on_state_changed
        self._on_status = on_status
        self._on_level = on_level
        self._on_phase = on_phase
        self._on_commit_error = on_commit_error
        self._lock = threading.Lock()
        self._stop_ev = threading.Event()
        self._active = False
        self._thread: Optional[threading.Thread] = None
        self._provider = "moss"
        self._mode = "free"  # free(自由输入) | click(点击输入)
        self._session_id = 0
        self._seq_next = 0
        self._seq_commit = 0
        self._pending_map: Dict[int, str] = {}
        self._commit_lock = threading.Lock()
        self._pending_uploads = 0
        self._streaming_adapter: Optional[StreamingASRAdapter] = None

    def register_streaming_adapter(self, adapter: Optional[StreamingASRAdapter]) -> None:
        """预留注册实时流式 WebSocket ASR 适配器。"""
        self._streaming_adapter = adapter

    def _emit_phase(self, phase: str, text: str = "") -> None:
        if self._on_phase:
            try:
                self._on_phase(phase, text)
            except Exception:
                pass

    def _emit_level(self, level: float) -> None:
        if self._on_level:
            try:
                self._on_level(max(0.0, min(1.0, float(level))))
            except Exception:
                pass

    @property
    def is_active(self) -> bool:
        return self._active

    def _normalize_mode(self, mode: Optional[str]) -> str:
        m = str(mode or "free").strip().lower()
        return "click" if m == "click" else "free"

    def configure(self, provider: str = "moss", mode: str = "free") -> None:
        self._provider = provider if provider in ASR_PRESET_MAP else "moss"
        self._mode = self._normalize_mode(mode)

    def start(self, provider: Optional[str] = None, mode: Optional[str] = None) -> bool:
        with self._lock:
            if self._active:
                return True
            if provider:
                self._provider = provider if provider in ASR_PRESET_MAP else "moss"
            if mode:
                self._mode = self._normalize_mode(mode)
            cfg = resolve_asr_config(self._provider)
            if not cfg["base_url"] or (not cfg["api_key"] and cfg["provider"] != "custom"):
                if self._on_status:
                    self._on_status(f"未配置 {cfg['label']} 密钥")
                self._emit_phase("error", "未配置密钥")
                return False

            self._stop_ev.clear()
            self._active = True
            with self._commit_lock:
                self._session_id += 1
                self._seq_next = 0
                self._seq_commit = 0
                self._pending_map.clear()
                self._pending_uploads = 0
            self._thread = threading.Thread(
                target=self._record_loop, args=(self._mode, self._provider, self._session_id), daemon=True
            )
            self._thread.start()
        if self._on_state:
            self._on_state(True)
        return True

    def stop(self) -> None:
        with self._lock:
            if not self._active:
                return
            self._stop_ev.set()

    def _finish_state(self) -> None:
        with self._lock:
            was = self._active
            self._active = False
        if was and self._on_state:
            self._on_state(False)

    def _dispatch_segment_async(self, pcm: bytes, provider: str, session_id: int) -> None:
        """参考 HajimiPet：并发上传分段音频 + 严格保序提交队列（一句说完立刻异步识别，绝不阻塞下一句）."""
        if not pcm or len(pcm) < 3200:
            return
        with self._commit_lock:
            if session_id != self._session_id:
                return
            seq = self._seq_next
            self._seq_next += 1
            self._pending_uploads += 1
        self._emit_phase("recognizing", "识别中…")

        def _worker() -> None:
            wav = pcm_to_wav_bytes(pcm, sample_rate=16000)
            ok, txt = transcribe_wav_bytes(
                wav,
                provider=provider,
                timeout=35.0,
                allow_rotate=True,
                on_rotate=lambda notice: self._on_status(notice) if self._on_status else None,
            )
            committed_texts: List[str] = []
            err_msg = ""
            with self._commit_lock:
                self._pending_uploads = max(0, self._pending_uploads - 1)
                if session_id != self._session_id:
                    return
                if ok:
                    self._pending_map[seq] = txt.strip()
                else:
                    self._pending_map[seq] = ""
                    err_msg = txt
                while self._seq_commit in self._pending_map:
                    piece = self._pending_map.pop(self._seq_commit)
                    self._seq_commit += 1
                    if piece:
                        committed_texts.append(piece)
                still_pending = self._pending_uploads

            if committed_texts:
                joined = "".join(committed_texts)
                detail = type_unicode_text(joined, return_detail=True)
                typed_ok = bool(detail.get("ok"))
                self._emit_phase("committed", "聆听中" if self._active else "")
                if typed_ok:
                    if self._on_status:
                        self._on_status(f"已上屏 {len(joined)} 字")
                else:
                    if self._on_commit_error:
                        try:
                            self._on_commit_error(detail)
                        except Exception:
                            pass
                    if self._on_status:
                        self._on_status(str(detail.get("message") or "文字未能正常上屏（未改动剪贴板）"))
                if self._active and still_pending == 0:
                    def _back_to_listen() -> None:
                        time.sleep(0.48)
                        if self._active and self._pending_uploads == 0:
                            self._emit_phase("listening", "聆听中")
                    threading.Thread(target=_back_to_listen, daemon=True).start()
            elif err_msg:
                self._emit_phase("error", err_msg)
                if self._on_status:
                    self._on_status(err_msg)
                if any(k in err_msg for k in ("额度", "余额", "API Key", "密钥", "配置有误", "无权限")):
                    self.stop()
            elif still_pending == 0:
                self._emit_phase("listening" if self._active else "idle", "聆听中" if self._active else "")

        threading.Thread(target=_worker, daemon=True).start()

    def _record_loop(self, mode: str, provider: str, session_id: int) -> None:
        sr = 16000
        chunk_ms = 100
        chunk_bytes = int(sr * 2 * chunk_ms / 1000)  # 3200 bytes = 0.1s
        num_bufs = 6

        wfx = _WAVEFORMATEX(
            wFormatTag=_WAVE_FORMAT_PCM,
            nChannels=1,
            nSamplesPerSec=sr,
            nAvgBytesPerSec=sr * 2,
            nBlockAlign=2,
            wBitsPerSample=16,
            cbSize=0,
        )
        sec = load_voice_secrets()
        pref_dev = str(sec.get("input_device_name") or "").strip()
        dev_id, dev_label, dev_fallback = resolve_input_device_id(pref_dev)
        if dev_fallback:
            _log_voice_error(f"audio_device_fallback: saved='{pref_dev}' missing, using WAVE_MAPPER")
            if self._on_status:
                self._on_status(f"未找到音源「{pref_dev}」，已临时改用系统默认")

        hwi = wintypes.HANDLE()
        res = _winmm.waveInOpen(ctypes.byref(hwi), dev_id, ctypes.byref(wfx), 0, 0, _CALLBACK_NULL)
        if res != 0 and dev_id != _WAVE_MAPPER:
            _log_voice_error(f"audio_device_open_failed: dev='{dev_label}' id={dev_id} rc={res}, fallback WAVE_MAPPER")
            res = _winmm.waveInOpen(ctypes.byref(hwi), _WAVE_MAPPER, ctypes.byref(wfx), 0, 0, _CALLBACK_NULL)
            if res == 0 and self._on_status:
                self._on_status(f"无法打开音源「{dev_label}」，已改用系统默认")
        if res != 0:
            _log_voice_error(f"mic_open_failed: dev='{dev_label}' id={dev_id} rc={res}")
            if self._on_status:
                self._on_status("麦克风打开失败")
            self._emit_phase("error", "麦克风打开失败")
            self._finish_state()
            return

        raw_bufs = [ctypes.create_string_buffer(chunk_bytes) for _ in range(num_bufs)]
        hdrs = [_WAVEHDR() for _ in range(num_bufs)]
        for i in range(num_bufs):
            hdrs[i].lpData = ctypes.cast(raw_bufs[i], ctypes.c_char_p)
            hdrs[i].dwBufferLength = chunk_bytes
            _winmm.waveInPrepareHeader(hwi, ctypes.byref(hdrs[i]), ctypes.sizeof(_WAVEHDR))
            _winmm.waveInAddBuffer(hwi, ctypes.byref(hdrs[i]), ctypes.sizeof(_WAVEHDR))

        _winmm.waveInStart(hwi)
        self._emit_phase("listening", "自由聆听中" if mode == "free" else "录音中（再点结束）")

        pre_roll: List[bytes] = []
        seg_chunks: List[bytes] = []
        has_speech = False
        silence_chunks = 0
        speech_chunks = 0

        user_vad = max(0.002, min(0.08, float(sec.get("vad_threshold", 0.012))))
        silence_cut_chunks = max(6, min(40, int(round(float(sec.get("silence_cut_sec", 1.2)) * 10))))
        # 仅在单段接近 18MB HTTP 物理极限（约 9.5 分钟连续无停顿）时透明切片，不设人工短上限
        http_safe_chunks = 5700

        last_audio_ts = time.monotonic()
        try:
            while not self._stop_ev.is_set():
                got_any = False
                for i in range(num_bufs):
                    if hdrs[i].dwFlags & _WHDR_DONE:
                        got_any = True
                        n = int(hdrs[i].dwBytesRecorded)
                        if n > 0:
                            last_audio_ts = time.monotonic()
                            data = raw_bufs[i].raw[:n]
                            rms = _pcm_rms(data)
                            rel_lvl = min(1.0, rms / max(0.025, user_vad * 4.0))
                            self._emit_level(rel_lvl)

                            if mode == "click":
                                # 点击输入模式：全量连续录制，绝不在中途停顿时截断，手动点停一次提交
                                seg_chunks.append(data)
                                if rms >= user_vad:
                                    has_speech = True
                                    speech_chunks += 1
                                if len(seg_chunks) >= http_safe_chunks:
                                    self._dispatch_segment_async(b"".join(seg_chunks), provider, session_id)
                                    seg_chunks.clear()
                            else:
                                # 自由输入模式：严格按用户手动设定阈值（含弹窗自动校准写入值）稳健停顿切段
                                if rms >= user_vad:
                                    if not has_speech:
                                        has_speech = True
                                        seg_chunks = list(pre_roll)
                                        pre_roll.clear()
                                        if self._pending_uploads == 0:
                                            self._emit_phase("speaking", "收音中")
                                    seg_chunks.append(data)
                                    speech_chunks += 1
                                    silence_chunks = 0
                                elif has_speech:
                                    seg_chunks.append(data)
                                    silence_chunks += 1
                                else:
                                    pre_roll.append(data)
                                    if len(pre_roll) > 4:  # 0.4s 前置缓冲，防吃首字
                                        pre_roll.pop(0)

                                if has_speech and ((silence_chunks >= silence_cut_chunks and speech_chunks >= 3) or len(seg_chunks) >= http_safe_chunks):
                                    pcm_seg = b"".join(seg_chunks)
                                    seg_chunks.clear()
                                    has_speech = False
                                    silence_chunks = 0
                                    speech_chunks = 0
                                    self._dispatch_segment_async(pcm_seg, provider, session_id)

                        hdrs[i].dwFlags &= ~_WHDR_DONE
                        hdrs[i].dwBytesRecorded = 0
                        _winmm.waveInAddBuffer(hwi, ctypes.byref(hdrs[i]), ctypes.sizeof(_WAVEHDR))
                if not got_any:
                    if time.monotonic() - last_audio_ts >= 3.5:
                        _log_voice_error("mic_stall: no audio frames received for 3.5s")
                        if self._on_status:
                            self._on_status("麦克风无音频输入，请检查设备是否断开或被占用")
                        self._emit_phase("error", "麦克风无音频输入")
                        break
                    time.sleep(0.02)
        finally:
            self._emit_level(0.0)
            try:
                _winmm.waveInStop(hwi)
                _winmm.waveInReset(hwi)
                for i in range(num_bufs):
                    _winmm.waveInUnprepareHeader(hwi, ctypes.byref(hdrs[i]), ctypes.sizeof(_WAVEHDR))
                _winmm.waveInClose(hwi)
            except Exception:
                pass
            # 手动停止时补发尾句（点击输入模式只要录满 0.4s 即提交；自由输入模式有未发人声即提交）
            if seg_chunks and ((mode == "click" and len(seg_chunks) >= 4) or (has_speech and speech_chunks >= 2)):
                self._dispatch_segment_async(b"".join(seg_chunks), provider, session_id)
            elif self._pending_uploads == 0:
                self._emit_phase("idle", "")
            self._finish_state()
