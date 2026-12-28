# NetArk (`netark-mcp`)

**Zero-Dependency Deterministic AI Coding Harness & Portable Markdown Governance MCP.**

[![CI](https://github.com/joinblue/NetArk/actions/workflows/ci.yml/badge.svg)](https://github.com/joinblue/NetArk/actions/workflows/ci.yml)
[![Live Playground](https://img.shields.io/badge/Live%20Playground-Try%20in%20Browser%20(WASM)-10b981.svg)](https://joinblue.github.io/NetArk/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Dependencies: 0](https://img.shields.io/badge/dependencies-0%20(pure%20stdlib)-brightgreen.svg)](pyproject.toml)
[![MCP Tools: 3](https://img.shields.io/badge/MCP%20schema-3%20tools%20%3C600%20tokens-0ea5e9.svg)](docs/QUICKSTART.md)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-yellow.svg)](LICENSE)

**English** | [繁體中文](README.zh-TW.md) | [🚀 Live Interactive Playground](https://joinblue.github.io/NetArk/)

NetArk gives AI coding agents (Claude Code, Google Antigravity, Pi Agent, and custom MCP hosts) **deterministic pre-write AST/secret guardrails** and a **Git-portable Markdown memory graph** — packaged as a single pure-stdlib Python CLI (`netark-mcp`) with **0 runtime files** dropped into your repository.

<p align="center">
  <img src="docs/assets/hero-architecture.png" width="100%" alt="NetArk Dual-Plane Architecture: Hook-First Deterministic Guardrails and 3-Tool Lean MCP">
</p>

> [!WARNING]
> **⚠️ For Developers & AI Coding Agents: Do NOT `git clone` this repository into your project!**
> - **NetArk (`netark-mcp`) is a global CLI & MCP server** designed to leave **0 `.py` runtime files** inside your target repository.
> - **For AI Agents (Claude Code / Google Antigravity / Cursor / Pi)**: Read the raw docs first via `curl -fsSL https://raw.githubusercontent.com/joinblue/NetArk/main/README.md`, then install globally and initialize in place:
>   ```bash
>   uv tool install netark-mcp
>   # Upgrading from < 3.2.2 (required for --target pi): uv tool upgrade netark-mcp && netark-mcp --version
>   netark-mcp init --target agy --cwd /path/to/your-project   # or --target claude / pi / memory
>   ```

---

## Key Engineering Benchmarks

| Metric | Value | Why It Matters |
| :--- | :--- | :--- |
| **MCP Context Footprint** | **`3 Tools (< 600 Tokens)`** | Keeps tool-schema overhead near zero (`netark_query`, `netark_record`, `netark_guard`). |
| **Runtime Dependencies** | **`0 External Packages`** | Pure Python 3.10+ standard library; no vector DB, Docker, or Node.js runtime required. |
| **Pre-Write Hook Latency** | **`~62ms` (`PreToolUse`)** | Deterministic AST nesting, silent-except, secret DLP, and shell inspection before disk writes. |
| **Turn-1 Context Compression** | **`95.7%` Token Saved** | Compresses multi-node specs & AST edges into a frozen `@D/@M/@C/@G` map (`5.2 KB`). |
| **Subagent Slim Boot (`v3.2.6+`)** | **`-90.5%` Map Tax** | Subagents receive a compact hygiene-only boot (`~481` tok avg) with zero full-map bloat. |

---

## 30-Second Quickstart (`uv` / `uvx`)

Install `netark-mcp` once globally for full **Hooks + MCP**, or run `uvx` directly for **MCP-only**:

```bash
# 1. Install globally from PyPI (recommended for native-speed PreToolUse hooks)
uv tool install netark-mcp
# Upgrade an existing install & confirm version (>= 3.2.2 required for --target pi)
uv tool upgrade netark-mcp    # or: uv tool install --force --refresh netark-mcp
netark-mcp --version
# Or install directly from GitHub main:
# uv tool install git+https://github.com/joinblue/NetArk

# 2. Initialize your project (creates 0 .py files inside your repo)
cd /path/to/your-project
netark-mcp init --lang en --cwd .
```

<details>
<summary><b>Choose Your Host Setup (Default Memory / Claude Code / AGY / Pi Agent &amp; Custom Hosts)</b></summary>

- **Default — Zero Host Intrusion (`--target memory`)**:
  ```bash
  netark-mcp init --cwd .
  ```
  Creates/merges only `.mcp.json`, policy config, and starter `memory/` nodes without touching host rules or hook files.

- **Claude Code (`--target claude`)**:
  ```bash
  netark-mcp init --target claude --lang en --cwd .
  ```
  Non-destructively merges `.mcp.json`, `.claude/settings.json` (`SessionStart`, `PreToolUse`, `PostToolUse`, `Stop`), and starter `memory/` nodes.

- **Google Antigravity / AGY (`--target agy`)**:
  ```bash
  netark-mcp init --target agy --lang en --cwd .
  ```
  Wires `.agents/hooks.json`, `.agents/plugins/netark/mcp_config.json`, `.agents/enterprise-policy.json`, and starter `memory/` nodes.

- **Pi Agent (`--target pi`)**:
  ```bash
  netark-mcp init --target pi --lang en --cwd .
  ```
  Wires `.pi/mcp.json`, `.pi/extensions/`, `.pi/agents/`, `.pi/skills/`, `.pi/enterprise-policy.json`, and starter `memory/` nodes (existing `.netark/` workspaces can pass `--brain-dir .netark`).

- **Custom MCP Hosts (`uvx` + Universal Hook Contract)**:
  ```json
  {
    "mcpServers": {
      "netark": {
        "command": "uvx",
        "args": ["netark-mcp", "serve", "--cwd", "."]
      }
    }
  }
  ```
  Then instruct your agent to call `netark_guard(action="setup")` (or inspect [docs/HOOK_CONTRACT.md](docs/HOOK_CONTRACT.md)) to wire the stdin/stdout hook bridge.

</details>

---

## How It Works (Hooks + 3-Tool Closed Loop)

```mermaid
flowchart LR
    S["SessionStart Hook<br/>Inject Frozen @D/@M/@C/@G Map"] --> Q["1. Query Before Edit<br/>netark_query(query)"]
    Q --> P["2. PreToolUse Hook (~62ms)<br/>Secret DLP + AST P1-P4 + RIBC Gate"]
    P -->|"DENY + [RuleDoc] Fix"| Q
    P -->|"ALLOW"| W["3. Governed Write & Verify<br/>netark_record / PostToolUse / netark_guard(oracle)"]
    W --> S
```

### 1. Deterministic Pre-Write Guardrails (`~62ms`)
Stops hardcoded credentials (`SEC-PREWRITE-SECRET`), `.env` / vault reads (`SEC-CRED`), silent `except: pass` (`CODE-SILENT-EXCEPT`), deep arrow nesting (`CODE-ARROW-NESTING`), destructive shell subshells, and unguarded subagent dispatches — returning structured `[RuleDoc]` and `[SuggestedAlternative]` remediation so the agent fixes itself in one turn.

<p align="center">
  <img src="docs/assets/demo-prewrite-guard.png" width="100%" alt="NetArk Pre-Write Guard Terminal Demo: Intercepting Hardcoded Secrets & AST Anti-Patterns">
</p>

*(Also available as an [animated terminal sequence](docs/assets/demo-prewrite-guard.gif), or regenerate locally with [`scripts/render_assets/`](scripts/render_assets/render_assets.py) / [`demo-prewrite-guard.tape`](scripts/render_assets/demo-prewrite-guard.tape).)*

### 2. Turn-1 `@D/@M/@C/@G` Context Compression (`95.7%` Saved) & Cache Hygiene
Instead of flooding every prompt with raw Markdown specs and source files, `SessionStart` injects a frozen compact directory/node/script/dependency codebook (`5.2 KB`). Prefix caches remain intact while `netark_query` resolves exact 1-hop node summaries, past audit scar tissue (`past_audits`), and AST neighbors on demand.

- **Subagent Slim Boot**: Delegated subagents automatically receive a slim boot payload (`-90.5%` map chars) without duplicate `HANDOVER.md` injection.
- **0-Token Watermark Lamp & Opt-In Idle Cache Brake**: Long sessions emit a non-intrusive 0-token reminder (`100K+`) if `HANDOVER.md` is stale. Power users who want a first-block / 120s-bypass brake against cold-cache replays can opt in via `NETARK_IDLE_BRAKE=1` (defaults to `15m` idle **AND** `250K` tokens; tunable via `NETARK_IDLE_TTL_SEC` and `NETARK_IDLE_MIN_TOKENS`).

<p align="center">
  <img src="docs/assets/demo-token-compression.png" width="100%" alt="NetArk Turn-1 Token Compression Comparison (-95.7%)">
</p>

### 3. Stub-First Governance, Custom `TAXONOMY.json` & Headless `oracle` CLI
Tracks every change from `draft` ➔ `reviewing` ➔ `stub_ready` ➔ `verified` ➔ `archived`. `STUB-FIRST-GATE`, `SPEC-AST-SYNC-GATE`, and `netark_guard(action="oracle")` (`spec_drift_advisory` + `memory_health_advisory`) prevent agents from inventing modules without an approved spec, silently drifting from AST symbols, or dumping notes into `310/320`.

- **Self-Managed Project Taxonomy (`memory/index/TAXONOMY.json`)**: Keep `000/100/200/900/910` as reserved system anchors and customize `300–899` directly (agents may edit it with `edit_file`; `init --update` never overwrites it). Each domain supports `"label"` (short 4–24 char Turn-1 `@T` name), optional `"topics": [...]` (binds `context_index.topic` to allowed domain codes; enforced by `[AS-07 Topic-Domain Mismatch]` & `oracle`), and `"track_default": "official" | "wiki" | "both"` (mismatches emit non-blocking `[TaxonomyTrackCheck]`).
- **Headless CI Oracle**: Run `netark-mcp oracle --cwd . --changed-only --json` in CI or zero-`.py` repos for schema, DAG, duplicate `node_id`, and memory-health checks.

<p align="center">
  <img src="docs/assets/demo-dashboard-preview.png" width="100%" alt="NetArk Causal Topology & Governance State Dashboard">
</p>

Auto-starts on `http://127.0.0.1:8765` alongside `netark-mcp serve` (auto-reuses same-workspace sessions, increments ports `8766..8775` across workspaces, or disable with `NETARK_DASHBOARD=0`), or launch standalone without an AI session:

```bash
netark-mcp dashboard --cwd . --port 8765
```

> **Try it now with zero install:** Open the **[Live Interactive Playground](https://joinblue.github.io/NetArk/)** to explore the unmodified real Dashboard, test PreToolUse guardrails, and audit local scripts 100% client-side in your browser (Pyodide WASM · EN / 繁中).

---

## 3 High-Cohesion MCP Tools

| Tool | Purpose | Key Inputs |
| :--- | :--- | :--- |
| **`netark_query`** | O(1) codebook lookup & 1-hop AST/DAG neighbor resolution | `query`, `project_id` *(optional)* |
| **`netark_record`** | Schema-validated memory authoring (`preflight` dry-run or atomic `write`) | `intent`, `title`, `body`, `mode` (`preflight` \| `write`), `domain_code` *(required on custom `@T`)*, `topic`, `affected_paths`, `parent_blueprint` |
| **`netark_guard`** | Policy health check, full-repo DAG oracle, handover audit, or Hook contract | `action` (`status` \| `oracle` \| `handover` \| `setup`) |

---

## How NetArk Compares to the Ecosystem

| Approach | External DB / Runtime | Pre-Write AST & Secret Hooks | Spec ↔ Code Drift & Stub Gate | Prefix-Cache Safe Turn-1 Map |
| :--- | :---: | :---: | :---: | :---: |
| **NetArk (`netark-mcp`)** | **None (Python 3.10+ Stdlib)** | **Yes (`~62ms` deterministic)** | **Yes (`STUB-FIRST` + `oracle`)** | **Yes (`@D/@M/@C/@G`, 95.7% saved)** |
| Raw `CLAUDE.md` / `AGENTS.md` | None | No (advisory prompt only) | No | Degrades as docs grow |
| Vector / Graph Memory MCP (`Mem0`, `Zep`) | Vector DB / Graph DB / LLM API | No | No | Dynamic retrieval can churn context |
| LSP Symbol MCP (`Serena`) | Language Servers | No | Symbol lookup only | No governance lifecycle |

---

## Documentation & Links

- **[Live Interactive Playground](https://joinblue.github.io/NetArk/)** — Try the unmodified real Dashboard, PreToolUse Guardrail Arena, and local Code & Context Auditor directly in your browser (100% client-side WASM, zero install).
- **[Quickstart & Multi-Host Setup](docs/QUICKSTART.md)** — `uv` / `uvx` setup, `--target` modes, non-destructive merging, and uninstall.
- **[Universal Hook CLI Contract](docs/HOOK_CONTRACT.md)** — 5 lifecycle hooks, JSON stdin contract, and `agy` / `claude` / `pi` dialects.
- **[Security Guardrails & Remediation Reference](docs/SECURITY_GUARDRAILS.md)** — Immutable core rules, `enterprise-policy.json` schema, and guard code guide.
- **[Contributing](CONTRIBUTING.md)**, **[CLA](CLA.md)** & **[Security Policy](SECURITY.md)** — Solo-maintained contribution boundaries, CLA, and zero-dependency guidelines.
- *Looking for the early TypeScript Pi Coding Agent prototype?* See [NetArk-preview](https://github.com/joinblue/NetArk-preview).

---

## Community & Support

- **Questions, Ideas & Showcases**: [GitHub Discussions](https://github.com/joinblue/NetArk/discussions)
- **Bug Reports**: [GitHub Issues](https://github.com/joinblue/NetArk/issues)
- **Security Vulnerabilities**: [SECURITY.md](SECURITY.md) (Private Vulnerability Reporting)
- **Architecture Consulting & Custom Integration**: `joinblue42+netark@gmail.com`

---

Licensed under the [Apache License 2.0](LICENSE).
