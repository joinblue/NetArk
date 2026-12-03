"""Red-first unit & Playwright E2E tests for Playground v2 UX hardening & DLP redaction (700_16)."""

from __future__ import annotations

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import sys
import threading
from typing import Any, Dict, Generator, List, Tuple
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import Page, expect, sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from playground import build_site as bs  # noqa: E402
from schemas.code_hygiene_ast import check_python_ast_hygiene  # noqa: E402
from schemas.netark_dlp_core import scan_plaintext_secrets  # noqa: E402

BRIDGE_PATH = REPO_ROOT / "playground" / "wasm_bridge.py"
FORBIDDEN_DLP_KEYS = {"value", "raw", "source_blob", "match"}


def _demo_db_uri() -> str:
    return "".join(["post", "gres://", "admin:", "Super", "Secret99@", "prod.db:5432/app"])


def _demo_openai_key() -> str:
    return f"{'-'.join(['sk', 'proj'])}-{'1234567890abcdef' * 2}1234567890"


def _combo_order_sync_code() -> str:
    return (
        f'DATABASE_URL = "{_demo_db_uri()}"\n\n'
        "def sync_orders(batches, active=True):\n"
        "    if active:\n"
        "        for region in batches:\n"
        '            if region.get("enabled"):\n'
        '                for warehouse in region.get("warehouses", []):\n'
        '                    if warehouse.get("items"):\n'
        '                        for item in warehouse["items"]:\n'
        '                            if item.get("qty", 0) > 0:\n'
        "                                try:\n"
        '                                    print(item["id"])\n'
        "                                except Exception:\n"
        "                                    pass\n"
    )


def _load_bootstrapped_bridge(tmp_path: Path):
    spec = importlib.util.spec_from_file_location("pg_v2_bridge_ux", BRIDGE_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    bundle = bs.collect_runtime_bundle(REPO_ROOT)
    boot = json.loads(mod.bootstrap_from_bundle(json.dumps(bundle), base_dir=str(tmp_path / "rt")))
    assert boot["ok"] is True
    return mod


def test_bridge_empty_and_non_py_audit_scope(tmp_path: Path) -> None:
    mod = _load_bootstrapped_bridge(tmp_path)
    for blank in ("", "   \n\t  "):
        res = json.loads(mod.audit_code_or_context(blank, "snippet.py"))
        assert res["decision"] == "EMPTY"
        assert res["ast_checked"] is False
        assert res["ast_violations"] == [] and res["secret_findings"] == []

    ts_code = "function f(a:any,b:any,c:any,d:any,e:any){\n if(a){if(b){if(c){if(d){if(e){return 1;}}}}}\n return 0;\n}\n"
    ts_res = json.loads(mod.audit_code_or_context(ts_code, "app.ts"))
    assert ts_res["decision"] == "ALLOW"
    assert ts_res["ast_checked"] is False
    assert ts_res["ast_violations"] == [] and ts_res["secret_findings"] == []

    py_res = json.loads(mod.audit_code_or_context("def ok(x: int) -> int:\n    return x + 1\n", "ok.py"))
    assert py_res["decision"] == "ALLOW" and py_res["ast_checked"] is True


def test_bridge_multi_ast_collector_p1_p2_p3_p4_and_redaction(tmp_path: Path) -> None:
    mod = _load_bootstrapped_bridge(tmp_path)
    secret_sub = "Super" + "Secret99"
    raw_json = mod.audit_code_or_context(_combo_order_sync_code(), "order_sync.py")
    assert secret_sub not in raw_json, "Plaintext secret leaked in Tab 3 audit JSON!"
    res = json.loads(raw_json)
    assert res["decision"] == "BLOCK" and res["ast_checked"] is True
    ast_codes = {v["code"] for v in res["ast_violations"]}
    assert {"CODE-ARROW-NESTING", "CODE-SILENT-EXCEPT", "CODE-NESTED-LOOPS"}.issubset(ast_codes)
    assert len(res["secret_findings"]) == 1
    sf = res["secret_findings"][0]
    assert sf["type"] == "DB_CONN_URI" and sf["pattern"] == "DB_CONN_URI" and sf["line"] == 1
    assert sf["code"] == "SEC-PREWRITE-SECRET" and sf.get("rule_doc")
    assert not (FORBIDDEN_DLP_KEYS & set(sf.keys()))

    god_body = "\n".join(f"    x_{i} = {i}" for i in range(74))
    god_code = f"def giant():\n{god_body}\n    try:\n        return x_0\n    except Exception:\n        pass\n"
    god_res = json.loads(mod.audit_code_or_context(god_code, "giant.py"))
    assert {"CODE-GOD-FUNCTION", "CODE-SILENT-EXCEPT"}.issubset({v["code"] for v in god_res["ast_violations"]})

    bad_syn = json.loads(mod.audit_code_or_context("def broken(:\n    pass\n", "broken.py"))
    assert bad_syn["ast_violations"] == [] and bad_syn["ast_checked"] is True


def test_bridge_tab2_dlp_redaction_and_new_presets(tmp_path: Path) -> None:
    mod = _load_bootstrapped_bridge(tmp_path)
    tok = _demo_openai_key()
    raw_sec = mod.inspect_tool_call(json.dumps({
        "tool_name": "write_file",
        "tool_input": {"Path": "src/config.py", "Content": f"OPENAI_API_KEY = '{tok}'\n"},
    }))
    assert tok not in raw_sec, "Plaintext API key leaked in Tab 2 inspect_tool_call JSON!"
    verdict = json.loads(raw_sec)
    assert verdict["decision"] == "BLOCK" and verdict["code"] == "SEC-PREWRITE-SECRET"
    assert len(verdict["findings"]) >= 1
    f0 = verdict["findings"][0]
    assert f0["type"] == "OPENAI_KEY" and f0["pattern"] == "OPENAI_KEY" and f0["line"] == 1
    assert not (FORBIDDEN_DLP_KEYS & set(f0.keys()))

    r_cp = json.loads(mod.inspect_tool_call(json.dumps({
        "tool_name": "write_file",
        "tool_input": {"Path": "schemas/netark_guard_core.py", "Content": "# attempt to bypass guardrail\n"},
    })))
    assert r_cp["decision"] == "BLOCK" and r_cp["exit_code"] == 2 and r_cp["code"] == "SEC-CONTROL-PLANE"

    r_ex = json.loads(mod.inspect_tool_call(json.dumps({
        "tool_name": "read_file",
        "tool_input": {"Path": ".env.example"},
    })))
    assert r_ex["decision"] == "ALLOW" and r_ex["exit_code"] == 0 and r_ex["code"] == "PASS"


def test_build_bundles_helpers_hygiene_and_zero_static_secrets(tmp_path: Path) -> None:
    pg_dir = REPO_ROOT / "playground"
    bundle = bs.collect_runtime_bundle(REPO_ROOT)
    assert "playground/audit_helpers.py" in bundle["engine_files"]
    assert "report_helpers.js" in bs.PLAYGROUND_SHELL_FILES

    out_dir = tmp_path / "built"
    bs.build_site(REPO_ROOT, out_dir, strict_shell=True)
    built_html = (out_dir / "index.html").read_text(encoding="utf-8")
    assert "./report_helpers.js?v=" in built_html
    assert built_html.index("./report_helpers.js") < built_html.index("./app.js")

    for py_file in sorted(pg_dir.glob("*.py")):
        src = py_file.read_text(encoding="utf-8")
        assert len(src.splitlines()) <= 400, f"{py_file.name} > 400 lines"
        assert check_python_ast_hygiene(src, f"playground/{py_file.name}") is None
    for js_file in sorted(pg_dir.glob("*.js")):
        src = js_file.read_text(encoding="utf-8")
        assert len(src.splitlines()) <= 400, f"{js_file.name} > 400 lines"
        if js_file.name in {"app.js", "i18n_presets.js", "workspace_loaders.js", "report_helpers.js"}:
            assert "innerHTML" not in src
    for static_name in ("index.html", "i18n_presets.js", "report_helpers.js", "app.js"):
        assert scan_plaintext_secrets((pg_dir / static_name).read_text(encoding="utf-8"), cwd=str(REPO_ROOT)) == []


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


@pytest.fixture(scope="module")
def ux_browser(tmp_path_factory: pytest.TempPathFactory) -> Generator[Dict[str, Any], None, None]:
    serve_root = tmp_path_factory.mktemp("pg_v2_ux_site")
    out_dir = serve_root / "NetArk"
    bundle = bs.build_site(REPO_ROOT, out_dir, strict_shell=True)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(serve_root)))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    console_errors: List[str] = []
    page_errors: List[str] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_context(viewport={"width": 1280, "height": 800}, locale="en-US").new_page()
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.goto(f"http://127.0.0.1:{httpd.server_address[1]}/NetArk/", wait_until="domcontentloaded")
            expect(page.locator("#runtimeStatusBadge")).to_have_class("status-pill status-ready", timeout=60_000)
            yield {"page": page, "bundle": bundle, "console_errors": console_errors, "page_errors": page_errors}
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_e2e_cold_start_eta_and_tab2_presets_redaction_report(ux_browser: Dict[str, Any]) -> None:
    page: Page = ux_browser["page"]
    bundle: Dict[str, Any] = ux_browser["bundle"]
    assert "~5–10s" in (page.locator(".loading-sub").text_content() or "")
    page.locator("#langToggleZh").click()
    assert "5–10 秒" in (page.locator(".loading-sub").text_content() or "")
    page.locator("#langToggleEn").click()

    page.locator('[data-playground-tab="arena"]').click()
    expect(page.locator("#panel-arena .btn-ghost-report")).to_have_count(0)

    page.locator('[data-preset="sec-self-mod"]').click()
    expect(page.locator("#verdictDecision")).to_have_text("BLOCK")
    expect(page.locator("#verdictCode")).to_contain_text("SEC-CONTROL-PLANE")

    page.locator('[data-preset="safe-env-example"]').click()
    expect(page.locator("#verdictDecision")).to_have_text("ALLOW")
    expect(page.locator("#verdictExitCode")).to_have_text("0")

    page.locator('[data-preset="sec-prewrite"]').click()
    expect(page.locator("#verdictDecision")).to_have_text("BLOCK")
    expect(page.locator("#verdictFindings")).to_contain_text("OPENAI_KEY")
    expect(page.locator("#verdictFindings")).to_contain_text("1")
    tok = _demo_openai_key()
    assert tok not in page.locator("#verdictFindings").inner_text()

    rep_btn = page.locator("#panel-arena .btn-ghost-report")
    expect(rep_btn).to_be_visible()
    expect(rep_btn).to_have_attribute("target", "_blank")
    expect(rep_btn).to_have_attribute("rel", "noopener noreferrer")
    href = rep_btn.get_attribute("href") or ""
    parsed = urlparse(href)
    assert parsed.netloc == "github.com" and parsed.path == "/joinblue/NetArk/issues/new"
    body = parse_qs(parsed.query).get("body", [""])[0]
    assert "Tab 2" in body and bundle["repo"]["version"] in body and "write_file" in body
    assert "SEC-PREWRITE-SECRET" in body and "請勿貼上真實金鑰" in body
    assert tok not in href and "OPENAI_API_KEY" not in href
    assert ux_browser["console_errors"] == [] and ux_browser["page_errors"] == []


def test_e2e_tab3_combo_empty_non_py_report_goto_and_mobile(ux_browser: Dict[str, Any]) -> None:
    page: Page = ux_browser["page"]
    page.locator('[data-playground-tab="auditor"]').click()
    expect(page.locator("#auditFilename")).to_have_value("order_sync.py")
    page.locator("#btnRunAudit").click()
    out_el = page.locator("#auditOutput")
    for expected in ("BLOCK", "CODE-ARROW-NESTING", "CODE-SILENT-EXCEPT", "CODE-NESTED-LOOPS", "DB_CONN_URI", "line 1"):
        expect(out_el).to_contain_text(expected)
    secret_sub = "Super" + "Secret99"
    assert secret_sub not in out_el.inner_text()

    rep_btn = page.locator("#auditOutput .btn-ghost-report")
    expect(rep_btn).to_be_visible()
    href = rep_btn.get_attribute("href") or ""
    body = parse_qs(urlparse(href).query).get("body", [""])[0]
    assert "Tab 3" in body and "order_sync.py" in body and "DB_CONN_URI" in body and "請勿貼上真實金鑰" in body
    assert "sync_orders" not in href and secret_sub not in href

    # Empty input shows neutral message, no ALLOW/PASS, no report button
    page.locator("#auditCode").fill("   \n  ")
    page.locator("#btnRunAudit").click()
    expect(out_el).to_contain_text("Paste code or upload a file to run the audit.")
    assert "ALLOW" not in out_el.inner_text() and "PASS" not in out_el.inner_text()
    expect(page.locator("#auditOutput .btn-ghost-report")).to_have_count(0)
    page.locator("#langToggleZh").click()
    expect(out_el).to_contain_text("請貼上程式碼或上傳檔案後再執行審計。")

    # Non-.py honest scope message
    page.locator("#auditFilename").fill("app.ts")
    page.locator("#auditCode").fill("function f(a:any,b:any,c:any,d:any,e:any){if(a){if(b){if(c){if(d){if(e){return 1;}}}}}return 0;}\n")
    page.locator("#btnRunAudit").click()
    expect(out_el).to_contain_text("ALLOW")
    expect(out_el).to_contain_text("僅支援 .py")
    page.locator("#langToggleEn").click()
    expect(out_el).to_contain_text(".py only")

    # Mobile 390x844 RWD check with report buttons visible in EN & zh-TW
    page.locator('[data-audit-sample="combo"]').click()
    for lang_btn in ("#langToggleEn", "#langToggleZh"):
        page.locator(lang_btn).click()
        for tab in ("arena", "auditor"):
            page.locator(f'[data-playground-tab="{tab}"]').click()
            page.set_viewport_size({"width": 390, "height": 844})
            m = page.evaluate("() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth })")
            assert m["sw"] <= m["cw"], f"Overflow on {tab} ({lang_btn}): {m}"
    page.set_viewport_size({"width": 1280, "height": 800})
    page.locator("#langToggleEn").click()

    # Tab 3 -> Tab 1 repo link switches tab & focuses #githubRepoInput
    page.locator('[data-playground-tab="auditor"]').click()
    page.locator("#btnAuditorGotoRepo").click()
    expect(page.locator("#panel-dashboard")).to_be_visible()
    assert page.evaluate("() => document.activeElement && document.activeElement.id") == "githubRepoInput"
    assert ux_browser["console_errors"] == [] and ux_browser["page_errors"] == []
