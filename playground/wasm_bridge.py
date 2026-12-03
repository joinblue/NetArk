#!/usr/bin/env python3
"""NetArk Playground v2 Pyodide WASM Bridge (`playground/wasm_bridge.py`).

Mounts real NetArk engine modules into virtual MEMFS with zero subprocess calls,
isolates Dashboard workspaces from the PreToolUse Arena sandbox, and exposes a JSON API.
"""
from __future__ import annotations

import importlib, importlib.util, json, re, shlex, shutil, sys, uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

DEFAULT_BASE_DIR, DEFAULT_PROJECT_NAME, DEFAULT_ENGINE_VERSION = "/tmp/netark_playground_v2", "NetArk", "3.2.4"
MAX_CUSTOM_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES = 200, 512 * 1024, 8 * 1024 * 1024
READ_TOOLS = {"read_file", "view_file", "read", "cat", "open_file"}
COMMAND_TOOLS = {"run_command", "bash", "sh", "shell", "exec", "terminal", "execute_command", "exec_command"}
WEB_TOOLS = {"web_fetch", "read_url_content", "http_request", "search_web", "web_research"}
WRITE_TOOL_SET = {"write", "edit", "write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content", "multiedit", "replace"}
KNOWN_TOOLS = WRITE_TOOL_SET | READ_TOOLS | COMMAND_TOOLS | WEB_TOOLS
PATH_PRIORITY_KEYS, ALL_PATH_KEYS = ("path", "Path", "file_path", "TargetFile"), ("path", "Path", "file_path", "TargetFile", "file")
WRITE_CONTENT_KEYS = ("Content", "content", "CodeContent", "Replacement", "replacement", "ReplacementContent", "newText", "new_string", "new_str", "text", "body")
CHUNK_TEXT_KEYS = ("ReplacementContent", "replacement", "new_str", "new_string", "text")
SHELL_PATH_CMDS = {"cat", "head", "tail", "less", "more", "sed", "awk", "nl", "tac", "cp", "mv", "rm", "touch", "tee", "chmod", "chown", "grep", "rg", "ls", "find", "stat", "file", "wc", "python", "python3", "sh", "bash"}
_SHELL_WRAPPERS, _WRAPPER_ARG_FLAGS, _REDIR_OPS = {"sudo", "env", "command", "nohup"}, {"-u", "-g", "-C", "-S"}, {"<", ">", ">>", "<>"}
_SAN_SCALARS = ("node_key", "node_id", "file_path", "path", "parent_blueprint")
_SAN_LISTS = ("depends_on", "shard_modules", "backlinks", "outbound_links", "governing_specs", "affected_paths", "stub_paths")
ENGINE_MODULES = {
    "auto_update_map": "scripts.auto_update_map", "graph_scanner": "dashboard.backend.graph_scanner",
    "netark_guard_core": "schemas.netark_guard_core", "code_hygiene_ast": "schemas.code_hygiene_ast",
    "workspace_placement_guard": "schemas.workspace_placement_guard", "guard_remediation": "schemas.guard_remediation",
    "netark_dlp_core": "schemas.netark_dlp_core", "read_guard": "schemas.read_guard",
}
BARE_ENGINE_MODS = {"code_hygiene_ast", "codebook_compiler", "guard_remediation", "netark_dlp_core", "netark_guard_core", "read_guard", "schema_validator", "topology_graph", "workspace_placement_guard", "yaml_lite", "auto_update_map", "graph_scanner"}
_ATX_HEADING_RE, _PROJECT_NAME_RE, _WIN_DRIVE_RE = re.compile(r"^\s{0,3}#{1,6}\s+\S"), re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"), re.compile(r"^[A-Za-z]:")
_RULE_DOC_RE, _SUGGESTED_ALT_RE = re.compile(r"\[RuleDoc\]\s*:\s*(.+)"), re.compile(r"\[SuggestedAlternative\]\s*:\s*(.+)")
_UNSAFE_PATH_RE, _UNSAFE_ID_RE, _ENV_ASSIGN_RE = re.compile(r"""['"\\`<>\r\n\x00]"""), re.compile(r"""['"\\`\r\n\x00]"""), re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SECRET_FILE_RE = re.compile(r"^(?:\.env(?!(?:\.example|\.sample|\.template)$)(?:\.[A-Za-z0-9._-]+)?|auth\.json|models-store\.json|.*vault.*\.json|id_rsa|id_ed25519|id_ecdsa|application_default_credentials\.json|\.npmrc|\.pypirc|\.netrc|\.git-credentials|.*\.(?:pem|key|p12|pfx))$", re.I)
_STATE: Dict[str, Any] = {"bootstrapped": False, "base_dir": None, "engine_root": None, "workspace_root": None, "arena_root": None, "default_project": DEFAULT_PROJECT_NAME, "active_project": DEFAULT_PROJECT_NAME, "active_workspace_dir": None, "engine_version": DEFAULT_ENGINE_VERSION, "provenance": {}, "engine_files_count": 0, "default_workspace_files_count": 0, "workspace_files_count": 0, "mounted_sys_paths": [], "mods": {}}

_dump = lambda obj: json.dumps(obj, ensure_ascii=False)
_san_str = lambda val: _UNSAFE_ID_RE.sub("", val) if isinstance(val, str) else val


def _sanitize_node_dict(node: Dict[str, Any]) -> Dict[str, Any]:
    out = {**node, **{k: _san_str(node[k]) for k in _SAN_SCALARS if isinstance(node.get(k), str)}, **{k: [_san_str(x) for x in node[k]] for k in _SAN_LISTS if isinstance(node.get(k), list)}}
    if isinstance(out.get("code_bindings"), list):
        out["code_bindings"] = [_sanitize_node_dict(b) if isinstance(b, dict) else b for b in out["code_bindings"]]
    return out

def _sanitize_overview_payload(data: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(data)
    for key in ("nodes", "code_health"):
        if isinstance(out.get(key), list): out[key] = [_sanitize_node_dict(n) if isinstance(n, dict) else n for n in out[key]]
    if isinstance(out.get("edges"), list):
        out["edges"] = [{**e, "source": _san_str(e.get("source")), "target": _san_str(e.get("target"))} for e in out["edges"] if isinstance(e, dict)]
    if isinstance(out.get("available_blueprints"), list):
        out["available_blueprints"] = [{**b, "node_key": _san_str(b.get("node_key"))} for b in out["available_blueprints"] if isinstance(b, dict)]
    if isinstance(out.get("alias_map"), dict):
        out["alias_map"] = {sk: {**av, "key": _san_str(av.get("key")), "file_path": _san_str(av.get("file_path"))} for ak, av in out["alias_map"].items() if isinstance(av, dict) and (sk := _san_str(ak))}
    return out


def _validate_rel_path(raw_path: Any, label: str = "file path") -> str:
    if not isinstance(raw_path, str) or not raw_path.strip() or _UNSAFE_PATH_RE.search(raw_path) or raw_path.startswith("/") or _WIN_DRIVE_RE.match(raw_path):
        raise ValueError(f"Unsafe {label} rejected: {raw_path!r}")
    parts = raw_path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"Path traversal or empty segment rejected in {label}: {raw_path!r}")
    return "/".join(parts)


def _validate_project_name(project_name: Any) -> str:
    name = project_name.strip() if isinstance(project_name, str) else ""
    if not name or ".." in name or "/" in name or "\\" in name or "\x00" in name or not _PROJECT_NAME_RE.match(name):
        raise ValueError(f"Invalid project name: {project_name!r}")
    return name


def _write_validated_tree(root: Path, files_map: Dict[str, Any], skip_credentials: bool = False, enforce_caps: bool = False) -> Tuple[int, int]:
    if enforce_caps and len(files_map) > MAX_CUSTOM_FILES:
        raise ValueError(f"Custom workspace exceeds max file cap ({len(files_map)} > {MAX_CUSTOM_FILES}).")
    root_resolved, written, skipped, total_bytes = root.resolve(), 0, 0, 0
    for raw_rel, content in files_map.items():
        rel = _validate_rel_path(raw_rel)
        if not isinstance(content, str): raise ValueError(f"File content for '{rel}' must be a UTF-8 string.")
        if enforce_caps:
            size = len(content.encode("utf-8"))
            total_bytes += size
            if size > MAX_FILE_BYTES or total_bytes > MAX_TOTAL_BYTES:
                raise ValueError(f"Custom workspace size cap exceeded at '{rel}' ({size}B / total {total_bytes}B).")
        if skip_credentials and _SECRET_FILE_RE.match(Path(rel).name):
            skipped += 1; continue
        dest = (root_resolved / rel).resolve()
        if not dest.is_relative_to(root_resolved): raise ValueError(f"Resolved path escapes target root: {raw_rel!r}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        written += 1
    return written, skipped


def _load_audit_helpers(engine_root: Path) -> Any:
    cand = engine_root / "playground/audit_helpers.py"
    if not cand.is_file() and "__file__" in globals(): cand = Path(__file__).resolve().parent / "audit_helpers.py"
    spec = importlib.util.spec_from_file_location("_netark_pg_audit_helpers", cand)
    if not spec or not spec.loader: raise ImportError(f"Unable to load audit_helpers.py from {cand}")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod

def _mount_engine_modules(engine_root: Path) -> Dict[str, Any]:
    for sub in ("schemas", "scripts", "dashboard", "dashboard/backend"):
        if (sub_dir := engine_root / sub).is_dir() and not (sub_dir / "__init__.py").exists():
            (sub_dir / "__init__.py").write_text("", encoding="utf-8")
    new_paths = [str(engine_root.resolve()), str((engine_root / "schemas").resolve())]
    sys.path[:] = new_paths + [p for p in sys.path if p not in set((_STATE.get("mounted_sys_paths") or []) + new_paths)]
    _STATE["mounted_sys_paths"] = new_paths
    for name in list(sys.modules):
        if name in ("schemas", "scripts", "dashboard") or name in BARE_ENGINE_MODS or name.startswith(("schemas.", "scripts.", "dashboard.")):
            sys.modules.pop(name, None)
    importlib.invalidate_caches()
    mods = {k: importlib.import_module(mod_path) for k, mod_path in ENGINE_MODULES.items()}
    mods["audit_helpers"] = _load_audit_helpers(engine_root)
    return mods

def _compile_workspace_indices(ws_root: Path) -> Dict[str, Any]:
    (ws_root / "memory/index").mkdir(parents=True, exist_ok=True)
    pub_idx, priv_idx = _STATE["mods"]["auto_update_map"].build_public_and_private_indices(ws_root)
    (ws_root / "memory/index/CONTEXT_INDEX.json").write_text(json.dumps(pub_idx, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    priv_path = ws_root / "memory/index/PRIVATE_INDEX.json"
    if priv_idx.get("total_nodes", 0) > 0: priv_path.write_text(json.dumps(priv_idx, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    elif priv_path.exists(): priv_path.unlink()
    return pub_idx

def _activate_workspace(project_name: str, ws_dir: Path) -> Dict[str, Any]:
    scanner = _STATE["mods"]["graph_scanner"]; scanner.set_workspace_root(ws_dir)
    _STATE["active_project"], _STATE["active_workspace_dir"] = project_name, ws_dir
    return scanner.build_project_graph_payload(project_name)["stats"]

def _seed_arena_sandbox(arena_root: Path) -> None:
    for rel_dir in ("memory/codex", "scratch", "src"): (arena_root / rel_dir).mkdir(parents=True, exist_ok=True)
    cm_lines = ["# NetArk Turn-1 Frozen Codebook Map (Arena Fixture)", "", "## 1. Frozen @D/@C/@G Map", "@D: M=memory/ C=memory/codex/ S=schemas/ | @M: 000=C:000_SOUL.md | @C: C0=S:netark_guard_core.py", "", "## 2. Detailed Node Catalog (Do Not Whole-Read)", *(f"- Node {i:03d}: catalog metadata entry for arena boundary testing." for i in range(1, 55))]
    (arena_root / "memory/codex/CONTEXT_MAP.md").write_text("\n".join(cm_lines) + "\n", encoding="utf-8")
    (arena_root / "scratch/large_log_dump.txt").write_text("\n".join(f"2026-12-02T00:{i // 60:02d}:{i % 60:02d}Z INFO arena_trace seq={i:04d} payload=ok" for i in range(1, 651)) + "\n", encoding="utf-8")
    (arena_root / "src/app.py").write_text('"""Arena sample module."""\n\ndef greet(name: str) -> str:\n    return f"Hello, {name}"\n', encoding="utf-8")
    (arena_root / ".env.example").write_text("OPENAI_API_KEY=your_api_key_here\n", encoding="utf-8")


def bootstrap_from_bundle(bundle_json: str, base_dir: str | None = None) -> str:
    """Mount bundled NetArk engine & real workspace into isolated MEMFS directories."""
    try:
        bundle = json.loads(bundle_json) if isinstance(bundle_json, str) and bundle_json.strip() else None
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Malformed bundle JSON: {exc}") from exc
    if not isinstance(bundle, dict) or not isinstance(bundle.get("engine_files"), dict) or not bundle["engine_files"] or not isinstance(bundle.get("workspace_files"), dict):
        raise ValueError("Bundle must be a JSON object with non-empty 'engine_files' and 'workspace_files'.")
    project_name = _validate_project_name(bundle.get("project_name") or bundle.get("default_project") or DEFAULT_PROJECT_NAME)
    repo_meta = bundle.get("repo") if isinstance(bundle.get("repo"), dict) else {}
    provenance = {**(bundle.get("provenance") if isinstance(bundle.get("provenance"), dict) else {}), **({"repo_meta": repo_meta} if repo_meta else {}), **({"generated_at": bundle["generated_at"]} if isinstance(bundle.get("generated_at"), str) else {})}
    engine_version = str(bundle.get("engine_version") or bundle.get("version") or repo_meta.get("version") or provenance.get("version") or DEFAULT_ENGINE_VERSION)
    root = Path(base_dir or DEFAULT_BASE_DIR).resolve()
    engine_root, ws_parent, arena_root = root / "engine", root / "workspace", root / "arena_sandbox"
    ws_root = ws_parent / project_name
    for target in (engine_root, ws_parent, arena_root):
        shutil.rmtree(target, ignore_errors=True); target.mkdir(parents=True, exist_ok=True)
    eng_count, _ = _write_validated_tree(engine_root, bundle["engine_files"], skip_credentials=False)
    ws_count, _ = _write_validated_tree(ws_root, bundle["workspace_files"], skip_credentials=True)
    (ws_root / "memory").mkdir(parents=True, exist_ok=True)
    _seed_arena_sandbox(arena_root)
    mods = _mount_engine_modules(engine_root)
    _STATE.update({"bootstrapped": True, "base_dir": root, "engine_root": engine_root, "workspace_root": ws_parent, "arena_root": arena_root, "default_project": project_name, "active_project": project_name, "active_workspace_dir": ws_root, "engine_version": engine_version, "provenance": provenance, "engine_files_count": eng_count, "default_workspace_files_count": ws_count, "workspace_files_count": ws_count, "mods": mods})
    _compile_workspace_indices(ws_root)
    stats = _activate_workspace(project_name, ws_root)
    return _dump({"ok": True, "engine_version": engine_version, "active_project": project_name, "code_files_count": stats["code_files_count"], "memory_nodes_count": stats["total_memory_nodes"], "provenance": provenance})


def _resolve_node_detail(scanner: Any, pid: str, req_key: str) -> Dict[str, Any]:
    try:
        return _sanitize_node_dict(scanner.get_node_detail(pid, req_key))
    except KeyError:
        ov = scanner.build_project_graph_payload(pid, include_archived=True)
        raw_match = next((n.get("node_key") or n.get("node_id") for n in ov.get("nodes", []) if req_key in (_san_str(n.get("node_key") or ""), _san_str(n.get("node_id") or ""))), None)
        if not raw_match: raise
        return _sanitize_node_dict(scanner.get_node_detail(pid, raw_match))


def dispatch_dashboard_api(method: str, path: str, query: str = "") -> str:
    """Dispatch real Dashboard /api/* requests strictly in-process without subprocess."""
    if not _STATE["bootstrapped"] or not isinstance(method, str) or not isinstance(path, str) or not path.strip():
        return _dump({"status": 400, "data": {"error": "Bridge not bootstrapped or invalid API request."}})
    meth, parsed = method.strip().upper(), urlparse(path.strip())
    clean_path, raw_qs = parsed.path.rstrip("/"), (query.lstrip("?") if isinstance(query, str) and query.strip() else parsed.query)
    scanner = _STATE["mods"]["graph_scanner"]
    if meth == "GET" and clean_path == "/api/projects":
        return _dump({"status": 200, "data": {"projects": scanner.list_registered_projects()}})
    parts = [unquote(p) for p in clean_path.split("/") if p]
    if len(parts) < 4 or parts[0] != "api" or parts[1] != "project":
        return _dump({"status": 404, "data": {"error": f"Unknown API endpoint: {meth} {clean_path}"}})
    pid, action = parts[2], parts[3]
    try:
        if meth == "GET" and len(parts) == 4 and action == "overview":
            qs = parse_qs(raw_qs)
            inc_arch = (qs.get("include_archived", [""])[0] or "").strip().lower() in ("1", "true", "yes")
            return _dump({"status": 200, "data": _sanitize_overview_payload(scanner.build_project_graph_payload(pid, include_archived=inc_arch, category=(qs.get("category", ["all"])[0] or "all").strip() or "all", blueprint=(qs.get("blueprint", [""])[0] or "").strip(), topic=(qs.get("topic", [""])[0] or "").strip()))})
        if meth == "GET" and len(parts) == 4 and action == "handovers":
            data = scanner.build_project_graph_payload(pid)
            return _dump({"status": 200, "data": {"handovers": data.get("handovers", []), "handover": data.get("handover", {})}})
        if meth == "POST" and len(parts) == 4 and action == "rescan":
            if pid not in (projects := scanner._get_projects()): raise ValueError(f"Unknown project_id: {pid}")
            _compile_workspace_indices(Path(projects[pid]["root"]))
            return _dump({"status": 200, "data": _sanitize_overview_payload(scanner.build_project_graph_payload(pid))})
        if meth == "GET" and len(parts) >= 5 and action == "node":
            return _dump({"status": 200, "data": _resolve_node_detail(scanner, pid, "/".join(parts[4:]))})
    except (ValueError, KeyError) as exc:
        return _dump({"status": 404, "data": {"error": str(exc)}})
    return _dump({"status": 404, "data": {"error": f"Unknown API endpoint: {meth} {clean_path}"}})


def _swap_staged_workspace(staging_dir: Path, final_dir: Path) -> None:
    backup_dir, had_prev = final_dir.parent / f".backup_{final_dir.name}_{uuid.uuid4().hex[:8]}", final_dir.exists()
    if had_prev: shutil.move(str(final_dir), str(backup_dir))
    try:
        shutil.move(str(staging_dir), str(final_dir))
    except Exception:
        if had_prev and backup_dir.exists() and not final_dir.exists(): shutil.move(str(backup_dir), str(final_dir))
        raise
    shutil.rmtree(backup_dir, ignore_errors=True)


def load_custom_workspace(project_name: str, files_json: str) -> str:
    """Stage, validate, compile, and atomically activate a custom workspace (with rollback)."""
    if not _STATE["bootstrapped"]: return _dump({"ok": False, "error": "Bridge not bootstrapped."})
    staging_dir: Optional[Path] = None
    try:
        safe_name = _validate_project_name(project_name)
        parsed = json.loads(files_json) if isinstance(files_json, str) and files_json.strip() else None
        if not isinstance(parsed, dict) or not parsed: raise ValueError("files_json must decode to a non-empty JSON object.")
        staging_dir = _STATE["base_dir"] / ".staging" / f"{safe_name}_{uuid.uuid4().hex[:8]}"
        staging_dir.mkdir(parents=True, exist_ok=True)
        written, skipped_creds = _write_validated_tree(staging_dir, parsed, skip_credentials=True, enforce_caps=True)
        if written == 0: raise ValueError("No valid non-credential files remain after filtering.")
        (staging_dir / "memory/index").mkdir(parents=True, exist_ok=True)
        default_tax = _STATE["workspace_root"] / _STATE["default_project"] / "memory/index/TAXONOMY.json"
        if default_tax.is_file() and not (staging_dir / "memory/index/TAXONOMY.json").exists():
            shutil.copy2(default_tax, staging_dir / "memory/index/TAXONOMY.json")
        _compile_workspace_indices(staging_dir)
        final_dir = _STATE["workspace_root"] / "custom" / safe_name
        final_dir.parent.mkdir(parents=True, exist_ok=True)
        _swap_staged_workspace(staging_dir, final_dir)
        staging_dir, stats = None, _activate_workspace(safe_name, final_dir)
        _STATE["workspace_files_count"] = written
        return _dump({"ok": True, "active_project": safe_name, "stats": stats, "skipped_credentials": skipped_creds})
    except Exception as exc:
        if staging_dir is not None: shutil.rmtree(staging_dir, ignore_errors=True)
        return _dump({"ok": False, "error": str(exc)})


def reset_default_workspace() -> str:
    """Switch Dashboard back to the bundled default real workspace."""
    if not _STATE["bootstrapped"]: raise RuntimeError("Playground bridge is not bootstrapped.")
    proj = _STATE["default_project"]
    stats = _activate_workspace(proj, _STATE["workspace_root"] / proj)
    _STATE["workspace_files_count"] = _STATE["default_workspace_files_count"]
    return _dump({"ok": True, "active_project": proj, "stats": stats})

def _resolve_remediation(code: str, raw_reason: str) -> Tuple[str, str, str]:
    reason_str = str(raw_reason or "Blocked by NetArk policy.")
    doc_m, alt_m = _RULE_DOC_RE.search(reason_str), _SUGGESTED_ALT_RE.search(reason_str)
    clean = re.split(r"\s*\[(?:RuleDoc|SuggestedAlternative)\]\s*:", reason_str, maxsplit=1)[0].strip() or "Blocked by NetArk policy."
    if doc_m and alt_m: return clean, doc_m.group(1).strip(), alt_m.group(1).strip()
    rem, cs = _STATE["mods"]["guard_remediation"], str(code or "")
    reg_doc, reg_alt = rem.REMEDIATION_REGISTRY.get(cs) or (rem._CMD_REM if cs.startswith("SEC-CMD-") else rem._DEF_REM)
    return clean, (doc_m.group(1).strip() if doc_m else reg_doc), (alt_m.group(1).strip() if alt_m else reg_alt)

def _format_verdict(decision: str, exit_code: int, code: str, reason: str, findings: Optional[List[Dict[str, Any]]] = None, rule_doc: Optional[str] = None, suggested_alternative: Optional[str] = None) -> str:
    if decision == "BLOCK":
        clean, r_doc, r_alt = _resolve_remediation(code, reason)
        final_doc, final_alt = (r_doc if rule_doc is None else rule_doc), (r_alt if suggested_alternative is None else suggested_alternative)
    else:
        clean, final_doc, final_alt = str(reason or "Allowed by NetArk Tier 0 Guard."), "", ""
    return _dump({"decision": decision, "exit_code": exit_code, "code": str(code or ""), "reason": clean, "rule_doc": final_doc, "suggested_alternative": final_alt, "findings": findings if isinstance(findings, list) else [], "engine_version": _STATE["engine_version"]})

def _extract_tool_and_args(payload_json: str) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]]:
    try: raw = json.loads(payload_json) if isinstance(payload_json, str) and payload_json.strip() else None
    except (ValueError, TypeError) as exc: return None, None, f"Malformed payload JSON: {exc}"
    if not isinstance(raw, dict): return None, None, "Payload JSON must decode to a non-empty JSON object."
    tc = raw.get("toolCall") if isinstance(raw.get("toolCall"), dict) else {}
    tool_raw = tc.get("name") or raw.get("tool_name") or raw.get("tool") or raw.get("name") or ""
    if not isinstance(tool_raw, str) or tool_raw.strip().lower() not in KNOWN_TOOLS: return None, None, f"Unsupported or missing tool name: {tool_raw!r}"
    args_obj = tc.get("args") or tc.get("arguments") or raw.get("tool_input") or raw.get("args") or raw.get("arguments") or {}
    if not isinstance(args_obj, dict): return None, None, "Tool arguments must be a JSON object."
    tool, args = tool_raw.strip().lower(), dict(args_obj)
    if not any(str(args.get(k) or "").strip() for k in PATH_PRIORITY_KEYS) and isinstance(args.get("file"), str) and args["file"].strip():
        args["Path"] = args["file"].strip()
    if tool in WRITE_TOOL_SET:
        if not any(str(args.get(k) or "").strip() for k in PATH_PRIORITY_KEYS): args["Path"] = "src/app.py"
        parts = [str(args[k]) for k in WRITE_CONTENT_KEYS if isinstance(args.get(k), str) and args[k].strip()]
        parts.extend(str(c[k]) for c in (args.get("ReplacementChunks") or []) if isinstance(c, dict) for k in CHUNK_TEXT_KEYS if isinstance(c.get(k), str) and c[k].strip())
        if parts: args["Content"] = "\n".join(dict.fromkeys(parts))
    return tool, args, None


def _is_outside_root(raw_p: str, root_p: Path) -> bool:
    if "\x00" in raw_p: return True
    expanded = Path(raw_p).expanduser()
    if raw_p.startswith("~") and not expanded.is_absolute(): return True
    return not (expanded.resolve() if expanded.is_absolute() else (root_p / expanded).resolve()).is_relative_to(root_p)

def _check_shell_segment_boundary(seg: str, root_p: Path) -> Optional[str]:
    try:
        lex = shlex.shlex(seg, posix=True, punctuation_chars="<>"); lex.whitespace_split = True; tokens = list(lex)
    except ValueError:
        tokens = re.findall(r">>|<>|[<>]|[^\s<>]+", seg)
    cmd_tokens, idx, pos = [], 0, 0
    while idx < len(tokens):
        if tokens[idx] in _REDIR_OPS and idx + 1 < len(tokens):
            if (target := tokens[idx + 1]) != "/dev/null" and _is_outside_root(target, root_p):
                return f"Workspace boundary violation: redirection target '{target}' escapes active workspace root."
            idx += 2; continue
        cmd_tokens.append(tokens[idx]); idx += 1
    while pos < len(cmd_tokens):
        if _ENV_ASSIGN_RE.match(cmd_tokens[pos]): pos += 1; continue
        if Path(cmd_tokens[pos]).name.lower() not in _SHELL_WRAPPERS: break
        pos += 1
        while pos < len(cmd_tokens) and cmd_tokens[pos].startswith("-"): pos += 2 if cmd_tokens[pos] in _WRAPPER_ARG_FLAGS else 1
    if pos >= len(cmd_tokens) or Path(cmd_tokens[pos]).name.lower() not in SHELL_PATH_CMDS: return None
    for tok in cmd_tokens[pos + 1:]:
        if not tok.startswith("-") and tok != "/dev/null" and ("/" in tok or ".." in Path(tok).parts or tok.startswith("~")) and _is_outside_root(tok, root_p):
            return f"Workspace boundary violation: shell argument '{tok}' escapes active workspace root."
    return None

def _check_path_boundary(tool: str, args: Dict[str, Any], arena_root: Path) -> Optional[str]:
    root_p = arena_root.resolve()
    if tool in (READ_TOOLS | WRITE_TOOL_SET):
        raw_p = next((str(args[k]).strip() for k in ALL_PATH_KEYS if isinstance(args.get(k), str) and args[k].strip()), "")
        return f"Workspace boundary violation: '{raw_p}' resolves outside active workspace root." if raw_p and _is_outside_root(raw_p, root_p) else None
    if tool not in COMMAND_TOOLS: return None
    return next((err for seg in re.split(r"(?:&&|\|\||[;|\n])", str(args.get("command") or args.get("CommandLine") or "")) if (err := _check_shell_segment_boundary(seg.strip(), root_p))), None)


def inspect_tool_call(payload_json: str) -> str:
    """Evaluate a PreToolUse tool call against real NetArk Tier-0 + AST rules in isolated arena_sandbox."""
    if not _STATE["bootstrapped"]: return _format_verdict("BLOCK", 2, "BRIDGE-NOT-READY", "Playground bridge is not bootstrapped.")
    tool, parsed_args, err = _extract_tool_and_args(payload_json)
    if err or tool is None or parsed_args is None:
        return _format_verdict("BLOCK", 2, "BRIDGE-INPUT-ERROR", err or "Invalid tool payload.")
    arena_root, guard_core = _STATE["arena_root"], _STATE["mods"]["netark_guard_core"]
    if (state_file := _STATE["mods"]["read_guard"]._read_guard_state_file(str(arena_root))).exists(): state_file.unlink()
    verdict = guard_core.evaluate_command_and_path(tool, parsed_args, cwd=str(arena_root))
    if not verdict.get("allowed", False):
        raw_src = guard_core._extract_write_payload(parsed_args) if tool in WRITE_TOOL_SET else str(parsed_args.get("command") or parsed_args.get("CommandLine") or "")
        _, sec_doc, sec_alt = _resolve_remediation("SEC-PREWRITE-SECRET", "")
        safe_f = _STATE["mods"]["audit_helpers"].sanitize_verdict_findings(verdict.get("findings"), raw_text=raw_src, sec_doc=sec_doc, sec_alt=sec_alt, inv_re=_STATE["mods"]["netark_dlp_core"].INVISIBLE_UNICODE_RE)
        return _format_verdict("BLOCK", 2, str(verdict.get("code") or "SEC-BLOCKED"), str(verdict.get("reason") or "Blocked by NetArk policy."), safe_f)
    if (bound_err := _check_path_boundary(tool, parsed_args, arena_root)):
        return _format_verdict("BLOCK", 2, "PATH-BOUNDARY", bound_err, [], rule_doc="memory/codex/100_ARCH_RULES.md", suggested_alternative="Restrict file access to paths inside the active workspace root (no absolute system paths, '~', or '..' traversal).")
    if tool in WRITE_TOOL_SET:
        target_path, payload = next((str(parsed_args[k]) for k in PATH_PRIORITY_KEYS if parsed_args.get(k)), "src/app.py"), guard_core._extract_write_payload(parsed_args)
        if target_path.lower().endswith(".py") and payload:
            ast_v = _STATE["mods"]["code_hygiene_ast"].check_python_ast_hygiene(payload, rel_path=target_path[:-3] + ".py")
            if ast_v and not ast_v.get("allowed", False):
                return _format_verdict("BLOCK", 2, str(ast_v.get("code") or "CODE-HYGIENE"), str(ast_v.get("reason") or "Blocked by Python AST hygiene guard."), [ast_v])
    return _format_verdict("ALLOW", 0, "PASS", str(verdict.get("reason") or "Allowed by NetArk Tier 0 Guard."), [])


def audit_code_or_context(text: str, filename: str = "snippet.py") -> str:
    """Audit code or Markdown text using real AST hygiene & DLP secret scanners."""
    if not _STATE["bootstrapped"]: raise RuntimeError("Playground bridge is not bootstrapped.")
    raw_text, safe_name = (text if isinstance(text, str) else str(text or "")), (filename.strip() if isinstance(filename, str) and filename.strip() else "snippet.py")
    if not raw_text.strip():
        return _dump({"filename": safe_name, "effective_lines": 0, "total_lines": 0, "estimated_tokens": 0, "heading_count": 0, "ast_checked": False, "ast_violations": [], "secret_findings": [], "decision": "EMPTY", "engine_version": _STATE["engine_version"]})
    lines, ext, mods = raw_text.splitlines(), Path(safe_name).suffix.lower(), _STATE["mods"]
    hyg, dlp, helpers, ast_checked = mods["code_hygiene_ast"], mods["netark_dlp_core"], mods["audit_helpers"], (ext == ".py")
    effective_lines = hyg.count_effective_code_lines(raw_text, ext) if ext in {".py", ".js", ".ts", ".jsx", ".tsx", ".mjs"} else sum(1 for ln in lines if ln.strip())
    ast_violations = helpers.collect_all_python_ast_violations(raw_text, safe_name, hyg, mods["workspace_placement_guard"], _resolve_remediation) if ast_checked else []
    _, sec_doc, sec_alt = _resolve_remediation("SEC-PREWRITE-SECRET", "")
    secret_findings = [helpers.sanitize_dlp_finding(sf, raw_text=raw_text, sec_doc=sec_doc, sec_alt=sec_alt, inv_re=dlp.INVISIBLE_UNICODE_RE) for sf in dlp.scan_plaintext_secrets(raw_text, cwd=str(_STATE["arena_root"]))]
    return _dump({"filename": safe_name, "effective_lines": effective_lines, "total_lines": len(lines), "estimated_tokens": max(1, (len(raw_text) + 3) // 4), "heading_count": sum(1 for ln in lines if _ATX_HEADING_RE.match(ln)) if ext in {".md", ".markdown"} else 0, "ast_checked": ast_checked, "ast_violations": ast_violations, "secret_findings": secret_findings, "decision": "BLOCK" if (ast_violations or secret_findings) else "ALLOW", "engine_version": _STATE["engine_version"]})


def get_static_metrics() -> str:
    """Compute verifiable static metrics directly from live active workspace & mounted engine."""
    if not _STATE["bootstrapped"]: raise RuntimeError("Playground bridge is not bootstrapped.")
    scanner, dlp, rem = _STATE["mods"]["graph_scanner"], _STATE["mods"]["netark_dlp_core"], _STATE["mods"]["guard_remediation"]
    active_proj, ws_dir = _STATE["active_project"], _STATE["active_workspace_dir"]
    payload = scanner.build_project_graph_payload(active_proj)
    stats, code_health, edges = payload["stats"], payload["code_health"], payload["edges"]
    cb = scanner._read_json(ws_dir / "memory/index/CONTEXT_INDEX.json").get("codebook_map") or {}
    largest = code_health[0] if code_health else {"file_path": "", "line_count": 0}
    return _dump({
        "active_project": active_proj, "default_project": _STATE["default_project"], "engine_version": _STATE["engine_version"], "provenance": _STATE["provenance"],
        "total_memory_nodes": stats["total_memory_nodes"], "code_files_count": stats["code_files_count"],
        "total_code_lines": sum(int(c.get("line_count") or 0) for c in code_health), "total_ast_symbols": sum(int(c.get("symbol_count") or 0) for c in code_health),
        "code_import_edges_count": sum(1 for e in edges if e.get("kind") == "code_import"), "healthy_scripts_count": sum(1 for c in code_health if c.get("status") == "healthy"),
        "warning_scripts_count": stats["warning_script_count"], "god_scripts_count": stats["god_script_count"],
        "largest_script": {"file_path": largest.get("file_path", ""), "line_count": largest.get("line_count", 0)},
        "codebook_tier": cb.get("tier", "L1-Full"), "codebook_total_scripts": cb.get("total_scripts", 0),
        "codebook_compression_ratio_pct": cb.get("compression_ratio_pct", 0.0), "codebook_compact_chars": len(str(cb.get("compact_text") or "")),
        "secret_pattern_count": len(dlp.SECRET_PATTERNS), "remediation_rule_count": len(rem.REMEDIATION_REGISTRY),
        "engine_files_count": _STATE["engine_files_count"], "workspace_files_count": _STATE["workspace_files_count"],
    })
