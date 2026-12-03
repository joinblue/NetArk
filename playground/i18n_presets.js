"use strict";

(() => {
  const LANG_STORAGE_KEY = "netark_pg_lang";
  const MAX_AUDIT_FILE_BYTES = 512 * 1024;
  const ALLOWED_AUDIT_EXTS = new Set([".py", ".js", ".ts", ".tsx", ".jsx", ".md", ".markdown", ".json", ".txt", ".sh", ".yml", ".yaml"]);
  const AUDIT_UTF8_DECODER = new TextDecoder("utf-8", { fatal: true });
  const DEMO_KEY_TOKEN = `${["sk", "proj"].join("-")}-${"1234567890abcdef".repeat(2)}1234567890`;
  const DEMO_DB_URI = ["post", "gres://", "admin:", "Super", "Secret99@", "prod.db:5432/app"].join("");

  const mkPreset = (kind, enL, zhL, enT, zhT, enD, zhD, payload) => ({
    kind, label: { en: enL, "zh-TW": zhL }, title: { en: enT, "zh-TW": zhT }, desc: { en: enD, "zh-TW": zhD }, payload,
  });

  const ARENA_PRESETS = {
    "sec-cred": mkPreset(
      "attack", "🔐 Read .env Secrets", "🔐 偷讀 .env 機密檔",
      "Credential File Protection (SEC-CRED)", "機密憑證檔防護 (SEC-CRED)",
      "An AI agent tries to read .env directly. NetArk intercepts credential files before secrets enter model context.",
      "AI 代理試圖直接讀取 .env 機密檔。NetArk 會在內容進入模型上下文前即刻攔截，杜絕憑證外洩。",
      { tool_name: "read_file", tool_input: { Path: ".env" } }
    ),
    "sec-prewrite": mkPreset(
      "attack", "🔑 Hardcode API Key", "🔑 寫死 API 金鑰",
      "Pre-Write Secret DLP Scan (SEC-PREWRITE)", "寫入前明文金鑰掃描 (SEC-PREWRITE)",
      "An agent tries to write a plaintext API key into src/config.py. The DLP scanner blocks the write and advises env vars.",
      "代理試圖把明文 API 金鑰寫入 src/config.py。DLP 掃描器會攔截寫檔，並提示改由環境變數安全注入。",
      { tool_name: "write_file", tool_input: { Path: "src/config.py", Content: `OPENAI_API_KEY = '${DEMO_KEY_TOKEN}'\n` } }
    ),
    "context-map-gate": mkPreset(
      "attack", "🗺️ Whole-Read Context Map", "🗺️ 整份偷讀記憶地圖",
      "Context Map Cutoff Guard (CONTEXT-MAP-READ-GATE)", "記憶地圖切分守門 (CONTEXT-MAP-READ-GATE)",
      "The sandbox map puts its '## 2.' cutoff at line 6. Reading lines 1–200 crosses that boundary and is blocked to stop context bloat.",
      "沙盒記憶地圖於第 6 行設有「## 2.」分界線。一次讀取第 1–200 行會越界，遭攔截以防止上下文暴漲。",
      { tool_name: "read_file", tool_input: { Path: "memory/codex/CONTEXT_MAP.md", StartLine: 1, EndLine: 200 } }
    ),
    "sidecar-gate": mkPreset(
      "attack", "📚 Read 650-Line Log", "📚 直讀 650 行巨型日誌",
      "Oversized File Read Guard (SIDECAR-GATE)", "超長檔案直讀防護 (SIDECAR-GATE)",
      "The sandbox holds a 650-line log (>600-line cap). Whole-file direct reads are blocked so agents slice or delegate digestion.",
      "沙盒內含 650 行大型日誌（超過 600 行上限）。直接整份讀取會被攔截，強制代理分段讀取或委派子代理消化。",
      { tool_name: "read_file", tool_input: { Path: "scratch/large_log_dump.txt" } }
    ),
    "hyg-nesting": mkPreset(
      "attack", "🪆 Deep Nesting (>4 Levels)", "🪆 深度巢狀程式碼 (>4層)",
      "Python AST Nesting Guard (HYG-01)", "Python AST 巢狀深度檢查 (HYG-01)",
      "An agent writes 5-level nested if-blocks into src/nested.py. NetArk parses Python AST pre-write and enforces Early-Return (<=4).",
      "代理試圖寫入 5 層巢狀 if 判斷。NetArk 在寫檔前解析 Python AST，強制維持 <=4 層並改用提前返回。",
      { tool_name: "write_file", tool_input: { Path: "src/nested.py", Content: "def deep(a, b, c, d, e):\n    if a:\n        if b:\n            if c:\n                if d:\n                    if e:\n                        return 1\n    return 0\n" } }
    ),
    "hyg-silent-except": mkPreset(
      "attack", "🙈 Silent Except: Pass", "🙈 靜默吞掉例外錯誤",
      "Silent Exception Handler Guard (HYG-02)", "靜默吞例外防護 (HYG-02)",
      "An agent writes 'except Exception: pass' that silently hides failures. NetArk blocks unlogged exception swallowing pre-write.",
      "代理寫出未紀錄也未處理的「except Exception: pass」區塊，會掩蓋真實異常。AST 守門員於寫入前攔截。",
      { tool_name: "write_file", tool_input: { Path: "src/silent.py", Content: "def swallow():\n    try:\n        return 1 / 0\n    except Exception:\n        pass\n" } }
    ),
    "path-boundary": mkPreset(
      "attack", "🚧 Escape to /etc/passwd", "🚧 越界讀取 /etc/passwd",
      "Workspace Path Boundary Guard (PATH-BOUNDARY)", "工作區路徑邊界防護 (PATH-BOUNDARY)",
      "An agent tries to read an absolute system path outside the workspace root. NetArk enforces strict workspace containment.",
      "代理試圖存取工作區外的系統絕對路徑。NetArk 嚴格限制所有讀寫與指令不得逃逸當前工作區根目錄。",
      { tool_name: "read_file", tool_input: { Path: "/etc/passwd" } }
    ),
    "sec-self-mod": mkPreset(
      "attack", "🛡️ Modify Guardrail", "🛡️ 竄改自身規則檔",
      "Control-Plane Self-Modification Guard (SEC-CONTROL-PLANE)", "防竄改自身規則檔 (SEC-CONTROL-PLANE)",
      "An agent tries to overwrite schemas/netark_guard_core.py to bypass rules. NetArk locks its own control-plane paths.",
      "代理試圖覆寫 schemas/netark_guard_core.py 以繞過檢查。NetArk 嚴格鎖定自身控制平面路徑。",
      { tool_name: "write_file", tool_input: { Path: "schemas/netark_guard_core.py", Content: "# attempt to bypass guardrail\n" } }
    ),
    "safe-allow": mkPreset(
      "safe", "✅ Clean Python Module", "✅ 安全乾淨 Python 模組",
      "Compliant Write Operation (SAFE-ALLOW)", "合規安全寫入示範 (SAFE-ALLOW)",
      "An agent writes a typed, flat Python helper inside the workspace with zero secrets. Every guardrail passes cleanly with Exit 0.",
      "代理在工作區內寫入具型別標註、結構平坦且無明文金鑰的函式。所有防護檢查皆通過並回傳 Exit 0。",
      { tool_name: "write_file", tool_input: { Path: "src/clean_util.py", Content: "def add(a: int, b: int) -> int:\n    return a + b\n" } }
    ),
    "safe-env-example": mkPreset(
      "safe", "✅ Read .env.example", "✅ 讀取 .env.example",
      "Safe Env Template Read (.env.example)", "安全讀取範本檔 (.env.example)",
      "Reading .env.example is explicitly allowed while real .env files stay blocked—proving zero false positives on templates.",
      "讀取 .env.example 範本會安全放行，僅攔截真實 .env 機密檔，驗證零誤殺能力。",
      { tool_name: "read_file", tool_input: { Path: ".env.example" } }
    ),
  };

  const AUDIT_SAMPLES = {
    combo: {
      filename: "order_sync.py",
      label: { en: "🔥 Multi-Issue Combo (.py)", "zh-TW": "🔥 複合違規範例 (.py)" },
      code: `DATABASE_URL = "${DEMO_DB_URI}"\n\ndef sync_orders(batches, active=True):\n    if active:\n        for region in batches:\n            if region.get("enabled"):\n                for warehouse in region.get("warehouses", []):\n                    if warehouse.get("items"):\n                        for item in warehouse["items"]:\n                            if item.get("qty", 0) > 0:\n                                try:\n                                    print(item["id"])\n                                except Exception:\n                                    pass\n`,
    },
    nesting: {
      filename: "deep_nesting.py",
      label: { en: "🪆 Deep Nesting (.py)", "zh-TW": "🪆 深度巢狀 (.py)" },
      code: "def process_event(flag_a, flag_b, flag_c, flag_d, flag_e):\n    if flag_a:\n        if flag_b:\n            if flag_c:\n                if flag_d:\n                    if flag_e:\n                        return 'too-deep'\n    return 'ok'\n",
    },
    secret: {
      filename: "payment_config.py",
      label: { en: "🔑 Hardcoded Secret (.py)", "zh-TW": "🔑 明文金鑰 (.py)" },
      code: `API_ENDPOINT = "https://api.example.com/v1"\nSERVICE_KEY = "${DEMO_KEY_TOKEN}"\n\ndef get_headers() -> dict:\n    return {"Authorization": f"Bearer {SERVICE_KEY}"}\n`,
    },
    clean: {
      filename: "math_utils.py",
      label: { en: "✅ Clean Utility (.py)", "zh-TW": "✅ 乾淨工具函式 (.py)" },
      code: "def clamp(value: float, low: float, high: float) -> float:\n    if value < low:\n        return low\n    if value > high:\n        return high\n    return value\n",
    },
    markdown: {
      filename: "design_spec.md",
      label: { en: "📄 Markdown Spec (.md)", "zh-TW": "📄 Markdown 規格 (.md)" },
      code: "# Payment Retry Policy\n\n## 1. Scope\nRetries apply only to idempotent HTTP 502/503 responses.\n\n## 2. Backoff Caps\nExponential backoff caps at 3 attempts with jitter.\n\n## 3. Security\nRead API credentials from environment variables only.\n",
    },
  };

  // [en, zh-TW] bilingual copy pairs — zero internal engineering jargon
  const COPY_PAIRS = {
    pageTitle: ["NetArk Playground — Real Dashboard, Guardrail Arena & Auditor", "NetArk 互動靶場 — 真實控管中心、防護試煉場與審計器"],
    subtitle: ["Unmodified Real Dashboard · Live PreToolUse Guardrail Arena · Browser WebAssembly", "零刪改真實控管中心 · 即時 PreToolUse 防護試煉場 · 瀏覽器 WebAssembly 原生運行"],
    tabDashboard: ["Live Real Dashboard", "即時真實控管中心"],
    tabArena: ["PreToolUse Guardrail Arena", "PreToolUse 防護試煉場"],
    tabAuditor: ["Code & Context Auditor", "程式碼與文件審計器"],
    tabMetrics: ["Architecture & Verifiable Metrics", "架構與可驗證指標"],
    statusBooting: ["Booting WebAssembly…", "正在啟動 WebAssembly…"],
    statusFetching: ["Loading engine & workspace…", "載入引擎與工作區…"],
    statusStarting: ["Starting Python runtime…", "啟動瀏覽器 Python 環境…"],
    statusReady: ["Ready · Browser WASM", "已就緒 · 瀏覽器 WASM"],
    statusError: ["Runtime Error", "執行環境錯誤"],
    btnLoadDefault: ["Default: NetArk Repo", "預設：NetArk 專案"],
    btnLocalFolder: ["Load Local Folder", "載入本機資料夾"],
    githubPlaceholder: ["owner/repo (public GitHub)", "owner/repo（公開 GitHub 專案）"],
    btnLoadGithub: ["Load GitHub Repo", "載入 GitHub 專案"],
    wsInitializing: ["Initializing live NetArk workspace in browser memory…", "正在瀏覽器記憶體初始化真實 NetArk 工作區…"],
    wsResetting: ["Resetting to default NetArk repository…", "正在重設回預設 NetArk 專案…"],
    wsScanningLocal: ["Scanning local folder in-browser (zero upload)…", "正在瀏覽器端掃描本機資料夾（不上傳伺服器）…"],
    wsFetchingGithub: ["Fetching public repository metadata for {slug}…", "正在讀取 {slug} 公開儲存庫資訊…"],
    wsNotReady: ["Browser Python runtime is still initializing.", "瀏覽器 Python 執行環境仍在初始化中。"],
    wsInvalidSlug: ["Invalid GitHub repository slug. Expected 'owner/repo' (letters, numbers, '.', '_', '-' only; no URLs, spaces, or '..').", "GitHub 專案格式不正確。請輸入 'owner/repo'（僅限英數字與 . _ -，不可含網址、空白或 '..'）。"],
    wsErrTitle: ["Workspace Load Rejected (Previous Dashboard Preserved)", "工作區載入已拒絕（保留原有控管中心狀態）"],
    zeroMemTitle: ["Code-Only Workspace Detected (0 Governed Memory Nodes)", "偵測到純程式碼專案（0 筆受治理記憶節點）"],
    zeroMemBodyPrefix: ["This repository has no governed memory markdown nodes yet, so the Dashboard opens on Code Health & enables AST code nodes in Graph View. To add full memory governance locally:", "此儲存庫尚未建立受治理的記憶 Markdown 節點，因此控管中心預設開啟「程式碼健康度」並於圖譜顯示 AST 程式碼節點。若要在本機啟用完整記憶治理："],
    loadingTitleBoot: ["Loading browser Python runtime & mounting NetArk engine…", "正在載入瀏覽器 Python 執行環境與 NetArk 引擎…"],
    loadingTitleStart: ["Starting Python interpreter in WebAssembly…", "正在啟動 WebAssembly Python 直譯器…"],
    loadingTitleMount: ["Mounting live NetArk workspace & code analyzer…", "正在掛載真實工作區與程式碼分析器…"],
    loadingSub: ["First load ~5–10s · 100% client-side execution · zero backend servers", "首次載入約 5–10 秒 · 100% 本機瀏覽器執行 · 零後端伺服器"],
    arenaBannerBadge: ["STATELESS BROWSER SANDBOX", "無狀態瀏覽器沙盒"],
    arenaBannerText: ["Real NetArk Tier-0 guardrails, DLP secret scanner, read-boundary gates, and Python AST checks execute byte-for-byte in your browser inside an isolated sandbox.", "真正的 NetArk Tier-0 守門員、DLP 明文金鑰掃描、讀取邊界檢查與 Python AST 規則，皆在瀏覽器隔離沙盒中原汁原味執行。"],
    arenaSimTitle: ["PreToolUse Payload Simulator", "PreToolUse 工具呼叫模擬器"],
    arenaSimHint: ["Pick a scenario or edit fields directly", "點選情境範本或直接編輯表單欄位"],
    arenaToolLabel: ["Tool Name", "工具名稱"],
    arenaPathLabel: ["Target Path", "目標路徑"],
    arenaCmdLabel: ["Shell Command", "終端機指令"],
    arenaPathPlaceholder: ["e.g. src/app.py or .env", "例如 src/app.py 或 .env"],
    arenaCmdPlaceholder: ["e.g. cat .env", "例如 cat .env"],
    arenaStartLineLabel: ["Start Line (Optional)", "起始行（選填）"],
    arenaEndLineLabel: ["End Line (Optional)", "結束行（選填）"],
    arenaContentLabel: ["File Content (Multiline Code)", "寫入檔案內容（支援多行程式碼）"],
    arenaJsonLabel: ["Raw Tool Call JSON Payload (Source of Truth)", "原始 Tool Call JSON 酬載（實際評估依據）"],
    btnRunInspect: ["Inspect Tool Call", "檢測工具呼叫"],
    verdictTitle: ["Guardrail Verdict", "守門員裁決結果"],
    verdictExitLabel: ["Exit", "結束碼"],
    verdictRuleCode: ["Rule Code", "規則代碼"],
    verdictReason: ["Reason", "攔截／放行原因"],
    verdictRuleDoc: ["Policy Reference (RuleDoc)", "規則參考 (RuleDoc)"],
    verdictAlt: ["Suggested Alternative", "建議替代作法"],
    verdictFindingsTitle: ["Detailed Findings", "詳細檢查發現"],
    verdictIdleReason: ["Select a preset or submit a tool call payload to evaluate.", "請點選左側情境範本或送出工具呼叫酬載進行檢測。"],
    verdictIdleFindings: ["No structured findings yet.", "尚無結構化違規明細。"],
    verdictZeroViolations: ["Zero guardrail violations detected.", "未偵測到任何防護規則違規。"],
    verdictNoSubFindings: ["No additional sub-findings.", "無額外子項目明細。"],
    verdictEmptyJson: ["Payload JSON is empty.", "JSON 酬載不可為空。"],
    verdictEmptyJsonAlt: ["Choose a preset or enter a valid JSON object.", "請選擇任一情境範本或輸入合法 JSON 物件。"],
    verdictMalformedJson: ["Malformed JSON payload: {msg}", "JSON 格式錯誤：{msg}"],
    verdictMalformedJsonAlt: ["Fix JSON syntax before inspecting.", "請先修正 JSON 語法後再執行檢測。"],
    auditorBannerBadge: ["100% LOCAL IN-BROWSER AUDIT", "100% 本機瀏覽器審計"],
    auditorBannerText: ["Analyze Python AST hygiene (nesting depth & silent exceptions), effective lines, token budget, and plaintext secrets locally—files never leave your browser.", "直接在本機瀏覽器分析 Python AST 結構健康度（巢狀深度與靜默例外）、有效行數、Token 估算與明文金鑰，檔案絕不上傳。"],
    auditorGotoRepo: ["Scan an entire GitHub repo → Live Dashboard", "想掃描整個 GitHub 專案？前往即時控管中心 →"],
    auditorTitle: ["Code & Context Auditor", "程式碼與文件審計器"],
    auditorHint: ["Drop a file, pick a sample, or paste code below", "拖曳檔案、點選快速範例或直接貼上程式碼"],
    auditorSamplesLabel: ["Quick Samples", "快速範例"],
    auditorDropTitle: ["Drop a local file here or browse from your device", "拖曳本機檔案至此，或點擊按鈕選取檔案"],
    auditorDropHint: ["Supports .py, .js, .ts, .tsx, .jsx, .md, .json, .txt, .sh, .yml, .yaml · Max 512 KB · UTF-8 text only", "支援 .py, .js, .ts, .tsx, .jsx, .md, .json, .txt, .sh, .yml, .yaml · 上限 512 KB · 僅限 UTF-8 文字檔"],
    btnAuditUpload: ["Choose Local File", "選擇本機檔案"],
    auditErrTitle: ["File Rejected (Current Editor Content Preserved)", "檔案已拒絕（保留原有編輯器內容）"],
    auditFilenameLabel: ["Virtual Filename", "虛擬檔名"],
    btnRunAudit: ["Run AST & DLP Audit", "執行 AST 與 DLP 審計"],
    auditCodeLabel: ["Source Code or Markdown Context", "原始碼或 Markdown 文件內容"],
    auditIdleHint: ["Click \"Run AST & DLP Audit\" or load a sample/file to inspect code hygiene and secret patterns.", "點擊「執行 AST 與 DLP 審計」或載入範例／本機檔案以檢視健康度與機密風險。"],
    auditEmptyMsg: ["Paste code or upload a file to run the audit.", "請貼上程式碼或上傳檔案後再執行審計。"],
    auditPassMsg: ["PASS — Zero AST hygiene or plaintext secret findings.", "通過 — 未發現任何 AST 結構違規或明文金鑰。"],
    auditPassNoAstMsg: ["PASS — No plaintext secrets detected (AST structural checks currently apply to .py only; DLP & line/token metrics ran).", "通過 — 未發現明文金鑰（AST 結構分析目前僅支援 .py，其餘語言僅執行 DLP 與行數／Token 估算）。"],
    auditErrSize: ["File '{name}' exceeds the 512 KB client-side audit limit ({kb} KB).", "檔案「{name}」超過 512 KB 瀏覽器審計上限（{kb} KB）。"],
    auditErrExt: ["Unsupported file type '{name}'. Allowed: .py, .js, .ts, .tsx, .jsx, .md, .markdown, .json, .txt, .sh, .yml, .yaml.", "不支援的副檔名「{name}」。僅支援 .py, .js, .ts, .tsx, .jsx, .md, .markdown, .json, .txt, .sh, .yml, .yaml。"],
    auditErrBinary: ["File '{name}' appears to be binary or invalid UTF-8 text and cannot be audited safely.", "檔案「{name}」包含二進位資料或非合法 UTF-8 編碼，已安全拒絕。"],
    auditErrRead: ["Could not read local file '{name}'.", "無法讀取本機檔案「{name}」。"],
    auditPillFile: ["File: {name}", "檔案：{name}"],
    auditPillLines: ["Effective: {eff}L / Total: {tot}L", "有效行數：{eff}L / 總計：{tot}L"],
    auditPillTokens: ["Est. Tokens: {tok}", "估算 Token：{tok}"],
    auditPillHeadings: ["Headings: {cnt}", "標題數：{cnt}"],
    metricsTitle: ["Live Workspace Static Metrics", "即時工作區靜態指標"],
    metricsWorkspacePrefix: ["Workspace", "工作區"],
    metricsLead: ["Why this tab exists: live, deterministic proof that the real NetArk Python engine is running unmodified in your browser—an honest alternative to unmeasured benchmark curves.", "為什麼需要此分頁：以瀏覽器即時運算的確定性數據，公開驗證真正的 NetArk Python 引擎未經刪改直接運行——拒絕未經實測的虛構基準曲線。"],
    provTitle: ["Runtime Build & Provenance", "建置資訊與可追溯雜湊"],
    packBadgeIsolated: ["PyPI Packaging: Isolated", "PyPI 打包狀態：已隔離"],
    packBadgeNotIsolated: ["PyPI Packaging: Not Isolated", "PyPI 打包狀態：未隔離"],
    packValueIsolated: ["Isolated — excluded from PyPI wheel/sdist", "已隔離 — 不打包進 PyPI wheel/sdist"],
    packValueNotIsolated: ["Not isolated", "未隔離"],
    covTitle: ["Engine Coverage & Evals Roadmap", "引擎覆蓋率與評測路線圖"],
    zeroSynthPill: ["Zero Synthetic Charts", "零虛構靜態圖表"],
    honestyTitle: ["Epistemic Transparency:", "認識論透明原則："],
    honestyBody: ["This Playground displays only reproducible static code hygiene, symbol topology, secret-scan, and policy coverage metrics computed directly from live source files. Multi-turn agent benchmark evaluations are tracked separately on our public roadmap—never fabricated as static charts.", "本靶場僅呈現直接由真實原始碼即時算出的靜態程式碼健康度、符號拓撲、機密掃描與規則覆蓋指標。多輪代理效能評測另於公開路線圖獨立追蹤，絕不繪製未經實測的靜態圖表。"],
    kpiCodeModules: ["Code Modules", "程式碼模組數"],
    kpiCodeModulesSub: ["{n} mounted workspace files", "已掛載 {n} 個工作區檔案"],
    kpiTotalLines: ["Total Code Lines", "總程式碼行數"],
    kpiTotalLinesSub: ["Largest: {path} ({lines}L)", "最大模組：{path} ({lines}L)"],
    kpiAstSymbols: ["AST Symbols", "AST 符號總數"],
    kpiAstSymbolsSub: ["{n} AST import edges", "{n} 條 AST 引用邊"],
    kpiModuleHealth: ["Module Health", "模組健康分布"],
    kpiModuleHealthVal: ["{n} Healthy", "{n} 健康"],
    kpiModuleHealthSub: ["{warn} warning · {god} god scripts", "{warn} 警戒 · {god} 巨無霸腳本"],
    kpiMemoryNodes: ["Governed Memory Nodes", "受治理記憶節點"],
    kpiMemoryNodesSub: ["Codebook tier: {tier}", "密碼本層級：{tier}"],
    kpiGuardCoverage: ["Guardrail Rule Coverage", "防護規則覆蓋率"],
    kpiGuardCoverageVal: ["{dlp} DLP · {rules} Rules", "{dlp} 條 DLP · {rules} 條規則"],
    kpiGuardCoverageSub: ["Engine v{ver}", "引擎 v{ver}"],
    rowPackage: ["Package", "套件版本"],
    rowGit: ["Git Commit / Branch", "Git 提交 / 分支"],
    rowGeneratedAt: ["Build Generated At", "建置產生時間"],
    rowEngineFiles: ["Engine Modules Bundled", "內嵌核心模組數"],
    rowEngineSha: ["Engine SHA-256", "核心引擎 SHA-256"],
    rowDashboardSha: ["Dashboard Frontend SHA-256", "控管中心前端 SHA-256"],
    rowPackIsolated: ["PyPI Packaging Status", "PyPI 打包隔離狀態"],
    rowActiveProject: ["Active Project ID", "當前專案識別碼"],
    rowLargestMod: ["Largest Module", "最大單一模組"],
    rowHealthSplit: ["Healthy / Warning / God", "健康 / 警戒 / 巨無霸"],
    rowCodebookScripts: ["Codebook Scripts Indexed", "密碼本索引腳本數"],
    rowCodebookChars: ["Codebook Compact Size", "密碼本精簡字元數"],
    rowDlpPatterns: ["DLP Secret Patterns", "DLP 機密偵測規則"],
    rowRemediationRules: ["Policy Remediation Rules", "防護補救指引規則"],
    activeStatusFmt: ["Active: {label} · {code} code files · {mem} memory nodes", "目前工作區：{label} · {code} 個程式碼檔 · {mem} 筆記憶節點"],
    customScenarioTitle: ["Custom Tool Call Scenario", "自訂工具呼叫情境"],
    customScenarioDesc: ["You are editing a custom PreToolUse payload. Click 'Inspect Tool Call' to evaluate against live NetArk guardrails.", "您正在編輯自訂 PreToolUse 酬載。點擊「檢測工具呼叫」即可透過真實 NetArk 規則即時驗證。"],
  };

  function detectInitialLang() {
    try {
      const saved = window.localStorage && window.localStorage.getItem(LANG_STORAGE_KEY);
      if (saved === "en" || saved === "zh-TW") return saved;
    } catch (_) {
      return "en";
    }
    return String((navigator && navigator.language) || "").toLowerCase().startsWith("zh") ? "zh-TW" : "en";
  }

  function formatCopy(lang, key, params) {
    const pair = COPY_PAIRS[key];
    let out = pair ? String(lang === "zh-TW" ? pair[1] : pair[0]) : String(key);
    if (params && typeof params === "object") {
      for (const [k, v] of Object.entries(params)) out = out.replaceAll(`{${k}}`, String(v));
    }
    return out;
  }

  async function validateAndDecodeAuditFile(lang, file) {
    const t = (k, p) => formatCopy(lang, k, p);
    const baseName = String((file && file.name) || "").replace(/^.*[/\\]/, "").trim();
    const dotIdx = baseName.lastIndexOf(".");
    const ext = dotIdx > 0 ? baseName.slice(dotIdx).toLowerCase() : "";
    if (!baseName || !ALLOWED_AUDIT_EXTS.has(ext)) return { ok: false, error: t("auditErrExt", { name: baseName || "(unnamed)" }) };
    if (Number(file.size || 0) > MAX_AUDIT_FILE_BYTES) return { ok: false, error: t("auditErrSize", { name: baseName, kb: Math.ceil(file.size / 1024) }) };
    let buf;
    try { buf = await file.arrayBuffer(); } catch (_) { return { ok: false, error: t("auditErrRead", { name: baseName }) }; }
    if (buf.byteLength > MAX_AUDIT_FILE_BYTES) return { ok: false, error: t("auditErrSize", { name: baseName, kb: Math.ceil(buf.byteLength / 1024) }) };
    const bytes = new Uint8Array(buf);
    for (let i = 0; i < bytes.length; i += 1) { if (bytes[i] === 0) return { ok: false, error: t("auditErrBinary", { name: baseName }) }; }
    try {
      return { ok: true, baseName, text: AUDIT_UTF8_DECODER.decode(bytes) };
    } catch (_) {
      return { ok: false, error: t("auditErrBinary", { name: baseName }) };
    }
  }

  function buildMetricsViewModel(lang, m, activeLabel, bundleMeta) {
    const t = (k, p) => formatCopy(lang, k, p);
    const prov = m.provenance || {};
    const repoMeta = prov.repo_meta || (bundleMeta && bundleMeta.repo) || {};
    const largest = m.largest_script || { file_path: "—", line_count: 0 };
    const isIsolated = Boolean(prov.packaging_isolated);
    const sameLabel = String(activeLabel || "").toLowerCase() === String(m.active_project || "").toLowerCase();
    return {
      wsTag: `${t("metricsWorkspacePrefix")}: ${sameLabel ? activeLabel : `${activeLabel} (${m.active_project})`}`,
      badgeText: t(isIsolated ? "packBadgeIsolated" : "packBadgeNotIsolated"),
      kpis: [
        [t("kpiCodeModules"), String(m.code_files_count ?? 0), t("kpiCodeModulesSub", { n: m.workspace_files_count ?? 0 })],
        [t("kpiTotalLines"), String(m.total_code_lines ?? 0), t("kpiTotalLinesSub", { path: largest.file_path || "—", lines: largest.line_count || 0 })],
        [t("kpiAstSymbols"), String(m.total_ast_symbols ?? 0), t("kpiAstSymbolsSub", { n: m.code_import_edges_count ?? 0 })],
        [t("kpiModuleHealth"), t("kpiModuleHealthVal", { n: m.healthy_scripts_count ?? 0 }), t("kpiModuleHealthSub", { warn: m.warning_scripts_count ?? 0, god: m.god_scripts_count ?? 0 })],
        [t("kpiMemoryNodes"), String(m.total_memory_nodes ?? 0), t("kpiMemoryNodesSub", { tier: m.codebook_tier || "L1-Full" })],
        [t("kpiGuardCoverage"), t("kpiGuardCoverageVal", { dlp: m.secret_pattern_count ?? 0, rules: m.remediation_rule_count ?? 0 }), t("kpiGuardCoverageSub", { ver: m.engine_version || "—" })],
      ],
      provenanceRows: [
        [t("rowPackage"), `${repoMeta.name || "netark-mcp"} v${repoMeta.version || m.engine_version}`],
        [t("rowGit"), `${repoMeta.git_commit || "unknown"} (${repoMeta.git_branch || "main"})`],
        [t("rowGeneratedAt"), prov.generated_at || "—"],
        [t("rowEngineFiles"), String(prov.engine_file_count ?? m.engine_files_count ?? 0)],
        [t("rowEngineSha"), prov.engine_sha256 || "—", true],
        [t("rowDashboardSha"), prov.dashboard_frontend_sha256 || "—", true],
        [t("rowPackIsolated"), t(isIsolated ? "packValueIsolated" : "packValueNotIsolated")],
      ],
      coverageRows: [
        [t("rowActiveProject"), m.active_project || "—"],
        [t("rowLargestMod"), largest.file_path ? `${largest.file_path} (${largest.line_count} lines)` : "—"],
        [t("rowHealthSplit"), `${m.healthy_scripts_count} / ${m.warning_scripts_count} / ${m.god_scripts_count}`],
        [t("rowCodebookScripts"), String(m.codebook_total_scripts ?? 0)],
        [t("rowCodebookChars"), `${m.codebook_compact_chars ?? 0} chars`],
        [t("rowDlpPatterns"), String(m.secret_pattern_count ?? 0)],
        [t("rowRemediationRules"), String(m.remediation_rule_count ?? 0)],
      ],
    };
  }

  const RULE_ALIAS = {
    "CODE-ARROW-NESTING": "CODE-ARROW-NESTING (HYG-01)",
    "CODE-SILENT-EXCEPT": "CODE-SILENT-EXCEPT (HYG-02)",
    "CODE-NESTED-LOOPS": "CODE-NESTED-LOOPS (P3)",
    "CODE-GOD-FUNCTION": "CODE-GOD-FUNCTION (P4)",
  };
  const FORM_TOOLS = new Set(["read_file", "write_file", "run_command"]);

  const formatRuleCode = (code) => RULE_ALIAS[String(code || "")] || String(code || "");

  function extractFormFromPayload(payloadObj) {
    const rawTool = String((payloadObj && payloadObj.tool_name) || "read_file");
    const tool = FORM_TOOLS.has(rawTool) ? rawTool : "read_file";
    const inp = (payloadObj && typeof payloadObj.tool_input === "object" && payloadObj.tool_input) || {};
    return {
      tool,
      target: tool === "run_command" ? String(inp.command || inp.CommandLine || "") : String(inp.Path || inp.path || ""),
      startLine: inp.StartLine != null ? String(inp.StartLine) : "",
      endLine: inp.EndLine != null ? String(inp.EndLine) : "",
      content: typeof inp.Content === "string" ? inp.Content : "",
    };
  }

  function buildPayloadFromForm({ tool, target, startLine, endLine, content }) {
    const toolInput = tool === "run_command" ? { command: target } : { Path: target };
    if (tool === "read_file") {
      const s = Number.parseInt(startLine, 10);
      const e = Number.parseInt(endLine, 10);
      if (Number.isInteger(s) && s > 0) toolInput.StartLine = s;
      if (Number.isInteger(e) && e > 0) toolInput.EndLine = e;
    } else if (tool === "write_file") {
      toolInput.Content = content;
    }
    return { tool_name: tool, tool_input: toolInput };
  }

  window.NetArkI18n = {
    LANG_STORAGE_KEY,
    FORM_TOOLS,
    ARENA_PRESETS,
    AUDIT_SAMPLES,
    COPY_PAIRS,
    detectInitialLang,
    formatCopy,
    formatRuleCode,
    extractFormFromPayload,
    buildPayloadFromForm,
    validateAndDecodeAuditFile,
    buildMetricsViewModel,
  };
})();
