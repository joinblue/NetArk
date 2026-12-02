"use strict";

(() => {
  const MAX_LOCAL_FILES = 150;
  const MAX_GITHUB_FILES = 80;
  const MAX_FILE_BYTES = 256 * 1024;
  const MAX_TOTAL_BYTES = 8 * 1024 * 1024;
  const GITHUB_BATCH_SIZE = 6;
  const EXCLUDED_DIRS = new Set([".git", "node_modules", "__pycache__", "venv", ".venv", "dist", "build"]);
  const CODE_EXT_RE = /\.(?:py|ts|js|tsx|jsx)$/i;
  const GITHUB_SLUG_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
  const UNSAFE_PATH_CHARS_RE = /['"\\`<>\r\n\u0000]/;
  const UTF8_DECODER = new TextDecoder("utf-8", { fatal: true });

  function encodePathSegments(rawPath) {
    return String(rawPath || "")
      .split("/")
      .map((seg) => encodeURIComponent(seg))
      .join("/");
  }

  function isSupportedWorkspacePath(rawRelPath) {
    if (typeof rawRelPath !== "string" || !rawRelPath.trim()) return false;
    if (UNSAFE_PATH_CHARS_RE.test(rawRelPath)) return false;
    const normalized = rawRelPath.replace(/^\/+|\/+$/g, "");
    if (!normalized) return false;
    for (const seg of normalized.split("/")) {
      const low = seg.toLowerCase();
      if (!seg || seg === "." || seg === ".." || EXCLUDED_DIRS.has(seg)) return false;
      if (low.startsWith(".env") || low === "auth.json" || low.includes("vault")) return false;
    }
    const lower = normalized.toLowerCase();
    if (lower === "readme.md" || lower === "contributing.md") return false;
    if (normalized === "memory/index/TAXONOMY.json") return true;
    if (lower.startsWith("memory/") && lower.endsWith(".md")) return true;
    return CODE_EXT_RE.test(normalized);
  }

  function getPathPriority(relPath) {
    if (relPath === "memory/index/TAXONOMY.json") return 0;
    const lower = relPath.toLowerCase();
    if (lower.startsWith("memory/") && lower.endsWith(".md")) return 1;
    return 2;
  }

  function prioritizeItems(items, getPath) {
    return [...items].sort((a, b) => {
      const pa = getPath(a);
      const pb = getPath(b);
      const prioDiff = getPathPriority(pa) - getPathPriority(pb);
      if (prioDiff !== 0) return prioDiff;
      return pa.localeCompare(pb);
    });
  }

  function sanitizeProjectName(rawName, fallbackPrefix) {
    const clean = String(rawName || "")
      .replace(/[\\/]+/g, "__")
      .replace(/[^A-Za-z0-9_.-]+/g, "_")
      .replace(/\.{2,}/g, "_")
      .replace(/^[^A-Za-z0-9]+/, "");
    return (clean || fallbackPrefix || "workspace").slice(0, 64);
  }

  function validateGithubSlug(rawSlug) {
    const trimmed = String(rawSlug || "").trim();
    if (!trimmed || !GITHUB_SLUG_RE.test(trimmed) || trimmed.includes("..")) return null;
    const [owner, repo] = trimmed.split("/");
    if (!owner || !repo || owner === "." || repo === ".") return null;
    return { slug: trimmed, owner, repo };
  }

  function decodeUtf8Strict(buffer) {
    if (!buffer || buffer.byteLength > MAX_FILE_BYTES) return null;
    const bytes = new Uint8Array(buffer);
    for (let i = 0; i < bytes.length; i += 1) {
      if (bytes[i] === 0) return null;
    }
    try {
      return UTF8_DECODER.decode(bytes);
    } catch (_) {
      return null;
    }
  }

  function checkGithubHttpError(resp, label, slug) {
    if (resp.status === 404) {
      return `GitHub repository '${slug}' not found or private (HTTP 404).`;
    }
    if (resp.status === 403 || resp.status === 429) {
      return `GitHub API rate limit exceeded while reading ${label} for '${slug}' (HTTP ${resp.status}). Try again later or use Load Local Folder.`;
    }
    if (!resp.ok) {
      return `GitHub API error while reading ${label} for '${slug}' (HTTP ${resp.status}).`;
    }
    return null;
  }

  function buildTruncationNote({ treeTruncated, totalMatched, maxCap, budgetTruncated }) {
    const notes = [];
    if (treeTruncated) notes.push("GitHub tree truncated");
    if (totalMatched > maxCap) notes.push(`capped at ${maxCap}/${totalMatched} files (memory prioritized)`);
    if (budgetTruncated) notes.push("8MB client budget reached");
    return notes.length ? `Note: ${notes.join("; ")}` : "";
  }

  async function collectLocalFolderFiles(fileList) {
    let rootFolder = "local-folder";
    const candidates = [];
    for (const file of fileList) {
      const rawRel = String(file.webkitRelativePath || file.name || "");
      if (UNSAFE_PATH_CHARS_RE.test(rawRel)) continue;
      const segs = rawRel.split("/").filter(Boolean);
      if (segs.length > 1) rootFolder = segs[0];
      const relPath = segs.length > 1 ? segs.slice(1).join("/") : segs[0];
      if (!isSupportedWorkspacePath(relPath) || file.size > MAX_FILE_BYTES) continue;
      candidates.push({ file, relPath });
    }

    const prioritized = prioritizeItems(candidates, (it) => it.relPath);
    const selected = prioritized.slice(0, MAX_LOCAL_FILES);
    const filesMap = {};
    let totalBytes = 0;
    let budgetTruncated = false;

    for (const item of selected) {
      let buf;
      try {
        buf = await item.file.arrayBuffer();
      } catch (_) {
        continue;
      }
      if (buf.byteLength > MAX_FILE_BYTES) continue;
      if (totalBytes + buf.byteLength > MAX_TOTAL_BYTES) {
        budgetTruncated = true;
        continue;
      }
      const text = decodeUtf8Strict(buf);
      if (text === null) continue;
      filesMap[item.relPath] = text;
      totalBytes += buf.byteLength;
    }

    return {
      filesMap,
      rootFolder,
      accepted: Object.keys(filesMap).length,
      truncationNote: buildTruncationNote({
        treeTruncated: false,
        totalMatched: prioritized.length,
        maxCap: MAX_LOCAL_FILES,
        budgetTruncated,
      }),
    };
  }

  async function fetchGithubRawBatch(owner, repo, branch, paths) {
    const out = {};
    const encodedOwner = encodeURIComponent(owner);
    const encodedRepo = encodeURIComponent(repo);
    const encodedBranch = encodePathSegments(branch);
    let totalBytes = 0;
    let budgetTruncated = false;

    for (let i = 0; i < paths.length; i += GITHUB_BATCH_SIZE) {
      const batch = paths.slice(i, i + GITHUB_BATCH_SIZE);
      const settled = await Promise.allSettled(
        batch.map(async (relPath) => {
          const url = `https://raw.githubusercontent.com/${encodedOwner}/${encodedRepo}/${encodedBranch}/${encodePathSegments(relPath)}`;
          const resp = await fetch(url);
          if (!resp.ok) return null;
          const buf = await resp.arrayBuffer();
          const text = decodeUtf8Strict(buf);
          if (text === null) return null;
          return { relPath, text, bytes: buf.byteLength };
        })
      );
      for (const result of settled) {
        if (result.status !== "fulfilled" || !result.value) continue;
        const { relPath, text, bytes } = result.value;
        if (totalBytes + bytes > MAX_TOTAL_BYTES) {
          budgetTruncated = true;
          continue;
        }
        out[relPath] = text;
        totalBytes += bytes;
      }
    }
    return { filesMap: out, totalBytes, budgetTruncated };
  }

  async function fetchGithubWorkspace(validated, onStatus) {
    const { slug, owner, repo } = validated;
    const encodedOwner = encodeURIComponent(owner);
    const encodedRepo = encodeURIComponent(repo);

    const metaResp = await fetch(`https://api.github.com/repos/${encodedOwner}/${encodedRepo}`);
    const metaErr = checkGithubHttpError(metaResp, "repository metadata", slug);
    if (metaErr) return { ok: false, error: metaErr };

    const metaData = await metaResp.json();
    const branch = String(metaData.default_branch || "main");
    if (typeof onStatus === "function") onStatus(`Fetching file tree for ${slug}@${branch}…`);

    const treeUrl = `https://api.github.com/repos/${encodedOwner}/${encodedRepo}/git/trees/${encodePathSegments(branch)}?recursive=1`;
    const treeResp = await fetch(treeUrl);
    const treeErr = checkGithubHttpError(treeResp, `file tree (${branch})`, slug);
    if (treeErr) return { ok: false, error: treeErr };

    const treeData = await treeResp.json();
    const matchedPaths = prioritizeItems(
      (Array.isArray(treeData.tree) ? treeData.tree : [])
        .filter((it) => it && it.type === "blob" && Number(it.size || 0) <= MAX_FILE_BYTES && isSupportedWorkspacePath(it.path))
        .map((it) => it.path),
      (p) => p
    );
    if (!matchedPaths.length) {
      return { ok: false, error: `Repository '${slug}' has 0 supported source or memory files within the 256KB cap.` };
    }

    const candidatePaths = matchedPaths.slice(0, MAX_GITHUB_FILES);
    if (typeof onStatus === "function") onStatus(`Downloading ${candidatePaths.length} files from ${slug}@${branch}…`);

    const { filesMap, budgetTruncated } = await fetchGithubRawBatch(owner, repo, branch, candidatePaths);
    if (!Object.keys(filesMap).length) {
      return { ok: false, error: `Could not download readable UTF-8 source files from '${slug}'.` };
    }

    return {
      ok: true,
      branch,
      filesMap,
      truncationNote: buildTruncationNote({
        treeTruncated: treeData.truncated === true,
        totalMatched: matchedPaths.length,
        maxCap: MAX_GITHUB_FILES,
        budgetTruncated,
      }),
    };
  }

  async function mountLocalFolderWorkspace(fileList, loadCustomFn) {
    const { filesMap, rootFolder, accepted, truncationNote } = await collectLocalFolderFiles(fileList);
    if (!accepted) {
      return { ok: false, error: "No supported files found (.py, .ts, .js, .tsx, .jsx, memory/**/*.md, memory/index/TAXONOMY.json within 256KB)." };
    }
    const projName = sanitizeProjectName(`local_${rootFolder}`, "local_ws");
    const res = JSON.parse(loadCustomFn(projName, JSON.stringify(filesMap)));
    if (!res.ok) return { ok: false, error: res.error || "Failed to mount local folder workspace." };
    return { ok: true, projectTag: res.active_project, label: `Local: ${rootFolder}`, notice: truncationNote };
  }

  async function mountGithubRepoWorkspace(validated, loadCustomFn, onStatus) {
    const { slug, owner, repo } = validated;
    const fetched = await fetchGithubWorkspace(validated, onStatus);
    if (!fetched.ok) return { ok: false, error: fetched.error || `Failed to fetch GitHub repository '${slug}'.` };
    const projName = sanitizeProjectName(`gh_${owner}_${repo}`, "gh_repo");
    const res = JSON.parse(loadCustomFn(projName, JSON.stringify(fetched.filesMap)));
    if (!res.ok) return { ok: false, error: res.error || `Failed to mount GitHub workspace '${slug}'.` };
    return { ok: true, projectTag: res.active_project, label: `GitHub: ${slug}`, notice: fetched.truncationNote || "" };
  }

  window.NetArkWorkspaceLoaders = {
    MAX_LOCAL_FILES,
    MAX_GITHUB_FILES,
    MAX_FILE_BYTES,
    MAX_TOTAL_BYTES,
    encodePathSegments,
    isSupportedWorkspacePath,
    prioritizeItems,
    sanitizeProjectName,
    validateGithubSlug,
    decodeUtf8Strict,
    collectLocalFolderFiles,
    fetchGithubRawBatch,
    fetchGithubWorkspace,
    mountLocalFolderWorkspace,
    mountGithubRepoWorkspace,
  };
})();
