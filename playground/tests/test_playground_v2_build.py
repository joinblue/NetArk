"""Unit and negative tests for Playground v2 Slice A (build_site.py & pages.yml)."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from playground import build_site as bs  # noqa: E402
from schemas.code_hygiene_ast import check_python_ast_hygiene  # noqa: E402


def _make_synthetic_repo(root: Path, with_shell: bool = True) -> Path:
    """Create a minimal synthetic repository for isolated build_site tests."""
    (root / "schemas").mkdir(parents=True)
    (root / "schemas" / "sample_engine.py").write_text("VALUE = 42\n", encoding="utf-8")
    (root / "dashboard" / "backend").mkdir(parents=True)
    (root / "dashboard" / "backend" / "graph_scanner.py").write_text("def scan(): return {}\n", encoding="utf-8")
    (root / "dashboard" / "frontend").mkdir(parents=True)
    (root / "dashboard" / "frontend" / "styles.css").write_bytes(b"body { color: #eee; }\n")
    (root / "dashboard" / "frontend" / "app.js").write_bytes(b"console.log('app');\n")
    (root / "dashboard" / "frontend" / "graph_canvas.js").write_bytes(b"console.log('canvas');\n")
    (root / "dashboard" / "frontend" / "index.html").write_text(
        '<!DOCTYPE html>\n<html>\n<head>\n  <link rel="stylesheet" href="/styles.css" />\n</head>\n'
        '<body>\n  <script src="/graph_canvas.js"></script>\n  <script src="/app.js"></script>\n</body>\n</html>\n',
        encoding="utf-8",
    )
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "auto_update_map.py").write_text("def update(): return True\n", encoding="utf-8")
    (root / "scripts" / "sync_doc_metadata.py").write_text("def sync(): return True\n", encoding="utf-8")
    (root / "memory" / "index").mkdir(parents=True)
    (root / "memory" / "index" / "TAXONOMY.json").write_text('{"topics": []}\n', encoding="utf-8")
    (root / "pyproject.toml").write_text(
        '[project]\nname = "demo-netark"\nversion = "9.9.9"\n',
        encoding="utf-8",
    )
    (root / "README.md").write_text("# Root README must never be bundled\n", encoding="utf-8")
    (root / "CONTRIBUTING.md").write_text("# Root CONTRIBUTING must never be bundled\n", encoding="utf-8")
    if with_shell:
        (root / "playground").mkdir(parents=True, exist_ok=True)
        for name in bs.PLAYGROUND_SHELL_FILES:
            (root / "playground" / name).write_text(f"// shell {name}\n", encoding="utf-8")
    return root


def test_pyproject_packaging_whitelists_exclude_playground() -> None:
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    wheel_blocks = re.findall(r"(?ms)^\[tool\.hatch\.build\.targets\.wheel[^\]]*\].*?(?=^\[|\Z)", text)
    sdist_blocks = re.findall(r"(?ms)^\[tool\.hatch\.build\.targets\.sdist[^\]]*\].*?(?=^\[|\Z)", text)
    assert wheel_blocks and sdist_blocks
    for block in wheel_blocks + sdist_blocks:
        assert "playground" not in block.lower()


def test_collect_runtime_bundle_on_real_dist_netark() -> None:
    bundle = bs.collect_runtime_bundle(REPO_ROOT)
    assert bundle["schema_version"] == "2.0.0"
    assert isinstance(bundle["generated_at"], str) and "T" in bundle["generated_at"]

    repo = bundle["repo"]
    assert repo["name"] == "netark-mcp"
    pyproj_ver = re.search(r'(?m)^version\s*=\s*"([^"]+)"', (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproj_ver and repo["version"] == pyproj_ver.group(1)
    assert repo["git_commit"]
    assert repo["git_branch"]

    engine = bundle["engine_files"]
    schema_py_keys = [k for k in engine if k.startswith("schemas/") and k.endswith(".py") and k != "schemas/__init__.py"]
    assert len(schema_py_keys) >= 19
    for required in bs.ENGINE_EXTRA_FILES:
        assert required in engine and engine[required].strip()
    for synth_key in bs.SYNTHETIC_INIT_KEYS:
        assert engine.get(synth_key) == ""
        assert not (REPO_ROOT / synth_key).exists(), f"Synthetic key persisted to repo: {synth_key}"

    workspace = bundle["workspace_files"]
    py_ws_keys = [k for k in workspace if k.endswith(".py")]
    assert len(py_ws_keys) >= 31
    assert not any(k.startswith("playground/tests/") for k in workspace)
    assert "memory/index/TAXONOMY.json" in workspace
    assert [k for k in workspace if k.startswith("memory/") and k.endswith(".md")] == []
    assert "README.md" not in workspace
    assert "CONTRIBUTING.md" not in workspace

    for key in list(engine) + list(workspace):
        low = key.lower()
        assert ".env" not in low and "auth.json" not in low and "vault" not in low

    prov = bundle["provenance"]
    assert set(prov.keys()) == {
        "engine_file_count",
        "engine_sha256",
        "workspace_code_file_count",
        "dashboard_frontend_sha256",
        "packaging_isolated",
    }
    assert prov["engine_file_count"] == len(engine)
    assert prov["workspace_code_file_count"] >= 31
    assert len(prov["engine_sha256"]) == 64
    assert len(prov["dashboard_frontend_sha256"]) == 64
    assert prov["packaging_isolated"] is True

    bundle2 = bs.collect_runtime_bundle(REPO_ROOT)
    assert bundle2["provenance"]["engine_sha256"] == prov["engine_sha256"]
    assert bundle2["provenance"]["dashboard_frontend_sha256"] == prov["dashboard_frontend_sha256"]


def test_rewrite_dashboard_index_html_preserves_all_other_bytes() -> None:
    raw = (REPO_ROOT / "dashboard" / "frontend" / "index.html").read_text(encoding="utf-8")
    rewritten = bs.rewrite_dashboard_index_html(raw)
    assert 'href="./styles.css"' in rewritten
    assert 'src="./graph_canvas.js"' in rewritten
    assert 'src="./app.js"' in rewritten
    assert 'href="/styles.css"' not in rewritten
    assert 'src="/graph_canvas.js"' not in rewritten
    assert 'src="/app.js"' not in rewritten
    assert '<script src="../dashboard_bridge_shim.js"></script>\n  <script src="./graph_canvas.js"></script>' in rewritten

    restored = (
        rewritten.replace('<script src="../dashboard_bridge_shim.js"></script>\n  ', "", 1)
        .replace('href="./styles.css"', 'href="/styles.css"')
        .replace('src="./graph_canvas.js"', 'src="/graph_canvas.js"')
        .replace('src="./app.js"', 'src="/app.js"')
    )
    assert restored == raw


@pytest.mark.parametrize(
    "missing_marker",
    ['href="/styles.css"', 'src="/graph_canvas.js"', 'src="/app.js"'],
)
def test_rewrite_dashboard_index_html_rejects_missing_marker(missing_marker: str) -> None:
    raw = (REPO_ROOT / "dashboard" / "frontend" / "index.html").read_text(encoding="utf-8")
    broken = raw.replace(missing_marker, "")
    with pytest.raises(ValueError, match="Missing required dashboard index.html marker"):
        bs.rewrite_dashboard_index_html(broken)


def test_build_site_on_real_repo_copies_dashboard_byte_for_byte(tmp_path: Path) -> None:
    out_dir = tmp_path / "built_site"
    bundle = bs.build_site(REPO_ROOT, out_dir, strict_shell=False)
    assert (out_dir / ".nojekyll").is_file()
    loaded = json.loads((out_dir / "runtime_bundle.json").read_text(encoding="utf-8"))
    assert loaded["provenance"]["engine_sha256"] == bundle["provenance"]["engine_sha256"]

    for asset in bs.DASHBOARD_STATIC_ASSETS:
        src_bytes = (REPO_ROOT / "dashboard" / "frontend" / asset).read_bytes()
        dst_bytes = (out_dir / "dashboard" / asset).read_bytes()
        assert dst_bytes == src_bytes

    expected_html = bs.rewrite_dashboard_index_html(
        (REPO_ROOT / "dashboard" / "frontend" / "index.html").read_text(encoding="utf-8")
    )
    assert (out_dir / "dashboard" / "index.html").read_text(encoding="utf-8") == expected_html


def test_build_site_with_shell_and_atomic_rollback_on_failure(tmp_path: Path) -> None:
    repo = _make_synthetic_repo(tmp_path / "repo", with_shell=True)
    out_dir = tmp_path / "site_out"
    bs.build_site(repo, out_dir, strict_shell=True)
    for name in bs.PLAYGROUND_SHELL_FILES:
        assert (out_dir / name).read_text(encoding="utf-8") == f"// shell {name}\n"

    sentinel = out_dir / "sentinel_marker.txt"
    sentinel.write_text("must survive failed rebuild", encoding="utf-8")
    (repo / "playground" / "wasm_bridge.py").unlink()
    with pytest.raises(FileNotFoundError, match="wasm_bridge.py"):
        bs.build_site(repo, out_dir, strict_shell=True)

    assert sentinel.is_file() and sentinel.read_text(encoding="utf-8") == "must survive failed rebuild"
    leftover_stages = [p for p in tmp_path.iterdir() if "_stage_" in p.name]
    assert leftover_stages == []


def test_build_site_rejects_unsafe_out_dir(tmp_path: Path) -> None:
    repo = _make_synthetic_repo(tmp_path / "nested" / "repo", with_shell=True)
    with pytest.raises(ValueError, match="Refusing unsafe out_dir"):
        bs.build_site(repo, repo)
    with pytest.raises(ValueError, match="Refusing unsafe out_dir"):
        bs.build_site(repo, repo.parent)
    with pytest.raises(ValueError, match="protected repo directory"):
        bs.build_site(repo, repo / "schemas")
    assert (repo / "schemas" / "sample_engine.py").is_file()


def test_collect_runtime_bundle_excludes_secrets_binaries_oversized_and_tests(tmp_path: Path) -> None:
    repo = _make_synthetic_repo(tmp_path / "sec_repo", with_shell=False)
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (repo / ".env.local").write_text("SECRET=2\n", encoding="utf-8")
    (repo / "auth.json").write_text('{"token":"x"}\n', encoding="utf-8")
    (repo / "prod_vault.json").write_text('{"key":"y"}\n', encoding="utf-8")
    (repo / "schemas" / "secret_vault.py").write_text("API_KEY = 'nope'\n", encoding="utf-8")
    (repo / "scripts" / "vault_helper.py").write_text("API_KEY = 'nope'\n", encoding="utf-8")
    (repo / "scripts" / "binary_mod.py").write_bytes(b"x = 1\x00\x01\xff")
    (repo / "scripts" / "huge_mod.py").write_text("#" * (bs.MAX_WORKSPACE_FILE_BYTES + 64), encoding="utf-8")
    (repo / "playground" / "tests").mkdir(parents=True)
    (repo / "playground" / "tests" / "test_fixture.py").write_text("def test_x(): pass\n", encoding="utf-8")
    (repo / "memory" / "notes").mkdir(parents=True)
    (repo / "memory" / "notes" / "real_note.md").write_text("# Real Note\n", encoding="utf-8")

    bundle = bs.collect_runtime_bundle(repo)
    engine = bundle["engine_files"]
    workspace = bundle["workspace_files"]

    for forbidden in (
        ".env",
        ".env.local",
        "auth.json",
        "prod_vault.json",
        "schemas/secret_vault.py",
        "scripts/vault_helper.py",
        "scripts/binary_mod.py",
        "scripts/huge_mod.py",
        "playground/tests/test_fixture.py",
        "README.md",
        "CONTRIBUTING.md",
    ):
        assert forbidden not in engine
        assert forbidden not in workspace

    assert workspace["memory/notes/real_note.md"] == "# Real Note\n"
    assert "schemas/sample_engine.py" in workspace


def test_pages_workflow_yaml_contract() -> None:
    pages_yml = REPO_ROOT / ".github" / "workflows" / "pages.yml"
    data = yaml.safe_load(pages_yml.read_text(encoding="utf-8"))
    on_block = data.get("on", data.get(True))
    assert isinstance(on_block, dict)
    assert "workflow_dispatch" in on_block
    push = on_block["push"]
    assert "main" in push["branches"]
    expected_paths = {
        "playground/**",
        "dashboard/**",
        "schemas/**",
        "scripts/**",
        "scripts/auto_update_map.py",
        "scripts/sync_doc_metadata.py",
        "src/**",
        "pyproject.toml",
        ".github/workflows/pages.yml",
    }
    assert expected_paths.issubset(set(push["paths"]))
    assert data["permissions"] == {"contents": "read", "pages": "write", "id-token": "write"}
    assert data["concurrency"]["group"] == "pages"

    all_steps = [step for job in data["jobs"].values() for step in job.get("steps", [])]
    uses = [step.get("uses", "") for step in all_steps]
    runs = [step.get("run", "") for step in all_steps]
    assert any(u.startswith("actions/checkout@") for u in uses)
    assert any(u.startswith("actions/setup-python@") for u in uses)
    assert any(u == "actions/configure-pages@v5" for u in uses)
    assert any(u == "actions/upload-pages-artifact@v3" for u in uses)
    assert any(u == "actions/deploy-pages@v4" for u in uses)
    assert any("python3 playground/build_site.py --out _site" in r for r in runs)

    upload_step = next(s for s in all_steps if s.get("uses") == "actions/upload-pages-artifact@v3")
    assert upload_step["with"]["path"] == "_site"
    py_step = next(s for s in all_steps if s.get("uses", "").startswith("actions/setup-python@"))
    assert str(py_step["with"]["python-version"]) == "3.11"


def test_build_site_ast_hygiene_and_line_budget() -> None:
    pg_dir = REPO_ROOT / "playground"
    assert "i18n_presets.js" in bs.PLAYGROUND_SHELL_FILES
    assert "workspace_loaders.js" in bs.PLAYGROUND_SHELL_FILES
    assert "report_helpers.js" in bs.PLAYGROUND_SHELL_FILES
    html = (pg_dir / "index.html").read_text(encoding="utf-8")
    assert "https://github.com/joinblue/NetArk" in html
    assert "hch2022" not in html
    assert html.index("./i18n_presets.js") < html.index("./app.js")
    assert html.index("./workspace_loaders.js") < html.index("./app.js")
    assert html.index("./report_helpers.js") < html.index("./app.js")

    for py_file in sorted(pg_dir.glob("*.py")):
        source = py_file.read_text(encoding="utf-8")
        assert len(source.splitlines()) <= 400, f"{py_file.name} exceeds 400 lines"
        assert check_python_ast_hygiene(source, f"playground/{py_file.name}") is None

    for js_file in sorted(pg_dir.glob("*.js")):
        js_text = js_file.read_text(encoding="utf-8")
        lines = js_text.splitlines()
        assert len(lines) <= 400, f"{js_file.name} exceeds 400 lines ({len(lines)})"
        if js_file.name in {"app.js", "i18n_presets.js", "workspace_loaders.js", "report_helpers.js"}:
            assert "innerHTML" not in js_text, f"Forbidden innerHTML found in {js_file.name}"


def test_cli_main_smoke(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out_dir = tmp_path / "cli_site"
    rc = bs.main(["--repo-root", str(REPO_ROOT), "--out", str(out_dir), "--allow-missing-shell"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert Path(payload["out_dir"]) == out_dir.resolve()
    assert payload["provenance"]["packaging_isolated"] is True


def test_build_site_applies_shell_cache_busters_and_nocache_headers(tmp_path: Path) -> None:
    import hashlib, threading, urllib.request
    from functools import partial
    from http.server import ThreadingHTTPServer

    out_dir = tmp_path / "cache_site"
    bs.build_site(REPO_ROOT, out_dir, strict_shell=True)
    built_html = (out_dir / "index.html").read_text(encoding="utf-8")
    for _, asset_name, template in bs.CACHE_BUSTED_SHELL_ASSETS:
        short_hash = hashlib.sha256((out_dir / asset_name).read_bytes()).hexdigest()[:10]
        assert template.format(h=short_hash) in built_html

    handler = partial(bs._NoCacheHTTPRequestHandler, directory=str(out_dir))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/app.js", timeout=5) as resp:
            assert "no-store" in (resp.headers.get("Cache-Control") or "")
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
