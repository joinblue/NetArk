#!/usr/bin/env python3
"""NetArk Unified Memory Contract, Namespace, Validation & Query Engine (schemas/memory_contract.py)."""

from __future__ import annotations

import json, re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

OFFICIAL_TYPES = ("constitution", "rule", "adr", "blueprint", "spec", "audit")
WIKI_TYPES = ("wiki", "note", "sop", "glossary", "digest")
ALL_ARTIFACT_TYPES = OFFICIAL_TYPES + WIKI_TYPES
VALID_STATUSES = ("draft", "reviewing", "stub_ready", "verified", "archived", "deprecated")
RECORD_WRITABLE_OFFICIAL_STATUSES = ("draft", "reviewing", "stub_ready")
GENERIC_TOPICS = {"Wiki", "Governance", "General"}
TOPIC_TAG_RE = re.compile(r"^[A-Za-z0-9_-]+$")
FACET_TAG_RE = re.compile(r"^[A-Za-z0-9_-]+:[A-Za-z0-9_-]+:[A-Za-z0-9_-]+:[A-Za-z0-9_-]+$")
_ASCII_TOPIC_INPUT_RE = re.compile(r"^[A-Za-z0-9_\s-]+$")
_DOM_CODE_RE = re.compile(r"^[0-9]{3}$")
_NODE_KEY_RE = re.compile(r"^[0-9]{3}\.[A-Z0-9_-]+\.v[0-9]+$")
_FM_SPLIT_RE = re.compile(r"^(\ufeff?---\r?\n)([\s\S]*?)(\r?\n---(?:\r?\n|$))([\s\S]*)$")
_TEMPLATE_FACET_NS_RE = re.compile(r'(["\'])NetArk:([A-Za-z0-9_-]+:[A-Za-z0-9_-]+:[A-Za-z0-9_-]+)\1')
MAX_KEYWORDS, MAX_KEYWORD_LEN, MAX_FACET_TAGS = 24, 64, 6

INTENT_ROUTES: Dict[str, Tuple[str, str, str]] = {
    "wiki": ("memory/wiki", "310", "wiki"), "note": ("memory/wiki", "310", "note"),
    "sop": ("memory/wiki", "320", "sop"), "glossary": ("memory/wiki", "330", "glossary"),
    "blueprint": ("memory/specs", "200", "blueprint"), "spec": ("memory/specs", "500", "spec"),
    "audit": ("memory/audits", "700", "audit"), "handover": ("memory/episodic", "900", "digest"),
}

MCP_TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "name": "netark_query",
        "description": "Call FIRST before reading files or guessing paths. Resolves codebook IDs ('310.18', 'C15'->file+line ranges), file paths, status buckets ('status:reviewing'|'status:draft'|'310:draft'), topics, CJK/ASCII keywords, facet_tags, multi-term queries, or 1-hop AST impact.",
        "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "Code/path/key/topic/keywords/bucket: '310.18' | 'C15' | 'schemas/foo.py' | 'status:reviewing' | 'status:draft' | '310:draft' | '<Topic>' | 'kw1 kw2'"}, "project_id": {"type": "string"}}, "required": ["query"]},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    },
    {
        "name": "netark_record",
        "description": "Create or replace governed memory/**/*.md (NEVER raw-write new memory files; edit_file is allowed for targeted edits on existing memory/**/*.md). Pass target_path to update in-place (omitted fields preserve existing values). Run mode='preflight' then mode='write' with preflight_token.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "intent": {"enum": ["wiki", "note", "sop", "glossary", "blueprint", "spec", "audit", "handover"]},
                "title": {"type": "string"}, "body": {"type": "string"}, "mode": {"enum": ["preflight", "write"]},
                "preflight_token": {"type": "string", "description": "Token from preflight; commit mode='write' without resending body"},
                "target_path": {"type": "string"},
                "status": {"type": "string", "enum": list(VALID_STATUSES), "description": "Official types: draft|reviewing|stub_ready only (AS-01)"},
                "topic": {"type": "string", "description": "ASCII only [A-Za-z0-9_-] (facet_tags seg 2)"},
                "keywords": {"type": "array", "items": {"type": "string"}, "description": "1-24 CJK/ASCII terms (<=64 chars each)"},
                "facet_tags": {"type": "array", "items": {"type": "string"}, "description": "1-6 4-seg ASCII tags 'Proj:Topic:Type:Track'"},
                "domain_code": {"type": "string", "description": "3-digit TAXONOMY.json code (required when custom @T exists)"}, "slug": {}, "parent_blueprint": {}, "shard_modules": {},
                "stub_paths": {}, "scope_profile": {}, "supersedes": {}, "relates_to": {}, "affected_paths": {},
            },
            "required": [],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    },
    {
        "name": "netark_guard",
        "description": "Read-only governance diagnostics (NEVER whole-read CONTEXT_MAP.md past '## 2.'). Use 'handover' BEFORE triaging memory for active tracks/objective; 'oracle' after multi-file/spec edits for full schema+DAG check; 'status' for policy/license/dashboard URL; 'setup' for hook contract.",
        "inputSchema": {"type": "object", "properties": {"action": {"enum": ["status", "oracle", "handover", "setup"], "description": "handover=tracks/objective; oracle=schema+DAG; status=policy/dashboard; setup=hook contract"}}, "required": ["action"]},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    },
]


def sanitize_namespace_segment(raw: str, fallback: str = "Project") -> str:
    """Sanitize an arbitrary project name into a schema-valid ASCII facet_tags segment."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", str(raw or "")).strip("_-")[:40].strip("_-")
    return cleaned or fallback


def resolve_project_namespace(root: Path, policy: Optional[Dict[str, Any]] = None) -> str:
    """Resolve facet_tags segment-1 namespace from policy override, root.name, or fallback."""
    raw = ""
    if isinstance(policy, dict):
        val = policy.get("project_namespace")
        raw = val.strip() if isinstance(val, str) else ""
    else:
        for rel in (".netark/enterprise-policy.json", ".pi/enterprise-policy.json", ".agents/enterprise-policy.json", "enterprise-policy.json"):
            cand = Path(root) / rel
            if not cand.is_file():
                continue
            try:
                data = json.loads(cand.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and isinstance(data.get("project_namespace"), str) and data["project_namespace"].strip():
                raw = data["project_namespace"].strip()
                break
    return sanitize_namespace_segment(raw, fallback="") or sanitize_namespace_segment(Path(root).resolve().name)


def build_default_facet_tag(
    namespace: str, topic_tag: str, art_type: str, is_official: bool, has_explicit_topic: bool, for_init: bool = False
) -> str:
    """Build canonical 4-segment facet_tag for a memory node."""
    ns = sanitize_namespace_segment(namespace)
    if art_type == "digest" and not has_explicit_topic:
        return f"{ns}:Episodic:Digest:SessionLog" if for_init else f"{ns}:Episodic:Handover:SessionState"
    topic_seg = sanitize_namespace_segment(topic_tag, fallback="General")
    type_seg = sanitize_namespace_segment(art_type.title(), fallback="Note")
    if for_init and not has_explicit_topic and art_type == "wiki":
        return f"{ns}:Wiki:Document:Wiki"
    return f"{ns}:{topic_seg}:{type_seg}:{'Official' if is_official else type_seg}"


def rewrite_template_namespace(rendered: str, namespace: str) -> str:
    """Rewrite NetArk: prefix inside YAML frontmatter facet_tags for external projects."""
    ns = sanitize_namespace_segment(namespace)
    if not rendered or ns == "NetArk":
        return rendered
    m = _FM_SPLIT_RE.match(rendered)
    if not m:
        return rendered
    fm_rewritten = _TEMPLATE_FACET_NS_RE.sub(rf"\g<1>{ns}:\g<2>\g<1>", m.group(2))
    return f"{m.group(1)}{fm_rewritten}{m.group(3)}{m.group(4)}"


def validate_record_topic(
    raw_topic: Any, existing_topics: List[str], default_topic: str
) -> Tuple[str, Optional[str], Optional[str]]:
    """Fail-fast validate ASCII topic tag and normalize against existing canonical topics."""
    cand_fb = str(default_topic or "General").strip()
    fallback = cand_fb if TOPIC_TAG_RE.fullmatch(cand_fb) else "General"
    if raw_topic is None:
        return fallback, None, None
    if not isinstance(raw_topic, str):
        return fallback, "[Topic] topic must be an ASCII string matching [A-Za-z0-9_-] (put CJK in 'keywords').", "Pass an ASCII topic like 'Ticketing' and put non-ASCII terms in 'keywords'."
    s = raw_topic.strip()
    if not s:
        return fallback, None, None
    tokens = [t for t in re.split(r"[^A-Za-z0-9]+", s) if t]
    if not _ASCII_TOPIC_INPUT_RE.fullmatch(s) or not tokens:
        return fallback, f"[Topic] Invalid topic '{s}': must be ASCII [A-Za-z0-9_-] only (put CJK/Chinese terms in 'keywords').", "Use an ASCII topic such as 'Ticketing' and put Chinese search terms in 'keywords'."
    norm_key = "".join(tokens).lower()
    for item in existing_topics:
        if re.sub(r"[^A-Za-z0-9]+", "", str(item)).lower() == norm_key:
            return str(item), None, None
    pascal = "".join(t[0].upper() + (t[1:].lower() if t.isupper() and len(t) > 2 else t[1:]) for t in tokens)
    if not TOPIC_TAG_RE.fullmatch(pascal):
        return fallback, f"[Topic] Invalid topic '{s}': must normalize to ASCII [A-Za-z0-9_-]+.", "Use an ASCII topic name."
    return pascal, None, None


def validate_and_normalize_keywords(
    raw_keywords: Any, default_slug: str, art_type: str, existing_keywords: Optional[List[str]] = None
) -> Tuple[List[str], Optional[str], Optional[str]]:
    """Validate/normalize CJK+ASCII keywords with omitted-field preservation and caps."""
    if raw_keywords is None:
        return (list(existing_keywords) if isinstance(existing_keywords, list) and existing_keywords else [default_slug, art_type]), None, None
    if not isinstance(raw_keywords, list) or not raw_keywords:
        return [], "[Keywords] keywords must be a non-empty array of strings (1-24 items, <=64 chars each).", "Pass 1-24 non-empty CJK/ASCII strings in 'keywords' or omit to keep defaults."
    if len(raw_keywords) > MAX_KEYWORDS:
        return [], f"[Keywords] keywords exceeds max cap ({len(raw_keywords)} > {MAX_KEYWORDS}).", f"Reduce 'keywords' to at most {MAX_KEYWORDS} search terms."
    out, seen = [], set()
    for item in raw_keywords:
        if not isinstance(item, str) or not (cleaned := item.strip()):
            return [], "[Keywords] Every item in keywords must be a non-empty string.", "Remove empty/non-string entries from 'keywords'."
        if len(cleaned) > MAX_KEYWORD_LEN:
            return [], f"[Keywords] Keyword '{cleaned[:20]}...' exceeds {MAX_KEYWORD_LEN}-char limit ({len(cleaned)}).", f"Keep each keyword <= {MAX_KEYWORD_LEN} characters."
        fold = cleaned.casefold()
        if fold not in seen:
            seen.add(fold)
            out.append(cleaned)
    return out, None, None


def validate_and_normalize_facet_tags(raw_facets: Any) -> Tuple[Optional[List[str]], Optional[str], Optional[str]]:
    """Validate optional explicit 4-segment ASCII facet_tags list."""
    if raw_facets is None:
        return None, None, None
    if not isinstance(raw_facets, list) or not raw_facets:
        return None, "[FacetTags] facet_tags must be a non-empty array of 1-6 4-segment ASCII tags.", "Pass 1-6 tags matching 'Proj:Topic:Type:Track' or omit to auto-generate."
    if len(raw_facets) > MAX_FACET_TAGS:
        return None, f"[FacetTags] facet_tags exceeds max cap ({len(raw_facets)} > {MAX_FACET_TAGS}).", f"Keep facet_tags to at most {MAX_FACET_TAGS} items."
    out: List[str] = []
    for item in raw_facets:
        if not isinstance(item, str) or not FACET_TAG_RE.fullmatch(cleaned := item.strip()):
            return None, f"[FacetTags] Invalid facet_tag '{item}': must match 4-segment ASCII 'Seg1:Seg2:Seg3:Seg4' (put CJK in 'keywords').", "Use 4 ASCII colon-separated segments like 'Project:Topic:Audit:Official'."
        if cleaned not in out:
            out.append(cleaned)
    return out, None, None


def validate_record_status(
    raw_status: Any, art_type: str, is_official: bool, existing_status: str, unverified_count: int, existed: bool = False
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Validate requested netark_record status while enforcing AS-01/AS-02 gates."""
    if raw_status is None:
        ex_s = str(existing_status or "").strip().lower()
        if not is_official and ex_s in ("verified", "archived") and unverified_count > 0:
            return None, f"[AS-02 StatusGate] Non-official '{art_type}' with status='{ex_s}' cannot contain {unverified_count} [UNVERIFIED] item(s).", "Remove/resolve all [UNVERIFIED] tags first, or pass status='draft'."
        return (ex_s if existed and ex_s else None), None, None
    if not isinstance(raw_status, str):
        return None, "[StatusGate] status must be a string.", f"Use one of: {', '.join(VALID_STATUSES)}."
    st = raw_status.strip().lower()
    if st not in VALID_STATUSES:
        return None, f"[StatusGate] Unknown status '{st}'. Allowed: {', '.join(VALID_STATUSES)}.", f"Use one of: {', '.join(VALID_STATUSES)}."
    if is_official and st in ("verified", "archived", "deprecated"):
        return None, f"[AS-01 StatusGate] Official '{art_type}' cannot set status='{st}' via netark_record (requires independent Challenger review + edit_file).", "Use draft/reviewing/stub_ready in netark_record; after Challenger review, update status & reviewer via edit_file."
    if st == "stub_ready" and art_type not in ("spec", "blueprint"):
        return None, f"[StatusGate] status='stub_ready' is only valid for 'spec' or 'blueprint' (got '{art_type}').", "Use status='draft' or 'reviewing'."
    if not is_official and st in ("verified", "archived") and unverified_count > 0:
        return None, f"[AS-02 StatusGate] Non-official '{art_type}' cannot set status='{st}' with {unverified_count} [UNVERIFIED] item(s).", "Remove/resolve all [UNVERIFIED] tags first, or use status='draft'."
    return st, None, None


def resolve_record_contract_fields(
    args: Dict[str, Any], eff_art: str, node_slug: str, root: Path, existing_topics: List[str],
    existing_fm: Optional[Dict[str, Any]], existed: bool, unverified_count: int, default_status: str,
) -> Tuple[str, Optional[str], str, bool, List[str], List[str], List[str], List[str]]:
    """Validate and resolve status, topic, keywords, and facet_tags with omitted-field preservation."""
    ex_fm = existing_fm if isinstance(existing_fm, dict) else {}
    ex_ci = ex_fm.get("context_index") if isinstance(ex_fm.get("context_index"), dict) else {}
    is_official = eff_art in OFFICIAL_TYPES
    ex_status, ex_topic = str(ex_fm.get("status") or "").strip(), str(ex_ci.get("topic") or "").strip()
    ex_kws = ex_ci.get("keywords") if isinstance(ex_ci.get("keywords"), list) and ex_ci.get("keywords") else None
    ex_facets = ex_ci.get("facet_tags") if isinstance(ex_ci.get("facet_tags"), list) and ex_ci.get("facet_tags") else None
    errs: List[str] = []
    prescs: List[str] = []
    raw_status, raw_topic = args.get("status"), args.get("topic")
    val_st, st_err, st_pre = validate_record_status(raw_status, eff_art, is_official, ex_status, unverified_count, existed=existed)
    if st_err:
        errs.append(st_err); prescs.append(st_pre or "")
    explicit_status = val_st if raw_status is not None and not st_err else None
    eff_status = explicit_status or (ex_status if existed and ex_status else default_status)
    has_exp_topic = raw_topic is not None and (not isinstance(raw_topic, str) or bool(raw_topic.strip()))
    resolved_topic, tp_err, tp_pre = validate_record_topic(raw_topic, existing_topics, "Episodic" if eff_art == "digest" else "General")
    if tp_err:
        errs.append(tp_err); prescs.append(tp_pre or "")
    resolved_kws, kw_err, kw_pre = validate_and_normalize_keywords(args.get("keywords"), node_slug, eff_art, existing_keywords=ex_kws)
    if kw_err:
        errs.append(kw_err); prescs.append(kw_pre or "")
    norm_facets, ft_err, ft_pre = validate_and_normalize_facet_tags(args.get("facet_tags"))
    if ft_err:
        errs.append(ft_err); prescs.append(ft_pre or "")
    ns = resolve_project_namespace(root)
    if norm_facets is not None:
        resolved_facets = norm_facets
        if not has_exp_topic:
            inferred = norm_facets[0].split(":")[1]
            if inferred not in GENERIC_TOPICS:
                resolved_topic, has_exp_topic = inferred, True
            elif ex_topic:
                resolved_topic = ex_topic
    elif has_exp_topic:
        resolved_facets = [build_default_facet_tag(ns, resolved_topic, eff_art, is_official, True)]
    elif ex_facets:
        resolved_facets = list(ex_facets)
        resolved_topic = ex_topic or (str(ex_facets[0]).split(":")[1] if ":" in str(ex_facets[0]) else resolved_topic)
    else:
        resolved_facets = [build_default_facet_tag(ns, resolved_topic, eff_art, is_official, False)]
    return eff_status, explicit_status, resolved_topic, has_exp_topic, resolved_kws, resolved_facets, errs, prescs


def _validate_context_index_fallback(ci: Any, label: str, errs: List[str]) -> None:
    if not isinstance(ci, dict):
        errs.append(f"[{label}] context_index: must be an object"); return
    if not isinstance(ci.get("domain_code"), str) or not _DOM_CODE_RE.fullmatch(ci["domain_code"]): errs.append(f"[{label}] context_index.domain_code: must be a 3-digit string")
    if not isinstance(ci.get("node_key"), str) or not _NODE_KEY_RE.fullmatch(ci["node_key"]): errs.append(f"[{label}] context_index.node_key: invalid format '{ci.get('node_key')}'")
    facets = ci.get("facet_tags")
    if not isinstance(facets, list) or not facets or any(not isinstance(t, str) or not FACET_TAG_RE.fullmatch(t) for t in facets): errs.append(f"[{label}] context_index.facet_tags: must be a non-empty list of 4-segment ASCII tags")
    kws = ci.get("keywords")
    if not isinstance(kws, list) or not kws or any(not isinstance(k, str) or not k.strip() for k in kws): errs.append(f"[{label}] context_index.keywords: must be a non-empty list of non-empty strings")
    summ = ci.get("summary_1line")
    if not isinstance(summ, str) or not (10 <= len(summ) <= 160): errs.append(f"[{label}] context_index.summary_1line: must be a string of length 10..160")
    topic = ci.get("topic")
    if topic is not None and (not isinstance(topic, str) or not TOPIC_TAG_RE.fullmatch(topic)): errs.append(f"[{label}] context_index.topic: must match ASCII [A-Za-z0-9_-]+ (got '{topic}')")


def validate_frontmatter_contract_fallback(data: Dict[str, Any], label: str) -> List[str]:
    """Zero-dependency contract validation when jsonschema is unavailable."""
    if not isinstance(data, dict):
        return [f"[{label}] Frontmatter must be an object"]
    errs: List[str] = []
    if "artifact_type" in data and (not isinstance(art := data.get("artifact_type"), str) or art not in ALL_ARTIFACT_TYPES):
        errs.append(f"[{label}] artifact_type: invalid value '{art}'")
    if "status" in data and (not isinstance(st := data.get("status"), str) or st not in VALID_STATUSES):
        errs.append(f"[{label}] status: invalid value '{st}'")
    if "context_index" in data:
        _validate_context_index_fallback(data.get("context_index"), label, errs)
    return errs


def _score_lookup_entry(entry: Dict[str, Any], keys: List[str], ql: str, terms: List[str]) -> int:
    path_norm = str(entry.get("path") or "").strip().replace("\\", "/").lstrip("./").lower()
    if path_norm and path_norm == ql.lstrip("./"):
        return 110
    raw_kws, raw_facets = entry.get("keywords"), entry.get("facet_tags")
    kws = [str(x).strip().lower() for x in raw_kws if isinstance(x, str) and x.strip()] if isinstance(raw_kws, list) else []
    facets = [str(x).strip().lower() for x in raw_facets if isinstance(x, str) and x.strip()] if isinstance(raw_facets, list) else []
    facet_segs = [seg for tag in facets for seg in tag.split(":") if seg]
    if ql in kws or ql in facet_segs:
        return 100
    if path_norm and Path(path_norm).name.startswith(ql):
        return 80
    rich_hay = " ".join(p for p in (*kws, *facets, str(entry.get("topic") or "").lower(), str(entry.get("summary_1line") or "").lower()) if p)
    if ql in rich_hay:
        return 60
    id_hay = " ".join(p for p in (*(k.lower() for k in keys), *(str(entry.get(f) or "").lower() for f in ("code", "path", "node_id", "node_key"))) if p)
    if len(terms) >= 2:
        if all(t in rich_hay for t in terms):
            return 55
        if all(t in f"{rich_hay} {id_hay}" for t in terms):
            return 45
    return 40 if ql in id_hay else 0


def search_reverse_lookup_matches(rev: Dict[str, Any], query: str) -> List[Dict[str, Any]]:
    """Search and rank reverse_lookup entries across keywords, facet_tags, summary, and multi-term queries."""
    q = (query or "").strip()
    if not q or not isinstance(rev, dict):
        return []
    ql = q.replace("\\", "/").lower()
    terms = [t for t in ql.split() if t]
    grouped: Dict[Tuple[Any, Any, Any], Tuple[Dict[str, Any], List[str]]] = {}
    for k, v in rev.items():
        if not isinstance(v, dict):
            continue
        sig = (v.get("kind"), v.get("code"), v.get("path"))
        if sig not in grouped:
            grouped[sig] = (v, [str(k)])
        else:
            grouped[sig][1].append(str(k))
    scored = [(sc, str(entry.get("path") or entry.get("code") or ""), entry) for entry, keys in grouped.values() if (sc := _score_lookup_entry(entry, keys, ql, terms)) > 0]
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in scored]


DEFAULT_TAXONOMY_DEFAULTS: Dict[str, Tuple[str, str]] = {
    "000": ("Core Constitution & Soul", "核心憲法與靈魂"), "100": ("System Architecture & Security Guardrails", "系統架構與安全護欄"),
    "200": ("Architecture Decisions & Epistemic Governance", "架構決策與認識論治理"), "300": ("Core Domain Logic & Active Ledger", "核心領域邏輯與活躍台帳"),
    "310": ("Library Wiki & Knowledge Graph Notes", "知識庫 Wiki 與圖譜筆記"), "320": ("Domain Workflows & SOPs", "領域工作流程與標準作業程序"),
    "330": ("Domain Glossaries & Ontologies", "領域詞彙表與本體庫"), "340": ("Code Quality & Anti-Pattern Registry", "代碼品質與反模式標籤庫"),
    "400": ("Data Schemas & Storage Protocols", "資料綱要與儲存協定"), "500": ("Agentic Harness & Prompt Contracts", "代理控制軛與提示詞契約"),
    "510": ("Model Pool & Routing Strategy", "模型池與路由策略"), "600": ("Verification Oracles & Testing", "驗證神諭與測試基準"),
    "700": ("Operations, Telemetry & Runtime", "維運、遙測與執行期治理"), "800": ("External Integrations & Tooling", "外部整合與工具鏈"),
    "900": ("Episodic Handover & Historical Archives", "情節交接與歷史封存"), "910": ("Episodic Handover & Session State", "情節交接與會話狀態"),
}


_TAX_SANITIZE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x1f\x7f-\x9f`|]+|\s+")


def _classify_taxonomy_entry(code: str, meta: Dict[str, Any]) -> Tuple[str, bool, List[str]]:
    lbl = _TAX_SANITIZE_RE.sub(" ", meta["label"]).strip() if isinstance(meta.get("label"), str) else ""
    ttl = _TAX_SANITIZE_RE.sub(" ", meta["title"]).strip() if isinstance(meta.get("title"), str) else ""
    raw_topics = meta.get("topics")
    topics = [t.strip() for t in raw_topics if isinstance(t, str) and t.strip()] if isinstance(raw_topics, list) else []
    if code not in DEFAULT_TAXONOMY_DEFAULTS: return (lbl or ttl or code), True, topics
    def_lbl, def_zh = DEFAULT_TAXONOMY_DEFAULTS[code]
    lbl_changed, ttl_changed = bool(lbl and lbl != def_lbl), bool(ttl and ttl not in (f"{def_lbl} ({def_zh})", def_lbl))
    is_cust = ((300 <= int(code) <= 899) and (lbl_changed or ttl_changed)) or bool(topics)
    return (ttl if (ttl_changed and not lbl_changed) else (lbl or ttl or code)), is_cust, topics


def _format_compact_t_line(custom_domains: Dict[str, str], max_chars: int = 520) -> str:
    if not custom_domains: return ""
    prefix, n, codes = "@T (Taxonomy): ", len(custom_domains), list(custom_domains.keys())
    cap = 24 if n <= 8 else (14 if n <= 16 else 10)
    items = [f"{c}={(_TAX_SANITIZE_RE.sub(' ', str(lbl)).strip() or c)[:cap].rstrip()}" for c, lbl in custom_domains.items()]
    if len(full := prefix + " | ".join(items)) <= max_chars: return full
    for k in range(n - 1, 0, -1):
        if len(cand := f"{prefix}{' | '.join(items[:k])} | ... (+{n - k}: {', '.join(codes[k:])})") <= max_chars: return cand
    kept: List[str] = []
    for idx, item in enumerate(items):
        rem = n - idx - 1
        if len(prefix + " | ".join([*kept, item]) + (f" | ... (+{rem})" if rem > 0 else "")) > max_chars: break
        kept.append(item)
    if not kept:
        sfx = f" | ... (+{n - 1})" if n > 1 else ""
        return f"{prefix}{items[0][: max(10, max_chars - len(prefix) - len(sfx))]}{sfx}"[:max_chars]
    rem = n - len(kept)
    return f"{prefix}{' | '.join(kept)} | ... (+{rem})" if rem > 0 else f"{prefix}{' | '.join(kept)}"


def inspect_project_taxonomy(root: Path) -> Dict[str, Any]:
    """Inspect memory/index/TAXONOMY.json against NetArk defaults; safely degrade on missing/malformed files."""
    empty: Dict[str, Any] = {"exists": False, "is_custom": False, "domains": {}, "custom_domains": {}, "domain_tracks": {}, "topic_to_domains": {}, "compact_t_line": ""}
    tax_path = Path(root) / "memory" / "index" / "TAXONOMY.json"
    if not tax_path.is_file(): return empty
    try: data = json.loads(tax_path.read_text(encoding="utf-8"))
    except (OSError, ValueError): return empty
    raw_domains = data.get("domains") if isinstance(data, dict) else None
    if not isinstance(raw_domains, dict) or not raw_domains: return empty
    domains, custom_domains, domain_tracks, topic_map = {}, {}, {}, {}
    def _ingest(code: Any, meta: Any, prefer_override: bool) -> None:
        if not isinstance(code, str) or not _DOM_CODE_RE.fullmatch(code) or not isinstance(meta, dict): return
        disp, is_cust, topics = _classify_taxonomy_entry(code, meta)
        if code not in domains or is_cust or (prefer_override and code not in custom_domains): domains[code] = disp
        if isinstance(raw_tr := meta.get("track_default"), str) and (tr := raw_tr.strip().lower()) in ("official", "wiki", "both") and (code not in domain_tracks or is_cust or (prefer_override and code not in custom_domains)):
            domain_tracks[code] = tr
        if is_cust: custom_domains[code] = disp
        for t in topics:
            k = t.lower()
            if code not in topic_map.setdefault(k, []): topic_map[k].append(code)
    sorted_raw = sorted(raw_domains.items(), key=lambda kv: str(kv[0]))
    for code, meta in sorted_raw:
        if isinstance(meta, dict) and isinstance(meta.get("subdomains"), dict):
            for sub_code, sub_meta in sorted(meta["subdomains"].items(), key=lambda kv: str(kv[0])): _ingest(sub_code, sub_meta, False)
    for code, meta in sorted_raw: _ingest(code, meta, True)
    if not domains: return empty
    sorted_doms, sorted_cust, sorted_tracks = dict(sorted(domains.items())), dict(sorted(custom_domains.items())), dict(sorted(domain_tracks.items()))
    sorted_topics = {k: sorted(v) for k, v in sorted(topic_map.items())}
    is_custom = bool(sorted_cust)
    return {"exists": True, "is_custom": is_custom, "domains": sorted_doms, "custom_domains": sorted_cust, "domain_tracks": sorted_tracks, "topic_to_domains": sorted_topics, "compact_t_line": _format_compact_t_line(sorted_cust) if is_custom else ""}


def match_topic_domains(topic_to_domains: Dict[str, List[str]], topic: str) -> List[str]:
    """Case- and separator-insensitive lookup of declared domain_code(s) for a topic."""
    t = str(topic or "").strip().lower()
    if not t or not topic_to_domains: return []
    if t in topic_to_domains: return list(topic_to_domains[t])
    norm = re.sub(r"[^A-Za-z0-9]+", "", t)
    if not norm: return []
    return sorted({c for k, cs in topic_to_domains.items() if (kn := re.sub(r"[^A-Za-z0-9]+", "", k)) and kn == norm for c in cs})


def collect_memory_health_advisory(root: Path, validated_nodes: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Compute non-blocking repo-wide memory health diagnostics (backlog, 310/320 drawer dump, topic mismatch)."""
    tax = inspect_project_taxonomy(root)
    off_open = off_closed = active_total = drawer_cnt = 0
    used_domains, mismatches = set(), []
    for nid, fm in (validated_nodes.items() if isinstance(validated_nodes, dict) else ()):
        if not isinstance(fm, dict): continue
        art, st = str(fm.get("artifact_type") or "").strip().lower(), str(fm.get("status") or "").strip().lower()
        if art in {"blueprint", "spec", "audit"}:
            if st in {"verified", "archived", "deprecated"}: off_closed += 1
            else: off_open += 1
        if st in {"archived", "deprecated"}: continue
        active_total += 1
        ci = fm.get("context_index") if isinstance(fm.get("context_index"), dict) else {}
        dom, sub = str(ci.get("domain_code") or "").strip(), str(ci.get("subdomain") or "").strip()
        ft0 = str(ci["facet_tags"][0]).split(":") if isinstance(ci.get("facet_tags"), list) and ci["facet_tags"] else []
        topic = str(ci.get("topic") or "").strip() or (ft0[1].strip() if len(ft0) == 4 else "")
        if dom: used_domains.add(dom)
        if sub: used_domains.add(sub)
        if dom in {"310", "320"} or sub in {"310", "320"}: drawer_cnt += 1
        if topic and (exp := match_topic_domains(tax["topic_to_domains"], topic)) and dom not in exp and (not sub or sub not in exp):
            mismatches.append(f"{ci.get('node_key') or nid} (topic={topic}, domain={dom}, expected={','.join(exp)})")
    mismatches.sort()
    off_total = off_open + off_closed
    empty_custom = sorted(c for c in tax["custom_domains"] if c not in {"310", "320"} and c not in used_domains)
    warnings: List[str] = []
    if off_total >= 5 and (off_closed == 0 or (off_open / off_total) >= 0.80):
        warnings.append(f"[MemoryHealth:OpenBacklog] {off_open}/{off_total} official blueprint/spec/audit nodes remain open ({off_closed} closed); promote finished nodes to 'verified' after Challenger review or archive obsolete drafts.")
    if tax["is_custom"] and active_total >= 10 and (drawer_cnt / active_total) >= 0.40 and len(empty_custom) >= 2:
        warnings.append(f"[MemoryHealth:DrawerDump] {drawer_cnt}/{active_total} active nodes ({drawer_cnt * 100 // active_total}%) sit in 310/320 while {len(empty_custom)} custom domains are empty ({', '.join(empty_custom)}); pass explicit 'domain_code' from @T / TAXONOMY.json.")
    if mismatches:
        warnings.append(f"[MemoryHealth:TopicDomainMismatch] {len(mismatches)} active node(s) violate TAXONOMY.json topic bindings: {'; '.join(mismatches[:5])}.")
    return {"is_custom_taxonomy": tax["is_custom"], "official_total": off_total, "official_open": off_open, "official_closed": off_closed, "active_total": active_total, "drawer_310_320": drawer_cnt, "empty_custom_domains": empty_custom, "topic_domain_mismatches": mismatches, "warnings": warnings}
