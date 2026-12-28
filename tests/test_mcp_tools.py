#!/usr/bin/env python3
"""Public regression tests for MCP tool schemas, 4-key annotations, Pi .ts hints, and tool handlers."""

from __future__ import annotations

import datetime
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from schemas.mcp_tools_core import MCP_TOOLS_SCHEMA, handle_mcp_tool_call, run_closed_mcp_init  # noqa: E402


class TestMCPToolsAndAnnotations(unittest.TestCase):
    """Verify MCP schema token budget, annotations parity, and query/record/guard execution."""

    def test_mcp_schema_annotations_and_budget(self) -> None:
        self.assertEqual([t["name"] for t in MCP_TOOLS_SCHEMA], ["netark_query", "netark_record", "netark_guard"])
        compact = json.dumps(MCP_TOOLS_SCHEMA, separators=(",", ":"))
        self.assertLessEqual(len(compact), 4000)
        self.assertLessEqual(len(compact) // 4, 1000)
        expected_ro = {"netark_query": True, "netark_record": False, "netark_guard": True}
        req_keys = {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
        for tool in MCP_TOOLS_SCHEMA:
            ann = tool.get("annotations", {})
            self.assertEqual(set(ann.keys()), req_keys)
            self.assertIs(ann["readOnlyHint"], expected_ro[tool["name"]])
            self.assertIs(ann["openWorldHint"], False)

    def test_pi_extensions_declare_annotations(self) -> None:
        pi_dir = ROOT / "templates" / "hosts" / "pi" / "extensions"
        for rel in ("model-router.ts", "subagent/index.ts", "web-research.ts"):
            text = (pi_dir / rel).read_text(encoding="utf-8")
            self.assertIn("annotations:", text, rel)
            for key in ("readOnlyHint:", "destructiveHint:", "idempotentHint:", "openWorldHint:"):
                self.assertIn(key, text, f"{rel} missing {key}")

    def test_query_record_and_guard_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            init_res = run_closed_mcp_init(tmp, target="memory", lang="en")
            self.assertEqual(init_res["status"], "ok")

            q0 = handle_mcp_tool_call("netark_query", {"query": "000"}, tmp)
            self.assertTrue(q0["found"])
            self.assertIsInstance(q0.get("total_lines"), int)
            self.assertIsInstance(q0.get("sections"), list)

            pre = handle_mcp_tool_call(
                "netark_record",
                {"intent": "note", "title": "Public Test Note", "mode": "preflight", "body": "- [FACT] Verified.\n"},
                tmp,
            )
            self.assertTrue(pre["ok"], pre)
            wr = handle_mcp_tool_call(
                "netark_record",
                {"intent": "note", "title": "Public Test Note", "mode": "write", "body": "- [FACT] Verified.\n"},
                tmp,
            )
            self.assertTrue(wr["ok"], wr)
            self.assertTrue((Path(tmp) / wr["target_path"]).is_file())

            for act in ("status", "oracle", "handover", "setup"):
                gres = handle_mcp_tool_call("netark_guard", {"action": act}, tmp)
                self.assertTrue(gres["ok"], (act, gres))

    def test_init_avoids_node_id_and_node_key_collisions(self) -> None:
        year = datetime.date.today().year
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_res = run_closed_mcp_init(tmp, target="memory", lang="en")
            self.assertEqual(init_res["status"], "ok")
            (root / "memory" / "LEDGER.md").unlink()
            soul_p = root / "memory" / "codex" / "000_SOUL.md"
            soul_p.write_text(soul_p.read_text(encoding="utf-8").replace("MEM-2026-0001", f"MEM-{year}-0004"), encoding="utf-8")

            reinit = run_closed_mcp_init(tmp, target="memory", lang="en")
            self.assertEqual(reinit["bootstrapped_memory_nodes"], ["memory/LEDGER.md"])
            ledger_txt = (root / "memory" / "LEDGER.md").read_text(encoding="utf-8")
            m_id = re.search(rf'(?m)^node_id:\s*["\']?(MEM-{year}-(\d{{4,}}))', ledger_txt)
            self.assertIsNotNone(m_id, ledger_txt[:200])
            self.assertGreaterEqual(int(m_id.group(2)), 6)
            self.assertTrue(handle_mcp_tool_call("netark_guard", {"action": "oracle"}, tmp)["ok"])

    def test_version_parity_and_docs_sync(self) -> None:
        pyproj = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        ver = re.search(r'(?m)^version\s*=\s*"([^"]+)"', pyproj).group(1)
        init_ver = re.search(r'(?m)^__version__\s*=\s*"([^"]+)"', (ROOT / "src" / "netark_mcp" / "__init__.py").read_text(encoding="utf-8")).group(1)
        srv_ver = re.search(r'(?m)^NETARK_VERSION\s*=\s*"([^"]+)"', (ROOT / "scripts" / "netark_mcp_server.py").read_text(encoding="utf-8")).group(1)
        self.assertEqual(ver, init_ver)
        self.assertEqual(ver, srv_ver)
        for flag in ("--version", "-V"):
            proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "netark_mcp_server.py"), flag], text=True, capture_output=True, check=True)
            self.assertEqual(proc.stdout.strip(), f"netark-mcp {ver}")
        docs_hc = (ROOT / "docs" / "HOOK_CONTRACT.md").read_text(encoding="utf-8")
        tmpl_hc = (ROOT / "templates" / "mcp" / "HOOK_CONTRACT.md").read_text(encoding="utf-8")
        self.assertEqual(docs_hc, tmpl_hc)
        self.assertIn("--target pi", docs_hc)
        self.assertIn("--target pi", (ROOT / "docs" / "QUICKSTART.md").read_text(encoding="utf-8"))

    def test_cross_dir_seq_preflight_dup_and_index_rollback(self) -> None:
        from schemas import mcp_tools_core as mtc

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(run_closed_mcp_init(tmp, target="memory", lang="en")["status"], "ok")
            for dom in ("500", "700"):
                sp = handle_mcp_tool_call("netark_record", {"intent": "spec", "mode": "write", "domain_code": dom, "slug": f"CORE_{dom}", "title": f"Core {dom}", "body": "- [FACT] Spec.\n- [FACT] Negative rollback case.\n"}, tmp)
                self.assertTrue(sp["ok"] and sp["target_path"].startswith(f"memory/specs/{dom}_01_"), sp)
                aud = handle_mcp_tool_call("netark_record", {"intent": "audit", "mode": "write", "domain_code": dom, "slug": f"AUD_{dom}", "title": f"Audit {dom}", "body": "- [FACT] Cross-dir audit.\n"}, tmp)
                self.assertTrue(aud["ok"] and aud["target_path"].startswith(f"memory/audits/{dom}_02_"), aud)

            forced = root / "memory" / "audits" / "500_01_FORCED_DUP.md"
            forced.write_text('---\nnode_id: "MEM-2026-9999"\n---\n', encoding="utf-8")
            dup_pre = handle_mcp_tool_call("netark_record", {"intent": "audit", "mode": "preflight", "domain_code": "500", "target_path": "memory/audits/500_01_FORCED_DUP.md", "title": "Dup", "body": "- [FACT] Dup.\n"}, tmp)
            self.assertFalse(dup_pre["ok"], dup_pre)
            self.assertTrue(any("[CODEBOOK-DUP-CODE]" in e for e in dup_pre.get("errors", [])), dup_pre)
            forced.unlink()

            pre_rb = handle_mcp_tool_call("netark_record", {"intent": "audit", "mode": "preflight", "domain_code": "600", "slug": "RB_TEST", "title": "RB", "body": "- [FACT] Rollback test.\n"}, tmp)
            self.assertTrue(pre_rb["ok"], pre_rb)
            orig_compile = mtc.compile_and_write_indices
            try:
                mtc.compile_and_write_indices = lambda _r: (_ for _ in ()).throw(ValueError("[CODEBOOK-DUP-CODE] Simulated"))
                rb_res = handle_mcp_tool_call("netark_record", {"mode": "write", "preflight_token": pre_rb["preflight_token"]}, tmp)
            finally:
                mtc.compile_and_write_indices = orig_compile
            self.assertFalse(rb_res["ok"], rb_res)
            self.assertFalse((root / pre_rb["target_path"]).exists())
            retry = handle_mcp_tool_call("netark_record", {"mode": "write", "preflight_token": pre_rb["preflight_token"]}, tmp)
            self.assertTrue(retry["ok"] and (root / retry["target_path"]).is_file(), retry)
            self.assertTrue(handle_mcp_tool_call("netark_guard", {"action": "oracle"}, tmp)["ok"])

    def test_700_18_oracle_spec_drift_advisory_and_query_scar_tissue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(run_closed_mcp_init(tmp, target="memory", lang="en")["status"], "ok")
            src = root / "projects" / "demo" / "src" / "mod.py"
            src.parent.mkdir(parents=True, exist_ok=True)
            src.write_text("def hello() -> str:\n    return 'ok'\n", encoding="utf-8")

            sp = handle_mcp_tool_call(
                "netark_record",
                {
                    "intent": "spec",
                    "mode": "write",
                    "domain_code": "500",
                    "slug": "DRIFT_DEMO",
                    "title": "Drift Demo Spec",
                    "affected_paths": ["projects/demo/src/mod.py"],
                    "body": "- [FACT] Implements hello().\n- [FACT] Negative boundary handled.\n",
                },
                tmp,
            )
            self.assertTrue(sp["ok"], sp)
            aud = handle_mcp_tool_call(
                "netark_record",
                {
                    "intent": "audit",
                    "mode": "write",
                    "domain_code": "700",
                    "slug": "MOD_SCAR",
                    "title": "Mod Scar Tissue",
                    "affected_paths": ["projects/demo/src/mod.py"],
                    "body": "- [FACT] Guard against empty return.\n",
                },
                tmp,
            )
            self.assertTrue(aud["ok"], aud)

            # Querying the code path returns concise past_audits (scar tissue) & active_specs from 700_18
            q_path = handle_mcp_tool_call("netark_query", {"query": "projects/demo/src/mod.py"}, tmp)
            self.assertTrue(q_path.get("found"), q_path)
            past_audits = q_path.get("past_audits") or []
            active_specs = q_path.get("active_specs") or []
            self.assertTrue(any("700_01_MOD_SCAR.md" in str(a.get("path", "")) for a in past_audits), q_path)
            self.assertTrue(any("500_01_DRIFT_DEMO.md" in str(s.get("path", "")) for s in active_specs), q_path)

            # Oracle includes non-blocking spec_drift_advisory key and remains ok=True
            oracle_res = handle_mcp_tool_call("netark_guard", {"action": "oracle"}, tmp)
            self.assertTrue(oracle_res["ok"], oracle_res)
            self.assertIsInstance(oracle_res.get("spec_drift_advisory"), dict)

    def test_v327_unified_contract_cjk_query_and_external_namespace(self) -> None:
        from schemas import schema_validator, topology_graph

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "muse-ticketing"
            root.mkdir()
            self.assertEqual(run_closed_mcp_init(str(root), target="agy", lang="zh-TW")["status"], "ok")
            soul_txt = (root / "memory" / "codex" / "000_SOUL.md").read_text(encoding="utf-8")
            self.assertIn('"muse-ticketing:Core:Constitution:Governance"', soul_txt)
            self.assertNotIn('"NetArk:Core:', soul_txt)

            pre = handle_mcp_tool_call(
                "netark_record",
                {
                    "intent": "audit",
                    "slug": "TICKET_REGRESSION",
                    "title": "票券回歸清單驗證",
                    "topic": "Ticketing",
                    "status": "reviewing",
                    "keywords": ["票券", "回歸", "攻擊清單"],
                    "body": "- [FACT] 票券退票併發鎖回歸清單已完成設計。\n",
                    "mode": "preflight",
                },
                str(root),
            )
            self.assertTrue(pre["ok"] and pre["status"] == "reviewing", pre)
            self.assertEqual(pre["facet_tags"], ["muse-ticketing:Ticketing:Audit:Official"])

            wr = handle_mcp_tool_call("netark_record", {"mode": "write", "preflight_token": pre["preflight_token"]}, str(root))
            self.assertTrue(wr["ok"] and wr["status"] == "reviewing", wr)
            fm, _ = topology_graph.parse_markdown_frontmatter(root / wr["target_path"])
            self.assertEqual(fm["context_index"]["keywords"], ["票券", "回歸", "攻擊清單"])

            # CJK keyword (not in title), multi-term CJK, zero-padded code, and facet prefix queries
            for q in ("攻擊清單", "票券 攻擊清單", "muse-ticketing:Ticketing", "700.01"):
                qr = handle_mcp_tool_call("netark_query", {"query": q}, str(root))
                self.assertTrue(qr.get("found"), (q, qr))

            # AS-01 official verified block & non-ASCII topic fail-fast
            bad_as01 = handle_mcp_tool_call(
                "netark_record",
                {"intent": "audit", "title": "Bypass", "status": "verified", "body": "- [FACT] x\n", "mode": "write"},
                str(root),
            )
            self.assertFalse(bad_as01["ok"])
            self.assertTrue(any("AS-01" in e for e in bad_as01.get("errors", [])), bad_as01)
            bad_topic = handle_mcp_tool_call(
                "netark_record",
                {"intent": "note", "title": "Bad Topic", "topic": "票券系統", "body": "- [FACT] x\n", "mode": "preflight"},
                str(root),
            )
            self.assertFalse(bad_topic["ok"])

            # Zero-dep schema fallback catches invalid status/facet_tags/null even without jsonschema
            orig_js = schema_validator.jsonschema
            try:
                schema_validator.jsonschema = None
                schema = json.loads((ROOT / "schemas" / "context_node.schema.json").read_text(encoding="utf-8"))
                errs = schema_validator.validate_against_schema({"artifact_type": None, "status": "bogus", "context_index": {"facet_tags": ["bad"], "keywords": []}}, schema, "Ctx")
                self.assertTrue(any("artifact_type" in e for e in errs) and any("status" in e for e in errs), errs)
            finally:
                schema_validator.jsonschema = orig_js

    def test_v328_headless_oracle_custom_taxonomy_and_track_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "quant-demo"
            root.mkdir()
            self.assertEqual(run_closed_mcp_init(str(root), target="agy", lang="zh-TW")["status"], "ok")
            tax_p = root / "memory" / "index" / "TAXONOMY.json"
            tax = json.loads(tax_p.read_text(encoding="utf-8"))
            self.assertIn("_usage", tax)
            tax["domains"]["510"] = {"title": "Quant Research", "label": "Quant", "track_default": "both", "topics": ["QuantBacktest"]}
            tax["domains"]["710"] = {"title": "Infra Ops", "label": "InfraOps", "track_default": "wiki"}
            tax_p.write_text(json.dumps(tax, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

            # Missing domain_code blocked on custom taxonomy
            miss = handle_mcp_tool_call("netark_record", {"intent": "note", "title": "No Dom", "topic": "QuantBacktest", "body": "- [FACT] x\n", "mode": "preflight"}, str(root))
            self.assertFalse(miss["ok"])
            self.assertTrue(any("AS-07 Taxonomy Required" in e for e in miss.get("errors", [])), miss)

            # Topic-domain mismatch blocked even with explicit domain_code
            bad_dom = handle_mcp_tool_call("netark_record", {"intent": "note", "title": "Wrong Dom", "domain_code": "710", "topic": "QuantBacktest", "body": "- [FACT] x\n", "mode": "preflight"}, str(root))
            self.assertFalse(bad_dom["ok"])
            self.assertTrue(any("AS-07 Topic-Domain Mismatch" in e for e in bad_dom.get("errors", [])), bad_dom)

            # track_default mismatch emits non-blocking [TaxonomyTrackCheck] warning
            trk = handle_mcp_tool_call("netark_record", {"intent": "note", "title": "Track Check", "domain_code": "500", "topic": "CoreOps", "body": "- [FACT] x\n", "mode": "preflight"}, str(root))
            self.assertTrue(trk["ok"], trk)
            self.assertTrue(any("[TaxonomyTrackCheck]" in w for w in trk.get("warnings", [])), trk)

            # Explicit matching domain succeeds and headless CLI oracle passes with memory_health_advisory
            ok_wr = handle_mcp_tool_call("netark_record", {"intent": "note", "title": "Factor Study", "domain_code": "510", "topic": "QuantBacktest", "body": "- [FACT] Factor study.\n", "mode": "write"}, str(root))
            self.assertTrue(ok_wr["ok"] and ok_wr["target_path"].startswith("memory/wiki/510_01_"), ok_wr)
            proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "netark_mcp_server.py"), "oracle", "--cwd", str(root), "--json"], text=True, capture_output=True, check=True)
            ores = json.loads(proc.stdout)
            self.assertTrue(ores["ok"] and isinstance(ores.get("memory_health_advisory"), dict), ores)


if __name__ == "__main__":
    unittest.main()
