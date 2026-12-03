"use strict";

(() => {
  const PYODIDE_INDEX_URL = "https://cdn.jsdelivr.net/pyodide/v0.26.4/full/";
  const DOM_IDS = [
    "langToggleEn", "langToggleZh", "runtimeStatusBadge", "runtimeStatusText", "engineVersionBadge", "btnLoadDefault", "localFolderInput", "btnLocalFolder", "githubRepoForm", "githubRepoInput",
    "btnLoadGithub", "workspaceStatus", "workspaceErrorBanner", "workspaceErrorText", "btnDismissError", "zeroMemoryBanner", "dashboardLoadingOverlay", "loadingOverlayText", "dashboardFrame",
    "arenaScenarioTitle", "arenaScenarioDesc", "arenaToolSelect", "arenaTargetLabel", "arenaTargetInput", "arenaLineRangeRow", "arenaStartLine", "arenaEndLine", "arenaContentRow", "arenaContentInput",
    "arenaPayload", "btnRunInspect", "verdictDecision", "verdictExitCode", "verdictCode", "verdictReason", "verdictRuleDoc", "verdictAlt", "verdictFindings", "verdictReportSlot",
    "btnAuditorGotoRepo", "auditDropZone", "auditFileInput", "btnAuditUpload", "auditErrorBanner", "auditErrorText", "btnDismissAuditError", "auditFilename", "auditCode", "btnRunAudit", "auditOutput",
    "metricsWorkspaceTag", "packagingIsolatedBadge", "metricsKpiGrid", "provenanceTableBody", "coverageTableBody",
  ];
  const state = {
    lang: "en", ready: false, busyWorkspace: false, runtimeMode: "loading", runtimeKey: "statusBooting",
    activeLabel: "NetArk", activeNotice: "", lastStats: null, bundleMeta: null, pyodide: null, pyFns: null,
    activePresetKey: "sec-cred", lastVerdict: null, lastVerdictTool: "", lastAuditResult: null, lastMetrics: null,
  };
  const dom = {};
  const loaders = () => window.NetArkWorkspaceLoaders;
  const i18n = () => window.NetArkI18n;
  const rep = () => window.NetArkReportHelpers;
  const repoInfo = () => (state.bundleMeta && state.bundleMeta.repo) || {};
  const t = (key, params) => i18n().formatCopy(state.lang, key, params);
  const escapeHtml = (raw) => String(raw == null ? "" : raw).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch] || ch));
  const clearElement = (node) => { while (node.firstChild) node.removeChild(node.firstChild); };
  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  };
  const setBannerError = (banner, textEl, msg) => { textEl.textContent = msg ? String(msg) : ""; banner.hidden = !msg; };
  const setRuntimeStatus = (mode, key) => {
    state.runtimeMode = mode;
    state.runtimeKey = key;
    dom.runtimeStatusBadge.className = `status-pill status-${mode}`;
    dom.runtimeStatusText.textContent = t(key);
  };
  const formatActiveStatus = (codeCount, memCount) => {
    const base = t("activeStatusFmt", { label: state.activeLabel, code: Number(codeCount || 0), mem: Number(memCount || 0) });
    return state.activeNotice ? `${base} · ${state.activeNotice}` : base;
  };

  function setWorkspaceBusy(busy, statusMessage) {
    const disabled = !state.ready || busy;
    state.busyWorkspace = busy;
    dom.btnLoadDefault.disabled = dom.btnLoadGithub.disabled = dom.localFolderInput.disabled = disabled;
    dom.btnLocalFolder.classList.toggle("is-disabled", disabled);
    dom.btnLocalFolder.setAttribute("aria-disabled", String(disabled));
    dom.btnLocalFolder.tabIndex = disabled ? -1 : 0;
    if (statusMessage) dom.workspaceStatus.textContent = statusMessage;
  }

  function handleOverviewLoaded(overviewData) {
    dom.dashboardLoadingOverlay.hidden = true;
    const stats = overviewData && typeof overviewData === "object" ? overviewData.stats : null;
    if (!stats) return;
    state.lastStats = { codeCount: stats.code_files_count, memCount: stats.total_memory_nodes };
    dom.zeroMemoryBanner.hidden = Number(stats.total_memory_nodes) !== 0;
    dom.workspaceStatus.textContent = formatActiveStatus(stats.code_files_count, stats.total_memory_nodes);
  }

  function switchTab(targetTab) {
    dom.tabButtons.forEach((b) => { const a = b.dataset.playgroundTab === targetTab; b.classList.toggle("active", a); b.setAttribute("aria-selected", String(a)); });
    dom.panels.forEach((p) => { const a = p.dataset.panel === targetTab; p.classList.toggle("active", a); p.hidden = !a; });
    if (targetTab === "metrics" && state.ready) refreshStaticMetrics();
  }

  function updateScenarioBox() {
    const preset = state.activePresetKey ? i18n().ARENA_PRESETS[state.activePresetKey] : null;
    dom.arenaScenarioTitle.textContent = preset ? (preset.title[state.lang] || preset.title.en) : t("customScenarioTitle");
    dom.arenaScenarioDesc.textContent = preset ? (preset.desc[state.lang] || preset.desc.en) : t("customScenarioDesc");
  }

  function updateArenaFormVisibility(tool) {
    const isCmd = tool === "run_command";
    dom.arenaLineRangeRow.hidden = tool !== "read_file";
    dom.arenaContentRow.hidden = tool !== "write_file";
    dom.arenaTargetLabel.textContent = t(isCmd ? "arenaCmdLabel" : "arenaPathLabel");
    dom.arenaTargetInput.placeholder = t(isCmd ? "arenaCmdPlaceholder" : "arenaPathPlaceholder");
  }

  function populateArenaForm(payloadObj) {
    const v = i18n().extractFormFromPayload(payloadObj);
    dom.arenaToolSelect.value = v.tool;
    updateArenaFormVisibility(v.tool);
    dom.arenaTargetInput.value = v.target;
    dom.arenaStartLine.value = v.startLine;
    dom.arenaEndLine.value = v.endLine;
    dom.arenaContentInput.value = v.content;
  }

  function syncArenaFormToJson() {
    const payload = i18n().buildPayloadFromForm({
      tool: dom.arenaToolSelect.value, target: dom.arenaTargetInput.value,
      startLine: dom.arenaStartLine.value, endLine: dom.arenaEndLine.value, content: dom.arenaContentInput.value,
    });
    dom.arenaPayload.value = JSON.stringify(payload, null, 2);
  }

  function markCustomArenaScenario() {
    state.activePresetKey = null;
    dom.presetButtons.forEach((btn) => btn.classList.remove("active"));
    updateScenarioBox();
  }

  function renderVerdict(verdict, toolName) {
    state.lastVerdict = verdict;
    if (toolName !== undefined) state.lastVerdictTool = toolName;
    const fmt = i18n().formatRuleCode;
    const decision = String(verdict.decision || "BLOCK").toUpperCase();
    const isAllow = decision === "ALLOW";
    dom.verdictDecision.textContent = decision;
    dom.verdictDecision.className = `decision-badge ${isAllow ? "decision-allow" : "decision-block"}`;
    dom.verdictExitCode.textContent = String(verdict.exit_code ?? (isAllow ? 0 : 2));
    dom.verdictCode.textContent = fmt(verdict.code || (isAllow ? "PASS" : "BLOCKED"));
    dom.verdictReason.textContent = String(verdict.reason || "");
    dom.verdictRuleDoc.textContent = verdict.rule_doc ? String(verdict.rule_doc) : "—";
    dom.verdictAlt.textContent = verdict.suggested_alternative ? String(verdict.suggested_alternative) : "—";
    clearElement(dom.verdictFindings);
    const findings = Array.isArray(verdict.findings) ? verdict.findings : [];
    if (!findings.length) dom.verdictFindings.appendChild(el("p", "empty-muted", t(isAllow ? "verdictZeroViolations" : "verdictNoSubFindings")));
    else for (const item of findings) dom.verdictFindings.appendChild(el("div", "finding-item", rep().formatVerdictFinding(state.lang, item, fmt)));
    clearElement(dom.verdictReportSlot);
    const r = repoInfo();
    rep().appendReportFooter(dom.verdictReportSlot, state.lang, {
      sourceTab: "Tab 2: PreToolUse Guardrail Arena", version: r.version || verdict.engine_version || "unknown", commit: r.git_commit || "unknown",
      targetLabel: state.lastVerdictTool || "unknown", decision, exitCode: verdict.exit_code ?? (isAllow ? 0 : 2),
      summaryCodes: [verdict.code, ...findings.map((f) => f && (f.pattern || f.type || f.code))].filter(Boolean),
    });
    dom.verdictReportSlot.hidden = false;
  }

  function runArenaInspect() {
    if (!state.ready || !state.pyFns) return;
    const rawText = dom.arenaPayload.value.trim();
    if (!rawText) return renderVerdict({ decision: "BLOCK", exit_code: 2, code: "BRIDGE-INPUT-ERROR", reason: t("verdictEmptyJson"), suggested_alternative: t("verdictEmptyJsonAlt") }, "invalid_payload");
    let parsed;
    try { parsed = JSON.parse(rawText); } catch (parseErr) { return renderVerdict({ decision: "BLOCK", exit_code: 2, code: "BRIDGE-INPUT-ERROR", reason: t("verdictMalformedJson", { msg: parseErr.message }), suggested_alternative: t("verdictMalformedJsonAlt") }, "invalid_payload"); }
    const toolName = (parsed && typeof parsed === "object" && (parsed.tool_name || parsed.tool || parsed.name || (parsed.toolCall && parsed.toolCall.name))) || "unknown";
    renderVerdict(JSON.parse(state.pyFns.inspectTool(rawText)), String(toolName));
  }

  function selectPreset(presetKey, autoInspect) {
    const preset = i18n().ARENA_PRESETS[presetKey];
    if (!preset) return;
    state.activePresetKey = presetKey;
    dom.presetButtons.forEach((btn) => btn.classList.toggle("active", btn.dataset.preset === presetKey));
    updateScenarioBox();
    populateArenaForm(preset.payload);
    dom.arenaPayload.value = JSON.stringify(preset.payload, null, 2);
    if (autoInspect && state.ready) runArenaInspect();
  }

  function renderAuditOutput(result) {
    state.lastAuditResult = result;
    const fmt = i18n().formatRuleCode;
    clearElement(dom.auditOutput);
    const decision = String(result.decision || "").toUpperCase();
    if (decision === "EMPTY") return dom.auditOutput.appendChild(el("p", "empty-muted audit-empty-notice", t("auditEmptyMsg")));
    const isAllow = decision === "ALLOW";
    const summaryRow = el("div", "audit-summary-row");
    summaryRow.append(
      el("span", `decision-badge ${isAllow ? "decision-allow" : "decision-block"}`, result.decision),
      el("span", "meta-pill", t("auditPillFile", { name: result.filename })),
      el("span", "meta-pill", t("auditPillLines", { eff: result.effective_lines, tot: result.total_lines })),
      el("span", "meta-pill", t("auditPillTokens", { tok: result.estimated_tokens }))
    );
    if (Number(result.heading_count) > 0) summaryRow.appendChild(el("span", "meta-pill", t("auditPillHeadings", { cnt: result.heading_count })));
    dom.auditOutput.appendChild(summaryRow);
    const astList = Array.isArray(result.ast_violations) ? result.ast_violations : [];
    const secList = Array.isArray(result.secret_findings) ? result.secret_findings : [];
    const wrap = el("div", "findings-list");
    if (!astList.length && !secList.length) wrap.appendChild(el("p", "empty-muted", t(result.ast_checked === false ? "auditPassNoAstMsg" : "auditPassMsg")));
    else {
      for (const v of astList) wrap.appendChild(el("div", "finding-item", `[AST | ${fmt(v.code || "HYG")}] ${v.reason || ""}${v.rule_doc ? ` (RuleDoc: ${v.rule_doc})` : ""}`));
      for (const s of secList) wrap.appendChild(el("div", "finding-item", rep().formatAuditDlpFinding(state.lang, s)));
    }
    dom.auditOutput.appendChild(wrap);
    const r = repoInfo();
    rep().appendReportFooter(dom.auditOutput, state.lang, {
      sourceTab: "Tab 3: Code & Context Auditor", version: r.version || result.engine_version || "unknown", commit: r.git_commit || "unknown",
      targetLabel: result.filename || "snippet.py", decision,
      summaryCodes: [...astList.map((v) => v.code), ...secList.map((s) => s.pattern || s.type || s.code)].filter(Boolean),
    });
  }

  const runLiveAudit = () => {
    if (!state.ready || !state.pyFns) return;
    const raw = dom.auditCode.value || "", fname = dom.auditFilename.value.trim() || "snippet.py";
    renderAuditOutput(raw.trim() ? JSON.parse(state.pyFns.auditText(raw, fname)) : { decision: "EMPTY", filename: fname });
  };

  function selectAuditSample(sampleKey, autoRun = true) {
    const sample = i18n().AUDIT_SAMPLES[sampleKey];
    if (!sample) return;
    setBannerError(dom.auditErrorBanner, dom.auditErrorText, "");
    dom.auditSampleButtons.forEach((btn) => btn.classList.toggle("active", btn.dataset.auditSample === sampleKey));
    dom.auditFilename.value = sample.filename;
    dom.auditCode.value = sample.code;
    if (autoRun && state.ready) runLiveAudit();
  }

  async function handleAuditFileUpload(file) {
    if (!file) return;
    const outcome = await i18n().validateAndDecodeAuditFile(state.lang, file);
    if (!outcome.ok) return setBannerError(dom.auditErrorBanner, dom.auditErrorText, outcome.error);
    setBannerError(dom.auditErrorBanner, dom.auditErrorText, "");
    dom.auditSampleButtons.forEach((btn) => btn.classList.remove("active"));
    dom.auditFilename.value = outcome.baseName;
    dom.auditCode.value = outcome.text;
    if (state.ready) runLiveAudit();
  }

  function renderTableRows(tbody, rows) {
    clearElement(tbody);
    for (const [label, value, isHash] of rows) {
      const tr = document.createElement("tr");
      const raw = String(value || "");
      const td = el("td", null, isHash && raw.length > 20 ? null : (raw || "—"));
      if (isHash && raw.length > 20) {
        const chip = el("code", "hash-chip", `${raw.slice(0, 16)}…`);
        chip.title = raw;
        td.title = raw;
        td.appendChild(chip);
      }
      tr.append(el("th", null, label), td);
      tbody.appendChild(tr);
    }
  }

  function renderStaticMetrics(m) {
    state.lastMetrics = m;
    const vm = i18n().buildMetricsViewModel(state.lang, m, state.activeLabel, state.bundleMeta);
    dom.metricsWorkspaceTag.textContent = vm.wsTag;
    dom.packagingIsolatedBadge.textContent = vm.badgeText;
    clearElement(dom.metricsKpiGrid);
    for (const [label, value, sub] of vm.kpis) {
      const card = el("div", "kpi-card");
      card.append(el("div", "kpi-label", label), el("div", "kpi-value", value), el("div", "kpi-sub", sub));
      dom.metricsKpiGrid.appendChild(card);
    }
    renderTableRows(dom.provenanceTableBody, vm.provenanceRows);
    renderTableRows(dom.coverageTableBody, vm.coverageRows);
  }
  const refreshStaticMetrics = () => { if (state.ready && state.pyFns) renderStaticMetrics(JSON.parse(state.pyFns.getMetrics())); };

  function applyLanguage(lang, persist) {
    state.lang = lang === "zh-TW" ? "zh-TW" : "en";
    document.documentElement.lang = state.lang === "zh-TW" ? "zh-Hant" : "en";
    document.title = t("pageTitle");
    if (persist) { try { window.localStorage.setItem(i18n().LANG_STORAGE_KEY, state.lang); } catch (_) { /* ignore */ } }
    [dom.langToggleEn, dom.langToggleZh].forEach((b) => { const a = b.dataset.lang === state.lang; b.classList.toggle("active", a); b.setAttribute("aria-pressed", String(a)); });
    document.querySelectorAll("[data-i18n]").forEach((node) => { node.textContent = t(node.dataset.i18n); });
    document.querySelectorAll("[data-i18n-placeholder]").forEach((node) => { node.placeholder = t(node.dataset.i18nPlaceholder); });
    dom.presetButtons.forEach((b) => { const p = i18n().ARENA_PRESETS[b.dataset.preset]; if (p) b.textContent = p.label[state.lang] || p.label.en; });
    dom.auditSampleButtons.forEach((b) => { const s = i18n().AUDIT_SAMPLES[b.dataset.auditSample]; if (s) b.textContent = s.label[state.lang] || s.label.en; });
    dom.runtimeStatusText.textContent = t(state.runtimeKey);
    updateScenarioBox();
    updateArenaFormVisibility(dom.arenaToolSelect.value);
    if (state.lastStats) dom.workspaceStatus.textContent = formatActiveStatus(state.lastStats.codeCount, state.lastStats.memCount);
    if (state.lastVerdict) renderVerdict(state.lastVerdict);
    if (state.lastAuditResult) renderAuditOutput(state.lastAuditResult);
    if (state.lastMetrics) renderStaticMetrics(state.lastMetrics);
  }

  async function runWorkspaceAction(busyMessage, actionFn) {
    if (!state.ready || state.busyWorkspace) return setBannerError(dom.workspaceErrorBanner, dom.workspaceErrorText, t("wsNotReady"));
    setBannerError(dom.workspaceErrorBanner, dom.workspaceErrorText, "");
    const previousStatusText = dom.workspaceStatus.textContent;
    let succeeded = false;
    setWorkspaceBusy(true, busyMessage);
    try {
      const outcome = await actionFn();
      if (!outcome || !outcome.ok) { if (outcome && outcome.error) setBannerError(dom.workspaceErrorBanner, dom.workspaceErrorText, outcome.error); } else {
        Object.assign(state, { activeLabel: outcome.label, activeNotice: outcome.notice || "" });
        succeeded = true;
        refreshStaticMetrics();
        dom.dashboardFrame.src = `./dashboard/index.html?ws=${encodeURIComponent(outcome.projectTag)}&t=${Date.now()}`;
      }
    } catch (err) {
      setBannerError(dom.workspaceErrorBanner, dom.workspaceErrorText, err && err.message ? err.message : String(err));
    } finally {
      if (!succeeded) dom.workspaceStatus.textContent = previousStatusText;
      setWorkspaceBusy(false);
    }
  }

  async function bootstrapPlayground() {
    try {
      setRuntimeStatus("loading", "statusFetching");
      const [bundleResp, bridgeResp] = await Promise.all([
        fetch("./runtime_bundle.json", { cache: "no-store" }),
        fetch("./wasm_bridge.py", { cache: "no-store" }),
      ]);
      if (!bundleResp.ok || !bridgeResp.ok) throw new Error(`Asset fetch failed (${bundleResp.status}/${bridgeResp.status}).`);
      const [bundleText, bridgePy] = await Promise.all([bundleResp.text(), bridgeResp.text()]);
      state.bundleMeta = JSON.parse(bundleText);
      if (typeof window.loadPyodide !== "function") throw new Error("Browser Python runtime loader failed to initialize.");
      dom.loadingOverlayText.textContent = t("loadingTitleStart");
      setRuntimeStatus("loading", "statusStarting");
      state.pyodide = await window.loadPyodide({ indexURL: PYODIDE_INDEX_URL });
      dom.loadingOverlayText.textContent = t("loadingTitleMount");
      await state.pyodide.runPythonAsync(bridgePy);
      const pyGet = (name) => state.pyodide.globals.get(name);
      state.pyFns = {
        bootstrap: pyGet("bootstrap_from_bundle"), dispatch: pyGet("dispatch_dashboard_api"), loadCustom: pyGet("load_custom_workspace"),
        resetDefault: pyGet("reset_default_workspace"), inspectTool: pyGet("inspect_tool_call"), auditText: pyGet("audit_code_or_context"), getMetrics: pyGet("get_static_metrics"),
      };
      const bootRes = JSON.parse(state.pyFns.bootstrap(bundleText));
      if (!bootRes.ok) throw new Error(bootRes.error || "Engine bootstrap failed.");
      window.__NETARK_PLAYGROUND_API__ = {
        request: (method, pathname, search) => state.pyFns.dispatch(String(method || "GET"), String(pathname || ""), String(search || "")),
        onOverviewLoaded: (data) => handleOverviewLoaded(data),
      };
      Object.assign(state, { ready: true, activeLabel: bootRes.active_project || "NetArk", activeNotice: "", lastStats: { codeCount: bootRes.code_files_count, memCount: bootRes.memory_nodes_count } });
      dom.engineVersionBadge.textContent = `v${bootRes.engine_version}`;
      setRuntimeStatus("ready", "statusReady");
      [dom.btnRunInspect, dom.btnRunAudit].forEach((b) => { b.disabled = false; });
      setWorkspaceBusy(false);
      dom.zeroMemoryBanner.hidden = Number(bootRes.memory_nodes_count) !== 0;
      dom.workspaceStatus.textContent = formatActiveStatus(bootRes.code_files_count, bootRes.memory_nodes_count);
      refreshStaticMetrics();
      selectPreset("sec-cred", false);
      dom.dashboardFrame.addEventListener("load", () => { dom.dashboardLoadingOverlay.hidden = true; });
      dom.dashboardFrame.src = "./dashboard/index.html";
    } catch (err) {
      const msg = err && err.message ? err.message : String(err);
      setRuntimeStatus("error", "statusError");
      dom.loadingOverlayText.textContent = `Bootstrap failed: ${msg}`;
      setBannerError(dom.workspaceErrorBanner, dom.workspaceErrorText, msg);
    }
  }

  function bindAllEvents() {
    dom.langToggleEn.addEventListener("click", () => applyLanguage("en", true));
    dom.langToggleZh.addEventListener("click", () => applyLanguage("zh-TW", true));
    dom.tabButtons.forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.playgroundTab)));
    dom.btnDismissError.addEventListener("click", () => setBannerError(dom.workspaceErrorBanner, dom.workspaceErrorText, ""));
    dom.btnDismissAuditError.addEventListener("click", () => setBannerError(dom.auditErrorBanner, dom.auditErrorText, ""));
    dom.btnLoadDefault.addEventListener("click", () => runWorkspaceAction(t("wsResetting"), async () => {
      const res = JSON.parse(state.pyFns.resetDefault());
      return res.ok ? { ok: true, projectTag: res.active_project || "NetArk", label: "NetArk", notice: "" } : { ok: false, error: res.error || "Failed to reset default workspace." };
    }));
    dom.localFolderInput.addEventListener("change", (e) => {
      const list = Array.from(e.target.files || []);
      e.target.value = "";
      if (list.length) runWorkspaceAction(t("wsScanningLocal"), () => loaders().mountLocalFolderWorkspace(list, state.pyFns.loadCustom));
    });
    dom.btnLocalFolder.addEventListener("keydown", (e) => { if (!dom.localFolderInput.disabled && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); dom.localFolderInput.click(); } });
    dom.githubRepoForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const validated = loaders().validateGithubSlug(dom.githubRepoInput.value);
      if (!validated) return setBannerError(dom.workspaceErrorBanner, dom.workspaceErrorText, t("wsInvalidSlug"));
      runWorkspaceAction(t("wsFetchingGithub", { slug: validated.slug }), () => loaders().mountGithubRepoWorkspace(validated, state.pyFns.loadCustom, (msg) => { dom.workspaceStatus.textContent = msg; }));
    });
    dom.presetButtons.forEach((btn) => btn.addEventListener("click", () => selectPreset(btn.dataset.preset, true)));
    dom.arenaToolSelect.addEventListener("change", () => { updateArenaFormVisibility(dom.arenaToolSelect.value); markCustomArenaScenario(); syncArenaFormToJson(); });
    [dom.arenaTargetInput, dom.arenaStartLine, dom.arenaEndLine, dom.arenaContentInput].forEach((inp) => inp.addEventListener("input", () => { markCustomArenaScenario(); syncArenaFormToJson(); }));
    dom.arenaPayload.addEventListener("input", () => {
      markCustomArenaScenario();
      try { const parsed = JSON.parse(dom.arenaPayload.value); if (parsed && typeof parsed === "object" && i18n().FORM_TOOLS.has(parsed.tool_name)) populateArenaForm(parsed); } catch (_) { /* keep malformed JSON */ }
    });
    dom.btnRunInspect.addEventListener("click", runArenaInspect);
    dom.btnAuditorGotoRepo.addEventListener("click", () => { switchTab("dashboard"); dom.githubRepoInput.focus(); });
    dom.auditSampleButtons.forEach((btn) => btn.addEventListener("click", () => selectAuditSample(btn.dataset.auditSample)));
    dom.btnRunAudit.addEventListener("click", runLiveAudit);
    dom.auditFileInput.addEventListener("change", (e) => { const f = e.target.files && e.target.files[0]; e.target.value = ""; handleAuditFileUpload(f); });
    dom.btnAuditUpload.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); dom.auditFileInput.click(); } });
    [dom.auditDropZone, dom.auditCode].forEach((zone) => {
      ["dragenter", "dragover"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); dom.auditDropZone.classList.add("is-dragover"); }));
      ["dragleave", "drop"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); dom.auditDropZone.classList.remove("is-dragover"); }));
      zone.addEventListener("drop", (e) => { const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]; handleAuditFileUpload(f); });
    });
  }

  function init() {
    DOM_IDS.forEach((id) => { dom[id] = document.getElementById(id); });
    Object.assign(dom, {
      tabButtons: Array.from(document.querySelectorAll("[data-playground-tab]")),
      panels: Array.from(document.querySelectorAll("[data-panel]")),
      presetButtons: Array.from(document.querySelectorAll("[data-preset]")),
      auditSampleButtons: Array.from(document.querySelectorAll("[data-audit-sample]")),
    });
    setWorkspaceBusy(false);
    bindAllEvents();
    selectPreset("sec-cred", false);
    selectAuditSample("combo", false);
    applyLanguage(i18n().detectInitialLang(), false);
    bootstrapPlayground();
  }
  window.__NETARK_PLAYGROUND_HELPERS__ = {
    escapeHtml,
    isSupportedWorkspacePath: (...args) => loaders().isSupportedWorkspacePath(...args),
    validateGithubSlug: (...args) => loaders().validateGithubSlug(...args),
    sanitizeProjectName: (...args) => loaders().sanitizeProjectName(...args),
  };
  document.addEventListener("DOMContentLoaded", init);
})();
