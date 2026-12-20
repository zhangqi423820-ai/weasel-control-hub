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
import queue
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
        "label": "硅基流动 SenseVoice",
        "base_url": "https://api.siliconflow.cn/v1/audio/transcriptions",
        "model": "FunAudioLLM/SenseVoiceSmall",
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


def load_voice_secrets() -> Dict[str, Any]:
    default: Dict[str, Any] = {
        "provider": "moss",
        "keys": {},
        "key_presets": {},
        "active_key_preset": {},
        "custom_url": "",
        "custom_model": "whisper-1",
        "vad_threshold": 0.012,
        "silence_cut_sec": 1.2,
        "hotwords": "",
        "auto_punct": True,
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


def get_provider_key_presets(sec: Dict[str, Any], provider: str) -> Tuple[List[Dict[str, str]], str]:
    """获取指定厂商的 API Key 预设列表与当前激活预设 ID（自动兼容迁移旧版单 Key 配置）。"""
    pid = (provider or "moss").strip().lower()
    raw_list = (sec.get("key_presets") or {}).get(pid)
    presets: List[Dict[str, str]] = []
    if isinstance(raw_list, list):
        for idx, item in enumerate(raw_list):
            if isinstance(item, dict):
                item_id = str(item.get("id") or f"{pid}_{idx + 1}").strip()
                item_name = str(item.get("name") or f"预设{idx + 1:02d}").strip()
                item_key = str(item.get("key") or "").strip()
                presets.append({"id": item_id, "name": item_name, "key": item_key})
    if not presets:
        legacy_key = str((sec.get("keys") or {}).get(pid) or "").strip()
        default_name = f"{pid.upper()}01" if pid != "custom" else "默认密钥"
        presets.append({"id": f"{pid}_1", "name": default_name, "key": legacy_key})
    active_id = str((sec.get("active_key_preset") or {}).get(pid) or "").strip()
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
    presets, active_id = get_provider_key_presets(sec, pid)
    active_item = next((p for p in presets if p["id"] == active_id), presets[0])
    api_key = str(active_item.get("key") or (sec.get("keys") or {}).get(pid) or "").strip()
    hotwords = str(sec.get("hotwords") or "").strip()
    auto_punct = bool(sec.get("auto_punct", True))
    prompt_parts: List[str] = []
    if auto_punct:
        prompt_parts.append("请使用规范简体中文标点符号（逗号、句号、问号、感叹号），短句和短语也请自然断句并补全标点。")
    if hotwords:
        prompt_parts.append(f"常见专有名词与热词：{hotwords}。")
    return {
        "provider": pid,
        "label": preset["label"],
        "preset_name": active_item.get("name", ""),
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
        "prompt": " ".join(prompt_parts).strip(),
    }


# ── Win32 Unicode 文本直接注入（不占用剪贴板，支持任意中英文与标点） ────────────
_user32 = ctypes.windll.user32
_INPUT_KEYBOARD = 1
_KEYEVENTF_UNICODE = 0x0004
_KEYEVENTF_KEYUP = 0x0002
_ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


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


def type_unicode_text(text: str) -> bool:
    """将识别到的文本直接以 UTF-16 Unicode 事件注入当前焦点输入框；返回 False 表示被系统权限拦截。"""
    if not text:
        return True
    raw_u16 = text.encode("utf-16-le")
    units = struct.unpack(f"<{len(raw_u16) // 2}H", raw_u16)
    items: List[_INPUT] = []
    for u in units:
        if u == 0x000A:  # \n -> Enter
            items.append(_INPUT(type=_INPUT_KEYBOARD, u=_INPUT_U(ki=_KEYBDINPUT(wVk=0x0D, wScan=0, dwFlags=0, time=0, dwExtraInfo=0))))
            items.append(_INPUT(type=_INPUT_KEYBOARD, u=_INPUT_U(ki=_KEYBDINPUT(wVk=0x0D, wScan=0, dwFlags=_KEYEVENTF_KEYUP, time=0, dwExtraInfo=0))))
            continue
        if u == 0x000D:
            continue
        items.append(_INPUT(type=_INPUT_KEYBOARD, u=_INPUT_U(ki=_KEYBDINPUT(wVk=0, wScan=u, dwFlags=_KEYEVENTF_UNICODE, time=0, dwExtraInfo=0))))
        items.append(_INPUT(type=_INPUT_KEYBOARD, u=_INPUT_U(ki=_KEYBDINPUT(wVk=0, wScan=u, dwFlags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP, time=0, dwExtraInfo=0))))
    if not items:
        return True
    chunk_sz = 2000
    total_sent = 0
    for i in range(0, len(items), chunk_sz):
        batch = items[i : i + chunk_sz]
        arr = (_INPUT * len(batch))(*batch)
        sent = int(_user32.SendInput(len(batch), ctypes.byref(arr), ctypes.sizeof(_INPUT)))
        total_sent += sent
    if total_sent == 0:
        _copy_to_clipboard_win32(text)
        return False
    return True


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


def _post_transcribe_once(
    base_url: str,
    body: bytes,
    content_type: str,
    api_key: str,
    provider: str,
    label: str,
    timeout: float,
) -> Tuple[bool, str, bool, str]:
    """执行单 Key 的识别请求（含临时网络/5xx 1次自动重试）。
    返回: (ok, text_or_friendly_err, rotatable_key_err, short_reason)
    """
    headers = {
        "Content-Type": content_type,
        "Accept": "application/json",
        "User-Agent": "WeaselControlHub-ASR/1.0",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    last_err = ""
    last_rotatable = False
    last_short = ""
    for attempt in range(2):
        req = urllib.request.Request(base_url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
                text = str(parsed.get("text") or parsed.get("transcript") or "").strip()
            except json.JSONDecodeError:
                text = raw.strip()
            return True, text, False, ""
        except urllib.error.HTTPError as he:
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

    fields: Dict[str, str] = {"model": model, "response_format": "json", "language": "zh"}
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

    first_item = ordered[0]
    ok, res_txt, rotatable, first_reason = _post_transcribe_once(
        base_url, body, content_type, first_item["key"], pid, cfg["label"], timeout
    )
    if ok or (not allow_rotate) or (not rotatable) or len(ordered) <= 1:
        return ok, res_txt

    # 触发自动轮切：依次尝试剩余预设，首个成功即持久化为新默认预设并提示用户
    tried_names = [first_item["name"]]
    for cand in ordered[1:]:
        tried_names.append(cand["name"])
        ok2, res_txt2, _rot2, _rsn2 = _post_transcribe_once(
            base_url, body, content_type, cand["key"], pid, cfg["label"], timeout
        )
        if ok2:
            try:
                latest_sec = load_voice_secrets()
                latest_sec.setdefault("active_key_preset", {})[pid] = cand["id"]
                latest_sec.setdefault("keys", {})[pid] = cand["key"]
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
_winmm = ctypes.windll.winmm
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


class MicLevelTester:
    """供中枢语音自定义弹窗使用的轻量实时试麦监听与底噪自动校准器（停止即完全释放麦克风）."""

    def __init__(self, on_rms: Callable[[float], None]) -> None:
        self._on_rms = on_rms
        self._stop_ev = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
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
        if _winmm.waveInOpen(ctypes.byref(hwi), _WAVE_MAPPER, ctypes.byref(wfx), 0, 0, _CALLBACK_NULL) != 0:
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
    """支持「自动语音识别 (auto)」与「长文本识别 (long)」的后台非阻塞语音控制器（自适应底噪双门限 VAD + 实时声纹电平/阶段回调）."""

    def __init__(
        self,
        on_state_changed: Optional[Callable[[bool], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
        on_level: Optional[Callable[[float], None]] = None,
        on_phase: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self._on_state = on_state_changed
        self._on_status = on_status
        self._on_level = on_level
        self._on_phase = on_phase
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
                typed_ok = type_unicode_text(joined)
                self._emit_phase("committed", "聆听中" if self._active else "")
                if self._on_status:
                    if typed_ok:
                        self._on_status(f"已上屏 {len(joined)} 字")
                    else:
                        self._on_status("目标窗口权限受限，文字已复制到剪贴板，按 Ctrl+V 粘贴")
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
        hwi = wintypes.HANDLE()
        res = _winmm.waveInOpen(ctypes.byref(hwi), _WAVE_MAPPER, ctypes.byref(wfx), 0, 0, _CALLBACK_NULL)
        if res != 0:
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

        sec = load_voice_secrets()
        user_vad = max(0.002, min(0.08, float(sec.get("vad_threshold", 0.012))))
        silence_cut_chunks = max(6, min(40, int(round(float(sec.get("silence_cut_sec", 1.2)) * 10))))
        # 仅在单段接近 18MB HTTP 物理极限（约 9.5 分钟连续无停顿）时透明切片，不设人工短上限
        http_safe_chunks = 5700

        # 自适应底噪跟踪：自动吸收麦克风硬件底噪/AGC 增益/风扇声，防止恒定底噪高于阈值导致自由模式永不断句
        noise_floor = user_vad * 0.6
        recent_rms: List[float] = []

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

                            # 忽略开麦前几帧近乎零的硬件静音，跟踪平稳底噪（8 帧=0.8s 内波动平缓即判定为环境底噪）
                            if rms > 0.0002:
                                recent_rms.append(rms)
                                if len(recent_rms) > 8:
                                    recent_rms.pop(0)
                                if len(recent_rms) == 8:
                                    r_min = min(recent_rms)
                                    r_max = max(recent_rms)
                                    r_avg = sum(recent_rms) / 8.0
                                    if (r_max - r_min) < max(0.008, r_avg * 0.32):
                                        # 平稳底噪：快速贴合真实环境底噪
                                        noise_floor = noise_floor * 0.45 + r_avg * 0.55
                                elif not has_speech and rms < noise_floor:
                                    noise_floor = noise_floor * 0.8 + rms * 0.2

                            eff_vad = max(user_vad, min(0.15, noise_floor * 1.45 + 0.005))
                            rel_lvl = min(1.0, max(0.0, rms - noise_floor) / max(0.025, eff_vad * 3.0))
                            self._emit_level(rel_lvl)

                            if mode == "click":
                                # 点击输入模式：全量连续录制，绝不在中途停顿时截断，手动点停一次提交
                                seg_chunks.append(data)
                                if rms >= eff_vad:
                                    has_speech = True
                                    speech_chunks += 1
                                if len(seg_chunks) >= http_safe_chunks:
                                    self._dispatch_segment_async(b"".join(seg_chunks), provider, session_id)
                                    seg_chunks.clear()
                            else:
                                # 自由输入模式：去偏置 + 高通 + 自适应底噪稳健停顿切段，并发识别保序上屏
                                if rms >= eff_vad:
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
