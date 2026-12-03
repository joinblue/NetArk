"use strict";

(() => {
  const ISSUE_BASE_URL = "https://github.com/joinblue/NetArk/issues/new";
  const REDACTION_COMMENT = "<!-- 請勿貼上真實金鑰或公司機密，請貼上脫敏後的最小重現範例 -->";

  const REPORT_LABELS = {
    en: "Report Unexpected Verdict",
    "zh-TW": "回報誤判 / 與預期不符",
  };

  function sanitizeMetaToken(raw, maxLen) {
    const cleaned = String(raw == null ? "" : raw).replace(/[\r\n\t]+/g, " ").trim();
    return cleaned.length > maxLen ? `${cleaned.slice(0, maxLen)}…` : cleaned;
  }

  function buildIssueUrl(opts) {
    const o = opts && typeof opts === "object" ? opts : {};
    const sourceTab = sanitizeMetaToken(o.sourceTab || "Playground", 80);
    const tabShort = sourceTab.split(":")[0] || "Playground";
    const version = sanitizeMetaToken(o.version || "unknown", 32);
    const commit = sanitizeMetaToken(o.commit || "unknown", 16);
    const targetLabel = sanitizeMetaToken(o.targetLabel || "unknown", 80);
    const decision = sanitizeMetaToken(o.decision || "UNKNOWN", 24).toUpperCase();
    const exitPart = o.exitCode !== undefined && o.exitCode !== null && o.exitCode !== "" ? ` | Exit Code: ${sanitizeMetaToken(o.exitCode, 8)}` : "";
    const codes = Array.isArray(o.summaryCodes)
      ? Array.from(new Set(o.summaryCodes.map((c) => sanitizeMetaToken(c, 64)).filter(Boolean))).join(", ")
      : sanitizeMetaToken(o.summaryCodes || "", 120);

    const title = `[Playground Verdict] ${tabShort}: ${decision}${codes ? ` (${codes})` : ""}`;
    const bodyLines = [
      "### Playground Verdict Report",
      `- **Source Tab**: ${sourceTab}`,
      `- **Playground Version**: v${version} (${commit})`,
      `- **Target (Tool / Filename)**: ${targetLabel}`,
      `- **Verdict Summary**: Decision=${decision}${exitPart} | Rules/Patterns=${codes || "None"}`,
      "",
      "### Minimal Redacted Repro",
      REDACTION_COMMENT,
      "",
      "```",
      "",
      "```",
      "",
      "### Expected Behavior",
      "",
    ];

    const url = new URL(ISSUE_BASE_URL);
    url.searchParams.set("title", title);
    url.searchParams.set("body", bodyLines.join("\n"));
    return url.toString();
  }

  function createReportFooter(lang, issueUrl) {
    const footer = document.createElement("div");
    footer.className = "report-footer";
    const link = document.createElement("a");
    link.className = "btn-ghost-report";
    link.href = issueUrl;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = REPORT_LABELS[lang === "zh-TW" ? "zh-TW" : "en"];
    footer.appendChild(link);
    return footer;
  }

  function formatVerdictFinding(lang, item, formatRuleCode) {
    if (typeof item === "string") return item;
    if (!item || typeof item !== "object") return "";
    const fmt = typeof formatRuleCode === "function" ? formatRuleCode : (c) => String(c || "");
    if (item.reason || item.message) {
      return `${fmt(item.code || item.pattern || item.type || "FINDING")}: ${item.reason || item.message}`;
    }
    const code = fmt(item.code || "SEC-PREWRITE-SECRET");
    const pat = String(item.pattern || item.type || "SECRET");
    const line = Number.isInteger(item.line) && item.line > 0 ? item.line : null;
    const layer = item.layer && item.layer !== "raw" ? String(item.layer) : "";
    if (lang === "zh-TW") {
      return `[${code} (${pat})] ${line ? `第 ${line} 行` : ""}偵測到明文機密${layer ? `（層級：${layer}）` : ""}`;
    }
    return `[${code} (${pat})] Secret detected${line ? ` at line ${line}` : ""}${layer ? ` (layer: ${layer})` : ""}`;
  }

  function formatAuditDlpFinding(lang, item) {
    const s = item && typeof item === "object" ? item : {};
    const code = String(s.code || "SEC-PREWRITE-SECRET");
    const pat = String(s.pattern || s.type || "SECRET");
    const line = Number.isInteger(s.line) && s.line > 0 ? s.line : null;
    const docPart = s.rule_doc ? ` (RuleDoc: ${s.rule_doc})` : "";
    if (lang === "zh-TW") {
      return `[DLP | ${code} (${pat})] ${line ? `第 ${line} 行偵測到明文機密` : "偵測到明文機密"}${docPart}`;
    }
    return `[DLP | ${code} (${pat})] Secret detected${line ? ` at line ${line}` : ""}${docPart}`;
  }

  function appendReportFooter(container, lang, opts) {
    container.appendChild(createReportFooter(lang, buildIssueUrl(opts)));
  }

  window.NetArkReportHelpers = {
    buildIssueUrl,
    createReportFooter,
    appendReportFooter,
    formatVerdictFinding,
    formatAuditDlpFinding,
  };
})();
