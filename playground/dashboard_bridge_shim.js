/* NetArk Playground v2 Dashboard Fetch Bridge Shim (vanilla ES6, <= 120 lines). */
(() => {
  if (typeof window === "undefined" || typeof window.fetch !== "function") return;
  if (window.__NETARK_DASHBOARD_SHIM_INSTALLED__) return;
  window.__NETARK_DASHBOARD_SHIM_INSTALLED__ = true;

  const nativeFetch = window.fetch.bind(window);
  const OVERVIEW_RE = /^\/api\/project\/([^/]+)\/(overview|rescan)\/?$/;
  let lastAutoProjectId = null;
  let autoSwitchedToCode = false;

  function makeJsonResponse(status, data) {
    const code = Number.isInteger(status) && status >= 100 && status <= 599 ? status : 500;
    return new Response(JSON.stringify(data ?? {}), {
      status: code,
      headers: { "Content-Type": "application/json; charset=utf-8" },
    });
  }

  function resolveBridgeApi() {
    try {
      const parentWin = window.parent;
      if (parentWin && parentWin.__NETARK_PLAYGROUND_API__) return parentWin.__NETARK_PLAYGROUND_API__;
    } catch (_) {
      return null;
    }
    return window.__NETARK_PLAYGROUND_API__ || null;
  }

  function applyZeroMemoryFirstLoadDefaults(projectId, data, isRescan) {
    const stats = data && typeof data === "object" ? data.stats : null;
    if (!stats) return;
    const memCount = Number(stats.total_memory_nodes);
    const isZeroMemoryCodeRepo = memCount === 0 && Number(stats.code_files_count) > 0;
    const key = String((data.project && data.project.id) || projectId || "");
    if (!isZeroMemoryCodeRepo) {
      const resetToMatrix = memCount > 0 && autoSwitchedToCode && !isRescan;
      if (!isRescan) lastAutoProjectId = key;
      if (resetToMatrix) {
        autoSwitchedToCode = false;
        window.setTimeout(() => {
          const matrixBtn = document.querySelector('.tab-btn[data-tab="matrix"]');
          if (matrixBtn && !matrixBtn.classList.contains("active")) matrixBtn.click();
        }, 0);
      }
      return;
    }
    if (isRescan && lastAutoProjectId === key) return;
    const isFirstLoadForProject = lastAutoProjectId !== key;
    lastAutoProjectId = key;

    window.setTimeout(() => {
      const codeToggle = document.getElementById("showCodeNodesToggle");
      if (codeToggle && !codeToggle.checked) {
        codeToggle.checked = true;
        codeToggle.dispatchEvent(new Event("change", { bubbles: true }));
      }
      if (isFirstLoadForProject) {
        const codeTabBtn = document.querySelector('.tab-btn[data-tab="code"]');
        if (codeTabBtn && !codeTabBtn.classList.contains("active")) {
          codeTabBtn.click();
          autoSwitchedToCode = true;
        }
      }
    }, 0);
  }

  window.fetch = async function patchedNetArkFetch(input, init) {
    const rawUrl = typeof input === "string" ? input : (input && typeof input.url === "string" ? input.url : "");
    if (!rawUrl) return nativeFetch(input, init);

    let parsed;
    try {
      parsed = new URL(rawUrl, window.location.origin);
    } catch (_) {
      return nativeFetch(input, init);
    }
    if (!parsed.pathname.startsWith("/api/")) {
      return nativeFetch(input, init);
    }

    const method = String((init && init.method) || (input && input.method) || "GET").toUpperCase();
    const api = resolveBridgeApi();
    if (!api || typeof api.request !== "function") {
      return makeJsonResponse(503, { error: "NetArk Playground bridge API is not initialized." });
    }

    try {
      const rawRes = await api.request(method, parsed.pathname, parsed.search || "");
      const envelope = typeof rawRes === "string" ? JSON.parse(rawRes) : (rawRes || {});
      const status = Number(envelope.status ?? 200);
      const data = envelope.data ?? {};
      const match = OVERVIEW_RE.exec(parsed.pathname);
      if (match && status >= 200 && status < 300) {
        if (typeof api.onOverviewLoaded === "function") {
          try {
            api.onOverviewLoaded(data);
          } catch (_) {
            /* isolate host callback errors from dashboard fetch flow */
          }
        }
        applyZeroMemoryFirstLoadDefaults(decodeURIComponent(match[1]), data, match[2] === "rescan");
      }
      return makeJsonResponse(status, data);
    } catch (err) {
      return makeJsonResponse(500, { error: String((err && err.message) || err || "Bridge request failed.") });
    }
  };

  window.__NETARK_DASHBOARD_SHIM__ = {
    resetAutoTab() {
      lastAutoProjectId = null;
      autoSwitchedToCode = false;
    },
  };
})();
