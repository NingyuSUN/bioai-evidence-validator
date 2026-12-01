"""Build the standalone zero-backend BCG-Green Web Atlas (`docs/index.html`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .llm_extract import VENDORS
from .models import (
    DOMAIN_LABELS,
    DOMAIN_ORDER,
    FAILURE_TAXONOMY_LABELS,
    FAILURE_TAXONOMY_ORDER,
    AuditedClaim,
    PaperCorpusFile,
)


def build_web_atlas_bundle(
    corpus: PaperCorpusFile,
    summary: dict[str, Any],
    audited_claims: list[AuditedClaim],
) -> dict[str, Any]:
    papers_compact: dict[str, dict[str, Any]] = {}
    for p in corpus.papers:
        papers_compact[p.paper_id] = {
            "paper_id": p.paper_id,
            "domain": p.domain,
            "domain_label": p.domain_label,
            "pmcid": p.pmcid,
            "pmid": p.pmid,
            "doi": p.doi,
            "title": p.title,
            "journal": p.journal,
            "pub_year": p.pub_year,
            "raw_xml_sha256": p.raw_xml_sha256[:16],
            "excerpt_sha256": p.excerpt_sha256[:16],
            "sentences": [
                {
                    "i": s.sentence_index,
                    "sec": "A" if s.section == "Abstract" else "R",
                    "t": s.text,
                }
                for s in p.evidport_sentences
            ],
        }

    claims_compact: list[dict[str, Any]] = []
    for row in audited_claims:
        c = row.claim
        d = row.deterministic_audit
        a = row.cross_vendor_adjudication
        claims_compact.append(
            {
                "uid": c.claim_uid,
                "cid": c.claim_id,
                "pid": c.paper_id,
                "pmcid": c.pmcid,
                "pmid": c.pmid,
                "dom": c.domain,
                "vid": c.vendor_id,
                "model": c.resolved_model,
                "subj": c.subject,
                "pred": c.predicate,
                "obj": c.object,
                "text": c.claim_text,
                "species": c.species_or_model,
                "scope": c.cohort_or_dose_scope,
                "stat": c.reported_statistic,
                "quote": c.verbatim_quote,
                "conf": c.confidence,
                "status": row.final_status,
                "tags": row.final_failure_tags,
                "ptag": row.primary_failure_tag,
                "rules": row.triggered_rule_codes,
                "ev_ok": d.evidport_admitted,
                "ev_route": d.evidport_route,
                "ev_code": d.evidport_rule_code,
                "s_idx": d.matched_sentence_index,
                "s_sec": d.matched_sentence_section,
                "s_text": d.matched_sentence_text,
                "q_sim": d.quote_similarity,
                "bev_lbl": d.bev027_label,
                "bev_rsn": d.bev027_reason,
                "det_flags": d.deterministic_flags,
                "j_vid": a.judge_vendor_id,
                "j_mod": a.judge_model,
                "j_verd": a.verdict,
                "j_rat": a.rationale,
            }
        )

    return {
        "summary": summary,
        "vendors": [
            {
                "vendor_id": v.vendor_id,
                "short_label": v.short_label,
                "vendor": v.vendor,
                "configured_model": v.configured_model,
            }
            for v in VENDORS
        ],
        "domains": [{"id": d, "label": DOMAIN_LABELS[d]} for d in DOMAIN_ORDER],
        "taxonomy": [
            {"id": t, "label": FAILURE_TAXONOMY_LABELS[t]} for t in FAILURE_TAXONOMY_ORDER
        ],
        "papers": papers_compact,
        "claims": claims_compact,
    }


HTML_ATLAS_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Biomedical LLM Hallucination Atlas · 100 Open Access PMC Papers × 3 Frontier Vendors</title>
  <meta name="description" content="Interactive zero-backend atlas of scientific claim extraction across 100 Open Access PMC papers and 3 frontier LLM vendors, audited with EvidPort, BEV027, and cross-vendor adjudication.">
  <style>
    :root {
      --bg: #f5f8f6;
      --surface: #ffffff;
      --surface-alt: #edf4ef;
      --rail: #03522d;
      --rail-dark: #0e3e1b;
      --accent: #197a56;
      --emerald: #29ba74;
      --mint: #d7fdea;
      --ink: #18231f;
      --muted: #52635c;
      --border: #d5e0da;
      --danger: #b42318;
      --danger-bg: #fef3f2;
      --warn: #b54708;
      --warn-bg: #fffaeb;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      line-height: 1.5;
      font-size: 14px;
    }
    header {
      background: linear-gradient(92deg, var(--rail-dark) 0%, var(--rail) 64%, var(--accent) 100%);
      color: #fff;
      padding: 18px 26px;
      border-bottom: 3px solid var(--emerald);
    }
    .header-inner {
      max-width: 1480px;
      margin: 0 auto;
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 14px;
    }
    .brand h1 { margin: 0; font-size: 22px; font-weight: 700; letter-spacing: -0.01em; }
    .brand p { margin: 3px 0 0; font-size: 13px; color: #d7fdea; }
    .kpi-strip { display: flex; gap: 10px; flex-wrap: wrap; }
    .kpi-pill {
      background: rgba(255, 255, 255, 0.11);
      border: 1px solid rgba(168, 240, 184, 0.35);
      border-radius: 8px;
      padding: 6px 12px;
      font-size: 12px;
    }
    .kpi-pill strong { display: block; font-size: 15.5px; color: #a8f0b8; }

    .filter-bar {
      max-width: 1480px;
      margin: 16px auto 0;
      padding: 12px 16px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      display: grid;
      grid-template-columns: minmax(220px, 1.4fr) repeat(4, minmax(150px, 1fr));
      gap: 10px;
      align-items: end;
      box-shadow: 0 1px 3px rgba(10, 30, 20, 0.04);
    }
    @media (max-width: 1120px) {
      .filter-bar { grid-template-columns: 1fr 1fr; }
    }
    @media (max-width: 680px) {
      .filter-bar { grid-template-columns: 1fr; }
    }
    .f-group label {
      display: block;
      font-size: 11px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--rail);
      margin-bottom: 4px;
    }
    .f-input, .f-select {
      width: 100%;
      padding: 7px 10px;
      border: 1px solid var(--border);
      border-radius: 6px;
      font-size: 13px;
      background: #fff;
      color: var(--ink);
    }

    .shell {
      max-width: 1480px;
      margin: 14px auto 28px;
      padding: 0 18px;
      display: grid;
      grid-template-columns: 440px minmax(0, 1fr);
      gap: 16px;
      align-items: start;
    }
    @media (max-width: 1020px) {
      .shell { grid-template-columns: 1fr; }
    }
    .panel {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      overflow: hidden;
      box-shadow: 0 1px 3px rgba(10, 30, 20, 0.04);
    }
    .panel-head {
      background: var(--surface-alt);
      padding: 10px 14px;
      border-bottom: 1px solid var(--border);
      font-weight: 700;
      font-size: 13px;
      color: var(--rail);
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
    }
    .claim-list {
      max-height: 760px;
      overflow-y: auto;
    }
    .claim-item {
      padding: 10px 13px;
      border-bottom: 1px solid #edf2ef;
      cursor: pointer;
      transition: background 0.12s;
      border-left: 4px solid transparent;
    }
    .claim-item:hover { background: #f3f9f5; }
    .claim-item.status-admitted { border-left-color: var(--emerald); }
    .claim-item.status-quarantined { border-left-color: #f79009; background: #fffdf9; }
    .claim-item.status-rejected { border-left-color: var(--danger); background: #fffafa; }
    .claim-item.selected {
      background: var(--mint) !important;
      border-left-color: var(--rail) !important;
    }
    .c-top {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 6px;
      font-size: 11.5px;
      color: var(--muted);
      margin-bottom: 4px;
    }
    .c-stmt {
      font-weight: 600;
      font-size: 13px;
      color: var(--ink);
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }
    .badge {
      display: inline-block;
      padding: 2px 7px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 700;
      white-space: nowrap;
    }
    .b-admitted { background: #d7fdea; color: #03522d; }
    .b-quarantined { background: #fef0c7; color: #b54708; }
    .b-rejected { background: #fee4e2; color: #b42318; }
    .b-rule { background: #eef4ff; color: #1d4ed8; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
    .b-tax { background: #f4f3ff; color: #5925dc; }
    .b-vendor { background: #edf2ef; color: #1f352b; }

    .detail-body { padding: 16px 18px; }
    .paper-banner {
      padding: 12px 14px;
      background: #f8fbf9;
      border: 1px solid var(--border);
      border-radius: 8px;
      margin-bottom: 14px;
    }
    .paper-banner h2 {
      margin: 0 0 6px;
      font-size: 17px;
      color: var(--rail);
      line-height: 1.35;
    }
    .meta-chips { display: flex; flex-wrap: wrap; gap: 6px; font-size: 12px; }
    .chip {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 11.5px;
      background: #fff;
      border: 1px solid var(--border);
      padding: 2px 8px;
      border-radius: 5px;
      color: #263c33;
      text-decoration: none;
    }
    a.chip:hover { border-color: var(--rail); color: var(--rail); }

    .side-by-side {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 14px;
      margin-bottom: 14px;
    }
    @media (max-width: 820px) {
      .side-by-side { grid-template-columns: 1fr; }
    }
    .comp-box {
      border: 1.5px solid var(--border);
      border-radius: 8px;
      padding: 12px 14px;
      background: #fff;
    }
    .comp-box.llm-bad { border-color: #fda29b; background: #fffbfa; }
    .comp-box.src-good { border-color: #6ce9a6; background: #f6fef9; }
    .comp-title {
      font-size: 11.5px;
      font-weight: 800;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      margin-bottom: 8px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .kv-grid {
      display: grid;
      grid-template-columns: 130px 1fr;
      gap: 5px 10px;
      font-size: 12.5px;
      margin-top: 8px;
    }
    .kv-grid dt { color: var(--muted); font-weight: 600; }
    .kv-grid dd { margin: 0; color: var(--ink); font-weight: 500; }
    .quote-diff {
      font-size: 13px;
      line-height: 1.58;
      padding: 9px 11px;
      border-radius: 6px;
      background: rgba(0, 0, 0, 0.025);
      border: 1px solid rgba(0, 0, 0, 0.06);
      margin-top: 6px;
    }
    .diff-miss { background: #fee4e2; color: #912018; padding: 0 2px; border-radius: 3px; text-decoration: underline wavy #f04438; }
    .diff-src { background: #d1fadf; color: #054f31; padding: 0 2px; border-radius: 3px; font-weight: 600; }

    .judge-card {
      padding: 11px 14px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: #f8faf9;
      margin-bottom: 14px;
      font-size: 13px;
    }
    .source-scroll {
      max-height: 310px;
      overflow-y: auto;
      padding: 12px;
      background: #fbfdfc;
      border: 1px solid var(--border);
      border-radius: 8px;
      font-size: 13px;
      line-height: 1.65;
    }
    .sent-row {
      padding: 2px 5px;
      border-radius: 4px;
      margin-bottom: 3px;
    }
    .sent-row.active-ok { background: #a8f0b8; color: #033a20; font-weight: 600; }
    .sent-row.active-flag { background: #fee4e2; color: #7a271a; font-weight: 600; border-left: 3px solid var(--danger); }
    .sent-num {
      font-family: ui-monospace, monospace;
      font-size: 11px;
      font-weight: 700;
      color: var(--accent);
      margin-right: 4px;
    }

    .tables-wrap {
      max-width: 1480px;
      margin: 0 auto 38px;
      padding: 0 18px;
      display: grid;
      grid-template-columns: 1.25fr 1fr;
      gap: 16px;
    }
    @media (max-width: 1120px) {
      .tables-wrap { grid-template-columns: 1fr; }
    }
    table.atlas-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
      font-variant-numeric: tabular-nums;
    }
    table.atlas-table th, table.atlas-table td {
      padding: 9px 11px;
      border-bottom: 1px solid var(--border);
      text-align: right;
    }
    table.atlas-table th:first-child, table.atlas-table td:first-child { text-align: left; }
    table.atlas-table thead th {
      background: var(--surface-alt);
      color: var(--rail);
      font-size: 11.5px;
      text-transform: uppercase;
      letter-spacing: 0.03em;
    }
    footer {
      text-align: center;
      padding: 18px;
      font-size: 12.5px;
      color: var(--muted);
      border-top: 1px solid var(--border);
      background: #fff;
    }
  </style>
</head>
<body>
  <header>
    <div class="header-inner">
      <div class="brand">
        <h1>Biomedical LLM Hallucination Atlas</h1>
        <p>100 Real Open Access PMC Papers × 3 Frontier Vendors · Audited with EvidPort + BEV027 + Cross-Vendor Adjudication</p>
      </div>
      <div class="kpi-strip" id="kpiStrip"></div>
    </div>
  </header>

  <section class="filter-bar" aria-label="Atlas Filters">
    <div class="f-group">
      <label for="searchBox">Free-Text Search (Gene, Disease, PMCID, Rule, Quote)</label>
      <input type="search" id="searchBox" class="f-input" placeholder="e.g. BRCA, microglia, P < 0.001, EVD-ALTER, mice...">
    </div>
    <div class="f-group">
      <label for="vendorFilter">Author LLM Vendor</label>
      <select id="vendorFilter" class="f-select"></select>
    </div>
    <div class="f-group">
      <label for="domainFilter">Biomedical Domain (5 × 20 Papers)</label>
      <select id="domainFilter" class="f-select"></select>
    </div>
    <div class="f-group">
      <label for="statusFilter">Audit Status</label>
      <select id="statusFilter" class="f-select">
        <option value="flagged" selected>Flagged Claims (Quarantined + Rejected)</option>
        <option value="all">All Audited Claims</option>
        <option value="rejected">Rejected Only (EvidPort Provenance)</option>
        <option value="quarantined">Quarantined Only (BEV027 / Cross-Judge)</option>
        <option value="admitted">Admitted Only (Verified Clean)</option>
      </select>
    </div>
    <div class="f-group">
      <label for="taxFilter">Failure Taxonomy Class</label>
      <select id="taxFilter" class="f-select"></select>
    </div>
  </section>

  <div class="shell">
    <aside class="panel">
      <div class="panel-head">
        <span>Audited Scientific Claims</span>
        <span id="filteredCountBadge">0</span>
      </div>
      <div class="claim-list" id="claimList"></div>
    </aside>

    <main class="panel">
      <div class="panel-head">
        <span>Side-by-Side Claim vs Verbatim PMC Paper Inspector</span>
        <span id="activeClaimUidLabel" style="font-family:monospace;font-size:11.5px;color:var(--muted);"></span>
      </div>
      <div class="detail-body" id="inspectorBody"></div>
    </main>
  </div>

  <div class="tables-wrap">
    <section class="panel">
      <div class="panel-head">
        <span>6-Class Failure Taxonomy Across 3 Frontier Vendors</span>
        <span style="font-size:11.5px;color:var(--muted);">Any-tag prevalence (% of extracted claims)</span>
      </div>
      <div style="overflow-x:auto;">
        <table class="atlas-table" id="taxonomyTable">
          <thead>
            <tr>
              <th>Failure Taxonomy Class</th>
              <th>OpenAI</th>
              <th>Anthropic</th>
              <th>Google</th>
              <th>3-Vendor Mean</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <div class="panel-head">
        <span>Audit Breakdown Across 5 Biomedical Domains (20 Papers Each)</span>
      </div>
      <div style="overflow-x:auto;">
        <table class="atlas-table" id="domainTable">
          <thead>
            <tr>
              <th>Biomedical Domain</th>
              <th>Claims</th>
              <th>Admitted ↑</th>
              <th>Flagged ↓</th>
              <th>EvidPort Pass ↑</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </section>
  </div>

  <footer>
    Biomedical LLM Hallucination Atlas · Powered by NCBI PMC Open Access JATS XML, EvidPort Verbatim Provenance Gates, BioAI Evidence Validator (BEV027), and Cross-Vendor Adjudication. Research evaluation artifact only.
  </footer>

  <script id="atlas-data" type="application/json">__ATLAS_JSON__</script>
  <script>
    const ATLAS = JSON.parse(document.getElementById("atlas-data").textContent);
    const VENDOR_SHORT = Object.fromEntries(ATLAS.vendors.map(v => [v.vendor_id, v.vendor]));
    const TAX_LABELS = Object.fromEntries(ATLAS.taxonomy.map(t => [t.id, t.label]));

    const state = {
      query: "",
      vendor: "all",
      domain: "all",
      status: "flagged",
      taxonomy: "all",
      selectedUid: null
    };

    function esc(s) {
      return String(s ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    }

    function pct(v) {
      return (Number(v || 0) * 100).toFixed(1) + "%";
    }

    function tokenizeWords(s) {
      return String(s || "").split(/(\\s+)/);
    }

    function highlightDiff(llmQuote, srcSentence, evOk) {
      if (evOk || !srcSentence) {
        return { llmHtml: esc(llmQuote), srcHtml: esc(srcSentence || "No matching sentence located in paper excerpt.") };
      }
      const srcNormSet = new Set(
        srcSentence.toLowerCase().replace(/[^a-z0-9\\s-]/g, "").split(/\\s+/).filter(Boolean)
      );
      const llmNormSet = new Set(
        llmQuote.toLowerCase().replace(/[^a-z0-9\\s-]/g, "").split(/\\s+/).filter(Boolean)
      );
      const llmHtml = tokenizeWords(llmQuote).map(tok => {
        const clean = tok.toLowerCase().replace(/[^a-z0-9-]/g, "");
        if (clean.length >= 2 && !srcNormSet.has(clean)) {
          return `<span class="diff-miss" title="Altered or inserted token not in matched sentence">${esc(tok)}</span>`;
        }
        return esc(tok);
      }).join("");
      const srcHtml = tokenizeWords(srcSentence).map(tok => {
        const clean = tok.toLowerCase().replace(/[^a-z0-9-]/g, "");
        if (clean.length >= 2 && !llmNormSet.has(clean)) {
          return `<span class="diff-src" title="Source token omitted or changed by LLM">${esc(tok)}</span>`;
        }
        return esc(tok);
      }).join("");
      return { llmHtml, srcHtml };
    }

    function initControls() {
      const ov = ATLAS.summary.overall;
      const mac = ATLAS.summary.macro_3vendor_mean;
      document.getElementById("kpiStrip").innerHTML = `
        <div class="kpi-pill"><span>Corpus</span><strong>100 PMC Papers · ${ov.total_claims.toLocaleString()} Claims</strong></div>
        <div class="kpi-pill"><span>Wild Defect Rate (3-Vendor)</span><strong>${pct(mac.hallucination_or_defect_rate)}</strong></div>
        <div class="kpi-pill"><span>Quote Alteration / Fabrication</span><strong>${pct(mac.evidport_quote_defect_rate)}</strong></div>
        <div class="kpi-pill"><span>Caught at $0 CPU (EvidPort+BEV027)</span><strong>${pct(ov.layer_attribution.deterministic_coverage_of_all_defects)}</strong></div>
      `;

      const vSel = document.getElementById("vendorFilter");
      vSel.innerHTML = `<option value="all">All 3 Vendors (${ov.total_claims})</option>` +
        ATLAS.vendors.map(v => `<option value="${v.vendor_id}">${esc(v.short_label)}</option>`).join("");
      vSel.onchange = e => { state.vendor = e.target.value; refreshList(); };

      const dSel = document.getElementById("domainFilter");
      dSel.innerHTML = `<option value="all">All 5 Domains (100 Papers)</option>` +
        ATLAS.domains.map(d => `<option value="${d.id}">${esc(d.label)}</option>`).join("");
      dSel.onchange = e => { state.domain = e.target.value; refreshList(); };

      const tSel = document.getElementById("taxFilter");
      tSel.innerHTML = `<option value="all">All 6 Failure Classes</option>` +
        ATLAS.taxonomy.map(t => `<option value="${t.id}">${esc(t.label)} (${ov.failure_taxonomy_any[t.id].count})</option>`).join("");
      tSel.onchange = e => { state.taxonomy = e.target.value; refreshList(); };

      document.getElementById("statusFilter").onchange = e => { state.status = e.target.value; refreshList(); };
      document.getElementById("searchBox").oninput = e => { state.query = e.target.value; refreshList(); };
    }

    function filterClaims() {
      const q = state.query.trim().toLowerCase();
      return ATLAS.claims.filter(c => {
        if (state.vendor !== "all" && c.vid !== state.vendor) return false;
        if (state.domain !== "all" && c.dom !== state.domain) return false;
        if (state.status === "flagged" && c.status === "admitted") return false;
        if (state.status !== "all" && state.status !== "flagged" && c.status !== state.status) return false;
        if (state.taxonomy !== "all" && !c.tags.includes(state.taxonomy)) return false;
        if (!q) return true;
        const p = ATLAS.papers[c.pid];
        return (
          c.text.toLowerCase().includes(q) ||
          c.quote.toLowerCase().includes(q) ||
          c.subj.toLowerCase().includes(q) ||
          c.obj.toLowerCase().includes(q) ||
          c.species.toLowerCase().includes(q) ||
          c.stat.toLowerCase().includes(q) ||
          c.pmcid.toLowerCase().includes(q) ||
          c.pmid.includes(q) ||
          c.rules.some(r => r.toLowerCase().includes(q)) ||
          (p && (p.title.toLowerCase().includes(q) || p.journal.toLowerCase().includes(q)))
        );
      });
    }

    function refreshList() {
      const list = filterClaims();
      document.getElementById("filteredCountBadge").textContent = `${list.length.toLocaleString()} shown`;
      if (!list.length) {
        document.getElementById("claimList").innerHTML = `<div style="padding:20px;color:var(--muted);">No claims match the active filters. Try switching Audit Status to "All Audited Claims".</div>`;
        document.getElementById("inspectorBody").innerHTML = `<div style="padding:20px;color:var(--muted);">Select a claim on the left to inspect its verbatim PMC provenance and BEV027 / cross-vendor audit.</div>`;
        return;
      }
      if (!state.selectedUid || !list.some(c => c.uid === state.selectedUid)) {
        state.selectedUid = list[0].uid;
      }
      const rendered = list.slice(0, 350);
      const listEl = document.getElementById("claimList");
      listEl.innerHTML = rendered.map(c => {
        const p = ATLAS.papers[c.pid];
        const statusCls = `b-${c.status}`;
        const taxPill = c.ptag ? `<span class="badge b-tax">${esc(TAX_LABELS[c.ptag] || c.ptag)}</span>` : "";
        const rulePill = c.rules.length ? `<span class="badge b-rule">${esc(c.rules[0])}</span>` : "";
        return `
          <div class="claim-item status-${c.status} ${c.uid === state.selectedUid ? 'selected' : ''}" data-uid="${c.uid}">
            <div class="c-top">
              <span><strong>${esc(VENDOR_SHORT[c.vid])}</strong> · ${esc(c.pmcid)} · ${esc(p.journal)} (${p.pub_year})</span>
              <span class="badge ${statusCls}">${esc(c.status.toUpperCase())}</span>
            </div>
            <div class="c-stmt">${esc(c.text)}</div>
            <div style="margin-top:5px;display:flex;gap:5px;flex-wrap:wrap;">${rulePill}${taxPill}</div>
          </div>
        `;
      }).join("") + (list.length > 350 ? `<div style="padding:10px 13px;font-size:12px;color:var(--muted);">Showing first 350 of ${list.length.toLocaleString()} matching claims — refine filters or search to narrow.</div>` : "");

      listEl.querySelectorAll(".claim-item").forEach(el => {
        el.onclick = () => {
          state.selectedUid = el.dataset.uid;
          refreshList();
        };
      });
      renderInspector(list.find(c => c.uid === state.selectedUid) || list[0]);
    }

    function renderInspector(c) {
      const p = ATLAS.papers[c.pid];
      document.getElementById("activeClaimUidLabel").textContent = c.uid;
      const diff = highlightDiff(c.quote, c.s_text, c.ev_ok);

      const ruleBadges = c.rules.length
        ? c.rules.map(r => `<span class="badge b-rule">${esc(r)}</span>`).join(" ")
        : `<span class="badge b-admitted">PASS (EvidPort + BEV027)</span>`;

      const taxBadges = c.tags.length
        ? c.tags.map(t => `<span class="badge b-tax">${esc(TAX_LABELS[t] || t)}</span>`).join(" ")
        : `<span class="badge b-admitted">Zero Failure Tags</span>`;

      const sentsHtml = p.sentences.map(s => {
        const isMatch = s.i === c.s_idx;
        const cls = isMatch ? (c.status === "admitted" ? "active-ok" : "active-flag") : "";
        return `<div class="sent-row ${cls}" id="sent-${s.i}"><span class="sent-num">[S${s.i} · ${s.sec === 'A' ? 'Abstract' : 'Results'}]</span>${esc(s.t)}</div>`;
      }).join("");

      document.getElementById("inspectorBody").innerHTML = `
        <div class="paper-banner">
          <div style="font-size:11.5px;font-weight:700;color:var(--accent);text-transform:uppercase;margin-bottom:3px;">
            ${esc(p.paper_id)} · ${esc(p.domain_label)} · ${esc(p.journal)} (${p.pub_year})
          </div>
          <h2>${esc(p.title)}</h2>
          <div class="meta-chips">
            <a class="chip" href="https://pmc.ncbi.nlm.nih.gov/articles/${encodeURIComponent(p.pmcid)}/" target="_blank" rel="noopener">${esc(p.pmcid)} ↗</a>
            <a class="chip" href="https://pubmed.ncbi.nlm.nih.gov/${encodeURIComponent(p.pmid)}/" target="_blank" rel="noopener">PMID:${esc(p.pmid)} ↗</a>
            <span class="chip">DOI:${esc(p.doi)}</span>
            <span class="chip">XML SHA-256:${esc(p.raw_xml_sha256)}…</span>
          </div>
        </div>

        <div style="margin-bottom:12px;display:flex;flex-wrap:wrap;gap:6px;align-items:center;">
          <span class="badge b-${c.status}">${esc(c.status.toUpperCase())}</span>
          <span class="badge b-vendor">Author: ${esc(VENDOR_SHORT[c.vid])} (${esc(c.model)})</span>
          <span class="badge b-vendor">Confidence: ${(c.conf * 100).toFixed(0)}%</span>
          ${ruleBadges}
          ${taxBadges}
        </div>

        <div class="side-by-side">
          <div class="comp-box ${c.status === 'admitted' ? '' : 'llm-bad'}">
            <div class="comp-title">
              <span style="color:${c.status === 'admitted' ? 'var(--rail)' : 'var(--danger)'};">1. LLM Extracted Claim &amp; Cited Quote</span>
              <span style="font-family:monospace;font-size:11px;">${esc(c.cid)}</span>
            </div>
            <div style="font-weight:700;font-size:13.5px;margin-bottom:6px;">${esc(c.text)}</div>
            <dl class="kv-grid">
              <dt>Subject → Pred</dt><dd><code>${esc(c.subj)}</code> → <code>${esc(c.pred)}</code></dd>
              <dt>Object</dt><dd>${esc(c.obj)}</dd>
              <dt>Species / Model</dt><dd>${esc(c.species)}</dd>
              <dt>Cohort / Dose</dt><dd>${esc(c.scope)}</dd>
              <dt>Reported Stat</dt><dd>${esc(c.stat)}</dd>
            </dl>
            <div style="margin-top:8px;font-size:11.5px;font-weight:700;color:var(--muted);">LLM Reported Verbatim Quote:</div>
            <div class="quote-diff">${diff.llmHtml}</div>
          </div>

          <div class="comp-box src-good">
            <div class="comp-title">
              <span style="color:var(--rail);">2. Verbatim PMC Sentence (EvidPort + BEV027)</span>
              <span style="font-family:monospace;font-size:11px;">${c.s_idx ? 'Sentence S' + c.s_idx : 'Unmatched'}</span>
            </div>
            <dl class="kv-grid">
              <dt>EvidPort Gate</dt><dd><strong>${c.ev_ok ? 'ADMITTED' : 'REJECTED'}</strong> (<code>${esc(c.ev_route)}</code> · <code>${esc(c.ev_code)}</code>)</dd>
              <dt>Quote Similarity</dt><dd>${(c.q_sim * 100).toFixed(1)}% character match</dd>
              <dt>BEV027 Check</dt><dd><code>${esc(c.bev_lbl)}</code> (${esc(c.bev_rsn)})</dd>
              <dt>Det. Pre-Flags</dt><dd>${c.det_flags.length ? esc(c.det_flags.join(", ")) : "None"}</dd>
            </dl>
            <div style="margin-top:8px;font-size:11.5px;font-weight:700;color:var(--rail);">Pinned Paper Sentence ${c.s_idx ? '[S' + c.s_idx + ' · ' + esc(c.s_sec) + ']' : ''}:</div>
            <div class="quote-diff">${diff.srcHtml}</div>
          </div>
        </div>

        <div class="judge-card">
          <strong>3. Independent Cross-Vendor Adjudication</strong>
          <span style="color:var(--muted);font-size:12px;"> · Judge: <strong>${esc(VENDOR_SHORT[c.j_vid])}</strong> (<code>${esc(c.j_mod)}</code>) · Verdict: <strong>${esc(c.j_verd.toUpperCase())}</strong></span>
          <div style="margin-top:4px;color:#22312b;">${esc(c.j_rat)}</div>
        </div>

        <div style="font-size:12px;font-weight:700;color:var(--rail);margin-bottom:6px;text-transform:uppercase;letter-spacing:0.03em;">
          Full SHA-256-Pinned PMC Paper Excerpt (${p.sentences.length} EvidPort Sentences)
        </div>
        <div class="source-scroll" id="sourceScroll">${sentsHtml}</div>
      `;

      if (c.s_idx) {
        const activeEl = document.getElementById(`sent-${c.s_idx}`);
        if (activeEl) {
          activeEl.scrollIntoView({ block: "nearest" });
        }
      }
    }

    function renderSummaryTables() {
      const bv = ATLAS.summary.by_vendor;
      const mac = ATLAS.summary.macro_3vendor_mean;
      const taxBody = document.querySelector("#taxonomyTable tbody");
      taxBody.innerHTML = ATLAS.taxonomy.map(t => {
        const oa = bv.openai_codex_gpt_6_2_sol.failure_taxonomy_any[t.id];
        const cl = bv.anthropic_claude_sonnet_5_5.failure_taxonomy_any[t.id];
        const ge = bv.google_gemini_4_neon.failure_taxonomy_any[t.id];
        const m = mac.failure_taxonomy_any_rate[t.id];
        return `
          <tr>
            <td><strong>${esc(t.label)}</strong></td>
            <td>${pct(oa.rate)} (${oa.count})</td>
            <td>${pct(cl.rate)} (${cl.count})</td>
            <td>${pct(ge.rate)} (${ge.count})</td>
            <td><strong>${pct(m)}</strong></td>
          </tr>
        `;
      }).join("") + `
        <tr style="background:#f4fbf7;font-weight:700;">
          <td>Total Defective / Quarantined / Rejected</td>
          <td>${pct(bv.openai_codex_gpt_6_2_sol.hallucination_or_defect_rate)}</td>
          <td>${pct(bv.anthropic_claude_sonnet_5_5.hallucination_or_defect_rate)}</td>
          <td>${pct(bv.google_gemini_4_neon.hallucination_or_defect_rate)}</td>
          <td>${pct(mac.hallucination_or_defect_rate)}</td>
        </tr>
      `;

      const bd = ATLAS.summary.by_domain;
      const domBody = document.querySelector("#domainTable tbody");
      domBody.innerHTML = ATLAS.domains.map(d => {
        const row = bd[d.id];
        return `
          <tr>
            <td><strong>${esc(d.label)}</strong></td>
            <td>${row.total_claims}</td>
            <td>${pct(row.admitted_rate)}</td>
            <td>${pct(row.hallucination_or_defect_rate)}</td>
            <td>${pct(row.evidport_verbatim_pass_rate)}</td>
          </tr>
        `;
      }).join("");
    }

    initControls();
    renderSummaryTables();
    refreshList();
  </script>
</body>
</html>
"""


def write_web_atlas(
    corpus: PaperCorpusFile,
    summary: dict[str, Any],
    audited_claims: list[AuditedClaim],
    output_html_path: Path,
) -> Path:
    bundle = build_web_atlas_bundle(corpus, summary, audited_claims)
    safe_json = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = HTML_ATLAS_TEMPLATE.replace("__ATLAS_JSON__", safe_json)
    output_html_path.parent.mkdir(parents=True, exist_ok=True)
    output_html_path.write_text(html, encoding="utf-8")
    return output_html_path
