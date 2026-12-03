#!/usr/bin/env python3
"""NetArk Playground v2 static site & runtime bundle assembler (build_site.py).

Zero-duplication builder: packages real `schemas/`, `dashboard/`, and workspace
code into an ephemeral static site directory (`--out`) without persisting copied
engine or dashboard files into Git.
"""

from __future__ import annotations

import argparse, hashlib, json, re, shutil, subprocess, sys, tempfile
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_REPO_ROOT_DEFAULT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT_DEFAULT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT_DEFAULT))

from schemas.code_hygiene_ast import discover_workspace_code_files  # noqa: E402

SCHEMA_VERSION = "2.0.0"
DEFAULT_OUT_DIR = Path(tempfile.gettempdir()) / "netark_playground_v2_site"
MAX_WORKSPACE_FILE_BYTES = 512 * 1024

DASHBOARD_STATIC_ASSETS = ("styles.css", "app.js", "graph_canvas.js")
DASHBOARD_ALL_FRONTEND = ("app.js", "graph_canvas.js", "index.html", "styles.css")
PLAYGROUND_SHELL_FILES = ("index.html", "styles.css", "i18n_presets.js", "workspace_loaders.js", "report_helpers.js", "app.js", "dashboard_bridge_shim.js", "wasm_bridge.py")
CACHE_BUSTED_SHELL_ASSETS = (
    ('href="./styles.css"', "styles.css", 'href="./styles.css?v={h}"'),
    ('src="./i18n_presets.js"', "i18n_presets.js", 'src="./i18n_presets.js?v={h}"'),
    ('src="./workspace_loaders.js"', "workspace_loaders.js", 'src="./workspace_loaders.js?v={h}"'),
    ('src="./report_helpers.js"', "report_helpers.js", 'src="./report_helpers.js?v={h}"'),
    ('src="./app.js"', "app.js", 'src="./app.js?v={h}"'),
)
ENGINE_EXTRA_FILES = ("dashboard/backend/graph_scanner.py", "scripts/auto_update_map.py", "scripts/sync_doc_metadata.py")
SYNTHETIC_INIT_KEYS = ("schemas/__init__.py", "dashboard/__init__.py", "dashboard/backend/__init__.py", "scripts/__init__.py")
PROTECTED_REPO_SUBDIRS = frozenset({".git", ".github", "dashboard", "memory", "playground", "schemas", "scripts", "src", "templates", "tests"})
INDEX_REWRITE_RULES = (
    ('href="/styles.css"', 'href="./styles.css"'),
    ('src="/graph_canvas.js"', 'src="./graph_canvas.js"'),
    ('src="/app.js"', 'src="./app.js"'),
)
SHIM_INJECT_SNIPPET = '<script src="../dashboard_bridge_shim.js"></script>\n  '
GRAPH_CANVAS_TAG = '<script src="./graph_canvas.js"></script>'


def _is_sensitive_or_excluded_path(rel_path: str) -> bool:
    """Return True if rel_path matches credential or excluded directory patterns."""
    parts = [p for p in rel_path.replace("\\", "/").strip("/").split("/") if p]
    if any(p in {".git", "__pycache__"} for p in parts):
        return True
    return any((low := p.lower()).startswith(".env") or low == "auth.json" or "vault" in low for p in parts)


def _read_utf8_capped(path: Path, max_bytes: int = MAX_WORKSPACE_FILE_BYTES) -> Optional[str]:
    """Read UTF-8 text file if regular, non-binary, and within size cap."""
    try:
        if not path.is_file() or path.stat().st_size > max_bytes:
            return None
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _sha256_mapping(items: Dict[str, str]) -> str:
    """Compute deterministic SHA-256 digest across sorted key/content pairs."""
    digest = hashlib.sha256()
    for key in sorted(items):
        digest.update(key.encode("utf-8") + b"\0" + items[key].encode("utf-8") + b"\0")
    return digest.hexdigest()


def _hash_dashboard_frontend(repo_root: Path) -> str:
    """Compute deterministic SHA-256 digest over real dashboard frontend assets."""
    digest = hashlib.sha256()
    frontend_dir = repo_root / "dashboard" / "frontend"
    for name in DASHBOARD_ALL_FRONTEND:
        asset = frontend_dir / name
        if asset.is_file():
            digest.update(name.encode("utf-8") + b"\0" + asset.read_bytes() + b"\0")
    return digest.hexdigest()


def _read_pyproject_metadata(repo_root: Path) -> Tuple[str, str]:
    """Extract project name and version from pyproject.toml using stdlib regex."""
    text = _read_utf8_capped(repo_root / "pyproject.toml")
    if not text:
        return repo_root.name, "0.0.0"
    name_m = re.search(r'(?m)^name\s*=\s*"([^"]+)"', text)
    ver_m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    return (name_m.group(1) if name_m else repo_root.name, ver_m.group(1) if ver_m else "0.0.0")


def _is_packaging_isolated(repo_root: Path) -> bool:
    """Verify pyproject.toml wheel/sdist build rules do not package playground/."""
    text = _read_utf8_capped(repo_root / "pyproject.toml")
    if not text:
        return True
    hatch_blocks = re.findall(r"(?ms)^\[tool\.hatch\.build[^\]]*\].*?(?=^\[|\Z)", text)
    return not any("playground" in block.lower() for block in hatch_blocks)


def _run_git_cmd(repo_root: Path, args: Sequence[str], fallback: str) -> str:
    """Run a read-only git command safely and fall back when unavailable."""
    try:
        proc = subprocess.run(["git", *args], cwd=str(repo_root), capture_output=True, text=True, encoding="utf-8", timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return fallback
    val = proc.stdout.strip()
    return val if proc.returncode == 0 and val else fallback


def rewrite_dashboard_index_html(raw_html: str) -> str:
    """Deterministically rewrite dashboard/frontend/index.html for relative Pages hosting."""
    if not isinstance(raw_html, str) or not raw_html.strip():
        raise ValueError("raw_html must be a non-empty string")
    missing = [old for old, _ in INDEX_REWRITE_RULES if old not in raw_html]
    if missing:
        raise ValueError(f"Missing required dashboard index.html marker(s): {', '.join(missing)}")
    rewritten = raw_html
    for old, new in INDEX_REWRITE_RULES:
        rewritten = rewritten.replace(old, new)
    if GRAPH_CANVAS_TAG not in rewritten:
        raise ValueError(f"Expected rewritten script tag not found: {GRAPH_CANVAS_TAG}")
    return rewritten.replace(GRAPH_CANVAS_TAG, SHIM_INJECT_SNIPPET + GRAPH_CANVAS_TAG, 1)


def _collect_engine_files(repo_root: Path) -> Dict[str, str]:
    """Collect whitelisted real Python engine files and synthetic __init__.py entries."""
    schemas_dir = repo_root / "schemas"
    if not schemas_dir.is_dir():
        raise FileNotFoundError(f"Missing required schemas directory: {schemas_dir}")
    engine_files: Dict[str, str] = {}
    for py_path in sorted(schemas_dir.glob("*.py")):
        rel = py_path.relative_to(repo_root).as_posix()
        if _is_sensitive_or_excluded_path(rel):
            continue
        if (text := _read_utf8_capped(py_path)) is not None:
            engine_files[rel] = text
    for rel in ENGINE_EXTRA_FILES:
        if _is_sensitive_or_excluded_path(rel):
            continue
        src = repo_root / rel
        if not src.is_file():
            raise FileNotFoundError(f"Missing required engine file: {src}")
        if (text := _read_utf8_capped(src)) is None:
            raise ValueError(f"Engine file unreadable or exceeds cap: {src}")
        engine_files[rel] = text
    audit_helper = repo_root / "playground" / "audit_helpers.py"
    if audit_helper.is_file() and (helper_text := _read_utf8_capped(audit_helper)) is not None:
        engine_files["playground/audit_helpers.py"] = helper_text
    for init_key in SYNTHETIC_INIT_KEYS:
        engine_files.setdefault(init_key, "")
    return dict(sorted(engine_files.items()))


def _collect_workspace_files(repo_root: Path) -> Tuple[Dict[str, str], int]:
    """Collect real workspace code files, TAXONOMY.json, and real memory/**/*.md."""
    py_files, ts_js_files = discover_workspace_code_files(repo_root)
    workspace_files: Dict[str, str] = {}
    code_count = 0
    for path in sorted(py_files + ts_js_files):
        rel = path.resolve().relative_to(repo_root).as_posix()
        if rel.startswith("playground/tests/") or _is_sensitive_or_excluded_path(rel):
            continue
        if (text := _read_utf8_capped(path)) is not None:
            workspace_files[rel] = text
            code_count += 1
    if (tax_text := _read_utf8_capped(repo_root / "memory" / "index" / "TAXONOMY.json")) is not None:
        workspace_files["memory/index/TAXONOMY.json"] = tax_text
    memory_dir = repo_root / "memory"
    if memory_dir.is_dir():
        for md_path in sorted(memory_dir.rglob("*.md")):
            rel = md_path.resolve().relative_to(repo_root).as_posix()
            if not _is_sensitive_or_excluded_path(rel) and (md_text := _read_utf8_capped(md_path)) is not None:
                workspace_files[rel] = md_text
    return dict(sorted(workspace_files.items())), code_count


def collect_runtime_bundle(repo_root: Path) -> Dict[str, Any]:
    """Build the deterministic runtime_bundle.json payload from real repository sources."""
    root = Path(repo_root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Repository root does not exist: {root}")
    repo_name, repo_version = _read_pyproject_metadata(root)
    engine_files = _collect_engine_files(root)
    workspace_files, code_count = _collect_workspace_files(root)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "repo": {
            "name": repo_name, "version": repo_version,
            "git_commit": _run_git_cmd(root, ("rev-parse", "--short", "HEAD"), "unknown"),
            "git_branch": _run_git_cmd(root, ("rev-parse", "--abbrev-ref", "HEAD"), "main"),
        },
        "engine_files": engine_files,
        "workspace_files": workspace_files,
        "provenance": {
            "engine_file_count": len(engine_files),
            "engine_sha256": _sha256_mapping(engine_files),
            "workspace_code_file_count": code_count,
            "dashboard_frontend_sha256": _hash_dashboard_frontend(root),
            "packaging_isolated": _is_packaging_isolated(root),
        },
    }


def _validate_out_dir(repo_root: Path, out_dir: Path) -> Tuple[Path, Path]:
    """Validate out_dir cannot wipe repo_root or its protected source directories."""
    repo_resolved, out_resolved = Path(repo_root).resolve(), Path(out_dir).resolve()
    if out_resolved == repo_resolved or repo_resolved.is_relative_to(out_resolved):
        raise ValueError(f"Refusing unsafe out_dir '{out_resolved}' overlapping repo_root '{repo_resolved}'")
    if out_resolved.is_relative_to(repo_resolved):
        top_part = out_resolved.relative_to(repo_resolved).parts[0]
        if top_part in PROTECTED_REPO_SUBDIRS:
            raise ValueError(f"Refusing out_dir inside protected repo directory '{top_part}': {out_resolved}")
    return repo_resolved, out_resolved


def _stage_dashboard_assets(repo_root: Path, stage_dir: Path) -> None:
    """Copy dashboard frontend assets verbatim and write rewritten index.html."""
    src_dir, dst_dir = repo_root / "dashboard" / "frontend", stage_dir / "dashboard"
    dst_dir.mkdir(parents=True, exist_ok=True)
    for asset_name in DASHBOARD_STATIC_ASSETS:
        src_file = src_dir / asset_name
        if not src_file.is_file():
            raise FileNotFoundError(f"Missing required dashboard asset: {src_file}")
        shutil.copyfile(src_file, dst_dir / asset_name)
    index_src = src_dir / "index.html"
    if not index_src.is_file():
        raise FileNotFoundError(f"Missing required dashboard index.html: {index_src}")
    (dst_dir / "index.html").write_text(rewrite_dashboard_index_html(index_src.read_text(encoding="utf-8")), encoding="utf-8")


def _apply_shell_cache_busters(stage_dir: Path) -> None:
    """Append deterministic content hashes (?v=<sha>) to staged Playground shell asset URLs."""
    index_path = stage_dir / "index.html"
    if not index_path.is_file():
        return
    html = index_path.read_text(encoding="utf-8")
    updated = html
    for needle, asset_name, template in CACHE_BUSTED_SHELL_ASSETS:
        asset_path = stage_dir / asset_name
        if needle in updated and asset_path.is_file():
            short_hash = hashlib.sha256(asset_path.read_bytes()).hexdigest()[:10]
            updated = updated.replace(needle, template.format(h=short_hash))
    if updated != html:
        index_path.write_text(updated, encoding="utf-8")


def _stage_playground_shell(repo_root: Path, stage_dir: Path, strict_shell: bool) -> None:
    """Copy Playground v2 shell files from playground/ into staged output."""
    shell_dir, missing = repo_root / "playground", []
    for name in PLAYGROUND_SHELL_FILES:
        src_file = shell_dir / name
        if src_file.is_file():
            shutil.copyfile(src_file, stage_dir / name)
        elif strict_shell:
            missing.append(name)
    if missing:
        raise FileNotFoundError(f"Missing required playground shell file(s): {', '.join(missing)}")
    _apply_shell_cache_busters(stage_dir)


def _atomic_replace_dir(stage_dir: Path, out_dir: Path) -> None:
    """Swap staged directory into out_dir with rollback on replacement failure."""
    backup_dir: Optional[Path] = None
    if out_dir.exists():
        backup_dir = Path(tempfile.mkdtemp(prefix=f".{out_dir.name}_bak_", dir=out_dir.parent))
        backup_dir.rmdir()
        out_dir.rename(backup_dir)
    try:
        stage_dir.rename(out_dir)
    except Exception:
        if backup_dir is not None and backup_dir.exists() and not out_dir.exists():
            backup_dir.rename(out_dir)
        raise
    if backup_dir is not None and backup_dir.exists():
        shutil.rmtree(backup_dir, ignore_errors=True)


def build_site(repo_root: Path, out_dir: Path, strict_shell: bool = True) -> Dict[str, Any]:
    """Assemble the complete Playground v2 static site atomically into out_dir."""
    repo_resolved, out_resolved = _validate_out_dir(repo_root, out_dir)
    out_resolved.parent.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(tempfile.mkdtemp(prefix=f".{out_resolved.name}_stage_", dir=out_resolved.parent))
    try:
        bundle = collect_runtime_bundle(repo_resolved)
        _stage_dashboard_assets(repo_resolved, stage_dir)
        _stage_playground_shell(repo_resolved, stage_dir, strict_shell=strict_shell)
        (stage_dir / "runtime_bundle.json").write_text(json.dumps(bundle, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        (stage_dir / ".nojekyll").write_text("", encoding="utf-8")
        _atomic_replace_dir(stage_dir, out_resolved)
        return bundle
    except Exception:
        shutil.rmtree(stage_dir, ignore_errors=True)
        raise


class _NoCacheHTTPRequestHandler(SimpleHTTPRequestHandler):
    """HTTP handler that disables browser caching during local preview."""

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()


def serve_site(site_dir: Path, host: str = "127.0.0.1", port: int = 8787) -> None:
    """Serve an assembled Playground v2 site locally over HTTP."""
    resolved = Path(site_dir).resolve()
    if not resolved.is_dir():
        raise FileNotFoundError(f"Built site directory does not exist: {resolved}")
    handler = partial(_NoCacheHTTPRequestHandler, directory=str(resolved))
    with ThreadingHTTPServer((host, port), handler) as httpd:
        print(f"Serving NetArk Playground v2 at http://{host}:{port}/ (dir={resolved})")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped local Playground v2 server.")


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for building and optionally serving Playground v2."""
    parser = argparse.ArgumentParser(description="Build NetArk Playground v2 static site.")
    parser.add_argument("--repo-root", type=Path, default=_REPO_ROOT_DEFAULT, help="Repository root path")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR, help="Output directory for assembled site")
    parser.add_argument("--serve", action="store_true", help="Serve the built site after assembly")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for --serve")
    parser.add_argument("--port", type=int, default=8787, help="Bind port for --serve")
    parser.add_argument("--allow-missing-shell", action="store_true", help="Allow building without shell assets")
    args = parser.parse_args(argv)
    bundle = build_site(args.repo_root, args.out, strict_shell=not args.allow_missing_shell)
    print(json.dumps({"out_dir": str(args.out.resolve()), "repo": bundle["repo"], "provenance": bundle["provenance"]}, ensure_ascii=False))
    if args.serve:
        serve_site(args.out, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
