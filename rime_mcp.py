"""Weasel Control Hub 本地标准 stdio MCP 服务端（零新增依赖）.

协议兼容：Model Context Protocol (JSON-RPC 2.0 over stdio)，支持标准换行 JSON 与 Content-Length 帧。
能力范围：
1. 外观与输入设置读写（日夜模式、皮肤、字体字号、每页词数、方案、简繁/标点开关、软键盘参数）并自动部署；
2. 快捷短语（custom_phrase.txt）、自动英文应用白名单、语音自定义热词管理；
3. 语音接口、识别模式与网络代理策略切换及连通性测试（严禁读取或暴露明文 API Key）；
4. 小狼毫运维操作（重新部署、重启算法服务、用户资料同步、查看脱敏后的最近语音日志）。
"""

from __future__ import annotations

import atexit
import contextlib
import io
import json
import os
import re
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

# 导入业务模块期间临时重定向 stdout，防止任何意外输出破坏 MCP stdio JSON-RPC 流
with contextlib.redirect_stdout(sys.stderr):
    import rime_hub as rh
    import rime_voice as rv

SERVER_NAME = "weasel-control-hub"
SERVER_VERSION = "1.0.0"
PROTOCOL_VERSION = "2024-11-05"

_SENSITIVE_KEY_RE = re.compile(r"\b(?:sk|key|token|bearer)[-_]?[A-Za-z0-9]{12,}\b", re.IGNORECASE)

MCP_SESSIONS_DIR = BASE_DIR / "mcp_sessions"
_SESSION_PID = os.getpid()
_SESSION_FILE = MCP_SESSIONS_DIR / f"pid_{_SESSION_PID}.json"
_SESSION_LOCK = threading.Lock()
_SESSION_STOP = threading.Event()
_SESSION_STATE: Dict[str, Any] = {
    "pid": _SESSION_PID,
    "client_name": "等待握手",
    "client_version": "",
    "connected_at": 0.0,
    "last_heartbeat": 0.0,
    "tool_calls": 0,
    "last_tool": "",
    "last_call_at": 0.0,
}


def _notify_mcp_udp() -> None:
    """非阻塞通知悬浮条与控制中枢立刻刷新 MCP 连接状态。"""
    for port in (47891, 47893):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setblocking(False)
            sock.sendto(b"mcp_changed", ("127.0.0.1", port))
            sock.close()
        except Exception:
            pass


def _write_session_heartbeat(notify: bool = False) -> None:
    with _SESSION_LOCK:
        try:
            MCP_SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
            _SESSION_STATE["last_heartbeat"] = time.time()
            tmp = MCP_SESSIONS_DIR / f".pid_{_SESSION_PID}.tmp"
            tmp.write_text(json.dumps(_SESSION_STATE, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, _SESSION_FILE)
        except Exception:
            return
    if notify:
        _notify_mcp_udp()


def _remove_session_heartbeat() -> None:
    _SESSION_STOP.set()
    with _SESSION_LOCK:
        try:
            if _SESSION_FILE.exists():
                _SESSION_FILE.unlink()
        except Exception:
            pass
    _notify_mcp_udp()


def _start_session_heartbeat() -> None:
    now = time.time()
    with _SESSION_LOCK:
        _SESSION_STATE["connected_at"] = now
        _SESSION_STATE["last_heartbeat"] = now
    _write_session_heartbeat(notify=True)
    atexit.register(_remove_session_heartbeat)

    def _loop() -> None:
        while not _SESSION_STOP.wait(4.0):
            _write_session_heartbeat(notify=False)

    t = threading.Thread(target=_loop, name="mcp_heartbeat", daemon=True)
    t.start()


def _sanitize_text(text: str) -> str:
    return _SENSITIVE_KEY_RE.sub("[REDACTED]", str(text or ""))


def _as_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes", "on")
    return bool(val)


def _parse_hotwords(raw: str) -> List[str]:
    parts = re.split(r"[、,，;\n\r]+", str(raw or ""))
    out: List[str] = []
    seen = set()
    for p in parts:
        w = p.strip()
        if w and w not in seen:
            seen.add(w)
            out.append(w)
    return out


# ── 工具实现 ──────────────────────────────────────────────────────────────────
def _tool_get_hub_status(_args: Dict[str, Any]) -> Dict[str, Any]:
    st = rh.load_state()
    sec = rv.load_voice_secrets()
    provider_status: List[Dict[str, Any]] = []
    for preset in rv.ASR_PRESETS:
        pid = preset["id"]
        key_presets, active_id = rv.get_provider_key_presets(sec, pid)
        has_key = any(bool(item.get("key")) for item in key_presets)
        provider_status.append(
            {
                "id": pid,
                "label": preset["label"],
                "model": preset["model"],
                "key_group": rv.get_provider_key_group(pid),
                "has_api_key": has_key,
                "active_key_preset_name": next(
                    (p["name"] for p in key_presets if p["id"] == active_id), ""
                ),
            }
        )
    return {
        "rime_user_dir": str(rh.RIME_USER_DIR),
        "resolved_theme": rh.resolve_day_night(st),
        "hub_state": st,
        "voice": {
            "provider": st.get("voice_provider", sec.get("provider", "moss")),
            "mode": st.get("voice_mode", "free"),
            "proxy_mode": sec.get("proxy_mode", "auto"),
            "vad_threshold": sec.get("vad_threshold", 0.012),
            "silence_cut_sec": sec.get("silence_cut_sec", 1.2),
            "input_device_name": sec.get("input_device_name", "") or "跟随系统默认",
            "hotwords": _parse_hotwords(str(sec.get("hotwords", ""))),
            "providers": provider_status,
        },
    }


def _tool_update_rime_settings(args: Dict[str, Any]) -> Dict[str, Any]:
    st = rh.load_state()
    changed: Dict[str, Any] = {}
    need_rime_deploy = False
    need_theme_sync = False

    valid_appearance = {"system", "day", "night"}
    valid_highlight = set(rh.SKIN_NAMES.keys())
    valid_shift = {k for k, _ in rh.SHIFT_MODES}
    valid_caps = {k for k, _ in rh.CAPS_MODES}
    valid_kb_switch = {"brown", "blue", "red", "game", "silent"}
    valid_kb_hover = {"silk", "tick", "off"}
    valid_kb_fx = {"off", "gold_spark", "ink_ripple"}

    if "appearance_mode" in args:
        v = str(args["appearance_mode"]).strip().lower()
        if v not in valid_appearance:
            raise ValueError(f"appearance_mode 仅支持: {sorted(valid_appearance)}")
        st["appearance_mode"] = v
        changed["appearance_mode"] = v
        need_rime_deploy = True
        need_theme_sync = True

    if "highlight_style" in args:
        v = str(args["highlight_style"]).strip().lower()
        if v not in valid_highlight:
            raise ValueError(f"highlight_style 仅支持: {sorted(valid_highlight)}")
        st["highlight_style"] = v
        changed["highlight_style"] = v
        need_rime_deploy = True

    if "horizontal" in args:
        v = _as_bool(args["horizontal"])
        st["horizontal"] = v
        changed["horizontal"] = v
        need_rime_deploy = True

    if "page_size" in args:
        v = max(3, min(10, int(args["page_size"])))
        st["page_size"] = v
        changed["page_size"] = v
        need_rime_deploy = True

    if "font_face" in args:
        v = str(args["font_face"]).strip()
        if not v:
            raise ValueError("font_face 不能为空")
        st["font_face"] = v
        changed["font_face"] = v
        need_rime_deploy = True

    if "font_point" in args:
        v = max(10, min(32, int(args["font_point"])))
        st["font_point"] = v
        changed["font_point"] = v
        need_rime_deploy = True

    if "opacity_pct" in args:
        v = max(50, min(100, int(args["opacity_pct"])))
        st["opacity_pct"] = v
        changed["opacity_pct"] = v
        need_rime_deploy = True

    if "corner_radius" in args:
        v = max(0, min(24, int(args["corner_radius"])))
        st["corner_radius"] = v
        changed["corner_radius"] = v
        need_rime_deploy = True

    if "schema" in args:
        v = str(args["schema"]).strip()
        if not v:
            raise ValueError("schema 不能为空")
        st["schema"] = v
        enabled = list(st.get("enabled_schemas") or [])
        if v not in enabled:
            enabled.insert(0, v)
            st["enabled_schemas"] = enabled
        changed["schema"] = v
        need_rime_deploy = True

    for bkey in ("traditional", "ascii_punct", "full_shape", "emoji_enabled", "inline_preedit", "enable_user_dict", "display_tray_icon"):
        if bkey in args:
            v = _as_bool(args[bkey])
            st[bkey] = v
            changed[bkey] = v
            need_rime_deploy = True

    if "shift_action" in args:
        v = str(args["shift_action"]).strip()
        if v not in valid_shift:
            raise ValueError(f"shift_action 仅支持: {sorted(valid_shift)}")
        st["shift_action"] = v
        changed["shift_action"] = v
        need_rime_deploy = True

    if "caps_action" in args:
        v = str(args["caps_action"]).strip()
        if v not in valid_caps:
            raise ValueError(f"caps_action 仅支持: {sorted(valid_caps)}")
        st["caps_action"] = v
        changed["caps_action"] = v
        need_rime_deploy = True

    if "kb_switch" in args:
        v = str(args["kb_switch"]).strip().lower()
        if v not in valid_kb_switch:
            raise ValueError(f"kb_switch 仅支持: {sorted(valid_kb_switch)}")
        st["kb_switch"] = v
        changed["kb_switch"] = v
        rh.notify_kb_setting(f"switch:{v}")

    if "kb_hover_snd" in args:
        v = str(args["kb_hover_snd"]).strip().lower()
        if v not in valid_kb_hover:
            raise ValueError(f"kb_hover_snd 仅支持: {sorted(valid_kb_hover)}")
        st["kb_hover_snd"] = v
        changed["kb_hover_snd"] = v
        rh.notify_kb_setting(f"hover_snd:{v}")

    if "kb_fx" in args:
        v = str(args["kb_fx"]).strip().lower()
        if v not in valid_kb_fx:
            raise ValueError(f"kb_fx 仅支持: {sorted(valid_kb_fx)}")
        st["kb_fx"] = v
        changed["kb_fx"] = v
        rh.notify_kb_setting(f"fx:{v}")

    if "kb_scale_pct" in args:
        v = max(50, min(150, int(args["kb_scale_pct"])))
        st["kb_scale_pct"] = v
        changed["kb_scale_pct"] = v
        rh.notify_kb_setting(f"scale:{v}")

    if "kb_auto_collapse_sec" in args:
        raw_s = int(args["kb_auto_collapse_sec"])
        v = 0 if raw_s <= 0 else max(3, min(60, raw_s))
        st["kb_auto_collapse_sec"] = v
        changed["kb_auto_collapse_sec"] = v
        rh.notify_kb_setting(f"auto_collapse:{v}")

    if not changed:
        return {"ok": True, "changed": {}, "deployed": False, "message": "未传入需要修改的配置项"}

    rh.save_state(st)
    if need_theme_sync:
        rh.notify_bar_theme_sync(rh.resolve_day_night(st), str(st.get("appearance_mode", "night")))

    deployed = False
    auto_deploy = _as_bool(args.get("auto_deploy", True))
    if need_rime_deploy:
        rh.build_rime_configs(st)
        if auto_deploy:
            deployed = rh.run_weasel_deploy_sync()

    return {
        "ok": True,
        "changed": changed,
        "deployed": deployed,
        "resolved_theme": rh.resolve_day_night(st),
    }


def _tool_list_custom_phrases(args: Dict[str, Any]) -> Dict[str, Any]:
    keyword = str(args.get("keyword") or "").strip().lower()
    limit = max(1, min(500, int(args.get("limit", 100))))
    _headers, entries = rh._parse_custom_phrases(rh.CUSTOM_PHRASE)
    items: List[Dict[str, str]] = []
    for text, code, weight in entries:
        if keyword and (keyword not in text.lower()) and (keyword not in code.lower()):
            continue
        items.append({"text": text, "code": code, "weight": weight})
    return {
        "file": str(rh.CUSTOM_PHRASE),
        "total": len(entries),
        "matched": len(items),
        "items": items[:limit],
    }


def _tool_upsert_custom_phrase(args: Dict[str, Any]) -> Dict[str, Any]:
    text = str(args.get("text") or "").replace("\t", " ").replace("\r", "").replace("\n", " ").strip()
    code = str(args.get("code") or "").replace("\t", "").replace("\r", "").replace("\n", "").strip()
    weight = str(args.get("weight") or "").strip()
    if not text or not code:
        raise ValueError("text（短语内容）与 code（触发编码）均不能为空")
    headers, entries = rh._parse_custom_phrases(rh.CUSTOM_PHRASE)
    updated = False
    new_entries: List[Tuple[str, str, str]] = []
    for t, c, w in entries:
        if c == code and t == text:
            new_entries.append((text, code, weight or w))
            updated = True
        else:
            new_entries.append((t, c, w))
    if not updated:
        new_entries.append((text, code, weight))
    rh._save_custom_phrases(rh.CUSTOM_PHRASE, headers, new_entries)
    deployed = rh.run_weasel_deploy_sync() if _as_bool(args.get("auto_deploy", True)) else False
    return {
        "ok": True,
        "action": "updated" if updated else "added",
        "entry": {"text": text, "code": code, "weight": weight},
        "total": len(new_entries),
        "deployed": deployed,
    }


def _tool_delete_custom_phrase(args: Dict[str, Any]) -> Dict[str, Any]:
    code = str(args.get("code") or "").strip()
    text = str(args.get("text") or "").strip()
    if not code and not text:
        raise ValueError("请至少提供 code 或 text 之一用于定位要删除的短语")
    headers, entries = rh._parse_custom_phrases(rh.CUSTOM_PHRASE)
    kept: List[Tuple[str, str, str]] = []
    removed: List[Dict[str, str]] = []
    for t, c, w in entries:
        match_code = (not code) or (c == code)
        match_text = (not text) or (t == text)
        if match_code and match_text:
            removed.append({"text": t, "code": c, "weight": w})
        else:
            kept.append((t, c, w))
    if not removed:
        return {"ok": True, "removed_count": 0, "deployed": False, "message": "未找到匹配的快捷短语"}
    rh._save_custom_phrases(rh.CUSTOM_PHRASE, headers, kept)
    deployed = rh.run_weasel_deploy_sync() if _as_bool(args.get("auto_deploy", True)) else False
    return {
        "ok": True,
        "removed_count": len(removed),
        "removed": removed,
        "remaining": len(kept),
        "deployed": deployed,
    }


def _tool_manage_ascii_apps(args: Dict[str, Any]) -> Dict[str, Any]:
    action = str(args.get("action") or "list").strip().lower()
    st = rh.load_state()
    apps = [str(x).strip() for x in (st.get("ascii_apps") or []) if str(x).strip()]
    if action == "list":
        return {"ascii_apps": apps, "count": len(apps)}

    targets = args.get("apps") or []
    if isinstance(targets, str):
        targets = [targets]
    clean_targets = [str(x).strip() for x in targets if str(x).strip()]
    if not clean_targets and action != "replace":
        raise ValueError("apps 列表不能为空（例如 ['Code.exe', 'WindowsTerminal.exe']）")

    if action == "add":
        for app in clean_targets:
            if not any(a.lower() == app.lower() for a in apps):
                apps.append(app)
    elif action == "remove":
        rm_low = {a.lower() for a in clean_targets}
        apps = [a for a in apps if a.lower() not in rm_low]
    elif action == "replace":
        apps = clean_targets
    else:
        raise ValueError("action 仅支持 list / add / remove / replace")

    st["ascii_apps"] = apps
    rh.save_state(st)
    rh.build_rime_configs(st)
    deployed = rh.run_weasel_deploy_sync() if _as_bool(args.get("auto_deploy", True)) else False
    return {"ok": True, "action": action, "ascii_apps": apps, "count": len(apps), "deployed": deployed}


def _tool_update_voice_hotwords(args: Dict[str, Any]) -> Dict[str, Any]:
    action = str(args.get("action") or "list").strip().lower()
    sec = rv.load_voice_secrets()
    cur = _parse_hotwords(str(sec.get("hotwords", "")))
    if action == "list":
        return {"hotwords": cur, "count": len(cur)}

    raw_words = args.get("words") or []
    if isinstance(raw_words, str):
        incoming = _parse_hotwords(raw_words)
    elif isinstance(raw_words, list):
        incoming = _parse_hotwords("、".join(str(x) for x in raw_words))
    else:
        incoming = []

    if action == "add":
        for w in incoming:
            if w not in cur:
                cur.append(w)
    elif action == "remove":
        rm_set = set(incoming)
        cur = [w for w in cur if w not in rm_set]
    elif action == "replace":
        cur = incoming
    else:
        raise ValueError("action 仅支持 list / add / remove / replace")

    sec["hotwords"] = "、".join(cur)
    rv.save_voice_secrets(sec)
    return {"ok": True, "action": action, "hotwords": cur, "count": len(cur)}


def _tool_configure_voice_asr(args: Dict[str, Any]) -> Dict[str, Any]:
    st = rh.load_state()
    sec = rv.load_voice_secrets()
    changed: Dict[str, Any] = {}
    st_dirty = False
    sec_dirty = False

    if "provider" in args:
        pid = str(args["provider"]).strip().lower()
        if pid not in rv.ASR_PRESET_MAP:
            raise ValueError(f"provider 仅支持: {list(rv.ASR_PRESET_MAP.keys())}")
        st["voice_provider"] = pid
        sec["provider"] = pid
        changed["provider"] = pid
        changed["provider_label"] = rv.ASR_PRESET_MAP[pid]["label"]
        st_dirty = True
        sec_dirty = True

    if "mode" in args:
        m = str(args["mode"]).strip().lower()
        if m not in ("free", "click"):
            raise ValueError("mode 仅支持 free（自由输入）或 click（点击输入）")
        st["voice_mode"] = m
        changed["mode"] = m
        st_dirty = True

    if "proxy_mode" in args:
        pm = str(args["proxy_mode"]).strip().lower()
        valid_pm = {k for k, _ in rv.PROXY_MODES}
        if pm not in valid_pm:
            raise ValueError(f"proxy_mode 仅支持: {sorted(valid_pm)}")
        sec["proxy_mode"] = pm
        changed["proxy_mode"] = pm
        sec_dirty = True

    if "silence_cut_sec" in args:
        v = round(max(0.6, min(4.0, float(args["silence_cut_sec"]))), 2)
        sec["silence_cut_sec"] = v
        changed["silence_cut_sec"] = v
        sec_dirty = True

    if "vad_threshold" in args:
        v = round(max(0.002, min(0.06, float(args["vad_threshold"]))), 4)
        sec["vad_threshold"] = v
        changed["vad_threshold"] = v
        sec_dirty = True

    if st_dirty:
        rh.save_state(st)
    if sec_dirty:
        rv.save_voice_secrets(sec)

    return {
        "ok": True,
        "changed": changed,
        "current": {
            "provider": st.get("voice_provider", sec.get("provider", "moss")),
            "mode": st.get("voice_mode", "free"),
            "proxy_mode": sec.get("proxy_mode", "auto"),
            "silence_cut_sec": sec.get("silence_cut_sec", 1.2),
            "vad_threshold": sec.get("vad_threshold", 0.012),
        },
    }


def _tool_test_voice_connection(args: Dict[str, Any]) -> Dict[str, Any]:
    st = rh.load_state()
    pid = str(args.get("provider") or st.get("voice_provider") or "moss").strip().lower()
    if pid not in rv.ASR_PRESET_MAP:
        raise ValueError(f"provider 仅支持: {list(rv.ASR_PRESET_MAP.keys())}")
    cfg = rv.resolve_asr_config(pid)
    ok, msg = rv.test_asr_connection(pid)
    return {
        "ok": ok,
        "provider": pid,
        "label": cfg["label"],
        "proxy_mode": cfg.get("proxy_mode", "auto"),
        "direct_connection": rv.should_use_direct_connection(pid, cfg.get("proxy_mode", "auto")),
        "message": _sanitize_text(msg),
    }


def _tool_deploy_or_restart_weasel(args: Dict[str, Any]) -> Dict[str, Any]:
    action = str(args.get("action") or "deploy").strip().lower()
    if action == "deploy":
        st = rh.load_state()
        rh.build_rime_configs(st)
        ok = rh.run_weasel_deploy_sync()
        return {"ok": ok, "action": "deploy", "message": "小狼毫重新部署完成" if ok else "重新部署失败或未找到 WeaselDeployer"}
    if action == "restart":
        rh.restart_weasel_server()
        return {"ok": True, "action": "restart", "message": "已触发重启小狼毫算法服务"}
    if action == "sync":
        ok, msg = rh.run_weasel_sync_blocking()
        return {"ok": ok, "action": "sync", "message": msg}
    raise ValueError("action 仅支持 deploy / restart / sync")


def _tool_get_voice_logs(args: Dict[str, Any]) -> Dict[str, Any]:
    lines_n = max(1, min(200, int(args.get("lines", 30))))
    log_path = BASE_DIR / "voice_error.log"
    if not log_path.exists():
        return {"exists": False, "lines": [], "message": "暂无语音错误日志"}
    raw_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    tail = [_sanitize_text(line) for line in raw_lines[-lines_n:]]
    return {"exists": True, "total_lines": len(raw_lines), "returned": len(tail), "lines": tail}


# ── MCP 工具注册表 ─────────────────────────────────────────────────────────────
TOOLS: List[Tuple[Dict[str, Any], Callable[[Dict[str, Any]], Dict[str, Any]]]] = [
    (
        {
            "name": "get_hub_status",
            "description": "查看小狼毫控制中枢当前配置状态、外观主题、输入开关、语音引擎、网络代理档位与热词列表（绝不返回明文 API Key）。",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        _tool_get_hub_status,
    ),
    (
        {
            "name": "update_rime_settings",
            "description": "修改小狼毫的外观皮肤、字体字号、每页词数、输入方案、简繁/标点/Emoji开关或软键盘参数，并自动同步状态栏与静默部署。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "appearance_mode": {"type": "string", "enum": ["system", "day", "night"], "description": "外观主题模式"},
                    "highlight_style": {"type": "string", "enum": list(rh.SKIN_NAMES.keys()), "description": "候选框高亮风格（gold 鎏金 / seal 朱砂 / ink 浓墨）"},
                    "horizontal": {"type": "boolean", "description": "是否横排候选框"},
                    "page_size": {"type": "integer", "minimum": 3, "maximum": 10, "description": "每页候选词数量"},
                    "font_face": {"type": "string", "description": "候选框字体名称"},
                    "font_point": {"type": "integer", "minimum": 10, "maximum": 32, "description": "候选框字号"},
                    "opacity_pct": {"type": "integer", "minimum": 50, "maximum": 100, "description": "窗口不透明度百分比"},
                    "corner_radius": {"type": "integer", "minimum": 0, "maximum": 24, "description": "圆角像素"},
                    "schema": {"type": "string", "description": "主输入方案 ID，例如 rime_ice 或 double_pinyin_flypy"},
                    "traditional": {"type": "boolean", "description": "是否默认输出繁体"},
                    "ascii_punct": {"type": "boolean", "description": "是否默认英文标点"},
                    "full_shape": {"type": "boolean", "description": "是否默认全角"},
                    "emoji_enabled": {"type": "boolean", "description": "是否开启候选 Emoji"},
                    "inline_preedit": {"type": "boolean", "description": "是否行内嵌入拼音"},
                    "enable_user_dict": {"type": "boolean", "description": "是否启用用户词典记忆"},
                    "display_tray_icon": {"type": "boolean", "description": "是否显示小狼毫系统托盘图标"},
                    "shift_action": {"type": "string", "enum": ["commit_code", "clear", "commit_text"]},
                    "caps_action": {"type": "string", "enum": ["clear", "commit_code", "commit_text", "noop"]},
                    "kb_switch": {"type": "string", "enum": ["brown", "blue", "red", "game", "silent"]},
                    "kb_hover_snd": {"type": "string", "enum": ["silk", "tick", "off"]},
                    "kb_fx": {"type": "string", "enum": ["off", "gold_spark", "ink_ripple"]},
                    "kb_scale_pct": {"type": "integer", "minimum": 50, "maximum": 150},
                    "kb_auto_collapse_sec": {"type": "integer", "minimum": 0, "maximum": 60},
                    "auto_deploy": {"type": "boolean", "description": "修改 Rime 配置后是否立即静默部署（默认 true）"},
                },
                "additionalProperties": False,
            },
        },
        _tool_update_rime_settings,
    ),
    (
        {
            "name": "list_custom_phrases",
            "description": "查看小狼毫 custom_phrase.txt 中的快捷短语列表，支持按关键词检索。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "可选过滤关键词（匹配短语正文或触发编码）"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 500, "description": "最多返回条数，默认 100"},
                },
                "additionalProperties": False,
            },
        },
        _tool_list_custom_phrases,
    ),
    (
        {
            "name": "upsert_custom_phrase",
            "description": "新增或更新一条小狼毫快捷短语（写入 custom_phrase.txt 并可选自动部署）。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "短语正文内容"},
                    "code": {"type": "string", "description": "触发编码（如 mymail、addr）"},
                    "weight": {"type": "string", "description": "可选权重数字字符串"},
                    "auto_deploy": {"type": "boolean", "description": "保存后是否自动静默部署（默认 true）"},
                },
                "required": ["text", "code"],
                "additionalProperties": False,
            },
        },
        _tool_upsert_custom_phrase,
    ),
    (
        {
            "name": "delete_custom_phrase",
            "description": "按触发编码或短语正文删除小狼毫快捷短语，并可选自动部署。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "要删除的触发编码"},
                    "text": {"type": "string", "description": "可选，精确匹配短语正文"},
                    "auto_deploy": {"type": "boolean", "description": "删除后是否自动静默部署（默认 true）"},
                },
                "additionalProperties": False,
            },
        },
        _tool_delete_custom_phrase,
    ),
    (
        {
            "name": "manage_ascii_apps",
            "description": "查看或增删「自动切换英文的应用白名单」（进程名如 Code.exe），修改后自动写入配置并部署。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "add", "remove", "replace"], "description": "操作类型"},
                    "apps": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "进程名列表，如 ['Code.exe', 'WindowsTerminal.exe']",
                    },
                    "auto_deploy": {"type": "boolean", "description": "修改后是否自动静默部署（默认 true）"},
                },
                "required": ["action"],
                "additionalProperties": False,
            },
        },
        _tool_manage_ascii_apps,
    ),
    (
        {
            "name": "update_voice_hotwords",
            "description": "查看、追加、移除或替换语音识别自定义热词列表（仅改 hotwords，不触碰任何 API Key）。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "add", "remove", "replace"]},
                    "words": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "热词列表",
                    },
                },
                "required": ["action"],
                "additionalProperties": False,
            },
        },
        _tool_update_voice_hotwords,
    ),
    (
        {
            "name": "configure_voice_asr",
            "description": "切换语音识别接口、识别模式（自由/点击）、网络代理策略（智能分流/强制直连/跟随系统代理）以及拾音断句参数。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "provider": {
                        "type": "string",
                        "enum": [p["id"] for p in rv.ASR_PRESETS],
                        "description": "语音识别接口 ID",
                    },
                    "mode": {"type": "string", "enum": ["free", "click"], "description": "识别模式"},
                    "proxy_mode": {
                        "type": "string",
                        "enum": [k for k, _ in rv.PROXY_MODES],
                        "description": "网络代理策略：auto 智能分流 / direct 强制直连 / system 跟随系统代理",
                    },
                    "silence_cut_sec": {"type": "number", "minimum": 0.6, "maximum": 4.0, "description": "停顿断句间隔（秒）"},
                    "vad_threshold": {"type": "number", "minimum": 0.002, "maximum": 0.06, "description": "拾音能量阈值"},
                },
                "additionalProperties": False,
            },
        },
        _tool_configure_voice_asr,
    ),
    (
        {
            "name": "test_voice_connection",
            "description": "用 0.6 秒静音 WAV 实测指定或当前语音识别接口的连通性与代理策略状态。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "provider": {
                        "type": "string",
                        "enum": [p["id"] for p in rv.ASR_PRESETS],
                        "description": "可选，不传则测试当前激活接口",
                    },
                },
                "additionalProperties": False,
            },
        },
        _tool_test_voice_connection,
    ),
    (
        {
            "name": "deploy_or_restart_weasel",
            "description": "执行小狼毫运维动作：deploy（重新部署）、restart（重启算法服务）或 sync（用户资料同步）。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["deploy", "restart", "sync"]},
                },
                "required": ["action"],
                "additionalProperties": False,
            },
        },
        _tool_deploy_or_restart_weasel,
    ),
    (
        {
            "name": "get_voice_logs",
            "description": "读取最近若干条语音识别错误日志（自动脱敏密钥信息），用于诊断超时、限流或余额问题。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "lines": {"type": "integer", "minimum": 1, "maximum": 200, "description": "返回最近条数，默认 30"},
                },
                "additionalProperties": False,
            },
        },
        _tool_get_voice_logs,
    ),
]

TOOL_DEFS = [item[0] for item in TOOLS]
TOOL_HANDLERS = {item[0]["name"]: item[1] for item in TOOLS}


# ── 标准 JSON-RPC 2.0 over stdio 传输层 ───────────────────────────────────────
class _StdioTransport:
    def __init__(self) -> None:
        self._in = sys.stdin.buffer
        self._out = sys.stdout.buffer
        self._use_content_length = False

    def read_message(self) -> Optional[Dict[str, Any]]:
        while True:
            line = self._in.readline()
            if not line:
                return None
            stripped = line.strip()
            if not stripped:
                continue
            # 兼容 LSP/旧版 Content-Length 帧头与新版 MCP 换行分隔 JSON
            if stripped.lower().startswith(b"content-length:"):
                self._use_content_length = True
                length = int(stripped.split(b":", 1)[1].strip())
                while True:
                    hdr = self._in.readline()
                    if not hdr or hdr in (b"\r\n", b"\n"):
                        break
                payload = self._in.read(length)
                if not payload:
                    return None
                return json.loads(payload.decode("utf-8"))
            return json.loads(stripped.decode("utf-8"))

    def write_message(self, msg: Dict[str, Any]) -> None:
        body = json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if self._use_content_length:
            header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
            self._out.write(header + body)
        else:
            self._out.write(body + b"\n")
        self._out.flush()


def _handle_request(req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    req_id = req.get("id")
    method = str(req.get("method") or "")
    params = req.get("params") or {}

    if method == "notifications/initialized" or method.startswith("notifications/"):
        return None

    if method == "initialize":
        client_ver = str(params.get("protocolVersion") or PROTOCOL_VERSION)
        cinfo = params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
        cname = str(cinfo.get("name") or "").strip() or "MCP 客户端"
        cver = str(cinfo.get("version") or "").strip()
        with _SESSION_LOCK:
            _SESSION_STATE["client_name"] = _sanitize_text(cname)[:48]
            _SESSION_STATE["client_version"] = _sanitize_text(cver)[:24]
        _write_session_heartbeat(notify=True)
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": client_ver if client_ver.startswith("2024-") or client_ver.startswith("2025-") else PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFS}}

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        handler = TOOL_HANDLERS.get(tool_name)
        if handler is None:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"未知工具: {tool_name}"},
            }
        try:
            with _SESSION_LOCK:
                _SESSION_STATE["tool_calls"] = int(_SESSION_STATE.get("tool_calls", 0)) + 1
                _SESSION_STATE["last_tool"] = tool_name
                _SESSION_STATE["last_call_at"] = time.time()
            _write_session_heartbeat(notify=True)
            with contextlib.redirect_stdout(sys.stderr):
                data = handler(arguments if isinstance(arguments, dict) else {})
            text = json.dumps(data, ensure_ascii=False, indent=2)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": text}],
                    "isError": False,
                },
            }
        except Exception as exc:
            err_text = _sanitize_text(str(exc))
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"执行失败: {err_text}"}],
                    "isError": True,
                },
            }

    if req_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"不支持的方法: {method}"},
    }


def main() -> None:
    _start_session_heartbeat()
    transport = _StdioTransport()
    try:
        while True:
            try:
                req = transport.read_message()
            except Exception as exc:
                sys.stderr.write(f"[rime_mcp] parse error: {exc}\n")
                sys.stderr.flush()
                continue
            if req is None:
                break
            resp = _handle_request(req)
            if resp is not None:
                transport.write_message(resp)
    finally:
        _remove_session_heartbeat()


if __name__ == "__main__":
    main()
