#!/usr/bin/env python3
"""
NetArk Causal Topology Graph & Gitignore Boundary Engine (schemas/topology_graph.py)
====================================================================================
Extracted from `schema_validator.py` to enforce modular separation:
  - `parse_markdown_frontmatter`: Parses YAML/JSON frontmatter and body from Markdown nodes
  - `load_all_memory_nodes`: Loads all governed Markdown memory nodes in `memory/`
  - `check_as06_node_exclusivity`: Validates `supersedes` and `conflicts_with` exclusivity rules
  - `detect_unlinked_topology_references`: Detects unlinked body references to active spec/audit nodes
  - `check_topology_graph`: Validates DAG dependencies (`depends_on`, `parent_blueprint`, `shard_modules`) and detects cycles
  - `_match_gitignore_rule` & `is_gitignored_path`: Prevents binding `affected_paths` to `.gitignore` secrets/caches
"""

from __future__ import annotations

import fnmatch, json, py_compile, re, shlex, subprocess, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from schemas.memory_contract import WIKI_TYPES, search_reverse_lookup_matches  # noqa: E402

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None


def parse_markdown_frontmatter(md_path: Path) -> Tuple[Dict[str, Any], str]:
    content = md_path.read_text(encoding="utf-8")
    if not content.startswith("---\n"):
        raise ValueError(f"{md_path}: Missing YAML frontmatter opening '---'")
    parts = content.split("\n---\n", 1)
    if len(parts) != 2:
        raise ValueError(f"{md_path}: Missing YAML frontmatter closing '---'")
    raw_fm, body = parts[0][4:], parts[1]
    if yaml is not None:
        data = yaml.safe_load(raw_fm)
    else:
        from schemas.yaml_lite import _parse_simple_yaml
        data = _parse_simple_yaml(raw_fm)
    if not isinstance(data, dict):
        raise ValueError(f"{md_path}: Frontmatter must parse to a JSON/YAML object")
    return data, body


def load_all_memory_nodes(project_root: Path) -> Dict[str, Dict[str, Any]]:
    memory_dir = project_root / "memory"
    nodes: Dict[str, Dict[str, Any]] = {}
    if not memory_dir.exists():
        return nodes
    for p in sorted(memory_dir.rglob("*.md")):
        if p.name == "CONTEXT_MAP.md":
            continue
        try:
            fm, _ = parse_markdown_frontmatter(p)
        except Exception:
            continue
        if isinstance(fm, dict) and "node_id" in fm:
            nodes[fm["node_id"]] = fm
    return nodes


def check_as06_node_exclusivity(node_id: str, fm: Dict[str, Any], all_nodes: Dict[str, Dict[str, Any]]) -> List[str]:
    errors: List[str] = []
    key_to_id = {nkey: nid for nid, nfm in all_nodes.items() if (nkey := nfm.get("context_index", {}).get("node_key"))}
    topo, status = fm.get("topology", {}), fm.get("status", "")
    for sup in topo.get("supersedes", []) or []:
        target_id = sup if sup in all_nodes else key_to_id.get(sup)
        if not target_id or target_id not in all_nodes:
            errors.append(f"[AS-06 Supersedes] {node_id} 宣告取代不存在的節點 ID 或定位鍵: {sup}")
            continue
        target_status = all_nodes[target_id].get("status", "")
        if target_status not in ("archived", "deprecated"):
            errors.append(f"[AS-06 Supersedes Conflict] {node_id} 宣告取代 {sup} ({target_id})，但舊節點狀態仍為「{target_status}」（必須先降級為 archived 或 deprecated）。")
    for conf in topo.get("conflicts_with", []) or []:
        target_id = conf if conf in all_nodes else key_to_id.get(conf)
        if target_id and target_id in all_nodes and status == "verified" and all_nodes[target_id].get("status", "") == "verified":
            errors.append(f"[AS-06 Mutual Exclusion] {node_id} 與互斥節點 {conf} ({target_id}) 不可同時處於 verified 狀態！")
    return errors


def detect_unlinked_topology_references(node_id: str, fm: Dict[str, Any], body: str, all_nodes: Dict[str, Dict[str, Any]]) -> List[str]:
    """Detects when an active (`verified`/`draft`) spec/audit explicitly references other `verified` spec/audit nodes while topology links are empty."""
    if fm.get("status", "") not in ("verified", "draft") or fm.get("artifact_type", "") in WIKI_TYPES:
        return []
    topo = fm.get("topology") if isinstance(fm.get("topology"), dict) else {}
    declared_refs = {x for src in (topo.get("depends_on"), topo.get("supersedes"), topo.get("conflicts_with"), topo.get("shard_modules"), topo.get("outbound_links"), fm.get("outbound_links")) if isinstance(src, (list, tuple, set)) for x in src if isinstance(x, str)} | ({topo["parent_blueprint"]} if isinstance(topo.get("parent_blueprint"), str) and topo["parent_blueprint"] else set())
    unlinked_targets: List[str] = []
    for target_id, target_fm in sorted(all_nodes.items()):
        if target_id == node_id or target_fm.get("status") != "verified" or target_fm.get("artifact_type") not in ("spec", "audit"):
            continue
        target_key = target_ci.get("node_key", "") if isinstance(target_ci := target_fm.get("context_index"), dict) else ""
        if target_id in declared_refs or (target_key and target_key in declared_refs):
            continue
        if target_id in body or (target_key and target_key in body):
            unlinked_targets.append(f"{target_id} ({target_key})" if target_key else target_id)
    if not unlinked_targets:
        return []
    return [f"[AS-06 Pending Topology Alignment] 節點 {node_id} 內文提及活躍節點 {', '.join(unlinked_targets)}，但標頭尚未宣告拓撲關聯（若為相依關係請加入 `topology.depends_on`；若為前向引用／修復承接請加入 `topology.outbound_links` 以避免循環依賴；若為新版取代舊版，請補齊 `supersedes` 並將舊節點降級為 archived/deprecated）。"]


def check_topology_graph(nodes: Dict[str, Dict[str, Any]]) -> List[str]:
    errors: List[str] = []
    known_ids = set(nodes.keys())
    key_to_node = {nkey: nid for nid, nfm in nodes.items() if (nkey := nfm.get("context_index", {}).get("node_key"))}
    adj: Dict[str, List[str]] = {n: [] for n in nodes}
    for node_id, fm in nodes.items():
        is_inactive = fm.get("status", "") in ("archived", "deprecated")
        topo_obj = fm.get("topology", {}) if isinstance(fm.get("topology"), dict) else {}
        for dep in topo_obj.get("depends_on", []):
            resolved = dep if dep in known_ids else key_to_node.get(dep)
            if not resolved:
                errors.append(f"[AS-04 Topology] {node_id} 依賴不存在的節點 ID 或定位鍵: {dep}")
            elif not is_inactive and nodes.get(resolved, {}).get("status", "") not in ("archived", "deprecated"):
                adj[node_id].append(resolved)
        if isinstance(parent_bp := topo_obj.get("parent_blueprint"), str) and parent_bp.strip() and not (parent_bp if parent_bp in known_ids else key_to_node.get(parent_bp)):
            errors.append(f"[AS-04 Topology] {node_id} parent_blueprint 指向不存在的藍圖節點: {parent_bp}")
        for shard_ref in (topo_obj.get("shard_modules") if isinstance(topo_obj.get("shard_modules"), list) else []):
            if isinstance(shard_ref, str) and shard_ref.strip() and not (shard_ref if shard_ref in known_ids else key_to_node.get(shard_ref)):
                errors.append(f"[AS-04 Topology] {node_id} shard_modules 包含不存在的子節點: {shard_ref}")
        errors.extend(check_as06_node_exclusivity(node_id, fm, nodes))
    visited: Dict[str, int] = {}

    def dfs(node: str, stack: List[str]) -> None:
        visited[node] = 1
        for nxt in adj.get(node, []):
            state = visited.get(nxt, 0)
            if state == 1:
                errors.append(f"[AS-04 Topology Cycle] 偵測到循環依賴: {' -> '.join(stack + [nxt])}")
            elif state == 0:
                dfs(nxt, stack + [nxt])
        visited[node] = 2

    for n in nodes:
        if visited.get(n, 0) == 0:
            dfs(n, [n])
    return errors


def _match_gitignore_rule(raw_line: str, rel_norm: str, basename: str) -> Tuple[bool, bool]:
    """Early-return helper evaluating a single .gitignore line. Returns (matched, is_negated)."""
    line = raw_line.strip()
    if not line or line.startswith("#"):
        return False, False
    neg = line.startswith("!")
    pat = line[1:].strip().lstrip("/") if neg else line.lstrip("/")
    if not pat:
        return False, False
    if pat.endswith("/"):
        dir_pat = pat.rstrip("/")
        matched = rel_norm == dir_pat or rel_norm.startswith(dir_pat + "/") or dir_pat in rel_norm.split("/")
        return matched, neg
    if fnmatch.fnmatch(rel_norm, pat) or fnmatch.fnmatch(basename, pat):
        return True, neg
    parts = rel_norm.split("/")
    matched = any(fnmatch.fnmatch("/".join(parts[:idx]), pat) for idx in range(1, len(parts)))
    return matched, neg


def is_gitignored_path(rel_path: str, project_root: Path) -> bool:
    """D-03 / #6 Fix: Prevent memory nodes from binding affected_paths to .gitignore-ignored secrets or ephemeral caches."""
    rel_norm = rel_path.strip().replace("\\", "/").lstrip("./")
    if not rel_norm:
        return False
    basename = Path(rel_norm).name
    if basename in {"auth.json", "models-store.json", ".env"} or (
        basename.startswith(".env.") and basename not in {".env.example", ".env.sample", ".env.template"}
    ) or ("vault" in basename.lower() and basename.endswith(".json")):
        return True
    gitignore_file = project_root / ".gitignore"
    if not gitignore_file.exists():
        return False
    ignored = False
    for raw_line in gitignore_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        matched, neg = _match_gitignore_rule(raw_line, rel_norm, basename)
        if matched:
            ignored = not neg
    return ignored


def _load_context_index(project_root: Path) -> Dict[str, Any]:
    idx_path = project_root / "memory" / "index" / "CONTEXT_INDEX.json"
    if not idx_path.is_file():
        return {}
    try:
        data = json.loads(idx_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _iter_unique_rev_nodes(rev: Dict[str, Any]) -> List[Dict[str, Any]]:
    seen, nodes = set(), []
    for v in rev.values():
        if not isinstance(v, dict) or v.get("kind") != "node":
            continue
        sig = v.get("node_id") or v.get("node_key") or v.get("path") or v.get("code")
        if sig and sig not in seen:
            seen.add(sig)
            nodes.append(v)
    return nodes


def _extract_rev_topic(entry: Dict[str, Any]) -> str:
    if (t := str(entry.get("topic") or "").strip()):
        return t
    tags = entry.get("facet_tags")
    return str(tags[0]).split(":")[1].strip() if isinstance(tags, list) and tags and ":" in str(tags[0]) else ""


def _format_match_item(m: Dict[str, Any]) -> Dict[str, Any]:
    return {f: m[f] for f in ("kind", "code", "path", "node_id", "node_key", "status", "topic", "summary_1line", "folded") if m.get(f) is not None and m.get(f) != ""}


def _scan_md_outline(md_path: Path) -> Dict[str, Any]:
    if not md_path.is_file(): return {}
    lines, in_fence, bp, raw = md_path.read_text(encoding="utf-8", errors="ignore").splitlines(), False, None, []
    for idx, ln in enumerate(lines, 1):
        s = ln.strip()
        if s.startswith("```"): in_fence = not in_fence; continue
        if in_fence: continue
        if bp is None and "<!-- 閱讀斷點" in s: bp = idx
        if re.match(r"^#{2,3}\s+", s) or s.startswith("<details>"):
            raw.append({"heading": "<details> 已落地歷史紀錄" if s.startswith("<details>") else s, "line_start": idx})
    sections = [{**sec, "line_end": (raw[i + 1]["line_start"] - 1 if i + 1 < len(raw) else len(lines))} for i, sec in enumerate(raw)]
    return {"total_lines": len(lines), "reading_breakpoint_line": bp, "sections": sections}


_ACTIVE_SPEC_STATUSES = {"draft", "reviewing", "stub_ready"}


def _resolve_spec_meta(spec: Dict[str, Any], rev: Dict[str, Any]) -> Tuple[str, str, str, str, str, bool]:
    """Return (code, node_key, path, status, summary_1line, is_audit) for a governing_specs item."""
    nid, nkey = str(spec.get("node_id") or ""), str(spec.get("node_key") or "")
    meta = (rev.get(nkey) or rev.get(nid)) if isinstance(rev, dict) else None
    meta = meta if isinstance(meta, dict) else {}
    path = re.sub(r"^(?:\./)+", "", str(spec.get("path") or meta.get("path") or "").replace("\\", "/"))
    eff_key = nkey or str(meta.get("node_key") or nid)
    code, status = str(spec.get("code") or meta.get("code") or ""), str(spec.get("status") or meta.get("status") or "").strip().lower()
    summary = str(spec.get("summary_1line") or meta.get("summary_1line") or "").strip()
    is_audit = path.startswith("memory/audits/") or eff_key.startswith("700.") or str(meta.get("artifact_type") or "").lower() == "audit"
    if isinstance(rev, dict) and rev and not meta and not status and not is_audit:
        status = "archived"
    return code, eff_key, path, status, summary, is_audit


def _split_script_governing_specs(raw_specs: Any, rev: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    """Split governing_specs into active_specs, past_audits (scar tissue), and verified_spec_count."""
    active_specs, past_audits, verified_count = [], [], 0
    for spec in (raw_specs if isinstance(raw_specs, list) else ()):
        if not isinstance(spec, dict): continue
        code, nkey, path, status, summary, is_audit = _resolve_spec_meta(spec, rev)
        if not (code or nkey or path): continue
        if is_audit:
            if (item := {k: v for k, v in (("code", code), ("node_key", nkey), ("path", path), ("summary_1line", summary)) if v}): past_audits.append(item)
        elif status in ("archived", "deprecated"):
            continue
        elif path.startswith("memory/codex/") or status in _ACTIVE_SPEC_STATUSES:
            active_specs.append({k: v for k, v in (("code", code), ("node_key", nkey), ("status", status or "verified"), ("path", path)) if v})
        else:
            verified_count += 1
    return active_specs, past_audits, verified_count


def _expand_entry_result(query: str, entry: Dict[str, Any], rev: Dict[str, Any], intel_map: Dict[str, Any], project_root: Optional[Path] = None) -> Dict[str, Any]:
    kind = entry.get("kind")
    if kind == "script":
        raw_cinfo = intel_map.get(entry.get("path", "")) if isinstance(intel_map, dict) else None
        cinfo = raw_cinfo if isinstance(raw_cinfo, dict) else {}
        imports, imported_by = list(cinfo.get("imports") or entry.get("imports") or []), list(cinfo.get("imported_by") or entry.get("imported_by") or [])
        active_specs, past_audits, verified_cnt = _split_script_governing_specs(entry.get("governing_specs") or cinfo.get("governing_specs") or [], rev)
        base = {k: v for k, v in entry.items() if k != "governing_specs"}
        return {"found": True, "query": query, **base, "imports": imports, "imported_by": imported_by, "active_specs": active_specs, "past_audits": past_audits, "verified_spec_count": verified_cnt}
    if kind == "node":
        deps = [{k: t[k] for k in ("code", "node_id", "node_key", "path", "summary_1line") if k in t} if isinstance(t := rev.get(d), dict) else {"ref": d} for d in (entry.get("depends_on") or [])]
        govs = [{k: t[k] for k in ("code", "path", "line_range") if k in t} if isinstance(t := rev.get(g), dict) else {"code": g} for g in (entry.get("governed_scripts") or [])]
        res: Dict[str, Any] = {"found": True, "query": query, **entry, "neighbors": {"depends_on": deps, "governed_scripts": govs}}
        if project_root is not None and entry.get("path"): res.update(_scan_md_outline(project_root / str(entry["path"])))
        if entry.get("artifact_type") == "blueprint" or entry.get("type") == "blueprint" or entry.get("shard_modules"):
            bp_refs = {x for x in (str(entry.get("node_key") or ""), str(entry.get("node_id") or "")) if x}
            bp_shards = {str(s).strip() for s in (entry.get("shard_modules") or []) if str(s).strip()}
            children = [
                n for n in _iter_unique_rev_nodes(rev)
                if n is not entry and (not entry.get("node_id") or n.get("node_id") != entry.get("node_id"))
                and (str(n.get("parent_blueprint") or "").strip() in bp_refs or str(n.get("node_key") or "") in bp_shards or str(n.get("node_id") or "") in bp_shards)
            ]
            children.sort(key=lambda s: str(s.get("path") or ""))
            expanded = [{k: c.get(k, [] if k in ("stub_paths", "depends_on") else "") for k in ("code", "node_id", "node_key", "status", "stub_paths", "summary_1line", "path", "depends_on")} for c in children]
            res["expanded_shards"] = expanded
        return res
    scripts = [v["code"] for v in rev.values() if isinstance(v, dict) and v.get("kind") == "script" and v.get("dir_code") == entry.get("code")]
    return {"found": True, "query": query, **entry, "neighbors": {"scripts": scripts} if kind == "dir" else {}}


def query_codebook_entry(project_root: Path, query: str) -> Dict[str, Any]:
    """O(1) reverse_lookup query with blueprint shard, status bucket, topic, and substring expansion."""
    q = (query or "").strip()
    if not q:
        return {"found": False, "query": query, "matches": []}
    idx = _load_context_index(project_root)
    rev, intel_map = (idx.get("codebook_map") or {}).get("reverse_lookup"), idx.get("code_intelligence_map") or {}
    if not isinstance(rev, dict):
        return {"found": False, "query": query, "matches": []}
    if isinstance(direct := rev.get(q) or rev.get(q.upper()) or rev.get(re.sub(r"(?<=\.)([A-Za-z]?)0+(\d+)", r"\1\2", q.upper())), dict):
        return _expand_entry_result(query, direct, rev, intel_map, project_root)
    nodes = _iter_unique_rev_nodes(rev)
    if (m_st := re.match(r"^(status|\d{3}):([A-Za-z_]+)$", q, re.IGNORECASE)):
        scope, target_st = m_st.group(1).lower(), m_st.group(2).lower()
        st_matches = sorted(
            [n for n in nodes if str(n.get("status") or "").lower() == target_st and (scope == "status" or str(n.get("subdomain") or "") == scope or str(n.get("domain_code") or "") == scope or str(n.get("code") or "").split(".")[0] == scope)],
            key=lambda x: str(x.get("path") or x.get("code") or ""),
        )
        return {"found": bool(st_matches), "query": q, "query_type": "status_bucket", "matches": [_format_match_item(m) for m in st_matches]}
    ql = q.lower()
    if (topic_nodes := sorted([n for n in nodes if _extract_rev_topic(n).lower() == ql], key=lambda x: str(x.get("path") or x.get("code") or ""))):
        return {"found": True, "query": q, "query_type": "topic", "topic": _extract_rev_topic(topic_nodes[0]), "matches": [_format_match_item(m) for m in topic_nodes]}
    matches = search_reverse_lookup_matches(rev, q)
    if not matches:
        return {"found": False, "query": query, "matches": []}
    res = _expand_entry_result(query, matches[0], rev, intel_map, project_root)
    res["matches"] = [_format_match_item(m) for m in matches[:10]]
    return res


def check_code_to_spec_drift(project_root: Path, rel_path: str) -> Optional[str]:
    """Return a Code-to-Spec drift warning if non-markdown rel_path has governing_specs."""
    rel = (rel_path or "").strip().replace("\\", "/").lstrip("./")
    if not rel or rel.endswith(".md"): return None
    intel_map = _load_context_index(project_root).get("code_intelligence_map")
    info = intel_map.get(rel) if isinstance(intel_map, dict) else None
    specs = info.get("governing_specs") if isinstance(info, dict) else None
    if not isinstance(specs, list) or not specs: return None
    bullets = "\n".join(f"  - [{s.get('node_key') or s.get('node_id', '')} | {s.get('node_id', '')}] `{s.get('path', '')}`" for s in specs if isinstance(s, dict))
    if not bullets: return None
    return f"⚠️ [Code-to-Spec Drift Alert | 源碼變更連動警報] 已修改受規格綁定源碼 `{rel}`：\n{bullets}\n💡 若本次變更涉及介面、路由或安全規則調整，請同步檢視並更新對應記憶節點與 `epistemic_profile`。"


_SELF_SCHEMA_RE = re.compile(r"^(?:\S*[/\\])?netark-mcp(?:\.exe|\.pyz)?$")


def _parse_self_oracle_args(tokens: List[str]) -> Optional[Tuple[str, str]]:
    if len(tokens) >= 2 and tokens[0] in ("python", "python3") and tokens[1] == "schemas/schema_validator.py": root_flag, rest = "--project-root", tokens[2:]
    elif len(tokens) >= 3 and tokens[0] in ("python", "python3") and tokens[1] == "scripts/netark_mcp_server.py" and tokens[2] == "oracle": root_flag, rest = "--cwd", tokens[3:]
    elif len(tokens) >= 2 and _SELF_SCHEMA_RE.fullmatch(tokens[0]) and tokens[1] == "oracle": root_flag, rest = "--cwd", tokens[2:]
    else: return None
    seen, i = {}, 0
    while i < len(rest):
        tok = rest[i]
        if tok in (root_flag, "--file") and i + 1 < len(rest): flag, val, i = tok, rest[i + 1], i + 2
        elif tok.startswith((f"{root_flag}=", "--file=")): flag, val = tok.split("=", 1); i += 1
        else: return None
        if flag in seen or not val: return None
        seen[flag] = val
    return (seen.get(root_flag, "."), seen["--file"]) if "--file" in seen else None


def check_stub_syntax(stub_target: Path, checked_stubs: Optional[Set[Path]] = None) -> Optional[str]:
    """Compile a Python stub file in-process with optional per-run deduplication."""
    resolved = stub_target.resolve()
    if checked_stubs is not None and resolved in checked_stubs:
        return None
    try:
        py_compile.compile(str(resolved), doraise=True)
    except (py_compile.PyCompileError, OSError) as exc:
        return str(exc).strip()
    if checked_stubs is not None:
        checked_stubs.add(resolved)
    return None


def split_top_level_and(cmd: str) -> Optional[List[str]]:
    """Split a command on unquoted '&&' unless unquoted shell operators make splitting unsafe."""
    parts, buf, quote, esc, i, n = [], [], "", False, 0, len(cmd)
    while i < n:
        ch = cmd[i]
        if esc: buf.append(ch); esc = False
        elif ch == "\\" and quote != "'": buf.append(ch); esc = True
        elif quote:
            buf.append(ch)
            if ch == quote: quote = ""
        elif ch in ("'", '"'): quote = ch; buf.append(ch)
        elif cmd.startswith("&&", i):
            if not (seg := "".join(buf).strip()): return None
            parts.append(seg); buf = []; i += 2; continue
        elif ch in "|;><`" or cmd.startswith("$(", i): return None
        else: buf.append(ch)
        i += 1
    if quote or esc or not (tail := "".join(buf).strip()):
        return None
    return parts + [tail]


def is_self_schema_oracle(cmd: str, expected_code: int, md_path: Path, project_root: Path) -> bool:
    """Return True when the oracle command only re-validates the current Markdown file with expected_code == 0."""
    if expected_code != 0 or not (parts := split_top_level_and(cmd.strip())) or len(parts) != 1: return False
    try: parsed = _parse_self_oracle_args(shlex.split(parts[0]))
    except ValueError: return False
    if not parsed: return False
    root_res = project_root.resolve()
    base_res = (root_res / parsed[0]).resolve()
    return base_res == root_res and (base_res / parsed[1]).resolve() == md_path.resolve()


def _exec_oracle_cmd(sub_cmd: str, project_root: Path, oracle_cache: Optional[Dict[str, Tuple[int, str]]]) -> Tuple[int, str]:
    if oracle_cache is not None and sub_cmd in oracle_cache:
        return oracle_cache[sub_cmd]
    proc = subprocess.run(sub_cmd, shell=True, cwd=str(project_root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
    res = (proc.returncode, (proc.stderr or "").strip() or (proc.stdout or "").strip())
    if oracle_cache is not None:
        oracle_cache[sub_cmd] = res
    return res


def run_cached_oracle(cmd: str, expected_code: int, md_path: Path, project_root: Path, oracle_cache: Optional[Dict[str, Tuple[int, str]]] = None) -> Optional[str]:
    """Execute a verification_oracle command with self-schema short-circuit, && splitting, and caching."""
    safe_cmd = re.sub(r"\s+--run-oracle\b", "", cmd) if any(k in cmd for k in ("schema_validator.py", "netark-mcp", "netark_mcp_server.py")) else cmd
    if is_self_schema_oracle(safe_cmd, expected_code, md_path, project_root):
        return None
    if expected_code == 0 and (parts := split_top_level_and(safe_cmd)) and len(parts) > 1:
        for sub_cmd in parts:
            rc, out = _exec_oracle_cmd(sub_cmd, project_root, oracle_cache)
            if rc != 0:
                return f"[AS-03 Oracle Failed] 指令 `{cmd}` 子命令 `{sub_cmd}` 回傳碼 {rc} != 預期 0。輸出: {out}"
        return None
    rc, out = _exec_oracle_cmd(safe_cmd, project_root, oracle_cache)
    return f"[AS-03 Oracle Failed] 指令 `{cmd}` 回傳碼 {rc} != 預期 {expected_code}。輸出: {out}" if rc != expected_code else None


def collect_changed_memory_files(project_root: Path) -> List[Path]:
    """Return existing modified/untracked governed Markdown files under memory/ (excluding CONTEXT_MAP.md)."""
    proc = subprocess.run(["git", "status", "--porcelain", "-uall", "--", "memory"], cwd=str(project_root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if proc.returncode != 0:
        return []
    found: Set[Path] = set()
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        raw_rel = line[3:].strip().split(" -> ")[-1].strip().strip('"')
        if raw_rel.endswith(".md") and Path(raw_rel).name != "CONTEXT_MAP.md" and (cand := (project_root / raw_rel).resolve()).is_file():
            found.add(cand)
    return sorted(found)


def _sanitize_rel_path(raw: Any) -> Optional[str]:
    if not isinstance(raw, str) or not (s := raw.strip()): return None
    norm = re.sub(r"^(?:\./)+", "", s.replace("\\", "/"))
    if not norm or norm == "." or norm.startswith("/") or Path(norm).is_absolute() or re.match(r"^[A-Za-z]:", norm) or ".." in Path(norm).parts:
        return None
    return norm


def _collect_git_changed_paths(project_root: Path) -> Optional[List[str]]:
    if not project_root.is_dir(): return None
    try:
        proc = subprocess.run(["git", "-c", "core.quotepath=false", "status", "--porcelain", "-uall"], cwd=str(project_root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=10, check=False)
    except (OSError, subprocess.SubprocessError, UnicodeError): return None
    if proc.returncode != 0: return None
    return [norm for ln in (proc.stdout or "").splitlines() if len(ln) >= 4 and (norm := _sanitize_rel_path(ln[3:].strip().split(" -> ")[-1].strip().strip('"')))]


def _advisory_specs_for_file(info: Dict[str, Any], rev: Dict[str, Any], changed_memory: Set[str]) -> List[str]:
    items: List[str] = []
    for spec in (info.get("governing_specs") if isinstance(info.get("governing_specs"), list) else ()):
        if not isinstance(spec, dict): continue
        _, nkey, path, status, _, is_audit = _resolve_spec_meta(spec, rev)
        if is_audit or status in ("archived", "deprecated") or (path and path in changed_memory): continue
        if not path.startswith("memory/codex/") and status not in _ACTIVE_SPEC_STATUSES: continue
        label = f"{nkey} ({path})" if (nkey and path) else (nkey or path)
        if label and label not in items: items.append(label)
        if len(items) >= 5: break
    return items


def collect_oracle_spec_drift_advisory(project_root: Path, changed_paths: Optional[List[str]] = None) -> Dict[str, List[str]]:
    """Reconcile changed source files against active specs & core codex rules; auto-silence already-updated specs."""
    idx = _load_context_index(project_root)
    if not isinstance(intel_map := idx.get("code_intelligence_map"), dict) or not intel_map: return {}
    cb = idx.get("codebook_map")
    rev = cb.get("reverse_lookup") if isinstance(cb, dict) and isinstance(cb.get("reverse_lookup"), dict) else {}
    raw_changed = _collect_git_changed_paths(project_root) if changed_paths is None else changed_paths
    if not isinstance(raw_changed, (list, tuple, set)): return {}
    clean_paths = list(dict.fromkeys(norm for p in raw_changed if (norm := _sanitize_rel_path(p))))
    changed_memory, advisory = {p for p in clean_paths if p.startswith("memory/")}, {}
    for rel in clean_paths:
        if len(advisory) >= 15: break
        if rel.startswith("memory/") or not isinstance(info := intel_map.get(rel), dict): continue
        if (items := _advisory_specs_for_file(info, rev, changed_memory)): advisory[rel] = items
    return advisory
