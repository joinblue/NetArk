#!/usr/bin/env python3
"""Cross-Host Route-B Idle Cache Brake & 0-Token Watermark Lamp (schemas/idle_cache_guard.py)."""

from __future__ import annotations

import contextlib, json, math, os, subprocess, tempfile, time
from pathlib import Path
from typing import Any, Dict, Optional

IDLE_CACHE_LRU_CAP, TAIL_SCAN_MAX_BYTES, BYPASS_WINDOW_SEC = 32, 65536, 120
DEFAULT_IDLE_TTL_SEC, DEFAULT_MIN_TOKENS, DEFAULT_LAMP_MIN_TOKENS, DEFAULT_STEP_TOKENS = 900, 250000, 100000, 50000


def _env_pos_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw.isdigit() and int(raw) > 0 else default

def default_idle_state_path() -> Path:
    return Path(tempfile.gettempdir()) / "netark_idle_cache_state.json"

def _pos_int(val: Any) -> int:
    return int(val) if not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(val) and int(val) > 0 else 0

def _valid_ts(val: Any) -> Optional[float]:
    return float(val) if not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(val) and float(val) >= 0 else None

def _extract_row_tokens(row: Dict[str, Any]) -> int:
    if row.get("type") == "PLANNER_RESPONSE":
        return _pos_int(row.get("input_tokens")) + _pos_int(row.get("cache_read_tokens"))
    usage = row.get("usage")
    if not isinstance(usage, dict):
        usage = row["message"].get("usage") if isinstance(row.get("message"), dict) else None
    if not isinstance(usage, dict): return 0
    c_val = usage.get("cache_read_input_tokens") if "cache_read_input_tokens" in usage else usage.get("cache_read_tokens")
    return _pos_int(usage.get("input_tokens")) + _pos_int(c_val)


def read_transcript_last_tokens(transcript_path: str) -> int:
    """Read at most the last 64 KB of transcript_path and return the last turn total input+cache_read tokens."""
    if not isinstance(transcript_path, str) or not (tp := transcript_path.strip()) or not (path := Path(tp)).is_file(): return 0
    try:
        start = max(0, path.stat().st_size - TAIL_SCAN_MAX_BYTES)
        with path.open("rb") as fh:
            fh.seek(start)
            chunk = fh.read(TAIL_SCAN_MAX_BYTES)
    except OSError: return 0
    if start > 0: chunk = chunk[nl + 1 :] if (nl := chunk.find(b"\n")) >= 0 else b""
    for raw in reversed(chunk.decode("utf-8", errors="ignore").splitlines()):
        if not (line := raw.strip()).startswith("{"): continue
        try: obj = json.loads(line)
        except Exception: continue  # noqa: silent-except
        if isinstance(obj, dict) and (tok := _extract_row_tokens(obj)) > 0: return tok
    return 0


def _load_idle_state(path: Path) -> Dict[str, Any]:
    if not path.is_file(): return {"order": [], "sessions": {}}
    try: raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception: return {"order": [], "sessions": {}}  # noqa: silent-except
    if not isinstance(raw, dict) or not isinstance(raw.get("sessions"), dict): return {"order": [], "sessions": {}}
    sessions = {k: dict(v) for k, v in raw["sessions"].items() if isinstance(k, str) and isinstance(v, dict)}
    raw_order = raw.get("order") if isinstance(raw.get("order"), list) else []
    order = list(dict.fromkeys(k for k in (*raw_order, *sessions.keys()) if isinstance(k, str) and k in sessions))[-IDLE_CACHE_LRU_CAP:]
    return {"order": order, "sessions": {k: sessions[k] for k in order}}

def _write_idle_state(path: Path, state: Dict[str, Any]) -> bool:
    if path.is_dir(): return False
    s_in = state.get("sessions") if isinstance(state.get("sessions"), dict) else {}
    raw_o = state.get("order") if isinstance(state.get("order"), list) else []
    order = list(dict.fromkeys(k for k in raw_o if isinstance(k, str) and k in s_in))[-IDLE_CACHE_LRU_CAP:]
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"order": order, "sessions": {k: s_in[k] for k in order}}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except Exception:  # noqa: silent-except
        with contextlib.suppress(OSError): tmp.unlink(missing_ok=True)
        return False

def _touch_and_write(path: Path, state: Dict[str, Any], key: str, rec: Dict[str, Any]) -> bool:
    state["order"] = [k for k in state["order"] if k != key] + [key]
    state["sessions"][key] = rec
    return _write_idle_state(path, state)

def _persist_lamp_bucket(session_key: str, bucket: int, state_path: Optional[Path] = None) -> bool:
    if not isinstance(session_key, str) or not (key := session_key.strip()): return False
    state = _load_idle_state(path := state_path or default_idle_state_path())
    if not isinstance((rec := state["sessions"].get(key)), dict): return False
    rec["last_lamp_bucket"] = _pos_int(bucket)
    return _touch_and_write(path, state, key, rec)

def record_session_activity(session_key: str, transcript_path: str = "", now_ts: Optional[float] = None, state_path: Optional[Path] = None) -> Dict[str, Any]:
    """Atomically record session activity (last_ts, last_tokens, started_ts) in LRU<=32 JSON state."""
    ts = time.time() if (p := (_valid_ts(now_ts) if now_ts is not None else None)) is None else p
    tokens = read_transcript_last_tokens(transcript_path) if transcript_path else 0
    if not isinstance(session_key, str) or not (key := session_key.strip()): return {"started_ts": ts, "last_ts": ts, "last_tokens": tokens}
    state = _load_idle_state(path := state_path or default_idle_state_path())
    prev = state["sessions"].get(key) or {}
    started_ts = _valid_ts(prev.get("started_ts"))
    rec: Dict[str, Any] = {**prev, "started_ts": ts if started_ts is None else started_ts, "last_ts": ts, "last_tokens": tokens if tokens > 0 else _pos_int(prev.get("last_tokens"))}
    for fld in ("warned_for_ts", "warned_at"): rec.pop(fld, None)
    _touch_and_write(path, state, key, rec)
    return dict(rec)

def evaluate_idle_cache_brake(
    session_key: str, cwd: str, payload: Optional[Dict[str, Any]] = None, *, is_subagent: bool = False,
    now_ts: Optional[float] = None, idle_ttl_sec: Optional[int] = None, min_tokens: Optional[int] = None, state_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Evaluate Route-B first-block / 120s-second-allow idle cache brake with Fail-Open safety."""
    if is_subagent or os.environ.get("NETARK_IDLE_BRAKE", "0").strip().lower() not in ("1", "true", "yes", "on") or not isinstance(session_key, str) or not (key := session_key.strip()): return {"action": "allow"}
    eff_ttl = _env_pos_int("NETARK_IDLE_TTL_SEC", DEFAULT_IDLE_TTL_SEC) if idle_ttl_sec is None else (_pos_int(idle_ttl_sec) or DEFAULT_IDLE_TTL_SEC)
    eff_min = _env_pos_int("NETARK_IDLE_MIN_TOKENS", DEFAULT_MIN_TOKENS) if min_tokens is None else (_pos_int(min_tokens) or DEFAULT_MIN_TOKENS)
    state = _load_idle_state(path := state_path or default_idle_state_path())
    if not isinstance((rec := state["sessions"].get(key)), dict) or (last_ts := _valid_ts(rec.get("last_ts"))) is None: return {"action": "allow"}
    ts = time.time() if now_ts is None else _valid_ts(now_ts)
    if ts is None or (idle_sec := int(ts - last_ts) if ts >= last_ts else 0) < eff_ttl: return {"action": "allow"}
    tp = next((v.strip() for k in ("transcriptPath", "transcript_path") if isinstance((v := payload.get(k)), str) and v.strip()), "") if isinstance(payload, dict) else ""
    last_tokens = (read_transcript_last_tokens(tp) if tp else 0) or _pos_int(rec.get("last_tokens"))
    if last_tokens <= 0 or last_tokens < eff_min: return {"action": "allow"}
    warned_for, warned_at = _valid_ts(rec.get("warned_for_ts")), _valid_ts(rec.get("warned_at"))
    if warned_for == last_ts and warned_at is not None and 0 <= (ts - warned_at) <= BYPASS_WINDOW_SEC:
        rec["last_ts"], rec["last_tokens"] = ts, last_tokens
        for fld in ("warned_for_ts", "warned_at"): rec.pop(fld, None)
        _touch_and_write(path, state, key, rec)
        return {"action": "allow", "bypassed": True}
    rec["warned_for_ts"], rec["warned_at"], rec["last_tokens"] = last_ts, ts, last_tokens
    if not _touch_and_write(path, state, key, rec): return {"action": "allow"}
    msg = (
        f"🧊 [NetArk 放冷剎車] 本對話已閒置 {max(1, idle_sec // 60)} 分鐘（水位約 {max(1, round(last_tokens / 1000))}K tokens，快取已過期）。\n"
        "• 已更新 HANDOVER.md：直接開新對話接手。\n"
        "• 有未落盤討論／進度：快取已冷無切模損失，建議暫切輕量模型（如 Flash / Haiku）於 120 秒內發「請整理本局討論與進度更新至 HANDOVER.md（不改程式碼）」，落盤後再開新局切回主模型。\n"
        "• 原地續聊：120 秒內再發一次即放行。"
    )
    return {"action": "terminate", "user_message": msg, "idle_sec": idle_sec, "last_tokens": last_tokens}

def _has_workspace_changes(root: Path, started_ts: float) -> bool:
    if not (root / ".git").exists(): return False
    try:
        st = subprocess.run(["git", "status", "--porcelain"], cwd=str(root), capture_output=True, text=True, timeout=2, check=False)
        if st.returncode == 0 and st.stdout.strip(): return True
        lg = subprocess.run(["git", "log", "-1", "--format=%ct"], cwd=str(root), capture_output=True, text=True, timeout=2, check=False)
        return lg.returncode == 0 and lg.stdout.strip().isdigit() and float(lg.stdout.strip()) >= started_ts
    except (OSError, subprocess.SubprocessError): return False

def build_handover_watermark_lamp(cwd: str, last_tokens: int, session_rec: Dict[str, Any], *, min_tokens: int = DEFAULT_LAMP_MIN_TOKENS, step_tokens: int = DEFAULT_STEP_TOKENS) -> Optional[str]:
    """Return a 1-line 0-token Chinese handover reminder when crossing a new token bucket with stale HANDOVER."""
    tok = _pos_int(last_tokens)
    if tok < min_tokens or isinstance(step_tokens, bool) or step_tokens <= 0 or not isinstance(session_rec, dict) or not isinstance(cwd, str) or not cwd.strip(): return None
    bucket = min_tokens + ((tok - min_tokens) // step_tokens) * step_tokens
    if _pos_int(session_rec.get("last_lamp_bucket")) >= bucket: return None
    started_ts = _valid_ts(session_rec.get("started_ts"))
    if started_ts is None: started_ts = _valid_ts(session_rec.get("last_ts"))
    if started_ts is None: return None
    root = Path(cwd).resolve()
    try: ho_mtime = ho.stat().st_mtime if (ho := root / "memory" / "episodic" / "HANDOVER.md").is_file() else -1.0
    except OSError: return None
    if ho_mtime >= started_ts or not _has_workspace_changes(root, started_ts): return None
    session_rec["last_lamp_bucket"] = bucket
    return f"💡 [水位提醒 {max(1, round(tok / 1000))}K] 本局已有異動且 HANDOVER.md 尚未更新，建議適時更新交接檔以利開新局省快取。"
