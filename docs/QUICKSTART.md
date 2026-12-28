# NetArk (`netark-mcp`) Quickstart Guide

NetArk is packaged as a zero-dependency Python CLI & stdio MCP server (`requires-python >= 3.10`, `dependencies = []`). Target business repositories stay completely clean with **0 `.py` runtime files** copied into your codebase.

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

## 1. Install `netark-mcp`

### Option A: Install Globally via `uv` (Recommended for Hooks + MCP)
Installing via `uv tool install` places an isolated, native-speed shim on your `PATH`, ideal for frequent `PreToolUse` hook invocations (`~62ms`):

```bash
# From PyPI (recommended)
uv tool install netark-mcp

# Upgrade an existing install & confirm version (>= 3.2.2 required for --target pi)
uv tool upgrade netark-mcp    # or: uv tool install --force --refresh netark-mcp
netark-mcp --version

# Or directly from GitHub
# uv tool install git+https://github.com/joinblue/NetArk
```

### Option B: Ephemeral Execution via `uvx` (MCP-Only)
If you only want to run the 3-tool MCP server without permanent installation:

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

---

## 2. Initialize Your Project (`5 Integration Modes`)

Navigate to your target repository and choose the integration depth you need:

### Mode 1: Zero-Intrusion Memory & MCP Only (Default)
Creates/merges `.mcp.json`, policy config, and bootstraps the 5-node `memory/` starter core (`000_SOUL.md`, `100_ARCH_RULES.md`, `200_DECISIONS.md`, `LEDGER.md`, `HANDOVER.md`) without touching host-specific hook folders or root `AGENTS.md` / `CLAUDE.md`:

```bash
cd /path/to/your-project
netark-mcp init --cwd .
# Use --lang en for English starter memory templates (default: zh-TW)
netark-mcp init --lang en --cwd .
```

### Mode 2: Claude Code (MCP + Native Lifecycle Hooks)
Wires `.mcp.json`, `.claude/settings.json` (`SessionStart`, `PreToolUse`, `PostToolUse`, `Stop`), and `memory/`:

```bash
netark-mcp init --target claude --lang en --cwd .
# Pass --write-rules only if you also want a root CLAUDE.md template
netark-mcp init --target claude --lang en --write-rules --cwd .
```

### Mode 3: Google Antigravity (`agy` — MCP + Hooks)
Wires `.agents/hooks.json`, `.agents/plugins/netark/mcp_config.json`, `.agents/enterprise-policy.json`, and `memory/`:

```bash
netark-mcp init --target agy --lang en --cwd .
# Pass --write-rules only if you also want a root AGENTS.md template
```

### Mode 4: Pi Agent (`pi` — MCP + Thin Bridge `.ts` Extensions)
Wires `.pi/mcp.json`, `.pi/extensions/netark-guard.ts` (thin bridge forwarding lifecycle events to `netark-mcp hook`), hub/specialist `.ts` extensions, agents, skills, `.pi/enterprise-policy.json`, and `memory/` with 0 `.py` files:

```bash
netark-mcp init --target pi --lang en --cwd .
# If migrating an existing .netark/ Pi workspace, pass --brain-dir .netark:
# netark-mcp init --target pi --brain-dir .netark --lang en --cwd .
# Pass --write-rules only if you also want a root AGENTS.md template
```

### Mode 5: Custom MCP Hosts (Universal Hook Contract)
1. Wire `netark-mcp serve --cwd .` in your host's MCP configuration.
2. Have your coding agent call `netark_guard(action="setup")` (or read [HOOK_CONTRACT.md](HOOK_CONTRACT.md)) to receive the Universal Hook CLI Contract with the `agy`, `claude`, and `pi` stdin/stdout dialects.
3. For custom `.ts` extensions or shell wrappers, spawn `netark-mcp hook --hook-mode pi --cwd <root>` with tool JSON on `stdin` and block whenever exit code `!= 0`.

---

## 3. Non-Destructive Merge Guarantees & Clean Uninstall

- **Existing Memory Preserved**: `netark-mcp init` never overwrites existing Markdown nodes in `memory/`.
- **Existing Hooks & Env Preserved**: Host `.mcp.json`, `.claude/settings.json`, and `.agents/hooks.json` are merged non-destructively — your unrelated MCP servers, environment variables, and custom hooks stay intact.
- **Absolute Binary Locking**: `init` resolves and records the absolute path to `netark-mcp` so GUI IDEs do not fail with `ENOENT`.
- **Clean Uninstall**: Remove NetArk hooks and MCP wiring while preserving your `memory/` directory by default:

```bash
netark-mcp uninstall --target all --cwd .
# Add --purge-memory only if you explicitly want to delete memory/
```

---

## 4. Verify Installation (30-Second Smoke Test)

Verify the installed CLI version, supported `--target` options, the `PreToolUse` secret block, and the Codebook Map compiler:

```bash
# 0. Confirm installed version (>= 3.2.2 required for --target pi) & init targets
netark-mcp --version
netark-mcp init --help

# 1. Synthetic PreToolUse smoke test (does not touch disk)
echo '{"tool_name":"read_file","tool_input":{"path":".env"}}' | netark-mcp hook --hook-mode claude --cwd .
# Expected: exit code 2 + SEC-CRED block

# 2. Compile & print Turn-1 compressed @D/@M/@C/@G Codebook Map
netark-mcp hook --query "" --cwd .

# 3. Run headless schema + DAG + memory-health oracle (CI-ready)
netark-mcp oracle --cwd . --json
```

---

## 5. Customizing Project Domains (`memory/index/TAXONOMY.json`)

Each project owns its own `memory/index/TAXONOMY.json` (agents may edit it directly; `netark-mcp init --update` never overwrites it):
- Keep `000`, `100`, `200`, `900`, `910` as reserved system anchors; customize **`300–899`** for project domains.
- Supported fields inside `domains["<code>"]`:
  - `"label"` *(recommended, 4–24 chars)*: concise display name shown in Turn-1 `@T` (preferred over verbose `"title"`).
  - `"topics"` *(optional `string[]`)*: binds `context_index.topic` values to allowed domain code(s) (case/separator-insensitive; multiple domains may share a topic). Enforced by `[AS-07 Topic-Domain Mismatch]` on write and audited in `oracle`.
  - `"track_default"`: `"official"` (`blueprint`/`spec`/`audit`), `"wiki"` (`note`/`sop`/`wiki`/`glossary`), or `"both"` (recommended for unified domains; mismatches emit a non-blocking `[TaxonomyTrackCheck]` warning).
- Sequence numbers are allocated across all `memory/` directories (`specs/`, `wiki/`, `audits/`), preventing short-code collisions when a domain uses `"track_default": "both"`.

```json
{
  "domains": {
    "500": {
      "title": "Quant Strategy & Empirical Research",
      "label": "Quant",
      "track_default": "both",
      "topics": ["QuantBacktest", "QuantResearch"]
    },
    "700": {
      "title": "Infrastructure & Schema Ops",
      "label": "InfraOps",
      "track_default": "both",
      "topics": ["NasIngestOps"]
    }
  }
}
```
