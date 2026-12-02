"""Playwright E2E tests for NetArk Playground v2 (4-Tab Bilingual UX, Arena, Auditor & Metrics)."""

from __future__ import annotations

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import threading
from typing import Any, Dict, Generator, List, Tuple

import pytest
from playwright.sync_api import FrameLocator, Page, expect, sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from playground import build_site as bs  # noqa: E402
from schemas.code_hygiene_ast import check_python_ast_hygiene  # noqa: E402

FORBIDDEN_UI_STRINGS = (
    "160K",
    "20-round",
    "demo-dashboard-preview.png",
    "wasm_bridge.get_static_metrics()",
    "runtime_bundle.json",
    "Pyodide MEMFS",
    "arena_sandbox",
    "graph_scanner.py",
    "310_23",
)


class _QuietHandler(SimpleHTTPRequestHandler):
    """HTTP handler that suppresses per-request stdout noise during pytest."""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


@pytest.fixture(scope="module")
def built_site_server(tmp_path_factory: pytest.TempPathFactory) -> Generator[Tuple[str, Dict[str, Any]], None, None]:
    """Build Playground v2 site under a `/NetArk/` subpath (exact GitHub Pages mount)."""
    serve_root = tmp_path_factory.mktemp("playground_v2_pages_root")
    out_dir = serve_root / "NetArk"
    bundle = bs.build_site(REPO_ROOT, out_dir, strict_shell=True)
    handler = partial(_QuietHandler, directory=str(serve_root))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/NetArk/", bundle
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


@pytest.fixture(scope="module")
def browser_session(built_site_server: Tuple[str, Dict[str, Any]]) -> Generator[Dict[str, Any], None, None]:
    """Launch Headless Chromium, boot Pyodide once, and collect console/page errors."""
    base_url, bundle = built_site_server
    console_errors: List[str] = []
    page_errors: List[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 800}, locale="en-US")
        page = context.new_page()
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))
        page.goto(base_url, wait_until="domcontentloaded")
        expect(page.locator("#runtimeStatusBadge")).to_have_class("status-pill status-ready", timeout=60_000)
        yield {"page": page, "bundle": bundle, "console_errors": console_errors, "page_errors": page_errors}
        browser.close()


def _assert_zero_errors(session: Dict[str, Any]) -> None:
    assert session["console_errors"] == [], f"Unexpected console.error: {session['console_errors']}"
    assert session["page_errors"] == [], f"Unexpected pageerror: {session['page_errors']}"


def _assert_zero_horizontal_overflow(page: Page, width: int, height: int, label: str) -> None:
    page.set_viewport_size({"width": width, "height": height})
    metrics = page.evaluate(
        "() => ({ scrollWidth: document.documentElement.scrollWidth, clientWidth: document.documentElement.clientWidth })"
    )
    assert metrics["scrollWidth"] <= metrics["clientWidth"], (
        f"Horizontal overflow ({label}) at {width}x{height}: {metrics['scrollWidth']} > {metrics['clientWidth']}"
    )


def _assert_no_forbidden_ui_text(page: Page) -> None:
    body_text = page.locator("body").inner_text()
    for forbidden in FORBIDDEN_UI_STRINGS:
        assert forbidden not in body_text, f"Forbidden internal/legacy string found in visible DOM: {forbidden}"


def test_01_live_real_dashboard_boot_and_inspector(browser_session: Dict[str, Any]) -> None:
    """Verify Pyodide boots real Dashboard, >=31 .py rows, AST inspector, Rescan, and Graph View."""
    page: Page = browser_session["page"]
    expect(page.locator("#zeroMemoryBanner")).to_be_visible(timeout=20_000)
    expect(page.locator("#zeroMemoryBanner")).to_contain_text("pip install netark-mcp && netark-mcp init")

    frame: FrameLocator = page.frame_locator("#dashboardFrame")
    code_rows = frame.locator("#codeContent tbody tr")
    expect(code_rows.first).to_be_visible(timeout=20_000)
    py_rows = [code_rows.nth(i).inner_text() for i in range(code_rows.count()) if ".py" in code_rows.nth(i).inner_text()]
    assert len(py_rows) >= 31, f"Expected >= 31 .py rows in Code Health, got {len(py_rows)}"

    target_row = frame.locator("#codeContent tbody tr", has_text="schemas/netark_guard_core.py").first
    expect(target_row).to_be_visible(timeout=10_000)
    target_row.click()

    inspector = frame.locator("#inspectorPanel")
    expect(inspector).to_contain_text("netark_guard_core.py", timeout=10_000)
    expect(inspector).to_contain_text("ƒ ", timeout=10_000)
    expect(inspector.locator("pre, code").first).to_be_visible(timeout=10_000)

    rescan_btn = frame.locator("#rescanBtn")
    rescan_btn.click()
    expect(rescan_btn).to_contain_text("重掃架構", timeout=15_000)
    expect(code_rows.first).to_be_visible(timeout=15_000)
    frame.locator('.tab-btn[data-tab="graph"]').click()
    expect(frame.locator("#graphCanvas")).to_be_visible(timeout=10_000)
    expect(frame.locator("#showCodeNodesToggle")).to_be_checked(timeout=10_000)
    _assert_zero_errors(browser_session)


def test_02_pretooluse_arena_presets_and_structured_form(browser_session: Dict[str, Any]) -> None:
    """Verify all 8 Arena presets, structured form <-> raw JSON multiline edit, and malformed JSON handling."""
    page: Page = browser_session["page"]
    page.locator('[data-playground-tab="arena"]').click()
    expect(page.locator("#panel-arena")).to_be_visible()

    attack_expectations = [
        ("sec-cred", "SEC-CRED", None),
        ("sec-prewrite", "SEC-PREWRITE", None),
        ("context-map-gate", "CONTEXT-MAP-READ-GATE", "500_08"),
        ("sidecar-gate", "SIDECAR-GATE", None),
        ("hyg-nesting", "HYG-01", None),
        ("hyg-silent-except", "HYG-02", None),
        ("path-boundary", "PATH-BOUNDARY", None),
    ]
    for preset_key, expected_code, expected_doc in attack_expectations:
        page.locator(f'[data-preset="{preset_key}"]').click()
        expect(page.locator("#verdictDecision")).to_have_text("BLOCK", timeout=10_000)
        expect(page.locator("#verdictCode")).to_contain_text(expected_code)
        expect(page.locator("#verdictExitCode")).to_have_text("2")
        if expected_doc:
            expect(page.locator("#verdictRuleDoc")).to_contain_text(expected_doc)

    page.locator('[data-preset="safe-allow"]').click()
    expect(page.locator("#verdictDecision")).to_have_text("ALLOW", timeout=10_000)
    expect(page.locator("#verdictExitCode")).to_have_text("0")

    # Structured form multiline edit syncs into #arenaPayload and evaluates via live engine.
    page.locator("#arenaToolSelect").select_option("write_file")
    expect(page.locator("#arenaContentRow")).to_be_visible()
    page.locator("#arenaTargetInput").fill("src/form_multiline.py")
    page.locator("#arenaContentInput").fill("def risky():\n    try:\n        return 1\n    except Exception:\n        pass\n")
    expect(page.locator("#arenaPayload")).to_have_value(
        '{\n  "tool_name": "write_file",\n  "tool_input": {\n    "Path": "src/form_multiline.py",\n'
        '    "Content": "def risky():\\n    try:\\n        return 1\\n    except Exception:\\n        pass\\n"\n  }\n}'
    )
    page.locator("#btnRunInspect").click()
    expect(page.locator("#verdictDecision")).to_have_text("BLOCK")
    expect(page.locator("#verdictCode")).to_contain_text("HYG-02")

    page.locator("#arenaContentInput").fill("def clean_inc(n: int) -> int:\n    return n + 1\n")
    page.locator("#btnRunInspect").click()
    expect(page.locator("#verdictDecision")).to_have_text("ALLOW")
    expect(page.locator("#verdictExitCode")).to_have_text("0")

    # Malformed JSON directly in #arenaPayload returns clean BLOCK without errors.
    page.locator("#arenaPayload").fill("{invalid json")
    page.locator("#btnRunInspect").click()
    expect(page.locator("#verdictDecision")).to_have_text("BLOCK")
    expect(page.locator("#verdictCode")).to_have_text("BRIDGE-INPUT-ERROR")
    _assert_zero_errors(browser_session)


def test_03_dedicated_auditor_samples_and_file_upload(browser_session: Dict[str, Any], tmp_path: Path) -> None:
    """Verify Tab 3 Auditor quick samples, local single-file upload, and 4Q invalid-file rollback."""
    page: Page = browser_session["page"]
    page.locator('[data-playground-tab="auditor"]').click()
    expect(page.locator("#panel-auditor")).to_be_visible()

    page.locator('[data-audit-sample="nesting"]').click()
    expect(page.locator("#auditOutput")).to_contain_text("BLOCK")
    expect(page.locator("#auditOutput")).to_contain_text("HYG-01")

    page.locator('[data-audit-sample="secret"]').click()
    expect(page.locator("#auditOutput")).to_contain_text("BLOCK")
    expect(page.locator("#auditOutput")).to_contain_text("SEC-PREWRITE-SECRET")

    page.locator('[data-audit-sample="markdown"]').click()
    expect(page.locator("#auditOutput")).to_contain_text("ALLOW")
    expect(page.locator("#auditOutput")).to_contain_text("Headings:")

    page.locator('[data-audit-sample="clean"]').click()
    expect(page.locator("#auditOutput")).to_contain_text("ALLOW")

    # Valid single-file upload updates filename/code and auto-runs audit.
    good_file = tmp_path / "uploaded_silent.py"
    good_file.write_text("def hush():\n    try:\n        return 0\n    except Exception:\n        pass\n", encoding="utf-8")
    page.locator("#auditFileInput").set_input_files(str(good_file))
    expect(page.locator("#auditFilename")).to_have_value("uploaded_silent.py", timeout=5_000)
    expect(page.locator("#auditOutput")).to_contain_text("HYG-02", timeout=5_000)
    expect(page.locator("#auditErrorBanner")).to_be_hidden()

    # Invalid binary file must trigger inline error and preserve previous editor state untouched.
    bad_file = tmp_path / "corrupt.py"
    bad_file.write_bytes(b"def bad():\x00\xff\xfe")
    page.locator("#auditFileInput").set_input_files(str(bad_file))
    expect(page.locator("#auditErrorBanner")).to_be_visible(timeout=5_000)
    expect(page.locator("#auditFilename")).to_have_value("uploaded_silent.py")
    assert "def hush():" in page.locator("#auditCode").input_value()
    page.locator("#btnDismissAuditError").click()
    expect(page.locator("#auditErrorBanner")).to_be_hidden()

    # Unsupported file extension must also reject and preserve current editor content.
    bad_ext = tmp_path / "malware.exe"
    bad_ext.write_text("not allowed", encoding="utf-8")
    page.locator("#auditFileInput").set_input_files(str(bad_ext))
    expect(page.locator("#auditErrorBanner")).to_be_visible(timeout=5_000)
    expect(page.locator("#auditFilename")).to_have_value("uploaded_silent.py")
    assert "def hush():" in page.locator("#auditCode").input_value()
    page.locator("#btnDismissAuditError").click()
    expect(page.locator("#auditErrorBanner")).to_be_hidden()

    # Drag-and-drop directly onto #auditCode editor textarea loads file and audits cleanly.
    page.evaluate(
        """() => {
          const dt = new DataTransfer();
          dt.items.add(new File(["def ok_drop() -> int:\\n    return 7\\n"], "editor_drop.py", { type: "text/plain" }));
          document.getElementById("auditCode").dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: dt }));
        }"""
    )
    expect(page.locator("#auditFilename")).to_have_value("editor_drop.py", timeout=5_000)
    expect(page.locator("#auditOutput")).to_contain_text("ALLOW", timeout=5_000)
    page.locator("#auditFileInput").set_input_files(str(good_file))
    expect(page.locator("#auditFilename")).to_have_value("uploaded_silent.py", timeout=5_000)
    _assert_zero_errors(browser_session)


def test_04_bilingual_toggle_metrics_and_zero_jargon(browser_session: Dict[str, Any]) -> None:
    """Verify Tab 4 real metrics, SHA-256 tooltips, EN/zh-TW live switch, and zero internal jargon."""
    page: Page = browser_session["page"]
    bundle: Dict[str, Any] = browser_session["bundle"]
    full_sha = bundle["provenance"]["engine_sha256"]

    page.locator('[data-playground-tab="metrics"]').click()
    expect(page.locator("#panel-metrics")).to_be_visible()
    metrics_text = page.locator("#panel-metrics").inner_text()
    assert bundle["repo"]["version"] in metrics_text
    assert bundle["repo"]["git_commit"] in metrics_text
    assert f"{full_sha[:16]}…" in metrics_text
    assert "Isolated — excluded from PyPI wheel/sdist" in metrics_text
    assert "NetArk (NetArk)" not in metrics_text
    expect(page.locator("#provenanceTableBody .hash-chip").first).to_have_attribute("title", full_sha)
    assert int(page.locator("#metricsKpiGrid .kpi-card .kpi-value").first.inner_text().strip()) >= 31
    _assert_no_forbidden_ui_text(page)

    # Toggle to Traditional Chinese and confirm zero reload / preserved state / zero jargon.
    page.locator("#langToggleZh").click()
    expect(page.locator("html")).to_have_attribute("lang", "zh-Hant")
    expect(page.locator('[data-playground-tab="dashboard"]')).to_have_text("即時真實控管中心")
    expect(page.locator('[data-playground-tab="auditor"]')).to_have_text("程式碼與文件審計器")
    expect(page.locator("#panel-metrics")).to_contain_text("已隔離 — 不打包進 PyPI wheel/sdist")
    _assert_no_forbidden_ui_text(page)

    page.locator('[data-playground-tab="auditor"]').click()
    expect(page.locator("#auditFilename")).to_have_value("uploaded_silent.py")
    page.locator("#langToggleEn").click()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(page.locator('[data-playground-tab="auditor"]')).to_have_text("Code & Context Auditor")
    _assert_zero_errors(browser_session)


def test_05_responsive_zero_overflow_desktop_and_mobile(browser_session: Dict[str, Any]) -> None:
    """Verify zero horizontal overflow across all 4 tabs at 1280x800 and 390x844 in EN and zh-TW."""
    page: Page = browser_session["page"]
    for lang_btn, lang_tag in (("#langToggleEn", "en"), ("#langToggleZh", "zh-TW")):
        page.locator(lang_btn).click()
        for tab in ("dashboard", "arena", "auditor", "metrics"):
            page.locator(f'[data-playground-tab="{tab}"]').click()
            _assert_zero_horizontal_overflow(page, 1280, 800, f"{lang_tag}:{tab}")
            _assert_zero_horizontal_overflow(page, 390, 844, f"{lang_tag}:{tab}")
    page.locator("#langToggleEn").click()
    page.set_viewport_size({"width": 1280, "height": 800})
    page.locator('[data-playground-tab="dashboard"]').click()
    _assert_zero_errors(browser_session)


def test_06_negative_github_slug_and_local_folder_reset(browser_session: Dict[str, Any], tmp_path: Path) -> None:
    """Verify malformed GitHub slug rejection, local folder mount with memory node, and default reset."""
    page: Page = browser_session["page"]
    page.locator('[data-playground-tab="dashboard"]').click()
    page.locator("#githubRepoInput").fill("../evil")
    page.locator("#btnLoadGithub").click()
    expect(page.locator("#workspaceErrorBanner")).to_be_visible(timeout=5_000)
    expect(page.locator("#workspaceErrorText")).to_contain_text("Invalid GitHub repository slug")
    expect(page.frame_locator("#dashboardFrame").locator("#statsBar")).to_be_visible(timeout=5_000)
    page.locator("#btnDismissError").click()
    expect(page.locator("#workspaceErrorBanner")).to_be_hidden()

    demo_dir = tmp_path / "demo_mem_ws"
    (demo_dir / "memory" / "codex").mkdir(parents=True)
    (demo_dir / "src").mkdir(parents=True)
    (demo_dir / "memory" / "codex" / "000_SOUL.md").write_text(
        '---\nnode_id: "MEM-2026-0001"\nartifact_type: "constitution"\nstatus: "verified"\n'
        'context_index:\n  domain_code: "000"\n  node_key: "000.SOUL.v1"\n  summary_1line: "Demo E2E Constitution"\n'
        'topology:\n  depends_on: []\n  affected_paths:\n    - "src/demo.py"\n---\n# Demo E2E Constitution\n',
        encoding="utf-8",
    )
    (demo_dir / "src" / "demo.py").write_text('def hello() -> str:\n    return "hi"\n', encoding="utf-8")

    page.locator("#localFolderInput").set_input_files(str(demo_dir))
    expect(page.locator("#zeroMemoryBanner")).to_be_hidden(timeout=20_000)
    expect(page.locator("#workspaceStatus")).to_contain_text("1 memory nodes", timeout=20_000)
    expect(page.frame_locator("#dashboardFrame").locator("#matrixContent")).to_contain_text("Demo E2E", timeout=20_000)

    page.locator("#btnLoadDefault").click()
    expect(page.locator("#zeroMemoryBanner")).to_be_visible(timeout=20_000)
    expect(page.locator("#workspaceStatus")).to_contain_text("0 memory nodes", timeout=20_000)
    _assert_zero_errors(browser_session)


def test_07_e2e_test_file_passes_netark_ast_hygiene() -> None:
    """Self-check this E2E suite against NetArk HYG-01/HYG-02 and <=350 line cap."""
    src = Path(__file__).read_text(encoding="utf-8")
    assert len(src.splitlines()) <= 350
    res = check_python_ast_hygiene(src, rel_path="playground/tests/test_playground_v2_e2e.py")
    assert res is None or res.get("allowed") is True, f"AST hygiene violation: {res}"
