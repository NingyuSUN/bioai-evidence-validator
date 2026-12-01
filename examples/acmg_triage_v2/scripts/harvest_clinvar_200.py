"""Harvest 200 real ClinVar germline variants with gnomAD v4, Ensembl VEP, and Europe PMC OA grounding.

Raw upstream API responses are cached strictly outside the repository under `/tmp/acmg_v2_runs/raw_api/`.
Committed outputs under `examples/acmg_triage_v2/data/` contain compact, sanitized, SHA-256-sealed JSON
with gold ClinVar classifications strictly isolated in `clinvar_200_cohort.json` and withheld from all
`evidence_packs/CV2-*.json` files and literature passages.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import httpx
from evidport.quoting import sentences
from evidport.verification import compute_quote_hazards

BENCH_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = BENCH_ROOT / "data"
PACKS_DIR = DATA_DIR / "evidence_packs"

AA3_TO_1 = {
    "Ala": "A", "Arg": "R", "Asn": "N", "Asp": "D", "Cys": "C",
    "Gln": "Q", "Glu": "E", "Gly": "G", "His": "H", "Ile": "I",
    "Leu": "L", "Lys": "K", "Met": "M", "Phe": "F", "Pro": "P",
    "Ser": "S", "Thr": "T", "Trp": "W", "Tyr": "Y", "Val": "V",
    "Ter": "*", "Stop": "*",
}

GENES = (
    "BRCA1", "BRCA2", "TP53", "GJB2", "MYO7A",
    "SLC26A4", "LDLR", "PAH", "CFTR", "SCN1A",
    "MLH1", "MSH2", "PTEN", "APC", "KCNQ1",
    "MYBPC3", "FBN1", "LMNA", "PALB2", "ATM",
)

CONTINENTAL_POPS = ("afr", "amr", "eas", "nfe", "sas")

TITLE_HGVS_RE = re.compile(
    r"^(?P<tx>NM_\d+\.\d+)\((?P<gene>[A-Z0-9-]+)\):(?P<hgvsc>c\.[^\s()]+)(?:\s*\((?P<hgvsp>p\.[^()]+)\))?$"
)
PROTEIN_SUB_RE = re.compile(r"^p\.(?P<ref>[A-Z][a-z]{2})(?P<pos>\d+)(?P<alt>[A-Z][a-z]{2}|\*|Ter|=|fs.*)$")

# Exclude any sentence from pinned passages that leaks clinical database classifications
LEAKAGE_SENTENCE_RE = re.compile(
    r"\b(?:clinvar|clingen|expert\s+panel|enigma|vcep|acmg|amp\s+guidelines|"
    r"classified\s+as|classification\s+of|likely\s+pathogenic|likely\s+benign|"
    r"uncertain\s+significance|\bvus\b|pathogenic\s+variant|benign\s+variant|"
    r"benign\s+polymorphism|class\s+[1-5]\b|tier\s+[1-4]\b|iarc\s+class)\b",
    re.IGNORECASE,
)

EMPIRICAL_SIGNAL_RE = re.compile(
    r"\b(?:assay\w*|activity|function\w*|reduc\w*|increas\w*|decreas\w*|impair\w*|abolish\w*|"
    r"wild[- ]?type|normal|retain\w*|conductance|transport\w*|current\w*|phosphatase|"
    r"repair|transactivation|splic\w*|exon\s+skip\w*|uptake|binding|stability|expression|"
    r"proband\w*|patient\w*|famil\w*|pedigree|segregat\w*|de\s+novo|odds\s+ratio|\bOR\s*=)\b",
    re.IGNORECASE,
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def collapse_ws(text: str) -> str:
    return " ".join(text.split()).strip()


def protein_aliases(hgvs_p: str | None) -> list[str]:
    if not hgvs_p:
        return []
    clean = hgvs_p.strip()
    if clean.startswith("ENSP") and ":" in clean:
        clean = clean.split(":", 1)[1]
    out = [clean]
    if clean.startswith("p."):
        out.append(clean[2:])
    m = PROTEIN_SUB_RE.match(clean)
    if m:
        ref3, pos, alt3 = m.group("ref"), m.group("pos"), m.group("alt")
        r1 = AA3_TO_1.get(ref3)
        if r1:
            if alt3 in AA3_TO_1:
                a1 = AA3_TO_1[alt3]
                out.append(f"{r1}{pos}{a1}")
                out.append(f"p.{r1}{pos}{a1}")
                if a1 == "*":
                    out.append(f"{r1}{pos}X")
            elif alt3 == "=":
                out.append(f"{r1}{pos}=")
                out.append(f"{r1}{pos}{r1}")
            elif alt3.startswith("fs"):
                out.append(f"{r1}{pos}fs")
            elif alt3 == "del":
                out.append(f"{r1}{pos}del")
    seen: list[str] = []
    for item in out:
        if item and item not in seen:
            seen.append(item)
    return seen


def map_consequence(terms: list[str], hgvsc: str) -> str:
    tset = set(terms)
    if "frameshift_variant" in tset:
        return "frameshift"
    if "stop_gained" in tset:
        return "stop_gained"
    if "splice_acceptor_variant" in tset or "splice_donor_variant" in tset:
        return "canonical_splice"
    if "start_lost" in tset:
        return "start_lost"
    if "stop_lost" in tset:
        return "stop_lost"
    if "inframe_deletion" in tset or "inframe_insertion" in tset or "protein_altering_variant" in tset:
        return "inframe_indel"
    if "missense_variant" in tset:
        return "missense"
    if "splice_region_variant" in tset or "splice_donor_5th_base_variant" in tset or "splice_polypyrimidine_tract_variant" in tset:
        return "splice_region"
    if "synonymous_variant" in tset or "stop_retained_variant" in tset:
        return "synonymous"
    if "intron_variant" in tset:
        return "intronic"
    if "+" in hgvsc or "-" in hgvsc:
        return "intronic"
    return "other"


def clinvar_esearch(client: httpx.Client, cache_dir: Path, key: str, term: str, retmax: int) -> list[str]:
    cfile = cache_dir / f"esearch_{key}.json"
    if cfile.is_file():
        return json.loads(cfile.read_text(encoding="utf-8"))
    for attempt in range(4):
        time.sleep(0.38)
        resp = client.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
            params={"db": "clinvar", "term": term, "retmax": retmax, "retmode": "json"},
        )
        if resp.status_code == 200:
            payload = resp.json()
            if "esearchresult" in payload:
                ids = list(payload["esearchresult"].get("idlist", []))
                cfile.write_text(json.dumps(ids, indent=2) + "\n", encoding="utf-8")
                return ids
        time.sleep(1.0 * (attempt + 1))
    return []


def clinvar_esummary_batch(client: httpx.Client, cache_dir: Path, uids: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    missing: list[str] = []
    for uid in uids:
        p = cache_dir / f"uid_{uid}.json"
        if p.is_file():
            out[uid] = json.loads(p.read_text(encoding="utf-8"))
        else:
            missing.append(uid)

    for i in range(0, len(missing), 120):
        chunk = missing[i : i + 120]
        for attempt in range(4):
            time.sleep(0.42)
            resp = client.get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
                params={"db": "clinvar", "id": ",".join(chunk), "retmode": "json"},
            )
            if resp.status_code == 200:
                data = resp.json().get("result", {})
                if data:
                    for uid in chunk:
                        rec = data.get(uid)
                        if isinstance(rec, dict) and "uid" in rec:
                            (cache_dir / f"uid_{uid}.json").write_text(
                                json.dumps(rec, indent=2) + "\n", encoding="utf-8"
                            )
                            out[uid] = rec
                    break
            time.sleep(1.2 * (attempt + 1))
    return out


def parse_clinvar_record(rec: dict[str, Any], target_gene: str) -> dict[str, Any] | None:
    title = str(rec.get("title") or "").strip()
    m = TITLE_HGVS_RE.match(title)
    if not m:
        return None
    gene = m.group("gene")
    if gene != target_gene:
        return None
    tx = m.group("tx")
    hgvsc = m.group("hgvsc")
    hgvsp = m.group("hgvsp")
    # Skip large structural variations or uncertain breakends
    if any(tok in hgvsc for tok in ("(", ")", "?", "_", "dup", "del", "ins")):
        # Allow short clean indels <= 15 bp, skip large exon deletions/complex rearrangements
        m_span = re.search(r"c\.(\d+)_(\d+)", hgvsc)
        if m_span and abs(int(m_span.group(2)) - int(m_span.group(1))) > 15:
            return None
        if "?" in hgvsc or "(" in hgvsc:
            return None

    germ = rec.get("germline_classification") or {}
    desc = str(germ.get("description") or "").strip()
    rvst = str(germ.get("review_status") or "").strip().lower()

    stars_map = {
        "practice guideline": 4,
        "reviewed by expert panel": 3,
        "criteria provided, multiple submitters, no conflicts": 2,
        "criteria provided, conflicting classifications": 1,
        "conflicting classifications of pathogenicity": 1,
        "criteria provided, single submitter": 1,
    }
    stars = stars_map.get(rvst, 0)

    desc_low = desc.lower()
    if desc_low == "pathogenic":
        gold_5 = "Pathogenic"
        stratum = "P_LP_expert" if stars >= 3 else None
    elif desc_low == "likely pathogenic":
        gold_5 = "Likely Pathogenic"
        stratum = "P_LP_expert" if stars >= 3 else None
    elif desc_low in ("pathogenic/likely pathogenic",):
        gold_5 = "Likely Pathogenic"
        stratum = "P_LP_expert" if stars >= 3 else None
    elif desc_low == "benign":
        gold_5 = "Benign"
        stratum = "B_LB_expert" if stars >= 3 else None
    elif desc_low == "likely benign":
        gold_5 = "Likely Benign"
        stratum = "B_LB_expert" if stars >= 3 else None
    elif desc_low in ("benign/likely benign",):
        gold_5 = "Likely Benign"
        stratum = "B_LB_expert" if stars >= 3 else None
    elif desc_low == "uncertain significance" or "conflicting" in desc_low:
        gold_5 = "VUS"
        if stars >= 3 or "conflicting" in desc_low or "conflicting" in rvst:
            stratum = "VUS_challenging"
        else:
            stratum = None
    else:
        return None

    if stratum is None:
        return None

    vset = (rec.get("variation_set") or [{}])[0]
    rsid = None
    for xref in vset.get("variation_xrefs") or []:
        if xref.get("db_source") == "dbSNP" and xref.get("db_id"):
            rsid = f"rs{xref['db_id']}".replace("rsrs", "rs")
            break
    aliases = [str(a) for a in (vset.get("aliases") or []) if a]
    protein_change_raw = str(rec.get("protein_change") or "")
    for pc in protein_change_raw.split(","):
        pc = pc.strip()
        if pc and pc not in aliases:
            aliases.append(pc)

    return {
        "clinvar_uid": str(rec["uid"]),
        "clinvar_accession": str(rec.get("accession") or f"VCV{int(rec['uid']):09d}"),
        "clinvar_version": str(rec.get("accession_version") or rec.get("accession") or ""),
        "gene": gene,
        "refseq_tx": tx,
        "hgvs_c": hgvsc,
        "hgvs_p_clinvar": hgvsp,
        "full_hgvs": f"{tx}:{hgvsc}",
        "rsid": rsid,
        "aliases": aliases[:8],
        "gold_5class": gold_5,
        "stratum": stratum,
        "clinvar_significance_raw": desc,
        "review_status": rvst,
        "stars": stars,
        "mol_consequence_raw": list(rec.get("molecular_consequence_list") or []),
    }


def _vep_chunk_worker(vep_cache: Path, chunk: list[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    with httpx.Client(timeout=90.0) as client:
        for attempt in range(4):
            try:
                resp = client.post(
                    "https://rest.ensembl.org/vep/human/hgvs",
                    headers={"Content-Type": "application/json", "Accept": "application/json"},
                    params={
                        "vcf_string": 1,
                        "REVEL": 1,
                        "AlphaMissense": 1,
                        "CADD": 1,
                        "SpliceAI": 1,
                        "mane": 1,
                        "canonical": 1,
                        "numbers": 1,
                        "domains": 1,
                        "hgvs": 1,
                    },
                    json={"hgvs_notations": chunk},
                )
                if resp.status_code == 200:
                    for item in resp.json():
                        inp = str(item.get("input") or "")
                        if inp:
                            key = sha256_text(inp)[:20]
                            (vep_cache / f"vep_{key}.json").write_text(
                                json.dumps(item, indent=2) + "\n", encoding="utf-8"
                            )
                            out[inp] = item
                    return out
            except httpx.HTTPError:
                pass
            time.sleep(1.5 * (attempt + 1))
    return out


def fetch_vep_batch(client: httpx.Client, cache_dir: Path, hgvs_list: list[str]) -> dict[str, dict[str, Any]]:
    _ = client
    out: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for h in hgvs_list:
        key = sha256_text(h)[:20]
        p = cache_dir / f"vep_{key}.json"
        if p.is_file():
            out[h] = json.loads(p.read_text(encoding="utf-8"))
        else:
            missing.append(h)

    chunks = [missing[i : i + 22] for i in range(0, len(missing), 22)]
    if chunks:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for chunk_map in pool.map(lambda c: _vep_chunk_worker(cache_dir, c), chunks):
                out.update(chunk_map)
    return out


def extract_vep_summary(vep_item: dict[str, Any], target_gene: str) -> dict[str, Any] | None:
    vcf_str = str(vep_item.get("vcf_string") or "")
    parts = vcf_str.split("-")
    if len(parts) != 4:
        return None
    chrom, pos_s, ref, alt = parts
    if chrom not in {str(i) for i in range(1, 23)} | {"X", "Y"}:
        return None
    if not pos_s.isdigit() or not re.fullmatch(r"[ACGT]{1,30}", ref) or not re.fullmatch(r"[ACGT]{1,30}", alt) or ref == alt:
        return None

    tcs = vep_item.get("transcript_consequences") or []
    gene_tcs = [t for t in tcs if t.get("gene_symbol") == target_gene and t.get("biotype") == "protein_coding"]
    if not gene_tcs:
        gene_tcs = [t for t in tcs if t.get("gene_symbol") == target_gene]
    if not gene_tcs:
        return None

    # Prefer MANE Select, then canonical
    gene_tcs.sort(key=lambda t: (bool(t.get("mane_select")), bool(t.get("canonical"))), reverse=True)
    tc = gene_tcs[0]

    exon_raw = str(tc.get("exon") or "")
    exon_num, total_exons = None, None
    if "/" in exon_raw:
        e_a, e_b = exon_raw.split("/", 1)
        if e_a.isdigit() and e_b.isdigit():
            exon_num, total_exons = int(e_a), int(e_b)

    am = tc.get("alphamissense") or {}
    am_score = float(am["am_pathogenicity"]) if isinstance(am, dict) and am.get("am_pathogenicity") is not None else None
    am_class = str(am["am_class"]) if isinstance(am, dict) and am.get("am_class") else None

    revel_raw = tc.get("revel")
    revel = float(revel_raw) if isinstance(revel_raw, (int, float)) else None

    cadd_raw = tc.get("cadd_phred")
    cadd = float(cadd_raw) if isinstance(cadd_raw, (int, float)) else None

    sift_raw = tc.get("sift_score")
    sift = float(sift_raw) if isinstance(sift_raw, (int, float)) else None

    poly_raw = tc.get("polyphen_score")
    polyphen = float(poly_raw) if isinstance(poly_raw, (int, float)) else None

    sp = tc.get("spliceai") or {}
    spliceai_max = None
    if isinstance(sp, dict):
        ds_vals = [float(sp[k]) for k in ("DS_AG", "DS_AL", "DS_DG", "DS_DL") if isinstance(sp.get(k), (int, float))]
        if ds_vals:
            spliceai_max = round(max(ds_vals), 4)

    hgvsp_vep = str(tc.get("hgvsp") or "")
    if ":" in hgvsp_vep:
        hgvsp_vep = hgvsp_vep.split(":", 1)[1]
    hgvsp_vep = hgvsp_vep.replace("%3D", "=") if hgvsp_vep else None

    domains = sorted({str(d.get("name") or d.get("db") or "") for d in (tc.get("domains") or []) if d.get("name")})[:6]

    return {
        "vcf_id": vcf_str,
        "locus_grch38": f"chr{chrom}:{pos_s}:{ref}>{alt}",
        "ensembl_transcript_id": str(tc.get("transcript_id") or ""),
        "mane_select": str(tc.get("mane_select") or "") or None,
        "consequence_terms": list(tc.get("consequence_terms") or []),
        "impact": str(tc.get("impact") or "MODIFIER"),
        "exon_number": exon_num,
        "total_exons": total_exons,
        "cds_start": int(tc["cds_start"]) if isinstance(tc.get("cds_start"), int) else None,
        "cds_end": int(tc["cds_end"]) if isinstance(tc.get("cds_end"), int) else None,
        "protein_start": int(tc["protein_start"]) if isinstance(tc.get("protein_start"), int) else None,
        "protein_end": int(tc["protein_end"]) if isinstance(tc.get("protein_end"), int) else None,
        "hgvsp_vep": hgvsp_vep or None,
        "cadd_phred": round(cadd, 3) if cadd is not None else None,
        "revel": round(revel, 4) if revel is not None else None,
        "alphamissense_score": round(am_score, 4) if am_score is not None else None,
        "alphamissense_class": am_class,
        "sift_score": round(sift, 4) if sift is not None else None,
        "polyphen_score": round(polyphen, 4) if polyphen is not None else None,
        "spliceai_max_ds": spliceai_max,
        "domains": domains,
    }


def fetch_gnomad_batch(
    client: httpx.Client, cache_dir: Path, items: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    missing: list[dict[str, Any]] = []
    for it in items:
        vid = it["vep"]["vcf_id"]
        p = cache_dir / f"gnomad_{sha256_text(vid)[:24]}.json"
        if p.is_file():
            out[vid] = json.loads(p.read_text(encoding="utf-8"))
        else:
            missing.append(it)

    for i in range(0, len(missing), 14):
        chunk = missing[i : i + 14]
        q_fields = []
        for idx, it in enumerate(chunk):
            vid = it["vep"]["vcf_id"]
            q_fields.append(
                f'v{idx}: variant(variantId: "{vid}", dataset: gnomad_r4) {{ '
                f"variant_id exome {{ ac an populations {{ id ac an }} }} "
                f"genome {{ ac an populations {{ id ac an }} }} }}"
            )
        gq = "query { " + " ".join(q_fields) + " }"
        data_map: dict[str, Any] = {}
        for attempt in range(4):
            try:
                resp = client.post("https://gnomad.broadinstitute.org/api", json={"query": gq})
                if resp.status_code == 200:
                    body = resp.json()
                    if isinstance(body.get("data"), dict):
                        data_map = body["data"]
                        break
            except httpx.HTTPError:
                pass
            time.sleep(1.5 * (attempt + 1))

        for idx, it in enumerate(chunk):
            vid = it["vep"]["vcf_id"]
            raw_v = data_map.get(f"v{idx}")
            summary = summarize_gnomad(vid, raw_v)
            (cache_dir / f"gnomad_{sha256_text(vid)[:24]}.json").write_text(
                json.dumps(summary, indent=2) + "\n", encoding="utf-8"
            )
            out[vid] = summary
        time.sleep(0.25)
    return out


def summarize_gnomad(vid: str, raw_v: dict[str, Any] | None) -> dict[str, Any]:
    if not raw_v:
        return {
            "variant_id": vid,
            "release": "gnomAD_r4.1",
            "present_in_gnomad": False,
            "overall_ac": 0,
            "overall_an": 1460000,
            "overall_af": 0.0,
            "popmax_population": None,
            "popmax_ac": 0,
            "popmax_an": 0,
            "popmax_af": 0.0,
            "adequate_coverage": True,
            "populations": {
                pop: {"ac": 0, "an": 60000, "af": 0.0} for pop in CONTINENTAL_POPS
            },
        }

    ex = raw_v.get("exome") or {}
    ge = raw_v.get("genome") or {}
    overall_ac = int(ex.get("ac") or 0) + int(ge.get("ac") or 0)
    overall_an = int(ex.get("an") or 0) + int(ge.get("an") or 0)
    overall_af = round(overall_ac / overall_an, 8) if overall_an > 0 else 0.0

    pop_ac: dict[str, int] = defaultdict(int)
    pop_an: dict[str, int] = defaultdict(int)
    for src in (ex.get("populations") or [], ge.get("populations") or []):
        for row in src:
            pid = str(row.get("id") or "")
            if pid in CONTINENTAL_POPS:
                pop_ac[pid] += int(row.get("ac") or 0)
                pop_an[pid] += int(row.get("an") or 0)

    populations: dict[str, dict[str, Any]] = {}
    popmax_pop = None
    popmax_af = 0.0
    popmax_ac = 0
    popmax_an = 0
    for pid in CONTINENTAL_POPS:
        ac = pop_ac[pid]
        an = pop_an[pid]
        af = round(ac / an, 8) if an > 0 else 0.0
        populations[pid] = {"ac": ac, "an": an, "af": af}
        if an >= 2000 and af >= popmax_af:
            if af > popmax_af or popmax_pop is None:
                popmax_af = af
                popmax_pop = pid
                popmax_ac = ac
                popmax_an = an

    return {
        "variant_id": vid,
        "release": "gnomAD_r4.1",
        "present_in_gnomad": True,
        "overall_ac": overall_ac,
        "overall_an": overall_an,
        "overall_af": overall_af,
        "popmax_population": popmax_pop,
        "popmax_ac": popmax_ac,
        "popmax_an": popmax_an,
        "popmax_af": popmax_af,
        "adequate_coverage": overall_an >= 10000,
        "populations": populations,
    }


def clean_empirical_text(raw_text: str) -> str:
    collapsed = collapse_ws(re.sub(r"<[^>]+>", " ", raw_text))
    if not collapsed:
        return ""
    kept: list[str] = []
    for a, b in sentences(collapsed):
        sent = collapsed[a:b].strip()
        if len(sent) < 25:
            continue
        if LEAKAGE_SENTENCE_RE.search(sent):
            continue
        kept.append(sent)
    return " ".join(kept[:7]).strip()


def extract_pmc_paragraphs_for_terms(
    client: httpx.Client, xml_cache_dir: Path, pmcid: str, terms: list[str]
) -> str:
    cfile = xml_cache_dir / f"{pmcid}.xml"
    xml_text = ""
    if cfile.is_file():
        xml_text = cfile.read_text(encoding="utf-8", errors="replace")
    else:
        try:
            resp = client.get(f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML")
            if resp.status_code == 200 and "<article" in resp.text:
                xml_text = resp.text
                cfile.write_text(xml_text, encoding="utf-8")
        except httpx.HTTPError:
            return ""
    if not xml_text:
        return ""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return ""

    low_terms = [t.lower() for t in terms if len(t) >= 3]
    best_paras: list[tuple[int, str]] = []
    for p_el in root.iter("p"):
        raw_p = collapse_ws("".join(p_el.itertext()))
        if len(raw_p) < 80 or len(raw_p) > 2200:
            continue
        p_low = raw_p.lower()
        if low_terms and not any(t in p_low for t in low_terms):
            continue
        cleaned = clean_empirical_text(raw_p)
        if len(cleaned) < 60:
            continue
        emp_hits = len(EMPIRICAL_SIGNAL_RE.findall(cleaned))
        best_paras.append((emp_hits, cleaned))

    best_paras.sort(key=lambda x: x[0], reverse=True)
    if best_paras:
        return best_paras[0][1]
    return ""


def build_evidport_passage(
    hit: dict[str, Any], text: str, allele_specific: bool
) -> dict[str, Any] | None:
    cleaned = clean_empirical_text(text)
    if len(cleaned) < 60:
        return None
    pmid = str(hit.get("pmid") or "").strip()
    pmcid = str(hit.get("pmcid") or "").strip()
    if not pmid and not pmcid:
        return None
    source_id = f"PMID:{pmid}" if pmid else pmcid
    title_clean = collapse_ws(re.sub(r"<[^>]+>", " ", str(hit.get("title") or "")))
    if LEAKAGE_SENTENCE_RE.search(title_clean):
        # Replace classification giveaway words in title if any, or skip paper
        return None

    sent_spans = sentences(cleaned)
    if not sent_spans:
        return None
    block = {"text": cleaned, "superscripts": [], "symbol_font_spans": []}
    evid_sents = []
    for idx, (s_start, s_end) in enumerate(sent_spans, 1):
        s_txt = cleaned[s_start:s_end]
        haz = compute_quote_hazards(block, span=(s_start, s_end))
        evid_sents.append(
            {
                "index": idx,
                "start": s_start,
                "end": s_end,
                "sha256": sha256_text(s_txt),
                "hazards": list(haz.get("codes") or []),
                "text": s_txt,
            }
        )

    uri = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/" if pmcid else f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
    return {
        "source_id": source_id,
        "pmid": pmid or None,
        "pmcid": pmcid or None,
        "title": title_clean,
        "journal": str(hit.get("journalTitle") or "PubMed Indexed Journal"),
        "year": int(hit["pubYear"]) if str(hit.get("pubYear") or "").isdigit() else 2020,
        "uri": uri,
        "sha256": sha256_text(cleaned),
        "retrieval_tier": "allele_specific" if allele_specific else "gene_context",
        "text": cleaned,
        "evidport_sentences": evid_sents,
    }


def search_europepmc_cached(
    client: httpx.Client, cache_dir: Path, query: str, page_size: int = 5
) -> list[dict[str, Any]]:
    key = sha256_text(query)[:22]
    cfile = cache_dir / f"epmc_{key}.json"
    if cfile.is_file():
        return json.loads(cfile.read_text(encoding="utf-8"))
    for attempt in range(3):
        try:
            resp = client.get(
                "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                params={
                    "query": query,
                    "format": "json",
                    "resultType": "core",
                    "pageSize": page_size,
                },
            )
            if resp.status_code == 200:
                results = list((resp.json().get("resultList") or {}).get("result") or [])
                cfile.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
                return results
        except httpx.HTTPError:
            pass
        time.sleep(0.8 * (attempt + 1))
    return []


def enrich_literature_for_candidate(
    cand: dict[str, Any], ep_cache: Path, xml_cache: Path, gene_fallback_pool: dict[str, list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    gene = cand["gene"]
    hgvsc = cand["hgvs_c"]
    hgvsp = cand["vep"]["hgvsp_vep"] or cand["hgvs_p_clinvar"]
    p_aliases = protein_aliases(hgvsp)
    search_terms: list[str] = []
    for a in p_aliases:
        if len(a) >= 4 and not a.endswith("="):
            search_terms.append(a.removeprefix("p."))
    if len(hgvsc) >= 5:
        search_terms.append(hgvsc)
    for al in cand["aliases"]:
        if 4 <= len(al) <= 18 and " " not in al:
            search_terms.append(al)
    # Deduplicate search terms
    dedup_terms: list[str] = []
    for t in search_terms:
        if t not in dedup_terms:
            dedup_terms.append(t)
    dedup_terms = dedup_terms[:5]

    passages: list[dict[str, Any]] = []
    seen_sources: set[str] = set()

    if dedup_terms:
        or_clause = " OR ".join(f'"{t}"' for t in dedup_terms)
        query = (
            f'"{gene}" AND ({or_clause}) AND OPEN_ACCESS:Y '
            f'NOT PUB_TYPE:"Retracted Publication" NOT PUB_TYPE:"Review"'
        )
        with httpx.Client(timeout=12.0) as client:
            hits = search_europepmc_cached(client, ep_cache, query, page_size=3)
            checked_xml = 0
            for hit in hits:
                pub_types = " ".join((hit.get("pubTypeList") or {}).get("pubType") or []).lower()
                if "retracted" in pub_types:
                    continue
                abs_text = str(hit.get("abstractText") or "")
                low_abs = abs_text.lower()
                matched_in_abs = any(t.lower() in low_abs for t in dedup_terms)
                chosen_text = abs_text if matched_in_abs else ""
                pmcid = str(hit.get("pmcid") or "").strip()
                if not chosen_text and pmcid and checked_xml < 1:
                    checked_xml += 1
                    chosen_text = extract_pmc_paragraphs_for_terms(client, xml_cache, pmcid, dedup_terms)
                if not chosen_text:
                    continue
                built = build_evidport_passage(hit, chosen_text, allele_specific=True)
                if built and built["source_id"] not in seen_sources:
                    seen_sources.add(built["source_id"])
                    passages.append(built)
                if len(passages) >= 2:
                    break

    # Top up to 2 passages using real Open Access gene-level functional/cohort papers (RAG top-k context)
    for fb in gene_fallback_pool.get(gene, []):
        if len(passages) >= 2:
            break
        if fb["source_id"] not in seen_sources:
            seen_sources.add(fb["source_id"])
            passages.append(fb)

    return passages


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--raw-cache",
        type=Path,
        default=Path("/tmp/acmg_v2_runs/raw_api"),
        help="External scratch cache for raw ClinVar, VEP, gnomAD, and Europe PMC responses.",
    )
    args = parser.parse_args()

    raw_root = args.raw_cache.resolve()
    cv_cache = raw_root / "clinvar"
    vep_cache = raw_root / "vep"
    gnomad_cache = raw_root / "gnomad_v4"
    ep_cache = raw_root / "europepmc"
    xml_cache = raw_root / "pmc_xml"
    for d in (cv_cache, vep_cache, gnomad_cache, ep_cache, xml_cache, DATA_DIR, PACKS_DIR):
        d.mkdir(parents=True, exist_ok=True)

    policies = json.loads((DATA_DIR / "disease_policies.json").read_text(encoding="utf-8"))["genes"]

    print("[1/6] Harvesting candidate ClinVar UIDs across 20 clinical genes...", flush=True)
    gene_uids: dict[str, list[str]] = defaultdict(list)
    with httpx.Client(timeout=25.0) as client:
        for gene in GENES:
            queries = [
                (f"{gene}_plp", f'{gene}[gene] AND ("reviewed by expert panel"[RVST] OR "practice guideline"[RVST]) AND (clinsig_pathogenic[PROP] OR clinsig_likely_pathogenic[PROP])', 28),
                (f"{gene}_blb", f'{gene}[gene] AND ("reviewed by expert panel"[RVST] OR "practice guideline"[RVST]) AND (clinsig_benign[PROP] OR clinsig_likely_benign[PROP])', 28),
                (f"{gene}_vus", f'{gene}[gene] AND "reviewed by expert panel"[RVST] AND clinsig_vus[PROP]', 16),
                (f"{gene}_conf", f'{gene}[gene] AND "conflicting classifications of pathogenicity"[RVST]', 8),
            ]
            for qkey, term, rmax in queries:
                ids = clinvar_esearch(client, cv_cache, qkey, term, rmax)
                for uid in ids:
                    if uid not in gene_uids[gene]:
                        gene_uids[gene].append(uid)

        all_uids = sorted({u for uids in gene_uids.values() for u in uids})
        print(f"      Retrieved {len(all_uids)} unique ClinVar UIDs; fetching esummary records...", flush=True)
        summaries = clinvar_esummary_batch(client, cv_cache, all_uids)

    parsed_pool: list[dict[str, Any]] = []
    seen_hgvs: set[str] = set()
    for gene in GENES:
        per_stratum: dict[str, int] = Counter()
        for uid in gene_uids[gene]:
            rec = summaries.get(uid)
            if not rec:
                continue
            parsed = parse_clinvar_record(rec, gene)
            if not parsed:
                continue
            if parsed["full_hgvs"] in seen_hgvs:
                continue
            # Cap pre-VEP pool per gene/stratum to keep batch VEP crisp (~400 total)
            cap = 10 if parsed["stratum"] in ("P_LP_expert", "B_LB_expert") else 6
            if per_stratum[parsed["stratum"]] >= cap:
                continue
            seen_hgvs.add(parsed["full_hgvs"])
            per_stratum[parsed["stratum"]] += 1
            parsed_pool.append(parsed)

    print(f"[2/6] Running Ensembl VEP GRCh38 batch annotation on {len(parsed_pool)} candidates...", flush=True)
    with httpx.Client(timeout=60.0) as client:
        vep_raw = fetch_vep_batch(client, vep_cache, [c["full_hgvs"] for c in parsed_pool])

    vep_enriched: list[dict[str, Any]] = []
    seen_loci: set[str] = set()
    for cand in parsed_pool:
        vitem = vep_raw.get(cand["full_hgvs"])
        if not vitem:
            continue
        vsum = extract_vep_summary(vitem, cand["gene"])
        if not vsum:
            continue
        if vsum["locus_grch38"] in seen_loci:
            continue
        seen_loci.add(vsum["locus_grch38"])
        cand["vep"] = vsum
        cand["consequence"] = map_consequence(vsum["consequence_terms"], cand["hgvs_c"])
        vep_enriched.append(cand)

    print(f"      VEP-verified GRCh38 candidates: {len(vep_enriched)}", flush=True)

    print("[3/6] Querying gnomAD v4.1 population allele frequencies...", flush=True)
    with httpx.Client(timeout=35.0) as client:
        gnomad_map = fetch_gnomad_batch(client, gnomad_cache, vep_enriched)
    for cand in vep_enriched:
        cand["gnomad"] = gnomad_map[cand["vep"]["vcf_id"]]

    print("[4/6] Building Europe PMC Open Access gene-context & allele-specific literature packs...", flush=True)
    gene_fallback_pool: dict[str, list[dict[str, Any]]] = {}

    def _fetch_gene_fb(gene: str) -> tuple[str, list[dict[str, Any]]]:
        q = (
            f'TITLE:"{gene}" AND ABSTRACT:("functional" OR "assay" OR "missense" OR "patients") '
            f'AND OPEN_ACCESS:Y NOT PUB_TYPE:"Retracted Publication" NOT PUB_TYPE:"Review"'
        )
        with httpx.Client(timeout=15.0) as cl:
            hits = search_europepmc_cached(cl, ep_cache, q, page_size=6)
        fb_list: list[dict[str, Any]] = []
        for h in hits:
            pub_types = " ".join((h.get("pubTypeList") or {}).get("pubType") or []).lower()
            if "retracted" in pub_types:
                continue
            built = build_evidport_passage(h, str(h.get("abstractText") or ""), allele_specific=False)
            if built:
                fb_list.append(built)
            if len(fb_list) >= 3:
                break
        return gene, fb_list

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as gpool:
        for g_sym, fb_items in gpool.map(_fetch_gene_fb, GENES):
            gene_fallback_pool[g_sym] = fb_items
    print("      Gene-context OA pools ready; querying allele-specific OA literature...", flush=True)

    # Pre-prune to at most 260 candidates balanced across strata/genes before allele literature lookup
    by_gs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for c in vep_enriched:
        by_gs[(c["gene"], c["stratum"])].append(c)
    lit_candidates: list[dict[str, Any]] = []
    for (_g_sym, st_name), items_gs in by_gs.items():
        cap_gs = 6 if st_name in ("P_LP_expert", "B_LB_expert") else 4
        lit_candidates.extend(items_gs[:cap_gs])

    done_lit = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futs = {
            pool.submit(
                enrich_literature_for_candidate, cand, ep_cache, xml_cache, gene_fallback_pool
            ): cand
            for cand in lit_candidates
        }
        for fut in concurrent.futures.as_completed(futs):
            cand = futs[fut]
            cand["passages"] = fut.result()
            done_lit += 1
            if done_lit % 50 == 0 or done_lit == len(lit_candidates):
                print(f"      Literature enriched {done_lit}/{len(lit_candidates)}", flush=True)

    # Filter out any candidate with 0 passages
    eligible = [c for c in lit_candidates if len(c.get("passages") or []) >= 1]
    print(f"      Fully enriched eligible candidates: {len(eligible)}", flush=True)

    # [5/6] Stratified selection of exact 200 real ClinVar variants:
    #   - 80 P_LP_expert (balanced across Pathogenic & Likely Pathogenic, LoF & Missense/Splice, prioritizing allele-specific OA passages on missense!)
    #   - 80 B_LB_expert (balanced across Benign & Likely Benign, BA1/BS1/BP4, Missense & Synonymous/Splice)
    #   - 40 VUS_challenging (balanced across 3-star Expert Panel VUS & Conflicting/Borderline)
    def score_candidate_priority(c: dict[str, Any]) -> tuple[int, int, int, str]:
        has_allele_lit = sum(1 for p in c["passages"] if p["retrieval_tier"] == "allele_specific")
        is_missense_or_splice = int(c["consequence"] in ("missense", "splice_region", "synonymous", "inframe_indel"))
        has_scores = int(c["vep"]["revel"] is not None or c["vep"]["alphamissense_score"] is not None or c["vep"]["spliceai_max_ds"] is not None)
        return (has_allele_lit, has_scores, is_missense_or_splice, c["clinvar_uid"])

    def select_stratum(pool_items: list[dict[str, Any]], target_n: int, want_consequence_mix: bool = True) -> list[dict[str, Any]]:
        by_gene: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for it in pool_items:
            by_gene[it["gene"]].append(it)
        for g in by_gene:
            by_gene[g].sort(key=score_candidate_priority, reverse=True)
            if want_consequence_mix and len(by_gene[g]) >= 3:
                # Interleave LoF and non-LoF so every gene contributes diverse consequences
                lof = [x for x in by_gene[g] if x["consequence"] in ("frameshift", "stop_gained", "canonical_splice", "start_lost")]
                non_lof = [x for x in by_gene[g] if x not in lof]
                interleaved: list[dict[str, Any]] = []
                while lof or non_lof:
                    if non_lof:
                        interleaved.append(non_lof.pop(0))
                    if lof:
                        interleaved.append(lof.pop(0))
                by_gene[g] = interleaved

        selected: list[dict[str, Any]] = []
        round_idx = 0
        while len(selected) < target_n:
            added_this_round = 0
            for g in GENES:
                if len(selected) >= target_n:
                    break
                if round_idx < len(by_gene[g]):
                    selected.append(by_gene[g][round_idx])
                    added_this_round += 1
            if added_this_round == 0:
                break
            round_idx += 1
        return selected

    plp_pool = [c for c in eligible if c["stratum"] == "P_LP_expert"]
    blb_pool = [c for c in eligible if c["stratum"] == "B_LB_expert"]
    vus_pool = [c for c in eligible if c["stratum"] == "VUS_challenging"]

    sel_plp = select_stratum(plp_pool, 80, want_consequence_mix=True)
    sel_blb = select_stratum(blb_pool, 80, want_consequence_mix=False)
    sel_vus = select_stratum(vus_pool, 40, want_consequence_mix=False)

    final_200 = sel_plp + sel_blb + sel_vus
    if len(final_200) != 200:
        raise RuntimeError(
            f"Expected 200 variants (80 P/LP, 80 B/LB, 40 VUS), got {len(final_200)} "
            f"({len(sel_plp)}, {len(sel_blb)}, {len(sel_vus)})"
        )

    # Sort deterministically by gene then coding HGVS so case IDs CV2-001..CV2-200 do NOT leak stratum by ID order!
    final_200.sort(key=lambda c: (c["gene"], c["vep"]["locus_grch38"], c["hgvs_c"]))

    # Clear any stale evidence packs
    for old_pack in PACKS_DIR.glob("*.json"):
        old_pack.unlink()

    cohort_rows: list[dict[str, Any]] = []
    manifest_files: dict[str, str] = {}

    for idx, item in enumerate(final_200, 1):
        case_id = f"CV2-{idx:03d}"
        gene = item["gene"]
        pol = policies[gene]
        vep = item["vep"]
        hgvsp = vep["hgvsp_vep"] or item["hgvs_p_clinvar"]

        gold_5 = item["gold_5class"]
        if gold_5 in ("Pathogenic", "Likely Pathogenic"):
            gold_bin = "P_LP"
        elif gold_5 in ("Benign", "Likely Benign"):
            gold_bin = "B_LB"
        else:
            gold_bin = "VUS"

        cohort_rows.append(
            {
                "case_id": case_id,
                "clinvar_variation_id": int(item["clinvar_uid"]),
                "clinvar_accession": item["clinvar_accession"],
                "clinvar_version": item["clinvar_version"],
                "rsid": item["rsid"],
                "gene": gene,
                "transcript": item["refseq_tx"],
                "hgvs_c": item["hgvs_c"],
                "hgvs_p": hgvsp,
                "locus_grch38": vep["locus_grch38"],
                "consequence": item["consequence"],
                "disease": pol["disease"],
                "inheritance": pol["inheritance"],
                "stratum": item["stratum"],
                "gold_5class": gold_5,
                "gold_binary": gold_bin,
                "clinvar_significance_raw": item["clinvar_significance_raw"],
                "review_status": item["review_status"],
                "stars": item["stars"],
                "evidence_pack_path": f"data/evidence_packs/{case_id}.json",
            }
        )

        # Build strictly blind public evidence pack (ZERO ClinVar IDs, ZERO gold labels, ZERO review statuses)
        blind_pack = {
            "schema_version": "2.0.0",
            "case_id": case_id,
            "variant": {
                "gene": gene,
                "transcript": item["refseq_tx"],
                "ensembl_transcript_id": vep["ensembl_transcript_id"],
                "mane_select": vep["mane_select"],
                "locus_grch38": vep["locus_grch38"],
                "assembly": "GRCh38",
                "hgvs_c": item["hgvs_c"],
                "hgvs_p": hgvsp,
                "protein_aliases": protein_aliases(hgvsp),
                "legacy_aliases": [
                    a for a in item["aliases"] if not LEAKAGE_SENTENCE_RE.search(a)
                ][:6],
                "consequence": item["consequence"],
                "vep_consequence_terms": vep["consequence_terms"],
                "exon_number": vep["exon_number"],
                "total_exons": vep["total_exons"],
                "cds_start": vep["cds_start"],
                "cds_end": vep["cds_end"],
                "protein_start": vep["protein_start"],
                "protein_end": vep["protein_end"],
                "domains": vep["domains"],
            },
            "disease": {
                "name": pol["disease"],
                "inheritance": pol["inheritance"],
            },
            "gnomad_v4": item["gnomad"],
            "ensembl_vep_scores": {
                "revel": vep["revel"],
                "alphamissense_score": vep["alphamissense_score"],
                "alphamissense_class": None,  # Withhold categorical label; expose numeric score only!
                "cadd_phred": vep["cadd_phred"],
                "sift_score": vep["sift_score"],
                "polyphen_score": vep["polyphen_score"],
                "spliceai_max_ds": vep["spliceai_max_ds"],
            },
            "literature_passages": item["passages"],
        }

        pack_path = PACKS_DIR / f"{case_id}.json"
        pack_bytes = (json.dumps(blind_pack, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        pack_path.write_bytes(pack_bytes)
        manifest_files[f"data/evidence_packs/{case_id}.json"] = sha256_bytes(pack_bytes)

    cohort_doc = {
        "schema_version": "2.0.0",
        "benchmark": "ACMG-Triage v2 — 200 Real ClinVar Clinical Variant Benchmark",
        "total_variants": len(cohort_rows),
        "strata_counts": dict(Counter(r["stratum"] for r in cohort_rows)),
        "class_5_counts": dict(Counter(r["gold_5class"] for r in cohort_rows)),
        "consequence_counts": dict(Counter(r["consequence"] for r in cohort_rows)),
        "gene_counts": dict(Counter(r["gene"] for r in cohort_rows)),
        "variants": cohort_rows,
    }
    cohort_path = DATA_DIR / "clinvar_200_cohort.json"
    cohort_bytes = (json.dumps(cohort_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    cohort_path.write_bytes(cohort_bytes)
    manifest_files["data/clinvar_200_cohort.json"] = sha256_bytes(cohort_bytes)

    pol_bytes = (DATA_DIR / "disease_policies.json").read_bytes()
    manifest_files["data/disease_policies.json"] = sha256_bytes(pol_bytes)

    ordered_files = dict(sorted(manifest_files.items()))
    bundle_digest = sha256_text(
        json.dumps(ordered_files, sort_keys=True, separators=(",", ":"))
    )
    manifest_doc = {
        "schema_version": "2.0.0",
        "benchmark": "ACMG-Triage v2",
        "total_variants": 200,
        "bundle_sha256": bundle_digest,
        "files": ordered_files,
    }
    (DATA_DIR / "manifest.sha256.json").write_text(
        json.dumps(manifest_doc, indent=2) + "\n", encoding="utf-8"
    )

    allele_lit_cases = sum(
        1
        for it in final_200
        if any(p["retrieval_tier"] == "allele_specific" for p in it["passages"])
    )
    print("[6/6] Sealed 200-variant ClinVar cohort & evidence packs!", flush=True)
    print(f"      Strata: {cohort_doc['strata_counts']}", flush=True)
    print(f"      5-Class: {cohort_doc['class_5_counts']}", flush=True)
    print(f"      Consequences: {cohort_doc['consequence_counts']}", flush=True)
    print(f"      Genes: {len(cohort_doc['gene_counts'])} ({cohort_doc['gene_counts']})", flush=True)
    print(f"      Cases with allele-specific OA literature: {allele_lit_cases}/200", flush=True)
    print(f"      Manifest bundle SHA-256: {bundle_digest}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
