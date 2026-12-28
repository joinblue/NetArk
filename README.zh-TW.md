# NetArk (`netark-mcp`)

**零外部依賴的確定性 AI 寫碼治理引擎與 Git 可攜式 Markdown 記憶 MCP。**

[![CI](https://github.com/joinblue/NetArk/actions/workflows/ci.yml/badge.svg)](https://github.com/joinblue/NetArk/actions/workflows/ci.yml)
[![Live Playground](https://img.shields.io/badge/Live%20Playground-Try%20in%20Browser%20(WASM)-10b981.svg)](https://joinblue.github.io/NetArk/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Dependencies: 0](https://img.shields.io/badge/dependencies-0%20(pure%20stdlib)-brightgreen.svg)](pyproject.toml)
[![MCP Tools: 3](https://img.shields.io/badge/MCP%20schema-3%20tools%20%3C600%20tokens-0ea5e9.svg)](docs/QUICKSTART.md)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-yellow.svg)](LICENSE)

[English](README.md) | **繁體中文** | [🚀 線上互動靶場 (Live Playground)](https://joinblue.github.io/NetArk/)

NetArk 為 AI 寫碼助手（Claude Code、Google Antigravity、Pi Agent 與自訂 MCP 宿主）提供**毫秒級寫前 AST／密鑰攔截護欄**與 **Git 原生可攜式記憶圖譜**，以純 Python 標準庫 CLI（`netark-mcp`）封裝交付，不在目標業務專案留下任何 `.py` 執行期腳本。

<p align="center">
  <img src="docs/assets/hero-architecture.png" width="100%" alt="NetArk 雙平面架構：生命週期 Hooks 與 3 工具精簡 MCP">
</p>

> [!WARNING]
> **⚠️ 給開發者與 AI 代理（AI Agents）的安裝防呆警示：請勿將本儲存庫 `git clone` 到您的業務專案目錄中！**
> - **NetArk (`netark-mcp`) 是全域 CLI 與 MCP 工具**，旨在讓您的業務專案保持 **0 個 `.py` 執行期腳本**。
> - **若您是 AI 代理（Claude Code / Google Antigravity / Cursor / Pi）**：請先透過 `curl -fsSL https://raw.githubusercontent.com/joinblue/NetArk/main/README.zh-TW.md` 讀取部署規範，並直接執行全域安裝與原位初始化：
>   ```bash
>   uv tool install netark-mcp
>   # 若由 < 3.2.2 升級（--target pi 必要）：uv tool upgrade netark-mcp && netark-mcp --version
>   netark-mcp init --target agy --cwd /path/to/your-project   # 或 --target claude / pi / memory
>   ```

---

## 核心工程實測指標

| 指標項目 | 實測數據 | 工程效益 |
| :--- | :--- | :--- |
| **MCP Schema 佔用** | **`3 工具 (< 600 Tokens)`** | 只暴露 `netark_query`、`netark_record`、`netark_guard`，極大化保留工作上下文。 |
| **外部依賴套件** | **`0 外部依賴`** | 100% Python 3.10+ 標準庫實作；不需向量資料庫、Docker 或 Node.js 執行環境。 |
| **寫前 Hook 延遲** | **`~62ms` (`PreToolUse`)** | 檔案寫入或命令執行前完成 AST 巢狀深度、靜默例外、憑證 DLP 與落點掃描。 |
| **Turn-1 上下文壓縮** | **`95.7%` Token 節省** | 開局自動將所有記憶節點、模組與 DAG 邊壓縮為凍結 `@D/@M/@C/@G` 代號圖譜（`5.2 KB`）。 |
| **子代理輕量啟動 (`v3.2.6+`)** | **`-90.5%` 地圖稅** | 子代理自動切換 Slim Boot（平均 `~481` tok），免重複注入全圖與交接快照。 |

---

## 30 秒快速上手（`uv` / `uvx`）

使用 `uv` 全域安裝即可同時啟用 **原生速度 Hooks + MCP**；若只需單純掛載 MCP 亦可直接以 `uvx` 啟動：

```bash
# 1. 從 PyPI 安裝 CLI（推薦：提供原生速度的 PreToolUse Hook 與 stdio MCP）
uv tool install netark-mcp
# 升級既有安裝並確認版本（支援 --target pi 需 >= 3.2.2）
uv tool upgrade netark-mcp    # 或：uv tool install --force --refresh netark-mcp
netark-mcp --version
# 或從 GitHub 最新主線安裝：
# uv tool install git+https://github.com/joinblue/NetArk

# 2. 初始化目標專案（預設 --target memory，不在專案留下任何 .py 檔）
cd /path/to/your-project
netark-mcp init --lang zh-TW --cwd .
```

<details>
<summary><b>選擇宿主整合模式（預設純記憶 / Claude Code / AGY / Pi Agent 與通用宿主）</b></summary>

- **預設模式 — 零宿主目錄侵入（`--target memory`）**：
  ```bash
  netark-mcp init --lang zh-TW --cwd .
  ```
  僅建立或非破壞性合併 `.mcp.json`、政策設定與 5 個初始 `memory/` 節點，不更動任何宿主專屬目錄或根目錄 `AGENTS.md`/`CLAUDE.md`。

- **Claude Code（`--target claude`）**：
  ```bash
  netark-mcp init --target claude --lang zh-TW --cwd .
  ```
  非破壞性合併 `.mcp.json`、`.claude/settings.json`（`SessionStart`、`PreToolUse`、`PostToolUse`、`Stop`）與初始 `memory/` 節點。

- **Google Antigravity / AGY（`--target agy`）**：
  ```bash
  netark-mcp init --target agy --lang zh-TW --cwd .
  ```
  自動接線 `.agents/hooks.json`、`.agents/plugins/netark/mcp_config.json`、`.agents/enterprise-policy.json` 與初始 `memory/` 節點。

- **Pi Agent（`--target pi`）**：
  ```bash
  netark-mcp init --target pi --lang zh-TW --cwd .
  ```
  自動接線 `.pi/mcp.json`、`.pi/extensions/`、`.pi/agents/`、`.pi/skills/`、`.pi/enterprise-policy.json` 與初始 `memory/` 節點（既有 `.netark/` 工作區可加 `--brain-dir .netark`）。

- **自訂 MCP 宿主（`uvx` ＋ 通用 Hook 契約）**：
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
  請 Agent 呼叫 `netark_guard(action="setup")`（或查閱 [docs/HOOK_CONTRACT.md](docs/HOOK_CONTRACT.md)）即可取得完整 `agy` / `claude` / `pi` stdin/stdout 橋接規範。

</details>

---

## 運作閉環（Hook 優先 ＋ 3 工具 MCP）

```mermaid
flowchart LR
    S["SessionStart Hook<br/>注入凍結 @D/@M/@C/@G 圖譜"] --> Q["1. 寫前查詢脈絡<br/>netark_query(query)"]
    Q --> P["2. PreToolUse Hook (~62ms)<br/>密鑰 DLP + AST P1-P4 + RIBC 門禁"]
    P -->|"DENY + [RuleDoc] 修正指引"| Q
    P -->|"ALLOW"| W["3. 結構化寫入與驗收<br/>netark_record / PostToolUse / netark_guard(oracle)"]
    W --> S
```

### 1. 確定性寫前護欄（`~62ms`）
在程式碼或記憶文件落盤前即時阻斷硬編碼金鑰（`SEC-PREWRITE-SECRET`）、`.env` / vault 讀取（`SEC-CRED`）、靜默 `except: pass`（`CODE-SILENT-EXCEPT`）、超過 4 層之巢狀控制流（`CODE-ARROW-NESTING`）、危險子殼層指令與殘缺子代理派工，並自動回傳 `[RuleDoc]` 與 `[SuggestedAlternative]` 讓 Agent 下一輪立即自癒修正。

<p align="center">
  <img src="docs/assets/demo-prewrite-guard.png" width="100%" alt="NetArk 寫前護欄實測終端展示：攔截硬編碼金鑰與 AST 反模式並回傳修復處方">
</p>

*（另提供[動態終端流程圖](docs/assets/demo-prewrite-guard.gif)，或使用 [`scripts/render_assets/`](scripts/render_assets/render_assets.py) / [`demo-prewrite-guard.tape`](scripts/render_assets/demo-prewrite-guard.tape) 本機重繪與錄製。）*

### 2. Turn-1 `@D/@M/@C/@G` 壓縮圖譜（省下 `95.7%` Token）與快取紀律
`SessionStart` 自動注入 `5.2 KB` 的凍結壓縮索引，在維持 Prompt Prefix Cache 穩定的同時免去盲目全文掃描；需要細節時再由 `netark_query` 以 O(1) 展開對應摘要、歷史稽核疤痕（`past_audits`）與 1-hop 程式碼 AST／文件依賴鄰居。

- **子代理 Slim Boot**：派發的子代理自動改用精簡衛生引導（地圖字元數大降 `90.5%`），不重複塞入完整地圖與 `HANDOVER.md`。
- **0-Token 水位燈號與選配式放冷剎車（Opt-In）**：長對話於 `100K+` 且 `HANDOVER.md` 尚未更新時提供零干擾單行提示；重度省額度用戶可顯式開啟 `NETARK_IDLE_BRAKE=1` 啟用放冷硬剎車（首攔＋120 秒二次放行，開啟後預設為閒置 ≥ `15m` **AND** 水位 ≥ `250K`，並支援 `NETARK_IDLE_TTL_SEC`／`NETARK_IDLE_MIN_TOKENS` 覆寫）。

<p align="center">
  <img src="docs/assets/demo-token-compression.png" width="100%" alt="NetArk Turn-1 Token 壓縮效果對比 (-95.7%)">
</p>

### 3. 五狀態交棒模型、自訂 `TAXONOMY.json` 與無頭 `oracle` CLI
強制規範從 `draft` ➔ `reviewing` ➔ `stub_ready` ➔ `verified` ➔ `archived` 演進，`STUB-FIRST-GATE`、`SPEC-AST-SYNC-GATE` 與 `netark_guard(action="oracle")`（`spec_drift_advisory` ＋ `memory_health_advisory`）確保先立規格再動碼、不與 AST 符號脫鉤，並防範「只生不結」與 `310/320` 雜物抽屜膨脹。

- **專案自管分類表（`memory/index/TAXONOMY.json`）**：保留 `000/100/200/900/910` 系統錨點，AI Agent 可直接編輯 `300–899` 業務域（`init --update` 絕不覆蓋）。每個號段支援短名 `"label"`（4–24 字元，優先顯示於開機 `@T`）、選填 `"topics": [...]`（綁定 `context_index.topic`，寫入違規硬擋 `[AS-07 Topic-Domain Mismatch]`、既有錯位由 `oracle` 點名）與 `"track_default": "official" | "wiki" | "both"`（跨軌觸發非阻斷 `[TaxonomyTrackCheck]`）。
- **無頭 CI 驗收**：於零 `.py` 專案或 GitHub Actions 直接執行 `netark-mcp oracle --cwd . --changed-only --json`，完成 Schema、DAG、重複 `node_id` 與記憶健康診斷。

<p align="center">
  <img src="docs/assets/demo-dashboard-preview.png" width="100%" alt="NetArk 因果拓撲與治理狀態儀表板預覽">
</p>

隨 `netark-mcp serve` 對話開啟自動於背景啟動 `http://127.0.0.1:8765`（同專案自動復用、跨專案自動遞補 `8766..8775`，設 `NETARK_DASHBOARD=0` 可關閉），亦可不開對話獨立啟動：

```bash
netark-mcp dashboard --cwd . --port 8765
```

> **免安裝立即試玩：** 前往 **[線上互動靶場 (Live Playground)](https://joinblue.github.io/NetArk/)**，直接在瀏覽器中體驗零刪改真實控管中心、PreToolUse 防護試煉場與本機腳本審計器（100% 瀏覽器端 Pyodide WASM 運行，支援繁中／EN 切換）。

---

## 3 大高內聚 MCP 工具

| 工具名稱 | 用途說明 | 關鍵參數 |
| :--- | :--- | :--- |
| **`netark_query`** | O(1) 查詢代號／節點摘要與 1-hop AST／DAG 鄰居 | `query`、`project_id` *（選填）* |
| **`netark_record`** | 寫入受管記憶文件（支援 `preflight` 預檢試算與原子 `write`） | `intent`、`title`、`body`、`mode`（`preflight` \| `write`）、`domain_code` *（自訂 `@T` 專案必填）*、`topic`、`affected_paths`、`parent_blueprint` |
| **`netark_guard`** | 檢查防護狀態、執行全庫無環 Oracle 驗收、交接審計或輸出 Hook 契約 | `action`（`status` \| `oracle` \| `handover` \| `setup`） |

---

## 與 2026 開源生態定位對比

| 方案類型 | 外部資料庫／依賴 | 寫前 AST 與密鑰攔截 | Spec ↔ Code 飄移與防跳步 | 前綴快取友善壓縮地圖 |
| :--- | :---: | :---: | :---: | :---: |
| **NetArk (`netark-mcp`)** | **無（Python 3.10+ 標準庫）** | **支援（`~62ms` 確定性阻斷）** | **支援（`STUB-FIRST` + `oracle`）** | **支援（`@D/@M/@C/@G`，省 95.7%）** |
| 純手寫 `CLAUDE.md` / `AGENTS.md` | 無 | 否（僅靠模型自覺遵守） | 否 | 隨專案長大快速膨脹 |
| 向量／圖譜記憶 MCP (`Mem0`, `Zep`) | 需向量庫 / 圖資料庫 / LLM API | 否 | 否 | 動態召回易破壞前綴快取 |
| 語意符號導航 MCP (`Serena`) | 需語言伺服器 (LSP) | 否 | 僅做符號引用查詢 | 無規格治理與交接生命週期 |

---

## 完整文件索引

- **[線上互動靶場 (Live Interactive Playground)](https://joinblue.github.io/NetArk/)** — 免安裝直接在瀏覽器體驗真實控管中心、PreToolUse 防護試煉場與本機程式碼／文件審計器（100% 瀏覽器端 WASM，支援繁中／EN）。
- **[快速入門與多宿主設定指南](docs/QUICKSTART.md)** — `uv` / `uvx` 安裝、`--target` 模式切換、非破壞性合併保證與卸載指令。
- **[通用 Hook CLI 契約](docs/HOOK_CONTRACT.md)** — 5 大生命週期事件、JSON stdin 欄位與 `agy` / `claude` / `pi` 三方言規範。
- **[安全護欄與阻斷碼處置手冊](docs/SECURITY_GUARDRAILS.md)** — 核心憲法不可關層 vs `enterprise-policy.json` 客製欄位與完整錯誤碼對照。
- **[貢獻指南](CONTRIBUTING.md)**、**[CLA](CLA.md)** 與 **[安全政策](SECURITY.md)** — 單人維護邊界、貢獻者授權協議與零外部依賴開發準則。
- *尋找早期 TypeScript 版 Pi Coding Agent 原型？* 請參考 [NetArk-preview](https://github.com/joinblue/NetArk-preview)。

---

## 社群與支援 (Community & Support)

- **技術交流、功能討論與案例分享**：[GitHub Discussions](https://github.com/joinblue/NetArk/discussions)
- **問題回報 (Bug Reports)**：[GitHub Issues](https://github.com/joinblue/NetArk/issues)
- **安全漏洞回報**：請依 [SECURITY.md](SECURITY.md) 走 GitHub 私密漏洞回報管道
- **多宿主架構交流與企業導入洽詢**：`joinblue42+netark@gmail.com`

---

依 [Apache License 2.0](LICENSE) 開源釋出。
