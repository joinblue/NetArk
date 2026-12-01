#!/usr/bin/env python3
"""NetArk Direct Read & Context Map Bound Guard (read_guard.py).

Governing Node: 500.SHARD_GUARD_REMEDIATION_AND_READ_GUARD_SPLIT.v1 (parent: 200.TOKEN_EFFICIENCY_AND_GUARD_MODULARIZATION_MASTER.v1).
Pure Python stdlib read-guard state, readonly subagent lease, CONTEXT-MAP-READ-GATE, and SIDECAR-GATE enforcement.
"""

from __future__ import annotations

import fnmatch, hashlib, json, math, os, re, shlex, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

READ_TOOLS_E1: Set[str] = {"read_file", "view_file", "read"}
SHELL_TOOLS_E1: Set[str] = {"bash", "run_command", "shell", "exec_command"}


def _coerce_int(val: Any, default: Optional[int]) -> Optional[int]:
    """Coerce non-bool finite values to int, returning default on bool/None/non-finite/malformed input."""
    if val is None or val == "" or isinstance(val, bool) or (isinstance(val, float) and not math.isfinite(val)):
        return default
    try:
        return int(val)
    except (TypeError, ValueError, OverflowError):
        return default


def _coerce_float(val: Any, default: float = 0.0) -> float:
    """Coerce non-bool finite values to float, returning default on malformed or NaN/Inf input."""
    if val is None or val == "" or isinstance(val, bool):
        return default
    try:
        parsed = float(val)
        return parsed if math.isfinite(parsed) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _arg_int(args: Dict[str, Any], keys: Tuple[str, ...]) -> Optional[int]:
    for k in keys:
        parsed = _coerce_int(args.get(k), None)
        if parsed is not None:
            return parsed
    return None


def _read_guard_state_file(cwd: str = ".") -> Path:
    digest = hashlib.md5(str(Path(cwd).resolve()).encode("utf-8")).hexdigest()[:12]
    return Path("/tmp") / f"netark_read_guard_{digest}.json"


def load_read_guard_state(cwd: str = ".") -> Dict[str, Any]:
    path = _read_guard_state_file(cwd)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:  # noqa: silent-except
            pass
    return {"lease_until": 0.0, "lease_quota": 0, "slices": {}}


def save_read_guard_state(cwd: str, state: Dict[str, Any]) -> None:
    path = _read_guard_state_file(cwd)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:  # noqa: silent-except
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:  # noqa: silent-except
            pass


def grant_readonly_subagent_lease(cwd: str = ".", ttl_sec: int = 180, quota: int = 15) -> None:
    """Grant a temporary read-guard lease so readonly subagents can digest large files."""
    state = load_read_guard_state(cwd)
    state["lease_until"] = time.time() + ttl_sec
    state["lease_quota"] = quota
    state.setdefault("slices", {})
    save_read_guard_state(cwd, state)


def consume_readonly_subagent_lease(cwd: str = ".") -> bool:
    """Consume one read unit if a valid, unexpired readonly subagent lease exists."""
    state = load_read_guard_state(cwd)
    lease_until = _coerce_float(state.get("lease_until"), 0.0)
    lease_quota = _coerce_int(state.get("lease_quota"), 0) or 0
    if time.time() < lease_until and lease_quota > 0:
        state["lease_quota"] = lease_quota - 1
        save_read_guard_state(cwd, state)
        return True
    return False


def _parse_read_span(args: Dict[str, Any], total_lines: int) -> Tuple[int, bool]:
    s_ln, e_ln = _arg_int(args, ("StartLine", "start_line")), _arg_int(args, ("EndLine", "end_line"))
    if s_ln is not None or e_ln is not None:
        if (s_ln is not None and s_ln <= 0) or (e_ln is not None and e_ln <= 0) or (s_ln is not None and e_ln is not None and s_ln > e_ln):
            return total_lines, False
        end_bound = min(total_lines, e_ln) if e_ln is not None else total_lines
        return max(1, end_bound - (s_ln or 1) + 1), True
    offset, limit = _arg_int(args, ("offset", "Offset")), _arg_int(args, ("limit", "Limit"))
    if limit is not None:
        return (total_lines, False) if limit <= 0 or (offset is not None and offset <= 0) else (limit, True)
    if offset is not None:
        return (total_lines, False) if offset <= 0 else (max(1, total_lines - offset + 1), True)
    return total_lines, False


def _split_shell_segments(cmd_str: str) -> List[str]:
    segs, cur, q, i, n = [], [], "", 0, len(cmd_str)
    while i < n:
        ch = cmd_str[i]
        if q:
            cur.append(ch)
            if ch == "\\" and q != "'" and i + 1 < n:
                cur.append(cmd_str[i + 1])
                i += 1
            elif ch == q:
                q = ""
        elif ch in ("'", '"'):
            q = ch
            cur.append(ch)
        elif cmd_str[i:i + 2] in ("&&", "||") or ch in (";", "|", "\n"):
            if (s := "".join(cur).strip()):
                segs.append(s)
            cur, i = [], i + (1 if cmd_str[i:i + 2] in ("&&", "||") else 0)
        else:
            cur.append(ch)
        i += 1
    return segs + ([s] if (s := "".join(cur).strip()) else [])


def _resolve_in_root(raw: str, root: Path) -> Optional[Path]:
    if not raw:
        return None
    try:
        p = (root / raw).resolve() if not Path(raw).is_absolute() else Path(raw).resolve()
        return p if p.is_file() and p.is_relative_to(root) else None
    except (OSError, ValueError):
        return None


def _parse_head_tail_args(args: List[str]) -> Optional[Tuple[int, int]]:
    """Parse head/tail options strictly: reject post-filename flags, repeated -n/--lines/-NUM, or unknown flags."""
    n_lines, files, seen_n, i = 10, 0, False, 0
    while i < len(args):
        a = args[i]
        if a == "--":
            return None if files > 0 else (n_lines, files + len(args) - i - 1)
        if not a.startswith("-") or a == "-":
            files, i = files + 1, i + 1
            continue
        if files > 0 or seen_n:
            return None
        seen_n = True
        if a in {"-n", "--lines"}:
            if i + 1 >= len(args) or not (args[i + 1].isascii() and args[i + 1].isdigit()):
                return None
            n_lines, i = int(args[i + 1]), i + 2
            continue
        val = a[2:] if a.startswith("-n") else (a[8:] if a.startswith("--lines=") else a[1:])
        if not (val.isascii() and val.isdigit()):
            return None
        n_lines, i = int(val), i + 1
    return n_lines, files


def _is_small_head_tail(args: List[str]) -> bool:
    parsed = _parse_head_tail_args(args)
    if parsed is None:
        return False
    n_lines, files = parsed
    return 0 <= n_lines <= 120 and max(1, files) * n_lines <= 240


def _extract_shell_dump_targets(cmd_str: str, root: Path) -> List[Path]:
    root_p, targets = Path(root).resolve(), []
    for seg in _split_shell_segments(cmd_str):
        try:
            tokens = shlex.split(seg, posix=True)
        except ValueError:
            tokens = seg.split()
        while tokens and (("=" in tokens[0] and not tokens[0].startswith("-")) or tokens[0] in {"sudo", "env", "command", "nohup"}):
            tokens.pop(0)
        if not tokens:
            continue
        cmd, args, cands = Path(tokens[0]).name.lower(), tokens[1:], []
        if cmd in {"cat", "head", "tail", "sed", "awk"} and not (cmd in {"head", "tail"} and _is_small_head_tail(args)):
            cands = [a.lstrip("<") for a in args if not a.startswith("-") and a != "<"]
        elif cmd in {"python", "python3"} and any(fn in seg for fn in ("open(", "read_text(", "readlines(")):
            for a in args:
                cands.extend(m[0] or m[1] for m in re.findall(r"'([^'\n]+)'|\"([^\"\n]+)\"", a))
                if not a.startswith("-"):
                    cands.append(a)
        for raw in cands:
            if (rp := _resolve_in_root(raw, root_p)):
                targets.append(rp)
    return targets


def _check_large_rel(target: Path, root: Path, exempt: Set[str], max_lines: int) -> Tuple[Optional[str], int]:
    try:
        rel = str(target.relative_to(root)).replace("\\", "/")
    except ValueError:
        return None, 0
    if rel in exempt or any(fnmatch.fnmatch(rel, pat) for pat in exempt):
        return None, 0
    try:
        total = len(target.read_text(encoding="utf-8", errors="ignore").splitlines())
    except OSError:
        return None, 0
    return (rel, total) if total > max_lines else (None, 0)


def _prune_salami_slices(raw_slices: Any, now: float) -> Dict[str, List[float]]:
    """Keep only valid numeric slice timestamps within the trailing 120s window."""
    if not isinstance(raw_slices, dict):
        return {}
    pruned: Dict[str, List[float]] = {}
    for key, vals in raw_slices.items():
        if not isinstance(key, str) or not isinstance(vals, list):
            continue
        recent = [ts for v in vals if (ts := _coerce_float(v, -1.0)) > 0.0 and -5.0 <= now - ts < 120.0]
        if recent:
            pruned[key] = recent
    return pruned


def _is_bounded_head_before_cutoff(args: List[str], cutoff: int) -> bool:
    """Allow bounded `head` on CONTEXT_MAP.md only for single-file positive reads strictly before cutoff."""
    if cutoff <= 1 or (parsed := _parse_head_tail_args(args)) is None:
        return False
    n_lines, files = parsed
    return files == 1 and 1 <= n_lines <= min(120, cutoff - 1)


def _arg_targets_context_map(raw: str, cm_path: Path, root_p: Path) -> bool:
    cleaned = re.sub(r"^\d*<+", "", raw).strip()
    if not cleaned:
        return False
    norm = cleaned.replace("\\", "/")
    if "private/CONTEXT_MAP.md" in norm or norm.lstrip("./").startswith("private/"):
        return False
    if _resolve_in_root(cleaned, root_p) == cm_path:
        return True
    if any(ch in cleaned for ch in "*?["):
        np = os.path.normpath(norm).replace("\\", "/").lstrip("./")
        if "/" in norm:
            return fnmatch.fnmatch("memory/codex/CONTEXT_MAP.md", np) or fnmatch.fnmatch(str(cm_path).replace("\\", "/"), norm)
        return ("context" in np.lower() or "map" in np.lower()) and fnmatch.fnmatch("CONTEXT_MAP.md", np)
    return norm == "CONTEXT_MAP.md" or norm.endswith("/CONTEXT_MAP.md")


def _segment_violates_context_map(seg: str, cm_path: Path, root_p: Path, cutoff: int) -> bool:
    malformed = False
    try:
        tokens = shlex.split(seg, posix=True)
    except ValueError:
        malformed = True
        tokens = seg.split()
    seg_no_priv = re.sub(r"(?:^|[/\\\s\"'<({`])private/CONTEXT_MAP\.md\b", " ", seg.replace("\\", "/"))
    has_reader = bool(re.search(r"\b(?:cat|head|tail|sed|awk|less|more|nl|tac)\b", seg))
    has_py_read = bool(re.search(r"\bpython3?\b", seg)) and any(fn in seg for fn in ("open(", "read_text(", "readlines(", "read_bytes("))
    if not (has_reader or has_py_read):
        return False
    cands = list(tokens) + [t.split("=", 1)[1] for t in tokens if "=" in t]
    cands.extend(m[0] or m[1] for t in tokens for m in re.findall(r"'([^'\n]+)'|\"([^\"\n]+)\"", t))
    has_cm_ref = bool(re.search(r"(?:^|[/\\\s\"'<({`])CONTEXT_MAP\.md\b", seg_no_priv)) or any(_arg_targets_context_map(c, cm_path, root_p) for c in cands)
    if not has_cm_ref:
        return False
    if malformed or any(ch in seg for ch in ("(", "{", "`")):
        return True
    while tokens and (("=" in tokens[0] and not tokens[0].startswith("-") and "<" not in tokens[0]) or Path(tokens[0]).name.lower() in {"sudo", "env", "command", "nohup"}):
        tokens.pop(0)
    if not tokens:
        return True
    cmd, args = Path(tokens[0]).name.lower(), tokens[1:]
    if cmd != "head" or any(ch in a for a in args for ch in "*?["):
        return True
    return not _is_bounded_head_before_cutoff(args, cutoff)


def check_context_map_read_bound(tool: str, args: Dict[str, Any], root: Path) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Enforce CONTEXT-MAP-READ-GATE bounded reads before '## 2.' cutoff."""
    safe_args = args if isinstance(args, dict) else {}
    root_p = Path(root).resolve()
    cm_path = (root_p / "memory" / "codex" / "CONTEXT_MAP.md").resolve()
    cutoff = next((i for i, ln in enumerate(cm_path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1) if ln.startswith("## 2.")), 180) if cm_path.is_file() else 180
    verdict = {
        "allowed": False,
        "code": "CONTEXT-MAP-READ-GATE",
        "reason": (
            f"禁止整檔或越過 '## 2.' (Line {cutoff}) 讀取 memory/codex/CONTEXT_MAP.md。請優先改用 MCP "
            '`netark_query(query="status:reviewing"|"status:draft"|"310:draft"|"<Topic>")` 與 '
            f'`netark_guard(action="handover")`，或限縮讀取 `StartLine=1, EndLine={cutoff - 1}`。\n'
            "  [RuleDoc]: memory/specs/500_08_SHARD_HOST_INJECTION_AND_MCP_DISCOVERY_CONTRACT.md\n"
            f"  [SuggestedAlternative]: Call netark_query(query='status:reviewing'|'status:draft'|'310:draft'|'<Topic>') and netark_guard(action='handover'), or read StartLine=1, EndLine={cutoff - 1}."
        ),
    }
    if tool in SHELL_TOOLS_E1:
        cmd = str(safe_args.get("command") or safe_args.get("CommandLine") or "")
        for seg in _split_shell_segments(cmd):
            if _segment_violates_context_map(seg, cm_path, root_p, cutoff):
                return True, verdict
        return False, None
    raw_path = str(safe_args.get("path") or safe_args.get("Path") or safe_args.get("file_path") or safe_args.get("TargetFile") or safe_args.get("file") or "")
    if not raw_path or (_resolve_in_root(raw_path, root_p) != cm_path and not raw_path.replace("\\", "/").lstrip("./").endswith("memory/codex/CONTEXT_MAP.md")):
        return False, None
    raw_start, raw_off = _arg_int(safe_args, ("StartLine", "start_line")), _arg_int(safe_args, ("offset", "Offset"))
    if (raw_start is not None and raw_start < 1) or (raw_off is not None and raw_off < 1):
        return True, verdict
    start_ln = raw_start if raw_start is not None else (raw_off if raw_off is not None else 1)
    end_ln = _arg_int(safe_args, ("EndLine", "end_line"))
    if end_ln is None and (lim := _arg_int(safe_args, ("limit", "Limit"))) is not None:
        end_ln = (start_ln + lim - 1) if lim >= 1 else None
    return (True, None) if end_ln is not None and 1 <= start_ln <= end_ln <= cutoff else (True, verdict)


_check_context_map_read_bound = check_context_map_read_bound


def check_direct_read_guard(
    tool_name: str,
    args: Dict[str, Any],
    cwd: str,
    policy: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Block unleased large-file direct reads, salami-slicing, and shell read dumps (SIDECAR-GATE)."""
    pol = policy if isinstance(policy, dict) else {}
    safe_args = args if isinstance(args, dict) else {}
    tool = (tool_name or "").lower()
    max_lines = _coerce_int(pol.get("max_direct_read_lines"), 600)
    if max_lines is None or max_lines <= 0 or tool not in (READ_TOOLS_E1 | SHELL_TOOLS_E1):
        return None
    max_slices = _coerce_int(pol.get("max_salami_slices_per_file"), 2)
    max_slices = 2 if max_slices is None else max_slices
    raw_exempt = pol.get("read_guard_exempt_paths")
    exempt = {str(p) for p in raw_exempt if isinstance(p, str) and p.strip()} if isinstance(raw_exempt, (list, tuple, set)) else {"memory/codex/CONTEXT_MAP.md"}
    root = Path(cwd).resolve()
    handled, cm_verdict = check_context_map_read_bound(tool, safe_args, root)
    if handled:
        return cm_verdict
    if tool in SHELL_TOOLS_E1:
        cmd_str = str(safe_args.get("command") or safe_args.get("CommandLine") or "")
        large = [rel for p in _extract_shell_dump_targets(cmd_str, root) if (rel := _check_large_rel(p, root, exempt, max_lines)[0])]
        if large and not consume_readonly_subagent_lease(cwd):
            return {"allowed": False, "code": "SIDECAR-GATE", "reason": f"Direct shell read of large file '{large[0]}' (> {max_lines} lines) is blocked. Delegate to invoke_subagent(TypeName='research') / Task(subagent_type='Explore')."}
        return None
    raw_path = str(safe_args.get("path") or safe_args.get("Path") or safe_args.get("file_path") or safe_args.get("TargetFile") or safe_args.get("file") or "")
    if not raw_path or not (target := _resolve_in_root(raw_path, root)):
        return None
    rel, total = _check_large_rel(target, root, exempt, max_lines)
    if not rel:
        return None
    span, _ = _parse_read_span(safe_args, total)
    if span > max_lines:
        return {"allowed": False, "code": "SIDECAR-GATE", "reason": f"Direct read of '{rel}' ({span}/{total} lines > {max_lines}) is blocked. Chunk reads <= {max_lines} lines or delegate to invoke_subagent(TypeName='research') / Task(subagent_type='Explore')."}
    if consume_readonly_subagent_lease(cwd):
        return None
    state, now = load_read_guard_state(cwd), time.time()
    slices = _prune_salami_slices(state.get("slices"), now)
    slices.setdefault(rel, []).append(now)
    if len(slices[rel]) > max_slices or len(slices) >= 2:
        return {"allowed": False, "code": "SIDECAR-GATE", "reason": f"Blocked salami-slicing on '{rel}' ({total} lines > {max_lines}). Delegate to invoke_subagent(TypeName='research') / Task(subagent_type='Explore')."}
    state["slices"] = slices
    save_read_guard_state(cwd, state)
    return None
