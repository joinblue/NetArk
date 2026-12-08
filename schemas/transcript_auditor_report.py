#!/usr/bin/env python3
"""Markdown report formatters for NetArk AGY Transcript Auditor (specs 500_22 & 500_23)."""

from __future__ import annotations

from typing import Any, Dict, List


def _fmt_bust_line(bust: Dict[str, Any]) -> str:
    gap = bust.get("idle_gap_sec")
    cat = bust.get("bust_category") or bust.get("cause") or "unknown_bust"
    suffix = f", gap={gap:.0f}s]" if gap is not None else "]"
    return (
        f"  - Bust step {bust['step']}: dropped `{bust['dropped_tokens']:,}` "
        f"({bust['prev_ctx']:,} -> cache {bust['cache_read']:,}) [{cat}{suffix}"
    )


def _fmt_subagents(rep: Dict[str, Any]) -> List[str]:
    c = rep["combined"]
    out = [
        f"- **Combined (Main + {c['subagent_count']} Subagents)**: {c['calls']} calls "
        f"| Uncached In: `{c['uncached_in']:,}` | Cache Read: `{c['cache_read']:,}` (**{c['cache_hit_pct']}%**) "
        f"| Output: `{c['output']:,}` | Equiv: **`{c['equiv_cost']:,.0f}`** "
        f"(Sub Share `{c['subagent_equiv_share_pct']}%` | Sub Map Tax `{c['subagent_map_tax_chars']:,}` ch "
        f"/ ~`{c['subagent_map_tax_tokens']:,.0f}` tok)",
    ]
    for sa in rep["subagents"]:
        sm = sa["main"]
        out.append(
            f"  - Subagent `{sa['conv_id'][:8]}`: {sm['calls']} calls | Clean-In `{sm['clean_in']:,}` "
            f"| Cache `{sm['cache_read']:,}` ({sm['cache_hit_pct']}%) | Out `{sm['output']:,}` | Equiv `{sm['equiv_cost']:,.0f}`"
        )
    return out


def format_single_report(rep: Dict[str, Any]) -> str:
    """Format a single conversation audit report as Markdown."""
    m, c = rep["main"], rep["combined"]
    lines: List[str] = [
        f"# AGY Transcript Audit — `{rep['conv_id']}`\n",
        "## 1. Core Token & Cache Metrics (700_11 Cost Model: Cache 0.1x / Output 5x)",
        f"- **Main**: {m['calls']} calls | Uncached In: `{m['uncached_in']:,}` | Cache Read: `{m['cache_read']:,}` "
        f"(**{m['cache_hit_pct']}%**) | Output: `{m['output']:,}` | Equiv: **`{m['equiv_cost']:,.0f}`**",
        f"- **Context & Efficiency**: Peak Context `{m['max_ctx']:,}` | Avg New-In/Call `{m['avg_new_in_per_call']:,.1f}` "
        f"| Output Share `{m['output_cost_pct']}%` | Models: `{m['models']}`",
        f"- **Cache Busts (>5K)**: {len(m['cache_busts'])} events (Dropped `{m['cache_bust_dropped_tokens']:,}` tok = "
        f"`{m['cache_bust_cost_pct']}%` equiv; Idle-TTL `{m['idle_ttl_dropped_tokens']:,}`, "
        f"Active-Evict `{m['active_eviction_dropped_tokens']:,}`) | Compactions: {len(m['compactions'])}",
    ]
    if rep["subagents"]:
        lines.extend(_fmt_subagents(rep))
    lines.extend([
        "\n## 2. De-noised NetArk Evaluation Metrics",
        f"- **Main Clean-In**: `{m['clean_in']:,}` (`{m['clean_in_per_call']:,.1f}` / call | `{m['clean_in_per_output']:.2f}` / output)",
        f"- **Main NetArk Tax**: `{m['netark_tax_tokens']:,.1f}` tok (`{m['netark_tax_pct']:.2f}%` of clean-in)",
        f"- **Main Read vs Query**: `read_file`={m['read_file_count']} "
        f"(avg `{m['read_file_avg_chars']:,.1f}` chars) | `netark_query`={m['netark_query_count']}",
    ])
    if rep["subagents"]:
        lines.append(
            f"- **Combined De-noised**: Clean-In `{c['clean_in']:,}` (`{c['clean_in_per_call']:,.1f}`/call | "
            f"`{c['clean_in_per_output']:.2f}`/out) | Tax `{c['netark_tax_tokens']:,.1f}` (`{c['netark_tax_pct']:.2f}%`) "
            f"| `read_file`={c['read_file_count']} (avg `{c['read_file_avg_chars']:,.1f}`) | `netark_query`={c['netark_query_count']}"
        )
    lines.extend([
        "\n## 3. NetArk Hook & Guard Audit",
        f"- Codebook Map Injections: `{m['codebook_injections']}` "
        f"(Duplicates: `{m['codebook_duplicate_injections']}`, Total Chars: `{m['codebook_total_chars']:,}`)",
        f"- Guard Blocks Observed: `{m['guard_blocks'] or 'None'}`",
    ])
    lines.extend(_fmt_bust_line(b) for b in m["cache_busts"][:6])
    lines.append("\n## 4. Top Context Growth Attribution (Scale-to-Actual Calibrated Tokens)")
    lines.extend(f"- `{k}`: ~`{tok:,.0f}` tok ({m['attribution_chars'].get(k, 0):,} chars)" for k, tok in list(m["attribution_tokens"].items())[:8])
    return "\n".join(lines)


def _pct_delta(va: float, vb: float) -> str:
    return "N/A" if va == 0 else f"{(vb - va) / va * 100.0:+.1f}%"


def format_compare_report(a: Dict[str, Any], b: Dict[str, Any]) -> str:
    """Format an A/B conversation comparison report as a Markdown table."""
    ca, cb, ma, mb = a["combined"], b["combined"], a["main"], b["main"]
    d = _pct_delta
    rows = [
        ("Combined Calls (Main+Sub)", f"{ca['calls']}", f"{cb['calls']}", d(ca["calls"], cb["calls"])),
        ("Combined Equiv Cost (0.1x/5x)", f"{ca['equiv_cost']:,.0f}", f"{cb['equiv_cost']:,.0f}", d(ca["equiv_cost"], cb["equiv_cost"])),
        ("Combined Cache Hit Rate", f"{ca['cache_hit_pct']:.1f}%", f"{cb['cache_hit_pct']:.1f}%", f"{cb['cache_hit_pct'] - ca['cache_hit_pct']:+.1f}pp"),
        ("Combined Clean-In (Bust-Free)", f"{ca['clean_in']:,}", f"{cb['clean_in']:,}", d(ca["clean_in"], cb["clean_in"])),
        ("Combined Clean-In / Call", f"{ca['clean_in_per_call']:,.1f}", f"{cb['clean_in_per_call']:,.1f}", d(ca["clean_in_per_call"], cb["clean_in_per_call"])),
        ("Combined Clean-In / Output", f"{ca['clean_in_per_output']:.2f}", f"{cb['clean_in_per_output']:.2f}",
         d(ca["clean_in_per_output"], cb["clean_in_per_output"])),
        ("Combined NetArk Tax (% Clean)", f"{ca['netark_tax_tokens']:,.0f} ({ca['netark_tax_pct']:.1f}%)",
         f"{cb['netark_tax_tokens']:,.0f} ({cb['netark_tax_pct']:.1f}%)", f"{cb['netark_tax_pct'] - ca['netark_tax_pct']:+.1f}pp"),
        ("read_file Calls (Avg Chars)", f"{ca['read_file_count']} ({ca['read_file_avg_chars']:,.0f})",
         f"{cb['read_file_count']} ({cb['read_file_avg_chars']:,.0f})", d(ca["read_file_avg_chars"], cb["read_file_avg_chars"])),
        ("netark_query Calls", f"{ca['netark_query_count']}", f"{cb['netark_query_count']}", d(ca["netark_query_count"], cb["netark_query_count"])),
        ("Peak Context (Main)", f"{ma['max_ctx']:,}", f"{mb['max_ctx']:,}", d(ma["max_ctx"], mb["max_ctx"])),
        ("Codebook Injections (Dups)", f"{ma['codebook_injections']} ({ma['codebook_duplicate_injections']})",
         f"{mb['codebook_injections']} ({mb['codebook_duplicate_injections']})", "-"),
        ("Subagents Spawned", f"{ca['subagent_count']}", f"{cb['subagent_count']}", "-"),
    ]
    out = [
        f"# A/B Transcript Comparison: `{a['conv_id'][:8]}` (A) vs `{b['conv_id'][:8]}` (B)\n",
        "| Metric | Session A | Session B | Delta (B vs A) |",
        "| :--- | ---: | ---: | ---: |",
    ]
    out.extend(f"| {name} | {va} | {vb} | {dv} |" for name, va, vb, dv in rows)
    return "\n".join(out)


def format_list_report(data: Dict[str, Any]) -> str:
    """Format recent conversation list data as a Markdown table."""
    lines = [
        "| Conv ID | Calls | Clean-In/Call | Clean/Out | Tax % | RF(avg)/NQ | Cache Hit | Equiv Cost | Sub |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for it in data["items"]:
        lines.append(
            f"| `{it['conv_id']}` | {it['calls']} | {it['clean_in_per_call']:,.1f} "
            f"| {it['clean_in_per_output']:.2f} | {it['netark_tax_pct']:.1f}% "
            f"| {it['read_file_count']}({it['read_file_avg_chars']:,.0f})/{it['netark_query_count']} "
            f"| {it['cache_hit_pct']:.1f}% | {it['equiv_cost']:,.0f} | {it['subagent_count']} |"
        )
    return "\n".join(lines)
