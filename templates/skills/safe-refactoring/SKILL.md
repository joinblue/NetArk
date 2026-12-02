---
name: safe-refactoring
description: 安全架構重構與零退化標準作業程序 (Safe Refactoring & Zero-Regression SOP) — 結合 affected_paths 拓撲檢視、既有腳本三分支施工法、跨模型審查與獨立測試防護
---

# 🛠️ Safe Refactoring Skill (安全架構重構標準技能書)

當執行既有腳本修改、跨檔案重構、模組拆解或介面升級時，嚴格遵循以下五步零退化流程：

## 1. 拓撲影響面盤點與 4Q 邊界檢查 (Topology, Impact & 4Q Boundary Analysis `[FACT]`)
- 重構前先呼叫 `netark_query(query="<file_or_code>")` 與查閱 `memory/LEDGER.md`，確認目標檔案是否列於任何記憶節點之 `topology.affected_paths`（嚴禁整讀 `CONTEXT_INDEX.json`）。
- 若涉及受保護之核心規格 (`spec` / `rule` / `adr`)，先閱讀對應節點之 `falsifiable_criterion`，確保重構不違反既有架構不變量。
- **4-Question Boundary Check（4Q 邊界清單）**：動工前逐一確認目標模組之 **失敗回滾（rollback）**、**省略欄位繼承（omitted-field preservation）**、**跨規則數值疊加（cross-rule caps）** 與 **畸形輸入繞過（malformed bypass）** 行為。

## 2. 建立基準測試快照 (Baseline Verification)
- 執行修改或重構前，先以繁體中文說明目的並執行既有測試套件，確認變更前基準為 `PASSED (exitCode = 0)`。

## 3. 修改既有腳本三分支施工法 (3-Way Existing-Script Modification Strategy)
依變更性質擇一執行（若同時涉及多類，須拆分為獨立原子步驟，禁止混寫）：

### 分支 A｜在舊腳本裡「新增」函式（Stub-First 介面審核）
- **保留既有可運作程式碼不動**，僅於檔案中新增目標函式之完整型別簽名、Docstring 與空殼主體（`raise NotImplementedError`）。
- 暫停並提交介面空殼供使用者審核參數型別與回傳契約，確認無誤後再實作內部邏輯並補齊測試。

### 分支 B｜修改舊函式的內部行為（簽名不變 ➔ Red-Test-First 施工圖）
- **免寫 Stub**：簽名未變時不拆成空殼，直接以**紅燈測試（Test-First）**作為施工圖。
- 先在對應測試檔寫出必然失敗的紅燈測試案例（明確餵入代表性輸入與 4Q 邊界輸入，並精確斷言預期輸出），執行確認紅燈失敗原因符合預期。
- **將測試案例的輸入與預期輸出交由使用者確認無誤後**，再修改舊函式內部實作，直到新舊測試全數轉綠。

### 分支 C｜修改舊函式的參數簽名（動到呼叫點 ➔ Signature-First 反掃呼叫點）
- **先只修改該函式的參數清單與型別宣告**（暫不混入其他行為重構）。
- 立刻執行型別檢查（如 `pyright` / LSP）或既有測試套件，讓工具一次性列出所有因簽名變更而報錯的呼叫點檔案與行號清單。
- 依清單逐一修正所有呼叫點與對應測試，再重跑型別檢查與全套測試確認歸零通過。

## 4. 分步原子化變更與跨模型找碴 (Atomic Edit & Cross-Model Challenge)
- 保持單次變更原子化，避免同時混雜功能變更、簽名變更與結構搬移。
- 對高風險架構變更，主動呼叫 `dispatch_specialist(specialist="challenger", ...)` 進行異體模型紅隊審查，排除邊界遺漏與死鏈風險。

## 5. 死鏈修復、索引重編與三段式通報 (Index Sync & 3-Part Report)
- 若涉及檔案搬移或記憶節點更新，執行 `python3 schemas/schema_validator.py --run-oracle && python3 scripts/auto_update_map.py`。
- 以 **【結論 / 邊界與異常 / 下一步行動】** 三段式結構輸出重構前後對照表與測試實證。
