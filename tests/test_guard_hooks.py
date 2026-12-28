#!/usr/bin/env python3
"""Public regression tests for deterministic PreToolUse security, AST, RIBC, and context-map gates."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from schemas.mcp_tools_core import run_closed_mcp_init  # noqa: E402


def _run_agy_hook(cwd: str, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    payload = json.dumps({"workspacePaths": [cwd], "toolCall": {"name": name, "args": args}})
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "netark_mcp_server.py"), "hook", "--hook-mode", "agy", "--cwd", cwd],
        input=payload,
        cwd=cwd,
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout)


class TestGuardHooks(unittest.TestCase):
    """Verify deterministic PreToolUse guard blocks without LLM drift."""

    def test_security_ast_ribc_and_context_map_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_closed_mcp_init(tmp, target="agy", lang="en")
            fake_key = "AKIA" + "IOSFODNN7EXAMPLE"
            deep_py = (
                "def f(a):\n if a:\n  for x in a:\n   while x:\n    try:\n"
                "     if x == 1:\n      return 1\n    except ValueError:\n     return 0\n"
            )
            cases = [
                ("read_file", {"Path": ".env"}, "SEC-CRED"),
                ("write_file", {"Path": "projects/demo/src/app.py", "Content": f'K = "{fake_key}"'}, "SEC-PREWRITE-SECRET"),
                ("write_file", {"Path": "projects/demo/src/deep.py", "Content": deep_py}, "CODE-ARROW-NESTING"),
                ("invoke_subagent", {"TypeName": "self", "Role": "Coder", "Prompt": "Write module"}, "SPEC-RIBC-GATE"),
                ("read_file", {"Path": "memory/codex/CONTEXT_MAP.md"}, "CONTEXT-MAP-READ-GATE"),
            ]
            for tool_name, tool_args, expected_code in cases:
                verdict = _run_agy_hook(tmp, tool_name, tool_args)
                self.assertEqual(verdict.get("decision"), "deny", (tool_name, verdict))
                self.assertIn(expected_code, verdict.get("reason", ""), verdict)

            cp_verdict = _run_agy_hook(tmp, "edit_file", {"Path": ".agents/hooks.json", "Target": "a", "Replacement": "b"})
            self.assertEqual(cp_verdict.get("decision"), "force_ask", cp_verdict)
            self.assertIn("SEC-CONTROL-PLANE", cp_verdict.get("reason", ""), cp_verdict)

    def test_closed_core_memory_write_alignment(self) -> None:
        valid_fm = '---\nnode_id: "MEM-2026-0008"\n---\n# Core Ledger\n'
        with tempfile.TemporaryDirectory() as tmp:
            run_closed_mcp_init(tmp, target="agy", lang="en")
            (Path(tmp) / "memory" / "LEDGER.md").unlink()

            ok_verdict = _run_agy_hook(tmp, "write_file", {"Path": "memory/LEDGER.md", "Content": valid_fm})
            self.assertEqual(ok_verdict.get("decision"), "allow", ok_verdict)

            bad_raw = _run_agy_hook(tmp, "write_file", {"Path": "memory/LEDGER.md", "Content": "# No frontmatter\n"})
            self.assertEqual(bad_raw.get("decision"), "deny", bad_raw)
            self.assertIn("SCHEMA-403-PREFILL", bad_raw.get("reason", ""), bad_raw)

            for rel in ("memory/specs/500_02_DIRECT.md", "memory/random_junk.md"):
                redir = _run_agy_hook(tmp, "write_file", {"Path": rel, "Content": valid_fm})
                self.assertEqual(redir.get("decision"), "deny", (rel, redir))
                self.assertIn("MCP-PROB-01-REDIRECT", redir.get("reason", ""), redir)

    def test_200_13_subagent_slim_boot_and_optin_idle_cache_brake(self) -> None:
        import os
        import time
        from schemas import idle_cache_guard as icg

        with tempfile.TemporaryDirectory() as tmp:
            run_closed_mcp_init(tmp, target="agy", lang="en")
            # Subagent SessionStart receives slim boot (<= 2500 chars) vs main full codebook map
            main_ss = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "netark_mcp_server.py"), "hook", "--session-start-mode", "agy", "--cwd", tmp],
                input=json.dumps({"workspacePaths": [tmp], "conversationId": "c-main", "rootConversationId": "c-main"}),
                cwd=tmp,
                text=True,
                capture_output=True,
                check=True,
            )
            sub_ss = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "netark_mcp_server.py"), "hook", "--session-start-mode", "agy", "--cwd", tmp],
                input=json.dumps({"workspacePaths": [tmp], "conversationId": "c-sub", "rootConversationId": "c-main"}),
                cwd=tmp,
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertLess(len(sub_ss.stdout), len(main_ss.stdout))
            self.assertIn("[HYG-AST]", sub_ss.stdout)
            self.assertNotIn("@M (Nodes)", sub_ss.stdout)
            self.assertNotIn("Session Boot Handover", sub_ss.stdout)

            # Opt-In idle cache brake: disabled by default, enabled via NETARK_IDLE_BRAKE=1 (15m / 250K defaults)
            state_path = Path(tmp) / "idle_state.json"
            tpath = Path(tmp) / "t.jsonl"
            tpath.write_text(json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": 40000, "cache_read_tokens": 220000}) + "\n", encoding="utf-8")
            icg.record_session_activity("ws:main", str(tpath), now_ts=1000.0, state_path=state_path)
            orig = os.environ.pop("NETARK_IDLE_BRAKE", None)
            try:
                self.assertEqual(icg.evaluate_idle_cache_brake("ws:main", tmp, now_ts=5000.0, state_path=state_path)["action"], "allow")
                os.environ["NETARK_IDLE_BRAKE"] = "1"
                res = icg.evaluate_idle_cache_brake("ws:main", tmp, now_ts=2000.0, state_path=state_path)
                self.assertEqual(res["action"], "terminate")
                bypass = icg.evaluate_idle_cache_brake("ws:main", tmp, now_ts=2060.0, state_path=state_path)
                self.assertEqual(bypass.get("bypassed"), True)
            finally:
                if orig is None:
                    os.environ.pop("NETARK_IDLE_BRAKE", None)
                else:
                    os.environ["NETARK_IDLE_BRAKE"] = orig


if __name__ == "__main__":
    unittest.main()
