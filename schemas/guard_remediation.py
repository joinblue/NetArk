#!/usr/bin/env python3
"""NetArk Guard Remediation Registry & Formatter (guard_remediation.py).

Governing Node: 500.SHARD_GUARD_REMEDIATION_AND_READ_GUARD_SPLIT.v1 (parent: 200.TOKEN_EFFICIENCY_AND_GUARD_MODULARIZATION_MASTER.v1).
Pure Python stdlib single source of truth for guard remediation pointers and formatting.
"""

from __future__ import annotations

from typing import Dict, Optional, Tuple

REMEDIATION_REGISTRY: Dict[str, Tuple[str, str]] = {
    "SIDECAR-GATE": (
        "memory/specs/500_14_SHARD_GUARD_REMEDIATION_AND_READ_GUARD_SPLIT.md",
        "Choose one compliant path: "
        "(A) Locate exact line ranges via netark_query(query=...) then call read_file(Path=..., StartLine=..., EndLine=...) (<=600 lines/call, max 2 slices/file); "
        "(B) Delegate whole-file digestion to invoke_subagent(TypeName='research', Role='Codebase Researcher', Prompt=...) "
        "(Claude: Task(subagent_type='Explore', prompt=...)). "
        "NEVER bypass with shell dumps (cat/head/tail/sed/awk) or salami-slicing.",
    ),
    "SPEC-RIBC-GATE": (
        "memory/specs/500_02_SHARD_RIBC_GATE.md",
        "Path A (Readonly): set Role/TypeName to a readonly whitelist role (research, Explore, Plan, scout, auditor, reviewer, challenger, architect). "
        "Path B (Construction): provide [R] path, [I] line cap, [B] 4Q boundaries (失敗回滾／省略欄位繼承／跨規則數值疊加／畸形輸入繞過), "
        "[C] 輸入輸出型別簽章＋至少 1 個測試標的（test_*.py / pytest / assert）或負向驗收案例 (>=60 chars).",
    ),
    "SEC-CRED": (
        "memory/codex/100_ARCH_RULES.md",
        "Never read/write .env*, auth.json, or key files; use os.environ.get('KEY_NAME') or *.example templates.",
    ),
    "SEC-CONTROL-PLANE": (
        "memory/codex/100_ARCH_RULES.md",
        "Control-plane updates require explicit human confirmation or authorized governance mode.",
    ),
    "SEC-CODE-PLACEMENT": (
        "memory/codex/100_ARCH_RULES.md",
        "Place business code under projects/<project_id>/{src,scripts,tests,configs}/ or tests under scratch/test_<name>.py.",
    ),
    "SEC-PREWRITE-SECRET": (
        "memory/codex/100_ARCH_RULES.md",
        "Remove hardcoded secrets and read via os.environ.get('KEY_NAME') or process.env.KEY_NAME.",
    ),
    "SEC-SSRF": (
        "memory/specs/100_01_SHARD_AST_DLP_GUARD.md",
        "Use public https:// URLs only; localhost, RFC1918 private IPs, and metadata endpoints are blocked.",
    ),
    "SEC-XPIA-WEB": (
        "memory/specs/100_01_SHARD_AST_DLP_GUARD.md",
        "Sanitize untrusted web parameters and strip prompt-override or shell-pipe injection text.",
    ),
    "SEC-DLP-EGRESS": (
        "memory/codex/100_ARCH_RULES.md",
        "Strip plaintext tokens/keys from outbound commands or replace them with redacted placeholders.",
    ),
    "SEC-EXFIL-01": (
        "memory/codex/100_ARCH_RULES.md",
        "Remove secret environment variable expansions and command substitutions from outbound network commands.",
    ),
    "MODULARITY-GATE": (
        "memory/codex/100_ARCH_RULES.md",
        "First explain your module-splitting plan vs reason for keeping a single file to the human, and only proceed after human confirmation (Allow or adding the path to modularity_exempt_paths).",
    ),
    "SCHEMA-403-PREFILL": (
        "memory/specs/500_01_SHARD_HOOK_LIFECYCLE.md",
        "Prepend the full YAML frontmatter skeleton, write notes to memory/wiki/, or run sync_doc_metadata.py --init.",
    ),
    "SPEC-FILENAME-FORMAT": (
        "memory/specs/500_01_SHARD_HOOK_LIFECYCLE.md",
        "Rename the node to <domain>_<2-digit-seq>_<UPPER_SLUG>.md using the suggested next sequence.",
    ),
    "MCP-PROB-01-REDIRECT": (
        "memory/specs/500_03_SHARD_CLOSED_MCP_PACKAGE.md",
        "Use MCP netark_record(intent=..., title=..., body=..., mode='preflight'|'write') instead of direct writes.",
    ),
    "SPEC-AST-SYNC-GATE": (
        "memory/specs/500_04_SHARD_NEXUS_HOOK_ENHANCEMENTS.md",
        "Cite real AST public symbols from affected_paths or tag planned/new files with stub/new intent.",
    ),
    "SPEC-BLUEPRINT-REQUIRED": (
        "memory/specs/500_05_SHARD_LIFECYCLE_AND_STEP_GATE.md",
        "Create a Master Blueprint (netark_record intent='blueprint') first, then bind this shard spec via topology.parent_blueprint.",
    ),
    "STUB-FIRST-GATE": (
        "memory/specs/500_05_SHARD_LIFECYCLE_AND_STEP_GATE.md",
        "Bind the new module in a draft/reviewing Spec's topology.stub_paths -> create a Python stub skeleton (pass/.../raise NotImplementedError) -> promote Spec to status: 'stub_ready' -> implement full code.",
    ),
    "CODE-ARROW-NESTING": (
        "memory/specs/100_01_SHARD_AST_DLP_GUARD.md",
        "Flatten control-flow nesting to <=4 layers using Early-Return guard clauses or helper functions.",
    ),
    "CODE-SILENT-EXCEPT": (
        "memory/specs/100_01_SHARD_AST_DLP_GUARD.md",
        "Handle or log exceptions explicitly, or annotate intentional fallbacks with '# noqa: silent-except'.",
    ),
    "CODE-NESTED-LOOPS": (
        "memory/specs/100_01_SHARD_AST_DLP_GUARD.md",
        "Flatten loop nesting to <=2 layers via helper extraction or dict/set lookups.",
    ),
    "CODE-GOD-FUNCTION": (
        "memory/specs/100_01_SHARD_AST_DLP_GUARD.md",
        "Refactor functions exceeding 70 effective lines into smaller single-purpose helpers.",
    ),
}
_CMD_REM: Tuple[str, str] = (
    "memory/specs/100_01_SHARD_AST_DLP_GUARD.md",
    "Avoid destructive rm/disk-format/chmod-root or remote curl|sh execution patterns.",
)
_DEF_REM: Tuple[str, str] = (
    "memory/codex/100_ARCH_RULES.md",
    "Review the policy reason above and choose a compliant workspace-safe alternative.",
)


def format_guard_remediation(code: Optional[str], reason: Optional[str]) -> str:
    """Append standardized [RuleDoc] and [SuggestedAlternative] pointers unless already present."""
    base = (str(reason) if reason else "Blocked by policy.").rstrip() or "Blocked by policy."
    if "[RuleDoc]" in base:
        return base
    code_s = str(code or "")
    doc, alt = REMEDIATION_REGISTRY.get(code_s) or (_CMD_REM if code_s.startswith("SEC-CMD-") else _DEF_REM)
    return f"{base}\n  [RuleDoc]: {doc}\n  [SuggestedAlternative]: {alt}"
