#!/usr/bin/env python3
"""NetArk AGY CLI Transcript Cache & Attribution Auditor (Pure Python Stdlib; specs 500_22 & 500_23)."""

from __future__ import annotations

import argparse, hashlib, json, math, re, sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from schemas.transcript_auditor_report import format_compare_report, format_list_report, format_single_report  # noqa: E402

DEFAULT_BRAIN_ROOT = Path.home() / ".gemini" / "antigravity-cli" / "brain"
MAX_FULL_BYTES, MAX_SUBAGENT_DEPTH, TURN1_CHARS_PER_TOKEN = 25 * 1024 * 1024, 4, 3.0
MIN_LIST_LIMIT, MAX_LIST_LIMIT, VALID_ACTIONS = 1, 100, ("single", "compare", "list")
MAP_BUCKETS = ("hook:codebook_map", "hook:codebook_refresh")
LIST_KEYS = (
    "calls", "equiv_cost", "cache_hit_pct", "clean_in", "clean_in_per_call", "clean_in_per_output",
    "netark_tax_tokens", "netark_tax_pct", "read_file_count", "read_file_avg_chars", "netark_query_count", "subagent_count",
)
DENIAL_PREFIXES = ("Encountered error", "tool call denied by pre-tool hook:", "denied by pre-tool hook:")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
GUARD_DENIAL_RE = re.compile(r"denied by pre-tool hook:[^\n]*\[NetArk[^\]]*\|\s*([A-Z0-9_-]+)\]")


def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None: return default
    try: return int(val)
    except (ValueError, TypeError): return default


def _clamp_limit(limit: Any) -> int:
    if isinstance(limit, bool): raise ValueError("limit must be an integer")
    try: return max(MIN_LIST_LIMIT, min(MAX_LIST_LIMIT, int(limit)))
    except (ValueError, TypeError) as exc: raise ValueError(f"Invalid limit value: {limit!r}") from exc


def _is_sensitive_path(path: Path) -> bool:
    return any((low := p.lower()).startswith(".env") or low == "auth.json" or "vault" in low for p in path.parts)


def _extract_tool_names(entry: Dict[str, Any]) -> List[str]:
    tcs = entry.get("tool_calls")
    return [str(tc.get("name") or "unknown") for tc in tcs if isinstance(tc, dict)] if isinstance(tcs, list) else []


def equiv_cost(uncached_in: int, cache_read: int, output: int) -> float:
    """700_11 cost model: Uncached=1.0x, CacheRead=0.1x, Output=5.0x."""
    return float(uncached_in) + 0.1 * float(cache_read) + 5.0 * float(output)


def _parse_iso_epoch(ts: Any) -> Optional[float]:
    """Parse RFC 3339 / ISO-8601 timestamp string to UTC epoch seconds, or None on invalid input."""
    if not isinstance(ts, str) or not (s := ts.strip()):
        return None
    norm = re.sub(r"(\.\d+)", lambda m: (m.group(1) + "000000")[:7], f"{s[:-1]}+00:00" if s.endswith(("Z", "z")) else s, count=1)
    try:
        dt = datetime.fromisoformat(norm)
    except (ValueError, TypeError, OverflowError):
        return None
    return (dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt).timestamp()


def _classify_bust_reason(prev_ts: Optional[float], curr_ts: Optional[float], idle_threshold_sec: float = 300.0) -> str:
    """Classify non-model-switch cache bust: idle_ttl_timeout | active_prefix_eviction | unknown_bust."""
    if any(v is None or isinstance(v, bool) for v in (prev_ts, curr_ts, idle_threshold_sec)):
        return "unknown_bust"
    try:
        p_val, c_val, thresh = float(prev_ts), float(curr_ts), float(idle_threshold_sec)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return "unknown_bust"
    if not all(math.isfinite(x) for x in (p_val, c_val, thresh)) or thresh < 0.0:
        return "unknown_bust"
    gap = c_val - p_val
    return "unknown_bust" if (not math.isfinite(gap) or gap < 0.0) else ("idle_ttl_timeout" if gap >= thresh else "active_prefix_eviction")


def _resolve_full_path(tp: Path, base_res: Optional[Path] = None) -> Optional[Path]:
    fp = tp.with_name("transcript_full.jsonl")
    if not (fp.exists() or fp.is_symlink()): return None
    fp_res = fp.resolve()
    if _is_sensitive_path(fp_res) or (base_res is not None and not fp_res.is_relative_to(base_res)):
        raise ValueError(f"Unsafe transcript_full.jsonl target: {fp}")
    return fp_res if fp_res.is_file() else None


def resolve_transcript_path(target: str, brain_root: Optional[Path] = None) -> Tuple[str, Path, Optional[Path]]:
    """Safely resolve a conversation UUID, brain dir, or .jsonl path (fail-closed)."""
    if not isinstance(target, str) or not (raw := target.strip()) or raw in {".", ".."}:
        raise ValueError("Empty or invalid transcript target")
    cand = Path(raw).expanduser()
    if ".." in cand.parts or _is_sensitive_path(cand): raise ValueError(f"Rejected unsafe transcript target: {raw}")
    if cand.is_absolute() and cand.is_file():
        res = cand.resolve()
        if _is_sensitive_path(res) or cand.suffix != ".jsonl" or res.suffix != ".jsonl": raise ValueError(f"Rejected unsafe transcript file: {cand.name}")
        return (cand.parent.parent.parent.name if cand.parent.name == "logs" else cand.stem), res, _resolve_full_path(cand)
    base = cand if cand.is_absolute() else (DEFAULT_BRAIN_ROOT if brain_root is None else Path(brain_root).expanduser())
    base_res, conv_id = base.resolve(), (cand.name if cand.is_absolute() else raw)
    tp = (cand if cand.is_absolute() else base / raw) / ".system_generated" / "logs" / "transcript.jsonl"
    tp_res = tp.resolve()
    if not tp_res.is_relative_to(base_res) or _is_sensitive_path(tp_res): raise ValueError(f"Target escapes brain_root: {raw}")
    if not tp_res.is_file(): raise FileNotFoundError(f"Transcript not found for target: {raw}")
    return conv_id, tp_res, _resolve_full_path(tp, base_res)


def _stamp_content_meta(obj: Dict[str, Any], text: str) -> None:
    obj.update(_full_len=len(text), _full_hash=hashlib.sha256(text.encode("utf-8")).hexdigest()[:16], _full_head=text[:200])


def _hydrate_truncated_lines(entries: List[Dict[str, Any]], full_path: Optional[Path]) -> None:
    needed = {int(e["_line_idx"]): e for e in entries if isinstance(e.get("truncated_fields"), list) and "content" in e["truncated_fields"]}
    if not needed or not full_path or not full_path.is_file() or full_path.stat().st_size > MAX_FULL_BYTES: return
    with full_path.open("r", encoding="utf-8", errors="replace") as fh:
        for idx, raw in enumerate(fh):
            if (entry := needed.get(idx)) is None: continue
            try: obj = json.loads(raw)
            except json.JSONDecodeError: continue
            if isinstance(obj, dict): _stamp_content_meta(entry, "" if obj.get("content") is None else str(obj.get("content")))


def load_entries(tp: Path, full_path: Optional[Path]) -> List[Dict[str, Any]]:
    """Load transcript.jsonl; fail-fast if wholly corrupt, degrade on stray bad lines."""
    entries, corrupt = [], 0
    with tp.open("r", encoding="utf-8", errors="replace") as fh:
        for idx, raw in enumerate(fh):
            if not (stripped := raw.strip()): continue
            try: obj = json.loads(stripped)
            except json.JSONDecodeError: obj = None
            if not isinstance(obj, dict): corrupt += 1; continue
            obj["_line_idx"] = idx
            _stamp_content_meta(obj, "" if obj.get("content") is None else str(obj.get("content")))
            entries.append(obj)
    if corrupt > 0 and not entries: raise ValueError(f"Corrupt JSONL in {tp.name}: {corrupt} invalid line(s)")
    _hydrate_truncated_lines(entries, full_path)
    return entries


def classify_system_message(entry: Dict[str, Any]) -> str:
    src, head = str(entry.get("source") or ""), f"{entry.get('_full_head') or ''} {str(entry.get('content') or '')[:300]}"
    if "NetArk Turn-1" in head or "Codebook" in head or "@D (Dirs):" in head: return "hook:codebook_map"
    if "Code-to-Spec Drift Alert" in head or "源碼變更連動警報" in head: return "hook:drift_alert"
    if src == "SYSTEM_SDK" or "injected by a " in head: return "hook:other"
    return "system:async_wakeup" if ("sender=" in head or "Task id" in head) else "system:other"


def extract_subagent_ids(entries: List[Dict[str, Any]], self_id: str) -> List[str]:
    found, seen, pending_tools = [], {self_id}, []
    for e in entries:
        etype = e.get("type")
        if etype == "PLANNER_RESPONSE": pending_tools = _extract_tool_names(e); continue
        if etype != "GENERIC": continue
        tname, content = (pending_tools.pop(0) if pending_tools else ""), str(e.get("content") or "")
        if tname != "invoke_subagent" or "conversationId" not in content: continue
        for uid in UUID_RE.findall(content):
            if uid not in seen: seen.add(uid); found.append(uid)
    return found


def _extract_guard_denials(content: str) -> Set[str]:
    head = content.splitlines()[:3]
    if any(ln.startswith("Showing lines ") for ln in head): return set()
    return {m.group(1) for ln in head if ln.lstrip().startswith(DENIAL_PREFIXES) for m in GUARD_DENIAL_RE.finditer(ln)}


def _collect_attribution(pending: List[Tuple[str, int]], delta_tok: int, b_tok: Dict[str, float], b_ch: Dict[str, int]) -> None:
    total_ch = sum(ch for _, ch in pending)
    for label, ch in pending: b_ch[label] += ch
    if total_ch > 0 and delta_tok > 0:
        for label, ch in pending: b_tok[label] += delta_tok * (ch / total_ch)


def _new_accumulator() -> Dict[str, Any]:
    return {
        "tot_in": 0, "tot_cache": 0, "tot_out": 0, "max_ctx": 0, "calls": 0, "prev_ctx": 0, "prev_out": 0, "prev_model": "", "prev_ts": None,
        "saw_checkpoint": False, "models": defaultdict(int), "busts": [], "compactions": [], "codebook_hashes": [], "guard_blocks": defaultdict(int),
        "tool_counts": defaultdict(int), "bucket_tokens": defaultdict(float), "bucket_chars": defaultdict(int), "pending_tools": [], "pending_inputs": [],
    }


def _handle_non_planner(entry: Dict[str, Any], st: Dict[str, Any]) -> None:
    etype, step = entry.get("type"), _safe_int(entry.get("step_index"), -1)
    if etype == "CHECKPOINT": st["saw_checkpoint"] = True
    elif etype == "USER_INPUT": st["pending_inputs"].append(("user:prompt", int(entry["_full_len"])))
    elif etype == "SYSTEM_MESSAGE":
        cat = classify_system_message(entry)
        st["pending_inputs"].append((cat, int(entry["_full_len"])))
        if cat == "hook:codebook_map": st["codebook_hashes"].append((step, int(entry["_full_len"]), str(entry["_full_hash"])))
    elif etype == "GENERIC":
        tname = st["pending_tools"].pop(0) if st["pending_tools"] else "unknown_tool"
        st["pending_inputs"].append((f"tool:{tname}", int(entry["_full_len"])))
        for rule in _extract_guard_denials(str(entry.get("content") or "")): st["guard_blocks"][rule] += 1


def _handle_planner(entry: Dict[str, Any], st: Dict[str, Any]) -> None:
    step = _safe_int(entry.get("step_index"), -1)
    ni, cr, oo = (max(0, _safe_int(entry.get(k), 0)) for k in ("input_tokens", "cache_read_tokens", "output_tokens"))
    model, ctx, prev_ctx, curr_ts = str(entry.get("model") or "unknown"), cr + ni, st["prev_ctx"], _parse_iso_epoch(entry.get("created_at"))
    st["calls"], st["tot_in"], st["tot_cache"], st["tot_out"] = st["calls"] + 1, st["tot_in"] + ni, st["tot_cache"] + cr, st["tot_out"] + oo
    st["max_ctx"], st["models"][model], delta = max(st["max_ctx"], ctx), st["models"][model] + 1, 0
    if (st["saw_checkpoint"] or (prev_ctx > 50_000 and ctx < prev_ctx * 0.55)) and prev_ctx > 0:
        st["compactions"].append({"step": step, "from_ctx": prev_ctx, "to_ctx": ctx})
        st["saw_checkpoint"] = False
    elif prev_ctx > 0 and cr < prev_ctx - 5_000:
        cause = "model_switch" if (st["prev_model"] and model != st["prev_model"]) else "prefix_or_ttl_bust"
        prev_ts = st["prev_ts"]
        gap = round(curr_ts - prev_ts, 6) if (prev_ts is not None and curr_ts is not None and curr_ts >= prev_ts) else None
        cat = "model_switch" if cause == "model_switch" else _classify_bust_reason(prev_ts, curr_ts)
        st["busts"].append({"step": step, "dropped_tokens": prev_ctx - cr, "prev_ctx": prev_ctx, "cache_read": cr, "new_in": ni,
                            "cause": cause, "bust_category": cat, "idle_gap_sec": gap, "model": model})
    elif prev_ctx == 0:
        delta = min(ni, int(sum(ch for _, ch in st["pending_inputs"]) / TURN1_CHARS_PER_TOKEN))
        if ni > delta: st["bucket_tokens"]["system:host_prompt_and_tools"] += ni - delta
    else:
        delta = max(0, ni - st["prev_out"])
    _collect_attribution(st["pending_inputs"], delta, st["bucket_tokens"], st["bucket_chars"])
    st["pending_inputs"], st["pending_tools"] = [], _extract_tool_names(entry)
    for tn in st["pending_tools"]: st["tool_counts"][tn] += 1
    st["prev_ctx"], st["prev_out"], st["prev_model"], st["prev_ts"] = ctx, oo, model, curr_ts


def _core_metrics(calls: int, uncached: int, cache: int, out: int, bust: int, tax: float, rf_cnt: int, rf_chars: int,
                  nq_cnt: int, clean_in: Optional[int] = None, idle_bust: int = 0, active_bust: int = 0) -> Dict[str, Any]:
    eq = equiv_cost(uncached, cache, out)
    c_in, tax_r = (max(0, uncached - bust) if clean_in is None else max(0, clean_in)), round(tax, 1)
    return {
        "calls": calls, "uncached_in": uncached, "cache_read": cache, "output": out, "equiv_cost": round(eq, 1),
        "cache_hit_pct": round((cache / max(1, uncached + cache)) * 100.0, 2), "cache_bust_dropped_tokens": bust,
        "avg_new_in_per_call": round(uncached / calls, 1) if calls > 0 else 0.0, "idle_ttl_dropped_tokens": idle_bust,
        "active_eviction_dropped_tokens": active_bust, "clean_in": c_in, "netark_tax_tokens": tax_r,
        "clean_in_per_call": round(c_in / calls, 1) if calls > 0 else 0.0, "read_file_count": rf_cnt,
        "clean_in_per_output": round(c_in / out, 2) if out > 0 else 0.0, "read_file_chars": rf_chars,
        "netark_tax_pct": round(tax_r / c_in * 100.0, 2) if c_in > 0 else 0.0, "netark_query_count": nq_cnt,
        "read_file_avg_chars": round(rf_chars / rf_cnt, 1) if rf_cnt > 0 else 0.0,
    }


def _summarize_step_events(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    st = _new_accumulator()
    for e in entries: (_handle_planner if e.get("type") == "PLANNER_RESPONSE" else _handle_non_planner)(e, st)
    seen_cb: Set[str] = set()
    dup_cb = sum(1 for _, _, h in st["codebook_hashes"] if h in seen_cb or seen_cb.add(h))  # type: ignore[func-returns-value]
    bust_cost = sum(b["dropped_tokens"] for b in st["busts"])
    idle_bust = sum(b["dropped_tokens"] for b in st["busts"] if b["bust_category"] == "idle_ttl_timeout")
    active_bust = sum(b["dropped_tokens"] for b in st["busts"] if b["bust_category"] == "active_prefix_eviction")
    tax = sum(v for k, v in st["bucket_tokens"].items() if k.startswith("hook:") or (k.startswith("tool:") and "netark" in k.lower()))
    nq_cnt = sum(int(v) for k, v in st["tool_counts"].items() if "netark_query" in k.lower())
    core = _core_metrics(st["calls"], st["tot_in"], st["tot_cache"], st["tot_out"], bust_cost, tax,
                         int(st["tool_counts"].get("read_file", 0)), int(st["bucket_chars"].get("tool:read_file", 0)),
                         nq_cnt, None, idle_bust, active_bust)
    eq = max(1.0, core["equiv_cost"])
    core.update(steps=len(entries), models=dict(st["models"]), max_ctx=st["max_ctx"], compactions=st["compactions"], cache_busts=st["busts"],
                cache_bust_cost_pct=round(bust_cost / eq * 100.0, 2), output_cost_pct=round((5.0 * st["tot_out"]) / eq * 100.0, 2),
                codebook_injections=len(st["codebook_hashes"]), codebook_duplicate_injections=dup_cb, guard_blocks=dict(st["guard_blocks"]),
                codebook_total_chars=sum(ch for _, ch, _ in st["codebook_hashes"]),
                tool_counts=dict(sorted(st["tool_counts"].items(), key=lambda kv: -kv[1])),
                attribution_tokens={k: round(v, 1) for k, v in sorted(st["bucket_tokens"].items(), key=lambda kv: -kv[1])},
                attribution_chars=dict(sorted(st["bucket_chars"].items(), key=lambda kv: -kv[1])))
    return core


def _build_combined_metrics(m: Dict[str, Any], subagents: List[Dict[str, Any]]) -> Dict[str, Any]:
    s_sum = lambda k: m[k] + sum(s["combined"][k] for s in subagents)
    comb = _core_metrics(s_sum("calls"), s_sum("uncached_in"), s_sum("cache_read"), s_sum("output"), s_sum("cache_bust_dropped_tokens"),
                         s_sum("netark_tax_tokens"), s_sum("read_file_count"), s_sum("read_file_chars"), s_sum("netark_query_count"),
                         s_sum("clean_in"), s_sum("idle_ttl_dropped_tokens"), s_sum("active_eviction_dropped_tokens"))
    sub_eq, map_ch, map_tok = sum(s["combined"]["equiv_cost"] for s in subagents), 0, 0.0
    for s in subagents:
        ch = sum(int(s["main"]["attribution_chars"].get(k, 0)) for k in MAP_BUCKETS)
        tok = sum(float(s["main"]["attribution_tokens"].get(k, 0.0)) for k in MAP_BUCKETS)
        map_ch += ch + int(s["combined"]["subagent_map_tax_chars"])
        map_tok += (tok if tok > 0.0 else ch / TURN1_CHARS_PER_TOKEN) + float(s["combined"]["subagent_map_tax_tokens"])
    comb.update(subagent_count=sum(1 + s["combined"]["subagent_count"] for s in subagents), subagent_map_tax_chars=map_ch,
                subagent_equiv_share_pct=round((sub_eq / comb["equiv_cost"]) * 100.0, 2) if comb["equiv_cost"] > 0 else 0.0,
                subagent_map_tax_tokens=round(map_tok, 1))
    return comb


def analyze_conversation(target: str, brain_root: Optional[Path] = None, include_subagents: bool = True,
                         visited: Optional[Set[str]] = None, max_depth: int = MAX_SUBAGENT_DEPTH, _depth: int = 0) -> Dict[str, Any]:
    """Analyze a conversation and recursively roll up spawned subagents."""
    root = DEFAULT_BRAIN_ROOT if brain_root is None else Path(brain_root).expanduser()
    conv_id, tp, fp = resolve_transcript_path(target, root)
    visited = set() if visited is None else visited
    visited.add(conv_id)
    entries = load_entries(tp, fp)
    metrics, subagents = _summarize_step_events(entries), []
    if include_subagents and _depth < max_depth:
        for cid in extract_subagent_ids(entries, conv_id):
            if cid in visited: continue
            try: subagents.append(analyze_conversation(cid, root, True, visited, max_depth, _depth + 1))
            except (FileNotFoundError, ValueError): continue
    comb = _build_combined_metrics(metrics, subagents)
    return {"conv_id": conv_id, "transcript_path": str(tp), "equiv_cost": comb["equiv_cost"], "main": metrics, "subagents": subagents, "combined": comb}


def list_recent_data(brain_root: Path, limit: int, include_subagents: bool = True) -> Dict[str, Any]:
    clamped = _clamp_limit(limit)
    if not brain_root.is_dir(): raise FileNotFoundError(f"Brain root not found: {brain_root}")
    cands = sorted(((tp.stat().st_mtime, d.name) for d in brain_root.iterdir()
                    if (tp := d / ".system_generated" / "logs" / "transcript.jsonl").is_file()), reverse=True)
    items: List[Dict[str, Any]] = []
    for _, cid in cands:
        if len(items) >= clamped: break
        try: rep = analyze_conversation(cid, brain_root, include_subagents=include_subagents)
        except (FileNotFoundError, ValueError): continue
        items.append({"conv_id": cid, "max_ctx": rep["main"]["max_ctx"], **{k: rep["combined"][k] for k in LIST_KEYS}})
    return {"limit": clamped, "count": len(items), "items": items}


def list_recent(brain_root: Optional[Path] = None, limit: int = 10, include_subagents: bool = True) -> str:
    """List recent conversations as a Markdown table with de-noised metrics."""
    return format_list_report(list_recent_data(DEFAULT_BRAIN_ROOT if brain_root is None else Path(brain_root).expanduser(), limit, include_subagents))


def run_transcript_audit_action(action: str, target: str = "", compare_b: str = "", limit: int = 10,
                                include_subagents: bool = True, brain_root: Optional[Path] = None) -> Dict[str, Any]:
    """Unified read-only MCP entry point for single, compare, and list audits."""
    if not isinstance(action, str) or action not in VALID_ACTIONS:
        return {"ok": False, "error": f"Invalid action {action!r}. Expected one of {VALID_ACTIONS}."}
    root = Path(brain_root).expanduser() if brain_root is not None else DEFAULT_BRAIN_ROOT
    try:
        if action == "list":
            data, md = (d := list_recent_data(root, limit, include_subagents)), format_list_report(d)
        elif not isinstance(target, str) or not target.strip():
            return {"ok": False, "error": "Invalid or missing string parameter: target"}
        elif action == "single":
            data, md = (r := analyze_conversation(target, root, include_subagents)), format_single_report(r)
        elif not isinstance(compare_b, str) or not compare_b.strip():
            return {"ok": False, "error": "Invalid or missing string parameter: compare_b"}
        else:
            ra, rb = analyze_conversation(target, root, include_subagents), analyze_conversation(compare_b, root, include_subagents)
            data, md = {"A": ra, "B": rb}, format_compare_report(ra, rb)
        return {"ok": True, "action": action, "data": data, "markdown": md}
    except (FileNotFoundError, ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="NetArk AGY transcript.jsonl cache & attribution auditor")
    ap.add_argument("--conv", help="Conversation UUID or path"); ap.add_argument("--compare", nargs=2, metavar=("A", "B"))
    ap.add_argument("--list", type=int, nargs="?", const=10); ap.add_argument("--no-subagents", action="store_true")
    ap.add_argument("--json", action="store_true"); ap.add_argument("--brain-root", default=str(DEFAULT_BRAIN_ROOT))
    args = ap.parse_args(argv)
    root, inc = Path(args.brain_root).expanduser(), not args.no_subagents
    if args.list is not None: res = run_transcript_audit_action("list", limit=args.list, include_subagents=inc, brain_root=root)
    elif args.compare: res = run_transcript_audit_action("compare", target=args.compare[0], compare_b=args.compare[1], include_subagents=inc, brain_root=root)
    elif args.conv: res = run_transcript_audit_action("single", target=args.conv, include_subagents=inc, brain_root=root)
    else: ap.print_help(); return 1
    out = (json.dumps(res["data"] if res["ok"] else res, ensure_ascii=False, indent=2) if args.json
           else (res["markdown"] if res["ok"] else f"Error: {res['error']}"))
    print(out, file=sys.stdout if res["ok"] else sys.stderr)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
