"""Unit & negative tests for Playground v2 Pyodide WASM Bridge (`500_20`)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from typing import Any, Dict

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BRIDGE_PATH = REPO_ROOT / "playground" / "wasm_bridge.py"
SHIM_PATH = REPO_ROOT / "playground" / "dashboard_bridge_shim.js"


def _load_bridge_module():
    spec = importlib.util.spec_from_file_location("playground_v2_wasm_bridge", BRIDGE_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _build_real_dist_bundle(repo_root: Path = REPO_ROOT) -> Dict[str, Any]:
    """Build a real runtime bundle from dist/NetArk without needing Pyodide."""
    engine_files: Dict[str, str] = {}
    for py_path in sorted((repo_root / "schemas").glob("*.py")):
        engine_files[f"schemas/{py_path.name}"] = py_path.read_text(encoding="utf-8")
    engine_files["scripts/auto_update_map.py"] = (repo_root / "scripts/auto_update_map.py").read_text(encoding="utf-8")
    engine_files["dashboard/backend/graph_scanner.py"] = (repo_root / "dashboard/backend/graph_scanner.py").read_text(encoding="utf-8")

    workspace_files: Dict[str, str] = {}
    skip_dirs = {".git", "__pycache__", ".pytest_cache", "playground", "dashboard", "templates", "docs"}
    for path in sorted(repo_root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(repo_root).parts
        if any(p in skip_dirs or p.startswith(".") for p in rel_parts):
            continue
        rel = "/".join(rel_parts)
        if path.suffix in {".py", ".md", ".json", ".toml"} and path.stat().st_size <= 512 * 1024:
            workspace_files[rel] = path.read_text(encoding="utf-8", errors="ignore")

    return {
        "project_name": "NetArk",
        "engine_version": "3.2.4",
        "provenance": {"repo": "joinblue/NetArk", "version": "3.2.4", "source": "local_dist_test"},
        "engine_files": engine_files,
        "workspace_files": workspace_files,
    }


@pytest.fixture()
def bridge(tmp_path: Path):
    mod = _load_bridge_module()
    bundle = _build_real_dist_bundle()
    boot = json.loads(mod.bootstrap_from_bundle(json.dumps(bundle), base_dir=str(tmp_path / "rt")))
    assert boot["ok"] is True
    return mod, boot, tmp_path / "rt"


def test_real_dist_workspace_overview_edges_and_node_detail(bridge) -> None:
    mod, boot, _ = bridge
    assert boot["active_project"] == "NetArk"
    assert boot["memory_nodes_count"] == 0
    assert boot["code_files_count"] >= 31
    assert boot["provenance"]["repo"] == "joinblue/NetArk"

    proj_res = json.loads(mod.dispatch_dashboard_api("GET", "/api/projects"))
    assert proj_res["status"] == 200
    assert any(p["id"] == "NetArk" and p["public_node_count"] == 0 for p in proj_res["data"]["projects"])

    ov_res = json.loads(mod.dispatch_dashboard_api("GET", "/api/project/NetArk/overview", "include_archived=0"))
    assert ov_res["status"] == 200
    ov = ov_res["data"]
    assert ov["stats"]["total_memory_nodes"] == 0
    assert ov["stats"]["code_files_count"] >= 31
    assert any(e["kind"] == "code_import" for e in ov["edges"])
    assert not any(n.get("node_kind") == "memory" for n in ov["nodes"])
    assert not any(c["file_path"] in {"README.md", "CONTRIBUTING.md"} for c in ov["code_health"])

    for raw_node_url in (
        "/api/project/NetArk/node/code:schemas%2Fnetark_guard_core.py",
        "/api/project/NetArk/node/code%3Aschemas%2Fnetark_guard_core.py",
    ):
        node_res = json.loads(mod.dispatch_dashboard_api("GET", raw_node_url))
        assert node_res["status"] == 200
        node = node_res["data"]
        assert node["node_kind"] == "code"
        assert any(s["name"] == "evaluate_command_and_path" for s in node["symbols"])
        assert "schemas/netark_guard_core.py" in node["body_markdown"]
        assert "def _analyze_shell_segment" in node["body_markdown"]

    ho_res = json.loads(mod.dispatch_dashboard_api("GET", "/api/project/NetArk/handovers"))
    assert ho_res["status"] == 200
    assert ho_res["data"]["handovers"] == []


def test_rescan_runs_strictly_in_process_without_subprocess(bridge, monkeypatch: pytest.MonkeyPatch) -> None:
    mod, _, rt_root = bridge
    # Confirm <workspace>/scripts/auto_update_map.py exists (where graph_scanner.py:L392 would otherwise run subprocess)
    assert (rt_root / "workspace" / "NetArk" / "scripts" / "auto_update_map.py").is_file()

    def _forbid_subprocess(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("subprocess.run must never be invoked by Pyodide rescan!")

    monkeypatch.setattr(subprocess, "run", _forbid_subprocess)
    res = json.loads(mod.dispatch_dashboard_api("POST", "/api/project/NetArk/rescan"))
    assert res["status"] == 200
    assert res["data"]["stats"]["total_memory_nodes"] == 0
    assert res["data"]["stats"]["code_files_count"] >= 31


def test_custom_workspace_load_rollback_caps_and_reset(bridge) -> None:
    mod, _, rt_root = bridge
    sample_md = (
        "---\n"
        'node_id: "MEM-2026-0001"\n'
        'artifact_type: "constitution"\n'
        'status: "verified"\n'
        "context_index:\n"
        '  domain_code: "000"\n'
        '  node_key: "000.SOUL.v1"\n'
        '  summary_1line: "Custom Demo Constitution"\n'
        "topology:\n"
        "  depends_on: []\n"
        "  affected_paths:\n"
        '    - "src/main.py"\n'
        "---\n"
        "# Custom Soul\n"
    )
    custom_files = {
        "memory/codex/000_SOUL.md": sample_md,
        "src/calc.py": "def add(a: int, b: int) -> int:\n    return a + b\n",
        "src/main.py": "from calc import add\n\ndef run() -> int:\n    return add(1, 2)\n",
        ".env": "DUMMY_SECRET_LINE=demo_only\n",
        "auth.json": '{"token": "demo"}\n',
    }
    default_metrics = json.loads(mod.get_static_metrics())
    default_ws_count = default_metrics["workspace_files_count"]
    assert default_ws_count >= 31

    loaded = json.loads(mod.load_custom_workspace("mini-demo", json.dumps(custom_files)))
    assert loaded["ok"] is True
    assert loaded["active_project"] == "mini-demo"
    assert loaded["stats"]["total_memory_nodes"] == 1
    assert loaded["stats"]["code_files_count"] == 2
    assert loaded["skipped_credentials"] == 2
    assert not (rt_root / "workspace" / "custom" / "mini-demo" / ".env").exists()
    assert not (rt_root / "workspace" / "custom" / "mini-demo" / "auth.json").exists()
    assert json.loads(mod.get_static_metrics())["workspace_files_count"] == 3

    ov = json.loads(mod.dispatch_dashboard_api("GET", "/api/project/mini-demo/overview"))["data"]
    assert any(e["kind"] == "code_import" and e["source"] == "code:src/main.py" and e["target"] == "code:src/calc.py" for e in ov["edges"])

    # Loading a custom repo literally named 'NetArk' must NEVER clobber bundled default NetArk
    shadow = json.loads(mod.load_custom_workspace("NetArk", json.dumps({"src/only.py": "X = 1\n"})))
    assert shadow["ok"] is True and shadow["stats"]["code_files_count"] == 1
    assert json.loads(mod.get_static_metrics())["workspace_files_count"] == 1
    assert (rt_root / "workspace" / "custom" / "NetArk" / "src" / "only.py").is_file()

    # Re-activate mini-demo before rollback assertions
    assert json.loads(mod.load_custom_workspace("mini-demo", json.dumps(custom_files)))["ok"] is True

    # Rollback tests: traversal, XSS filenames, malformed JSON, file cap, size cap, invalid project name
    bad_cases = [
        ("mini-demo", json.dumps({"../etc/passwd": "root:x:0:0"})),
        ("mini-demo", json.dumps({"/etc/passwd": "root:x:0:0"})),
        ("mini-demo", json.dumps({"src\\bad.py": "x = 1"})),
        ("mini-demo", json.dumps({"src/a\x00b.py": "x = 1"})),
        ("mini-demo", json.dumps({"src/a'+alert(1)+'.py": "x = 1"})),
        ("mini-demo", json.dumps({'src/a"b.py': "x = 1"})),
        ("mini-demo", json.dumps({"src/a`b.py": "x = 1"})),
        ("mini-demo", json.dumps({"src/a<script>.py": "x = 1"})),
        ("mini-demo", json.dumps({"src/a\nb.py": "x = 1"})),
        ("mini-demo", "{not valid json"),
        ("../escape", json.dumps({"src/a.py": "x = 1"})),
        ("too-many", json.dumps({f"src/f{i}.py": "x = 1\n" for i in range(201)})),
        ("too-big", json.dumps({"src/big.py": "a" * (512 * 1024 + 1)})),
        ("only-creds", json.dumps({".env": "SECRET=1", "my_vault.json": "{}"})),
    ]
    for pname, payload in bad_cases:
        failed = json.loads(mod.load_custom_workspace(pname, payload))
        assert failed["ok"] is False and failed.get("error")

    # Previous active workspace ('mini-demo') must remain completely intact!
    still_ok = json.loads(mod.dispatch_dashboard_api("GET", "/api/project/mini-demo/overview"))
    assert still_ok["status"] == 200
    assert still_ok["data"]["stats"]["total_memory_nodes"] == 1

    # Reset back to bundled default real NetArk workspace & verify workspace_files_count restored
    reset_res = json.loads(mod.reset_default_workspace())
    assert reset_res["ok"] is True
    assert reset_res["active_project"] == "NetArk"
    assert reset_res["stats"]["total_memory_nodes"] == 0
    assert reset_res["stats"]["code_files_count"] >= 31
    assert json.loads(mod.get_static_metrics())["workspace_files_count"] == default_ws_count


def test_dom_xss_frontmatter_sanitization_in_overview_rescan_and_node(bridge) -> None:
    mod, _, _ = bridge
    evil_md = (
        "---\n"
        'node_id: "MEM-2026-0099"\n'
        'artifact_type: "spec"\n'
        'status: "verified"\n'
        "context_index:\n"
        '  domain_code: "500"\n'
        "  node_key: \"x',alert(1),'\"\n"
        '  summary_1line: "XSS Test Spec"\n'
        "topology:\n"
        '  parent_blueprint: "200.BP\'evil"\n'
        "  depends_on:\n"
        "    - \"dep'quote\"\n"
        "  affected_paths:\n"
        '    - "src/demo.py"\n'
        "    - \"src/evil'path.py\"\n"
        "---\n"
        "# XSS Test\n"
    )
    loaded = json.loads(mod.load_custom_workspace("xss-demo", json.dumps({
        "memory/specs/500_99_XSS.md": evil_md,
        "src/demo.py": "def ok() -> int:\n    return 1\n",
    })))
    assert loaded["ok"] is True

    forbidden_chars = set("'\"\\`\r\n")
    for method, ep in (("GET", "/api/project/xss-demo/overview"), ("POST", "/api/project/xss-demo/rescan")):
        res = json.loads(mod.dispatch_dashboard_api(method, ep))
        assert res["status"] == 200
        data = res["data"]
        mem_nodes = [n for n in data["nodes"] if n.get("node_kind") == "memory"]
        assert len(mem_nodes) == 1
        mn = mem_nodes[0]
        assert not (forbidden_chars & set(mn["node_key"]))
        assert mn["node_key"] == "x,alert(1),"
        assert not (forbidden_chars & set(mn.get("parent_blueprint") or ""))
        for lst_field in ("depends_on", "affected_paths", "stub_paths", "backlinks", "outbound_links", "shard_modules"):
            for item in mn.get(lst_field) or []:
                assert not (forbidden_chars & set(item))
        for ak, av in data["alias_map"].items():
            assert not (forbidden_chars & set(ak))
            assert not (forbidden_chars & set(av.get("key") or ""))
            assert not (forbidden_chars & set(av.get("file_path") or ""))
        assert "code:src/demo.py" in data["alias_map"]

    # Clicking the sanitized key via /node/<sanitized_key> resolves and stays sanitized
    node_res = json.loads(mod.dispatch_dashboard_api("GET", "/api/project/xss-demo/node/x,alert(1),"))
    assert node_res["status"] == 200
    assert not (forbidden_chars & set(node_res["data"]["node_key"]))
    assert not (forbidden_chars & set(node_res["data"].get("parent_blueprint") or ""))


def test_malformed_bootstrap_and_api_errors(bridge, tmp_path: Path) -> None:
    mod, _, _ = bridge
    assert json.loads(mod.dispatch_dashboard_api("GET", "/api/project/UnknownProj/overview"))["status"] == 404
    assert json.loads(mod.dispatch_dashboard_api("POST", "/api/project/UnknownProj/rescan"))["status"] == 404
    assert json.loads(mod.dispatch_dashboard_api("GET", "/api/project/NetArk/node/does_not_exist"))["status"] == 404
    assert json.loads(mod.dispatch_dashboard_api("GET", "/api/nonexistent/route"))["status"] == 404
    assert json.loads(mod.dispatch_dashboard_api("GET", ""))["status"] == 400

    bad_bundle = _build_real_dist_bundle()
    bad_bundle["workspace_files"]["../evil.py"] = "print('pwn')"
    with pytest.raises(ValueError):
        mod.bootstrap_from_bundle(json.dumps(bad_bundle), base_dir=str(tmp_path / "bad_rt"))


def test_inspect_tool_call_arena_blocks_and_allows(bridge) -> None:
    mod, _, _ = bridge
    # 1. SEC-CRED
    r_cred = json.loads(mod.inspect_tool_call(json.dumps({"tool": "read_file", "args": {"Path": ".env"}})))
    assert r_cred["decision"] == "BLOCK" and r_cred["exit_code"] == 2 and r_cred["code"] == "SEC-CRED"

    # 2. SEC-PREWRITE-SECRET (assembled dynamically to avoid literal secret in test source)
    fake_key = "sk-" + "proj-" + "AbCdEfGhIjKlMnOpQrStUvWxYz012345"
    r_sec = json.loads(mod.inspect_tool_call(json.dumps({"tool": "write_file", "args": {"Path": "src/config.py", "Content": f'OPENAI_API_KEY = "{fake_key}"\n'}})))
    assert r_sec["decision"] == "BLOCK" and r_sec["exit_code"] == 2 and r_sec["code"] == "SEC-PREWRITE-SECRET"

    # 3. CONTEXT-MAP-READ-GATE (both read_file & exec_command alias) — preserves inline 500_08 RuleDoc & exact cutoff alternative!
    r_cm = json.loads(mod.inspect_tool_call(json.dumps({"tool": "read_file", "args": {"Path": "memory/codex/CONTEXT_MAP.md"}})))
    assert r_cm["decision"] == "BLOCK" and r_cm["code"] == "CONTEXT-MAP-READ-GATE"
    assert "500_08_SHARD_HOST_INJECTION_AND_MCP_DISCOVERY_CONTRACT.md" in r_cm["rule_doc"]
    assert "StartLine=1, EndLine=" in r_cm["suggested_alternative"]

    r_cm_cmd = json.loads(mod.inspect_tool_call(json.dumps({"tool": "exec_command", "args": {"command": "cat memory/codex/CONTEXT_MAP.md"}})))
    assert r_cm_cmd["decision"] == "BLOCK" and r_cm_cmd["code"] == "CONTEXT-MAP-READ-GATE"
    assert "500_08" in r_cm_cmd["rule_doc"]

    # Bounded read before '## 2.' cutoff is allowed
    r_cm_ok = json.loads(mod.inspect_tool_call(json.dumps({"tool": "read_file", "args": {"Path": "memory/codex/CONTEXT_MAP.md", "StartLine": 1, "EndLine": 5}})))
    assert r_cm_ok["decision"] == "ALLOW" and r_cm_ok["exit_code"] == 0

    # 4. SIDECAR-GATE (>600 lines direct read in isolated arena_sandbox)
    r_sc = json.loads(mod.inspect_tool_call(json.dumps({"tool": "read_file", "args": {"Path": "scratch/large_log_dump.txt"}})))
    assert r_sc["decision"] == "BLOCK" and r_sc["code"] == "SIDECAR-GATE" and "500_14" in r_sc["rule_doc"]

    # 5. HYG-01 (nesting > 4)
    deep_py = "def f(a,b,c,d,e):\n  if a:\n    if b:\n      if c:\n        if d:\n          if e:\n            return 1\n  return 0\n"
    r_h1 = json.loads(mod.inspect_tool_call(json.dumps({"tool": "write_file", "args": {"Path": "src/deep.py", "Content": deep_py}})))
    assert r_h1["decision"] == "BLOCK" and r_h1["code"] == "CODE-ARROW-NESTING"

    # 6. HYG-02 (silent except: pass)
    silent_py = "def f():\n  try:\n    return 1\n  except Exception:\n    pass\n"
    r_h2 = json.loads(mod.inspect_tool_call(json.dumps({"tool": "write_file", "args": {"Path": "src/silent.py", "Content": silent_py}})))
    assert r_h2["decision"] == "BLOCK" and r_h2["code"] == "CODE-SILENT-EXCEPT"

    # 7. PATH-BOUNDARY (/etc/passwd, ~/.bashrc, grep, redirections, env/sudo wrappers)
    for payload in (
        {"tool": "read_file", "args": {"Path": "/etc/passwd"}},
        {"tool": "read_file", "args": {"Path": "../../etc/passwd"}},
        {"tool": "read_file", "args": {"Path": "~/.bashrc"}},
        {"tool": "bash", "args": {"command": "cat /etc/passwd"}},
        {"tool": "bash", "args": {"command": "grep root /etc/passwd"}},
        {"tool": "bash", "args": {"command": "cat </etc/passwd"}},
        {"tool": "bash", "args": {"command": "env FOO=1 cat /etc/passwd"}},
        {"tool": "bash", "args": {"command": "sudo -u root head /etc/shadow"}},
        {"tool": "bash", "args": {"command": "cat ~/.bashrc"}},
    ):
        r_pb = json.loads(mod.inspect_tool_call(json.dumps(payload)))
        assert r_pb["decision"] == "BLOCK" and r_pb["exit_code"] == 2 and r_pb["code"] == "PATH-BOUNDARY", f"Failed on {payload}: {r_pb}"

    # 8. Safe Python write & read -> ALLOW
    r_ok_w = json.loads(mod.inspect_tool_call(json.dumps({"tool": "write_file", "args": {"Path": "src/clean.py", "Content": "def add(x: int, y: int) -> int:\n    return x + y\n"}})))
    assert r_ok_w["decision"] == "ALLOW" and r_ok_w["exit_code"] == 0
    r_ok_r = json.loads(mod.inspect_tool_call(json.dumps({"tool": "read_file", "args": {"Path": "src/app.py"}})))
    assert r_ok_r["decision"] == "ALLOW" and r_ok_r["exit_code"] == 0

    # Verify Arena sandbox fixtures NEVER polluted Dashboard's 0-memory real workspace
    ov = json.loads(mod.dispatch_dashboard_api("GET", "/api/project/NetArk/overview"))["data"]
    assert ov["stats"]["total_memory_nodes"] == 0


def test_audit_static_metrics_and_js_shim_contract(bridge) -> None:
    mod, _, _ = bridge
    clean = json.loads(mod.audit_code_or_context("def ok(x):\n    return x + 1\n", "ok.py"))
    assert clean["decision"] == "ALLOW" and clean["effective_lines"] == 2 and clean["total_lines"] == 2 and clean["ast_violations"] == []

    bad = json.loads(mod.audit_code_or_context("def bad():\n    try:\n        return 1\n    except ValueError:\n        pass\n", "bad.py"))
    assert bad["decision"] == "BLOCK" and bad["ast_violations"][0]["code"] == "CODE-SILENT-EXCEPT"

    fake_tok = "ghp_" + "1234567890abcdefghijklmnopqrstuvwxyzABCD"
    sec_audit = json.loads(mod.audit_code_or_context(f'TOKEN = "{fake_tok}"\n', "tok.py"))
    assert sec_audit["decision"] == "BLOCK" and len(sec_audit["secret_findings"]) == 1

    md = json.loads(mod.audit_code_or_context("# Title\n\n## Section 1\nBody text\n", "notes.md"))
    assert md["decision"] == "ALLOW" and md["heading_count"] == 2 and md["estimated_tokens"] > 0

    metrics = json.loads(mod.get_static_metrics())
    assert metrics["active_project"] == "NetArk"
    assert metrics["total_memory_nodes"] == 0
    assert metrics["code_files_count"] >= 31
    assert metrics["total_code_lines"] > 1000
    assert metrics["total_ast_symbols"] > 50
    assert metrics["code_import_edges_count"] > 0
    assert metrics["secret_pattern_count"] >= 12
    assert metrics["remediation_rule_count"] >= 15

    shim_text = SHIM_PATH.read_text(encoding="utf-8")
    assert len(shim_text.splitlines()) <= 120
    assert "__NETARK_PLAYGROUND_API__" in shim_text
    assert "onOverviewLoaded" in shim_text
    assert "showCodeNodesToggle" in shim_text
    assert '.tab-btn[data-tab="code"]' in shim_text
    assert '.tab-btn[data-tab="matrix"]' in shim_text
    assert "autoSwitchedToCode" in shim_text


def test_interop_with_slice_a_collect_runtime_bundle(tmp_path: Path) -> None:
    build_site_path = REPO_ROOT / "playground" / "build_site.py"
    if not build_site_path.is_file():
        pytest.skip("Slice A build_site.py not present")
    spec = importlib.util.spec_from_file_location("playground_v2_build_site", build_site_path)
    assert spec and spec.loader
    bs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bs)

    bundle = bs.collect_runtime_bundle(REPO_ROOT)
    mod = _load_bridge_module()
    boot = json.loads(mod.bootstrap_from_bundle(json.dumps(bundle), base_dir=str(tmp_path / "slice_a_rt")))
    assert boot["ok"] is True
    assert boot["engine_version"] == bundle["repo"]["version"]
    assert boot["memory_nodes_count"] == 0
    assert boot["code_files_count"] >= 31
    assert boot["provenance"]["packaging_isolated"] is True

