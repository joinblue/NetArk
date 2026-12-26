#!/usr/bin/env python3
"""NetArk Codebook Delta Refresh & Normalized Hash Engine (schemas/codebook_delta.py).

Governing Node: 500.SHARD_CODEBOOK_DELTA_REFRESH.v1 (parent: 200.TOKEN_EFFICIENCY_AND_GUARD_MODULARIZATION_MASTER.v1).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MAX_DELTA_ITEMS = 12
MAX_DELTA_RATIO = 0.35
SLIM_SUBAGENT_MAX_CHARS = 1200
REFRESH_NOTICE = "> 🔄 [Codebook Refresh] 本份取代先前 Map（僅列異動項目，未列項目沿用前版），舊短代碼以本份為準。"
_STATIC_PREFIXES = ("@R ", "[HYG-AST]", "[HYG-DEBUG]", "[DELEGATE]", "💡 [Lookup Rule]")
_EDGE_SPLIT_RE = re.compile(r"\s+(?:<|=>|->)\s+")
_LINE_RANGE_RE = re.compile(r"\(L\d+-(\d+)\)\s*$")
_COMPACTION_FLAGS = ("compacted", "isCompacted", "postCompact", "afterCompaction")


def _extract_header_meta(line: str) -> str:
    m = re.search(r"\((Nodes:[^)]+)\)", line) or re.search(r"\(([^)]+)\)", line)
    if m:
        return m.group(1).strip()
    return re.sub(r"\s*(?:Turn-1 Frozen Codebook Map|Codebook Map · Refresh)\s*", " ", line).strip()


def _normalize_script_token(token: str) -> Tuple[str, str, str]:
    raw = token.strip()
    key = raw.split("=", 1)[0].strip() if "=" in raw else raw
    m = _LINE_RANGE_RE.search(raw)
    if not m:
        return key, raw, raw
    line_count = int(m.group(1))
    bucket = "ok" if line_count <= 400 else ("warn400" if line_count <= 550 else "over550")
    return key, _LINE_RANGE_RE.sub(f"[{bucket}]", raw), raw


def _parse_node_line(stripped: str, nodes: Dict[str, str], meta: Dict[str, str]) -> None:
    if stripped == "(none)":
        return
    if stripped.startswith("310_wiki:"):
        meta["310_wiki"] = stripped
        return
    if stripped.startswith("folded:"):
        meta["folded"] = stripped
        return
    if stripped.startswith("[Active Blueprint & Shards]"):
        meta["active_shards"] = stripped
        return
    for tok in stripped.split(" | "):
        item = tok.strip()
        if "=" in item:
            nodes[item.split("=", 1)[0].strip()] = item


def _parse_script_line(stripped: str, scripts_norm: Dict[str, str], scripts_raw: Dict[str, str]) -> None:
    if stripped == "(none)":
        return
    for tok in stripped.split(" | "):
        item = tok.strip()
        if not item:
            continue
        key, norm, raw = _normalize_script_token(item)
        scripts_norm[key] = norm
        scripts_raw[key] = raw


def _parse_graph_line(stripped: str, graph: Dict[str, str]) -> None:
    m = re.match(r"^\[(DAG|SYN|AST)\]\s*(.*)$", stripped)
    if not m:
        return
    tag, body = m.group(1), m.group(2).strip()
    if not body or body == "(none)":
        return
    for edge in body.split(" | "):
        item = edge.strip()
        if not item:
            continue
        src = _EDGE_SPLIT_RE.split(item, maxsplit=1)[0].strip()
        graph[f"{tag}:{src}"] = f"[{tag}] {item}"


def extract_codebook_snapshot(compact_text: str) -> Dict[str, Any]:
    """Extract normalized @M/@C/@G snapshot entries from compact codebook text."""
    header, dirs, section = "", "", ""
    nodes: Dict[str, str] = {}
    meta: Dict[str, str] = {}
    scripts_norm: Dict[str, str] = {}
    scripts_raw: Dict[str, str] = {}
    graph: Dict[str, str] = {}
    for raw_line in (compact_text or "").splitlines():
        stripped = raw_line.strip()
        if not stripped or any(stripped.startswith(p) for p in _STATIC_PREFIXES):
            continue
        if stripped.startswith("## "):
            header = _extract_header_meta(stripped)
        elif stripped.startswith("@D "):
            dirs = stripped
        elif stripped.startswith("@M "):
            section = "M"
        elif stripped.startswith("@C "):
            section = "C"
        elif stripped.startswith("@G "):
            section = "G"
        elif section == "M":
            _parse_node_line(stripped, nodes, meta)
        elif section == "C":
            _parse_script_line(stripped, scripts_norm, scripts_raw)
        elif section == "G":
            _parse_graph_line(stripped, graph)
    return {
        "header": header,
        "dirs": dirs,
        "nodes": nodes,
        "meta": meta,
        "scripts_norm": scripts_norm,
        "scripts_raw": scripts_raw,
        "graph": graph,
    }


def is_valid_snapshot(snapshot: Any) -> bool:
    """Return True when snapshot has well-typed structured codebook fields."""
    if not isinstance(snapshot, dict):
        return False
    for key in ("nodes", "scripts_norm", "graph"):
        if not isinstance(snapshot.get(key), dict):
            return False
    for key in ("header", "dirs"):
        if not isinstance(snapshot.get(key, ""), str):
            return False
    if snapshot.get("meta") is not None and not isinstance(snapshot.get("meta"), dict):
        return False
    if snapshot.get("scripts_raw") is not None and not isinstance(snapshot.get("scripts_raw"), dict):
        return False
    return True


def compute_codebook_hash_key(snapshot: Dict[str, Any]) -> str:
    """Compute stable hash16 ignoring static rules and within-bucket @C line drift."""
    payload = {
        "header": snapshot.get("header", ""),
        "dirs": snapshot.get("dirs", ""),
        "nodes": snapshot.get("nodes", {}),
        "meta": snapshot.get("meta", {}),
        "scripts": snapshot.get("scripts_norm", {}),
        "graph": snapshot.get("graph", {}),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _diff_section(
    kind: str,
    prev_map: Dict[str, Any],
    curr_map: Dict[str, Any],
    prev_disp: Optional[Dict[str, Any]] = None,
    curr_disp: Optional[Dict[str, Any]] = None,
) -> Tuple[List[str], int, int, int]:
    p_disp = prev_disp if isinstance(prev_disp, dict) else prev_map
    c_disp = curr_disp if isinstance(curr_disp, dict) else curr_map
    lines: List[str] = []
    n_add = n_mod = n_rem = 0
    for key, val in curr_map.items():
        if key not in prev_map:
            lines.append(f"+{kind} {c_disp.get(key, val)}")
            n_add += 1
        elif prev_map[key] != val:
            lines.append(f"~{kind} {c_disp.get(key, val)}")
            n_mod += 1
    for key, val in prev_map.items():
        if key not in curr_map:
            lines.append(f"-{kind} {p_disp.get(key, val)}")
            n_rem += 1
    return lines, n_add, n_mod, n_rem


def _parse_dirs_line(dirs_line: str) -> Optional[Dict[str, str]]:
    """Parse `@D (Dirs): K=path/ ...` tokens strictly; return None on malformed/space-split/duplicate tokens."""
    stripped = (dirs_line or "").strip()
    if not stripped:
        return {}
    m = re.match(r"^@D\b[^:]*:\s*(.*)$", stripped)
    if not m:
        return None
    out: Dict[str, str] = {}
    for tok in m.group(1).split():
        if "=" not in tok:
            return None
        k, v = tok.split("=", 1)
        if not k or not v or k in out:
            return None
        out[k] = f"{k}={v}"
    return out


def build_codebook_delta(
    prev_snap: Optional[Dict[str, Any]],
    curr_snap: Dict[str, Any],
    full_compact_text: str = "",
) -> Optional[str]:
    """Build compact Codebook Map · Refresh delta or return None to trigger full refresh."""
    if not is_valid_snapshot(prev_snap) or not is_valid_snapshot(curr_snap):
        return None
    assert prev_snap is not None
    prev_nodes, curr_nodes = prev_snap["nodes"], curr_snap["nodes"]
    prev_sn, curr_sn = prev_snap["scripts_norm"], curr_snap["scripts_norm"]
    total_base = len(prev_nodes) + len(prev_sn)
    if total_base == 0 or (len(curr_nodes) + len(curr_sn)) == 0:
        return None
    prev_dirs_raw, curr_dirs_raw = prev_snap.get("dirs", ""), curr_snap.get("dirs", "")
    prev_dirs, curr_dirs = _parse_dirs_line(prev_dirs_raw), _parse_dirs_line(curr_dirs_raw)
    if prev_dirs is None or curr_dirs is None or (bool(prev_dirs) != bool(curr_dirs)):
        return None
    if any(k in curr_dirs and prev_dirs[k] != curr_dirs[k] for k in prev_dirs):
        return None
    d_lines, da, dm, dr = _diff_section("Dir", prev_dirs, curr_dirs)
    if prev_dirs_raw != curr_dirs_raw and not d_lines:
        return None

    n_lines, na, nm, nr = _diff_section("Node", prev_nodes, curr_nodes)
    m_lines, ma, mm, mr = _diff_section("Node", prev_snap.get("meta") or {}, curr_snap.get("meta") or {})
    s_lines, sa, sm, sr = _diff_section(
        "Script", prev_sn, curr_sn, prev_snap.get("scripts_raw"), curr_snap.get("scripts_raw")
    )
    g_lines, ga, gm, gr = _diff_section("Graph", prev_snap["graph"], curr_snap["graph"])

    n_add, n_mod, n_rem = da + na + ma + sa + ga, dm + nm + mm + sm + gm, dr + nr + mr + sr + gr
    total_diff = n_add + n_mod + n_rem
    if total_diff == 0 or total_diff > MAX_DELTA_ITEMS:
        return None
    node_diff = na + nm + nr + ma + mm + mr
    if (total_diff / total_base) > MAX_DELTA_RATIO:
        return None
    if prev_nodes and (node_diff / len(prev_nodes)) > MAX_DELTA_RATIO:
        return None

    first_line = (full_compact_text or "").splitlines()[0] if (full_compact_text or "").strip() else ""
    m_proj = re.search(r"\[([^\[\]]+?)\s+Turn-1 Frozen Codebook Map\]", first_line)
    proj_name = m_proj.group(1).strip() if m_proj and m_proj.group(1).strip() else "NetArk"
    hdr_meta = f" ({curr_snap['header']})" if curr_snap.get("header") else ""
    header_line = f"## 🧭 [{proj_name} Codebook Map · Refresh (Delta: +{n_add}/~{n_mod}/-{n_rem})]{hdr_meta}"
    return "\n".join([header_line, REFRESH_NOTICE, *d_lines, *n_lines, *m_lines, *s_lines, *g_lines])


def empty_agy_state() -> Dict[str, Any]:
    """Return a clean empty AGY session LRU state structure."""
    return {"order": [], "hashes": {}, "snapshots": {}, "inv_nums": {}}


def load_agy_state(state_file: Path) -> Dict[str, Any]:
    """Load and validate AGY session LRU state, resetting cleanly on corruption."""
    if not state_file.exists():
        return empty_agy_state()
    try:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
    except Exception:
        return empty_agy_state()
    if not isinstance(raw, dict) or not isinstance(raw.get("order"), list) or not isinstance(raw.get("hashes"), dict):
        return empty_agy_state()
    raw_snaps, raw_invs = raw.get("snapshots"), raw.get("inv_nums")
    if (raw_snaps is not None and not isinstance(raw_snaps, dict)) or (raw_invs is not None and not isinstance(raw_invs, dict)):
        return empty_agy_state()
    return {
        "order": [k for k in dict.fromkeys(raw["order"]) if isinstance(k, str)],
        "hashes": {k: v for k, v in raw["hashes"].items() if isinstance(k, str) and isinstance(v, str)},
        "snapshots": {k: v for k, v in (raw_snaps or {}).items() if isinstance(k, str) and is_valid_snapshot(v)},
        "inv_nums": {k: v for k, v in (raw_invs or {}).items() if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and v >= 0},
    }


def write_agy_state(
    state_file: Path,
    state: Dict[str, Any],
    session_key: str,
    cur_hash: str,
    curr_snap: Optional[Dict[str, Any]],
    inv_num: Optional[int],
    lru_cap: int = 32,
) -> None:
    """Persist pruned AGY session LRU state atomically."""
    order = ([k for k in state["order"] if k != session_key] + [session_key])[-lru_cap:]
    keep = set(order)
    hashes = {**{k: v for k, v in state["hashes"].items() if k in keep}, session_key: cur_hash}
    snapshots = {k: v for k, v in state["snapshots"].items() if k in keep}
    if is_valid_snapshot(curr_snap):
        snapshots[session_key] = curr_snap
    inv_nums = {k: v for k, v in state["inv_nums"].items() if k in keep}
    if inv_num is not None:
        inv_nums[session_key] = inv_num
    payload = {"order": order, "hashes": hashes, "snapshots": snapshots, "inv_nums": inv_nums}
    tmp_path = state_file.with_name(f".{state_file.name}.{os.getpid()}.tmp")
    try:
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, state_file)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def is_compacted_payload(payload: Optional[Dict[str, Any]]) -> bool:
    """Return True when hook payload indicates post-compaction context loss."""
    if not isinstance(payload, dict):
        return False
    return any(payload.get(flag) is True for flag in _COMPACTION_FLAGS) or payload.get("event") in ("PostCompact", "PreCompress")


def _is_subagent_payload(payload: Optional[Dict[str, Any]]) -> bool:
    """Return True only when payload has non-empty str conversationId != rootConversationId."""
    if not isinstance(payload, dict):
        return False
    cid, rid = payload.get("conversationId"), payload.get("rootConversationId")
    if not isinstance(cid, str) or not isinstance(rid, str):
        return False
    cid_s, rid_s = cid.strip(), rid.strip()
    return bool(cid_s and rid_s and cid_s != rid_s)


def _build_slim_subagent_text(compact: str) -> str:
    """Extract <=1200-char subagent boot text (@D + HYG rules + Lookup Rule; no @M/@C/@G/HANDOVER)."""
    if not compact:
        return ""
    header, dirs_line, hyg_lines, lookup_line = "", "", [], ""
    for raw_ln in compact.splitlines():
        stripped = raw_ln.strip()
        if not stripped:
            continue
        if not header and stripped.startswith("## "):
            header = stripped
        elif not dirs_line and stripped.startswith("@D "):
            dirs_line = stripped
        elif stripped.startswith(("[HYG-AST]", "[HYG-DEBUG]")):
            hyg_lines.append(f"  {stripped}")
        elif not lookup_line and stripped.startswith("💡 [Lookup Rule]"):
            lookup_line = stripped
    fixed = [p for p in (header, *hyg_lines, lookup_line) if p]
    if dirs_line:
        budget = SLIM_SUBAGENT_MAX_CHARS - (sum(len(p) for p in fixed) + len(fixed))
        if len(dirs_line) > budget and budget > 20:
            dirs_line = dirs_line[: budget - 4].rstrip() + " ..."
        elif budget <= 20:
            dirs_line = ""
    out = "\n".join(p for p in (header, dirs_line, *hyg_lines, lookup_line) if p)
    if len(out) > SLIM_SUBAGENT_MAX_CHARS:
        out = out[: SLIM_SUBAGENT_MAX_CHARS - 3].rstrip() + "..."
    return out


def _agy_session_keys(root: Path, payload: Optional[Dict[str, Any]]) -> Tuple[str, str, Optional[int]]:
    """Extract normalized workspace hash, conversation/session id, and non-negative invocationNum."""
    rhash = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:12]
    p = payload if isinstance(payload, dict) else {}
    conv_id = ""
    for key in ("conversationId", "conversation_id", "sessionId", "session_id"):
        val = p.get(key)
        if isinstance(val, str) and val.strip():
            conv_id = val.strip()
            break
    inv_num: Optional[int] = None
    for key in ("invocationNum", "invocation_num"):
        raw_inv = p.get(key)
        if raw_inv is None or raw_inv == "" or isinstance(raw_inv, bool) or not isinstance(raw_inv, (int, str)):
            continue
        try:
            parsed = int(raw_inv)
            if parsed < 0:
                continue
            inv_num = parsed
            break
        except (TypeError, ValueError):
            inv_num = None
    return rhash, conv_id, inv_num


def _extract_idle_session_info(root: Path, payload: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """Extract normalized `<rhash>:<conv_id>` session key and transcript path from hook payload."""
    rhash, conv_id, _ = _agy_session_keys(root, payload)
    p = payload if isinstance(payload, dict) else {}
    tp = ""
    for key in ("transcriptPath", "transcript_path"):
        val = p.get(key)
        if isinstance(val, str) and val.strip():
            tp = val.strip()
            break
    return (f"{rhash}:{conv_id}" if conv_id else ""), tp
