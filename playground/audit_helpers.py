#!/usr/bin/env python3
"""NetArk Playground v2 Multi-AST Violation Collector & DLP Redaction Helpers (`audit_helpers.py`).

Pure Python stdlib helpers reusing real `schemas.code_hygiene_ast` & `schemas.workspace_placement_guard`
primitives to surface all P1-P4 Python AST violations and strictly redact plaintext secrets before JS return.
"""

from __future__ import annotations

import ast
import textwrap
from typing import Any, Callable, Dict, List, Optional, Tuple

FORBIDDEN_SECRET_KEYS = frozenset({"value", "raw", "source_blob", "match"})
_DLP_HINT_KEYS = frozenset({"value", "raw", "source_blob", "match", "entropy", "layer"})
_ResolveFn = Callable[[str, str], Tuple[str, str, str]]


def locate_secret_line(raw_text: str, value: Any = None, source_blob: Any = None, inv_re: Any = None) -> Optional[int]:
    """Compute 1-based line number for a DLP finding in raw_text, or None if absent."""
    if not isinstance(raw_text, str) or not raw_text:
        return None
    candidates = [c for c in (value, source_blob) if isinstance(c, str) and c]
    for needle in candidates:
        if (idx := raw_text.find(needle)) >= 0:
            return raw_text.count("\n", 0, idx) + 1
    if inv_re is None:
        return None
    for lineno, line in enumerate(raw_text.splitlines(), 1):
        cleaned = inv_re.sub("", line)
        if any(needle in cleaned for needle in candidates):
            return lineno
    return None


def sanitize_dlp_finding(sf: Dict[str, Any], raw_text: str = "", sec_doc: str = "", sec_alt: str = "", inv_re: Any = None) -> Dict[str, Any]:
    """Strip all plaintext secret fields and return only safe DLP metadata with 1-based line."""
    s_type = str(sf.get("type") or sf.get("pattern") or "SECRET")
    raw_line = sf.get("line")
    line = int(raw_line) if isinstance(raw_line, int) and raw_line > 0 else None
    if line is None and raw_text:
        line = locate_secret_line(raw_text, sf.get("value"), sf.get("source_blob"), inv_re=inv_re)
    return {
        "type": s_type, "pattern": s_type, "line": line, "layer": str(sf.get("layer") or "raw"),
        "entropy": sf.get("entropy"), "code": str(sf.get("code") or "SEC-PREWRITE-SECRET"),
        "rule_doc": str(sf.get("rule_doc") or sec_doc or "memory/codex/100_ARCH_RULES.md"),
        "suggested_alternative": str(sf.get("suggested_alternative") or sec_alt or "Remove hardcoded secrets and read via os.environ.get('KEY_NAME') or process.env.KEY_NAME."),
    }


def sanitize_verdict_findings(findings: Any, raw_text: str = "", sec_doc: str = "", sec_alt: str = "", inv_re: Any = None) -> List[Dict[str, Any]]:
    """Sanitize Tab 2 verdict findings list so zero plaintext secret values ever cross to JS."""
    if not isinstance(findings, list):
        return []
    safe_items: List[Dict[str, Any]] = []
    for item in findings:
        if not isinstance(item, dict):
            continue
        is_dlp = bool(_DLP_HINT_KEYS & set(item.keys())) or ("type" in item and "allowed" not in item)
        safe_items.append(
            sanitize_dlp_finding(item, raw_text=raw_text, sec_doc=sec_doc, sec_alt=sec_alt, inv_re=inv_re)
            if is_dlp else {k: v for k, v in item.items() if k not in FORBIDDEN_SECRET_KEYS}
        )
    return safe_items


def _parse_python_ast(raw_text: str, rel_path: str) -> Optional[ast.AST]:
    """Parse Python source with dedent fallback; return None cleanly on syntax errors."""
    for cand in (raw_text, textwrap.dedent(raw_text)):
        try:
            return ast.parse(cand, filename=rel_path or "<memory>")
        except (SyntaxError, IndentationError, ValueError):
            continue
    return None


def _enrich_violation(item: Dict[str, Any], resolve_remediation: _ResolveFn) -> Dict[str, Any]:
    clean_r, doc, alt = resolve_remediation(str(item.get("code") or ""), str(item.get("reason") or ""))
    return {**item, "reason": clean_r, "rule_doc": doc, "suggested_alternative": alt}


def _collect_func_violations(
    funcs: List[ast.AST],
    lines: List[str],
    rel_path: str,
    hyg_mod: Any,
    wpg_mod: Any,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    p1_list: List[Dict[str, Any]] = []
    p3_list: List[Dict[str, Any]] = []
    p4_list: List[Dict[str, Any]] = []
    for node in funcs:
        ln = getattr(node, "lineno", 1)
        def_line = lines[ln - 1].lower() if 1 <= ln <= len(lines) else ""
        depth = hyg_mod._max_cf_depth(node.body, 0)
        if depth > 4:
            p1_list.append({
                "allowed": False, "code": "CODE-ARROW-NESTING", "function": node.name, "depth": depth, "line": ln,
                "reason": f"[P1 CODE-ARROW-NESTING] Function '{node.name}' in '{rel_path}' reaches control-flow nesting depth {depth} (> 4 max allowed, line {ln}). Flatten using Early-Return guard clauses (`if not cond: return/continue`) or extract a helper.",
            })
        loop_depth = wpg_mod._max_loop_depth(node.body, 0)
        if loop_depth > 2 and "noqa: nested-loops" not in def_line:
            p3_list.append({
                "allowed": False, "code": "CODE-NESTED-LOOPS", "function": node.name, "depth": loop_depth, "line": ln,
                "reason": f"[P3 CODE-NESTED-LOOPS] Function '{node.name}' in '{rel_path}' reaches loop nesting depth {loop_depth} (> 2 max allowed, line {ln}). Flatten loops or use vectorization/lookup tables.",
            })
        span = wpg_mod._effective_func_lines(node, lines)
        if span > 70 and "noqa: god-function" not in def_line:
            p4_list.append({
                "allowed": False, "code": "CODE-GOD-FUNCTION", "function": node.name, "lines": span, "line": ln,
                "reason": f"[P4 CODE-GOD-FUNCTION] Function '{node.name}' in '{rel_path}' is {span} effective lines long (> 70 max allowed, line {ln}). Refactor into smaller helper functions.",
            })
    return p1_list, p3_list, p4_list


def collect_all_python_ast_violations(
    raw_text: str,
    rel_path: str,
    hyg_mod: Any,
    wpg_mod: Any,
    resolve_remediation: _ResolveFn,
) -> List[Dict[str, Any]]:
    """Collect all P1-P4 Python AST violations in deterministic order without short-circuiting."""
    if not raw_text or not raw_text.strip():
        return []
    tree = _parse_python_ast(raw_text, rel_path)
    if tree is None:
        return []
    lines = raw_text.splitlines()
    funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    p1_list, p3_list, p4_list = _collect_func_violations(funcs, lines, rel_path, hyg_mod, wpg_mod)
    p2_list: List[Dict[str, Any]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ExceptHandler) and hyg_mod._is_silent_except_body(node.body)):
            continue
        ln = getattr(node, "lineno", 1)
        s_ln, e_ln = max(0, ln - 1), min(len(lines), getattr(node, "end_lineno", ln))
        if "noqa: silent-except" not in "\n".join(lines[s_ln:e_ln]).lower():
            p2_list.append({
                "allowed": False, "code": "CODE-SILENT-EXCEPT", "line": ln,
                "reason": f"[P2 CODE-SILENT-EXCEPT] Silent exception block (`except ...: pass`) in '{rel_path}' at line {ln} without '# noqa: silent-except'. Handle/log the exception explicitly, or append '# noqa: silent-except'.",
            })
    return [_enrich_violation(item, resolve_remediation) for item in (*p1_list, *p2_list, *p3_list, *p4_list)]
