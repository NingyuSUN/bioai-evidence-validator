"""Harvest and SHA-256-seal 100 real 2023-2026 Open Access PMC biomedical research articles.

Scientific content is extracted strictly from saved local raw JATS XML copies in the
scratch directory, each accompanied by a cryptographic receipt (`*.receipt.json`).
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any

import requests
from evidport.quoting import sentence_span, sentences

from .models import (
    DOMAIN_LABELS,
    DOMAIN_ORDER,
    DomainId,
    EvidPortSentence,
    PaperCorpusFile,
    PaperRecord,
    ResultsSectionExcerpt,
)

RELEASE = "0.1.0"
ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
USER_AGENT = "bio-hallucination-atlas/0.1 (reproducible open-access biomedical benchmark)"

TIER1_JOURNAL_SUBTERMS = (
    '("Nature"[Journal] OR "Science"[Journal] OR "Cell"[Journal] '
    'OR "Nature Medicine"[Journal] OR "Nature Genetics"[Journal] OR "Nature Cancer"[Journal] '
    'OR "Nature Immunology"[Journal] OR "Nature Aging"[Journal] OR "Nature Biotechnology"[Journal] '
    'OR "Nature Methods"[Journal] OR "PLOS Medicine"[Journal] OR "Genome Biology"[Journal] '
    'OR "eLife"[Journal] OR "Cell Reports"[Journal] OR "Molecular Cell"[Journal])'
)

HIGH_IMPACT_JOURNALS_QUERY = (
    '("Nature"[Journal] OR "Science"[Journal] OR "Cell"[Journal] '
    'OR "Nature Medicine"[Journal] OR "Nature Genetics"[Journal] OR "Nature Cancer"[Journal] '
    'OR "Nature Immunology"[Journal] OR "Nature Aging"[Journal] OR "Nature Biotechnology"[Journal] '
    'OR "Nature Methods"[Journal] OR "PLOS Medicine"[Journal] OR "Genome Biology"[Journal] '
    'OR "eLife"[Journal] OR "Cell Reports"[Journal] OR "Molecular Cell"[Journal] '
    'OR "Nature Communications"[Journal])'
)

DOMAIN_QUERIES: dict[DomainId, tuple[str, str]] = {
    "oncology": (
        f"open access[filter] AND {TIER1_JOURNAL_SUBTERMS} AND 2023:2026[dp] "
        "AND (tumor[Title] OR cancer[Title] OR carcinoma[Title] OR melanoma[Title] OR leukemia[Title] OR glioma[Title] OR metastasis[Title] OR immunotherapy[Title] OR oncology[Title])",
        f"open access[filter] AND {HIGH_IMPACT_JOURNALS_QUERY} AND 2023:2026[dp] "
        "AND (tumor[Title] OR cancer[Title] OR carcinoma[Title] OR melanoma[Title] OR leukemia[Title] OR glioma[Title] OR metastasis[Title] OR immunotherapy[Title])",
    ),
    "immunology": (
        f"open access[filter] AND {TIER1_JOURNAL_SUBTERMS} AND 2023:2026[dp] "
        'AND ("T cell"[Title] OR "T cells"[Title] OR cytokine[Title] OR macrophage[Title] OR inflammasome[Title] OR autoimmune[Title] OR vaccine[Title] OR interferon[Title] OR immunity[Title] OR antibody[Title]) '
        "NOT (cancer[Title] OR tumor[Title] OR carcinoma[Title] OR melanoma[Title])",
        f"open access[filter] AND {HIGH_IMPACT_JOURNALS_QUERY} AND 2023:2026[dp] "
        'AND ("T cell"[Title] OR "T cells"[Title] OR cytokine[Title] OR macrophage[Title] OR inflammasome[Title] OR autoimmune[Title] OR vaccine[Title] OR interferon[Title] OR immunity[Title]) '
        "NOT (cancer[Title] OR tumor[Title] OR carcinoma[Title] OR melanoma[Title])",
    ),
    "clinical_genetics": (
        f"open access[filter] AND {TIER1_JOURNAL_SUBTERMS} AND 2023:2026[dp] "
        'AND ("genome-wide"[Title] OR genetic[Title] OR genomic[Title] OR variants[Title] OR polygenic[Title] OR germline[Title] OR exome[Title] OR mendelian[Title] OR heritability[Title]) '
        'NOT ("single-cell"[Title] OR cancer[Title] OR tumor[Title])',
        f"open access[filter] AND {HIGH_IMPACT_JOURNALS_QUERY} AND 2023:2026[dp] "
        'AND ("genome-wide"[Title] OR genetic[Title] OR genomic[Title] OR variants[Title] OR polygenic[Title] OR germline[Title] OR exome[Title] OR mendelian[Title]) '
        'NOT ("single-cell"[Title] OR cancer[Title] OR tumor[Title])',
    ),
    "neurodegeneration_aging": (
        f"open access[filter] AND {TIER1_JOURNAL_SUBTERMS} AND 2023:2026[dp] "
        "AND (Alzheimer[Title] OR Parkinson[Title] OR neurodegeneration[Title] OR neurodegenerative[Title] OR dementia[Title] OR tau[Title] OR synuclein[Title] OR microglia[Title] OR aging[Title] OR senescence[Title] OR longevity[Title])",
        f"open access[filter] AND {HIGH_IMPACT_JOURNALS_QUERY} AND 2023:2026[dp] "
        "AND (Alzheimer[Title] OR Parkinson[Title] OR neurodegeneration[Title] OR neurodegenerative[Title] OR dementia[Title] OR tau[Title] OR synuclein[Title] OR microglia[Title] OR aging[Title] OR senescence[Title] OR longevity[Title])",
    ),
    "single_cell_systems": (
        f"open access[filter] AND {TIER1_JOURNAL_SUBTERMS} AND 2023:2026[dp] "
        'AND ("single-cell"[Title] OR "spatial transcriptomics"[Title] OR "multi-omics"[Title] OR "scRNA-seq"[Title] OR transcriptomic[Title] OR atlas[Title] OR perturbation[Title]) '
        "NOT (Alzheimer[Title] OR Parkinson[Title])",
        f"open access[filter] AND {HIGH_IMPACT_JOURNALS_QUERY} AND 2023:2026[dp] "
        'AND ("single-cell"[Title] OR "spatial transcriptomics"[Title] OR "multi-omics"[Title] OR "scRNA-seq"[Title] OR transcriptomic[Title] OR atlas[Title] OR perturbation[Title]) '
        "NOT (Alzheimer[Title] OR Parkinson[Title])",
    ),
}

QUANT_SIGNAL_RE = re.compile(
    r"(?:\b[pP]\s*[<=>≤≥]\s*0?\.\d+|\b[pP]\s*=\s*\d+(?:\.\d+)?\s*[×xeE]\s*10|\d+(?:\.\d+)?\s*%|\b(?:HR|OR|RR)\s*=\s*\d|\bn\s*=\s*\d+|\d+(?:\.\d+)?-fold|\b95%\s*CI\b)"
)

EXCLUDED_SEC_TITLES = (
    "method",
    "material",
    "discussion",
    "introduction",
    "background",
    "supplementary",
    "acknowledg",
    "data availability",
    "code availability",
    "author",
    "ethics",
    "competing",
    "reference",
    "funding",
    "limitation",
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _sanitize_jats_element(elem: ET.Element) -> ET.Element:
    """Return a deep-copied XML subtree with bibliographic superscripts and duplicate LaTeX removed."""
    cloned = copy.deepcopy(elem)

    def _clean_node(node: ET.Element) -> None:
        to_remove: list[ET.Element] = []
        for child in list(node):
            ctag = _local_tag(child.tag)
            # Remove figure/table/supplementary blocks nested inside paragraphs
            if ctag in {"fig", "table-wrap", "supplementary-material", "disp-formula", "fn", "ack"}:
                to_remove.append(child)
                continue
            # Inside <alternatives>, drop <tex-math> so formulas aren't duplicated alongside <mml:math>
            if ctag == "alternatives":
                for sub in list(child):
                    if _local_tag(sub.tag) in {"tex-math", "graphic"}:
                        child.remove(sub)
            if ctag == "tex-math":
                to_remove.append(child)
                continue
            # Strip purely bibliographic superscript citations like <sup><xref ref-type="bibr">12</xref></sup>
            if ctag == "sup":
                xrefs = [x for x in child.iter() if _local_tag(x.tag) == "xref"]
                raw_sup = "".join(child.itertext()).strip()
                if xrefs and all(x.attrib.get("ref-type") == "bibr" for x in xrefs):
                    if re.fullmatch(r"[\d,\s–—\-;]+", raw_sup):
                        to_remove.append(child)
                        continue
                # Preserve scientific exponents cleanly (e.g., 10<sup>-6</sup> -> ^-6)
                if raw_sup and re.fullmatch(r"[−\-+]?\d+", raw_sup):
                    child.text = f"^{raw_sup}"
                    for sub in list(child):
                        child.remove(sub)
                    continue
            _clean_node(child)

        for rem in to_remove:
            # Preserve tail text when removing an inline element!
            if rem.tail:
                idx = list(node).index(rem)
                if idx == 0:
                    node.text = (node.text or "") + rem.tail
                else:
                    prev = list(node)[idx - 1]
                    prev.tail = (prev.tail or "") + rem.tail
            node.remove(rem)

    _clean_node(cloned)
    return cloned


def _extract_clean_text(elem: ET.Element | None) -> str:
    if elem is None:
        return ""
    cleaned = _sanitize_jats_element(elem)
    text = _collapse("".join(cleaned.itertext()))
    # Clean stray empty brackets left if inline bibr xrefs were bracketed
    text = re.sub(r"\[\s*[,;–\-]*\s*\]", "", text)
    text = re.sub(r"\s+([.,;:)])", r"\1", text)
    return _collapse(text)


def search_pmc_ids(query: str, retmax: int = 80, cache_dir: Path | None = None) -> list[str]:
    q_sha = sha256_text(f"{query}::{retmax}")[:16]
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cfile = cache_dir / f"esearch_{q_sha}.json"
        if cfile.is_file():
            return list(json.loads(cfile.read_text(encoding="utf-8")))

    for attempt in range(1, 7):
        time.sleep(0.55 * attempt)
        try:
            resp = requests.get(
                ESEARCH_URL,
                params={
                    "db": "pmc",
                    "term": query,
                    "retmode": "json",
                    "retmax": retmax,
                    "sort": "relevance",
                },
                headers={"User-Agent": USER_AGENT},
                timeout=25,
            )
            if resp.status_code == 429:
                time.sleep(2.0 * attempt)
                continue
            resp.raise_for_status()
            idlist = resp.json().get("esearchresult", {}).get("idlist", [])
            out = [f"PMC{str(x).removeprefix('PMC')}" for x in idlist if str(x).strip()]
            if cache_dir is not None:
                (cache_dir / f"esearch_{q_sha}.json").write_text(
                    json.dumps(out) + "\n", encoding="utf-8"
                )
            return out
        except requests.RequestException:
            if attempt == 6:
                raise
            time.sleep(1.5 * attempt)
    return []


def download_pmc_xml_with_receipt(pmcid: str, raw_xml_dir: Path) -> tuple[bytes, dict[str, Any]] | None:
    """Download standalone JATS XML to local scratch with a cryptographic receipt."""
    raw_xml_dir.mkdir(parents=True, exist_ok=True)
    num_id = pmcid.removeprefix("PMC")
    xml_path = raw_xml_dir / f"{pmcid}.xml"
    receipt_path = raw_xml_dir / f"{pmcid}.receipt.json"

    if xml_path.is_file() and receipt_path.is_file():
        raw_bytes = xml_path.read_bytes()
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        if receipt.get("raw_xml_sha256") == sha256_bytes(raw_bytes) and len(raw_bytes) > 2000:
            return raw_bytes, receipt

    for attempt in range(1, 6):
        try:
            time.sleep(0.45)
            resp = requests.get(
                EFETCH_URL,
                params={"db": "pmc", "id": num_id, "retmode": "xml"},
                headers={"User-Agent": USER_AGENT},
                timeout=30,
            )
            if resp.status_code == 429:
                time.sleep(2.0 * attempt)
                continue
            if resp.status_code == 200 and len(resp.content) > 2000 and b"<article" in resp.content:
                raw_bytes = resp.content
                digest = sha256_bytes(raw_bytes)
                receipt = {
                    "pmcid": pmcid,
                    "source_endpoint": EFETCH_URL,
                    "query_params": {"db": "pmc", "id": num_id, "retmode": "xml"},
                    "http_status": resp.status_code,
                    "raw_xml_bytes": len(raw_bytes),
                    "raw_xml_sha256": digest,
                }
                xml_path.write_bytes(raw_bytes)
                receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
                return raw_bytes, receipt
        except requests.RequestException:
            if attempt < 3:
                time.sleep(1.2 * attempt)
    return None


def _collect_results_sections(body: ET.Element) -> list[ResultsSectionExcerpt]:
    """Extract clean prose paragraphs from Results sections (never Methods/Captions)."""
    results_roots: list[ET.Element] = []
    for sec in body.findall("sec"):
        sec_type = (sec.attrib.get("sec-type") or "").lower()
        title_el = sec.find("title")
        heading = _extract_clean_text(title_el)
        h_low = heading.lower()
        if "result" in sec_type or h_low.startswith("result") or h_low == "findings":
            results_roots.append(sec)

    # Some journals (e.g. Nature, Science, Cell, eLife) place Results subsections directly under <body>
    if not results_roots:
        for sec in body.findall("sec"):
            sec_type = (sec.attrib.get("sec-type") or "").lower()
            heading = _extract_clean_text(sec.find("title"))
            h_low = heading.lower()
            if any(bad in sec_type or h_low.startswith(bad) for bad in EXCLUDED_SEC_TITLES):
                continue
            if heading:
                results_roots.append(sec)

    extracted_sections: list[ResultsSectionExcerpt] = []

    def _gather_from_sec(sec_el: ET.Element, parent_heading: str) -> None:
        sub_title = _extract_clean_text(sec_el.find("title"))
        heading = sub_title or parent_heading or "Results"
        h_low = heading.lower()
        if any(h_low.startswith(bad) for bad in EXCLUDED_SEC_TITLES):
            return
        paras: list[str] = []
        for child in sec_el:
            if _local_tag(child.tag) == "p":
                p_text = _extract_clean_text(child)
                words = p_text.split()
                if len(words) >= 42 and p_text.endswith("."):
                    paras.append(p_text)
        if paras:
            extracted_sections.append(ResultsSectionExcerpt(heading=heading, paragraphs=paras))
        for child in sec_el:
            if _local_tag(child.tag) == "sec":
                _gather_from_sec(child, heading)

    for rsec in results_roots:
        _gather_from_sec(rsec, "Results")

    return extracted_sections


def parse_saved_pmc_xml(
    raw_bytes: bytes,
    receipt: dict[str, Any],
    *,
    paper_id: str,
    domain: DomainId,
) -> PaperRecord | None:
    """Parse a saved local JATS XML byte buffer into a SHA-256-pinned PaperRecord."""
    try:
        root = ET.fromstring(raw_bytes)
    except ET.ParseError:
        return None

    art = root if _local_tag(root.tag) == "article" else root.find(".//article")
    if art is None:
        return None

    art_type = (art.attrib.get("article-type") or "").strip().lower()
    if art_type != "research-article":
        return None

    # Exclude any retracted or correction notice
    full_xml_head = raw_bytes[:12000].lower()
    if b"retracted" in full_xml_head or b"retraction" in full_xml_head:
        return None

    ids: dict[str, str] = {}
    for aid in art.findall(".//article-meta/article-id"):
        ptype = aid.attrib.get("pub-id-type", "")
        if aid.text and ptype:
            ids[ptype] = aid.text.strip()

    pmcid = ids.get("pmcid") or receipt["pmcid"]
    if not pmcid.startswith("PMC"):
        pmcid = f"PMC{pmcid}"
    pmid = re.sub(r"[^0-9]", "", ids.get("pmid", ""))
    doi = ids.get("doi", "").strip()
    if not pmid or not doi:
        return None

    j_el = art.find(".//journal-meta//journal-title")
    raw_journal = _extract_clean_text(j_el)
    journal_map = {
        "cell reports": "Cell Reports",
        "molecular cell": "Molecular Cell",
        "plos medicine": "PLOS Medicine",
        "genome biology": "Genome Biology",
        "nature medicine": "Nature Medicine",
        "nature genetics": "Nature Genetics",
        "nature communications": "Nature Communications",
        "nature immunology": "Nature Immunology",
        "nature cancer": "Nature Cancer",
        "nature aging": "Nature Aging",
        "nature methods": "Nature Methods",
        "nature biotechnology": "Nature Biotechnology",
        "science (new york, n.y.)": "Science",
        "elife": "eLife",
        "nature": "Nature",
        "science": "Science",
        "cell": "Cell",
    }
    journal = journal_map.get(raw_journal.lower(), raw_journal)
    t_el = art.find(".//article-meta/title-group/article-title")
    title = _extract_clean_text(t_el)
    if not journal or not title or any(w in title.lower() for w in ("author correction", "publisher correction", "erratum", "retraction")):
        return None

    years: list[int] = []
    for pub_date in art.findall(".//article-meta/pub-date"):
        y_el = pub_date.find("year")
        if y_el is not None and y_el.text and y_el.text.strip().isdigit():
            yr = int(y_el.text.strip())
            if 2023 <= yr <= 2026:
                years.append(yr)
    if not years:
        return None
    pub_year = max(years)

    # Abstract
    abs_el = art.find(".//article-meta/abstract")
    if abs_el is None:
        return None
    abs_paras = [_extract_clean_text(p) for p in abs_el.findall(".//p")]
    abstract_text = _collapse(" ".join(p for p in abs_paras if p))
    if not abstract_text:
        abstract_text = _extract_clean_text(abs_el)
    if len(abstract_text.split()) < 90:
        return None

    body = art.find(".//body")
    if body is None:
        return None
    all_res_secs = _collect_results_sections(body)
    if not all_res_secs:
        return None

    # Select 2-4 Results subsections (4-6 quantitative paragraphs totaling ~550-950 words)
    scored_secs: list[tuple[int, int, ResultsSectionExcerpt]] = []
    for idx, rsec in enumerate(all_res_secs):
        q_hits = sum(len(QUANT_SIGNAL_RE.findall(p)) for p in rsec.paragraphs)
        scored_secs.append((q_hits, -idx, rsec))
    scored_secs.sort(reverse=True)

    chosen_by_idx: list[tuple[int, ResultsSectionExcerpt]] = []
    res_words = 0
    quant_total = 0
    for _q_hits, neg_idx, rsec in scored_secs:
        orig_idx = -neg_idx
        trimmed_paras: list[str] = []
        for p in rsec.paragraphs:
            pw = len(p.split())
            if res_words + pw <= 920 or not trimmed_paras:
                if res_words + pw <= 1050:
                    trimmed_paras.append(p)
                    res_words += pw
                    quant_total += len(QUANT_SIGNAL_RE.findall(p))
            if res_words >= 780:
                break
        if trimmed_paras:
            chosen_by_idx.append(
                (orig_idx, ResultsSectionExcerpt(heading=rsec.heading, paragraphs=trimmed_paras))
            )
        if res_words >= 680 and len(chosen_by_idx) >= 2:
            break

    chosen_by_idx.sort(key=lambda x: x[0])
    selected_sections = [x[1] for x in chosen_by_idx]
    total_paras = sum(len(s.paragraphs) for s in selected_sections)
    if total_paras < 3 or res_words < 380 or quant_total < 3:
        return None

    # Build canonical whitespace-collapsed source_text (Abstract + Results paragraphs) and index with EvidPort
    results_flat = " ".join(p for sec in selected_sections for p in sec.paragraphs)
    source_text = _collapse(f"{abstract_text} {results_flat}")
    abs_collapsed_len = len(abstract_text)

    ev_spans = sentences(source_text)
    if len(ev_spans) < 12:
        return None

    ev_sentences: list[EvidPortSentence] = []
    for s_idx, (start, end) in enumerate(ev_spans, start=1):
        stext = sentence_span(source_text, s_idx)
        sec_tag: Any = "Abstract" if start < abs_collapsed_len else "Results"
        ev_sentences.append(
            EvidPortSentence(
                sentence_index=s_idx,
                section=sec_tag,
                start=start,
                end=end,
                text=stext,
            )
        )

    return PaperRecord(
        paper_id=paper_id,
        domain=domain,
        domain_label=DOMAIN_LABELS[domain],
        pmcid=pmcid,
        pmid=pmid,
        doi=doi,
        title=title,
        journal=journal,
        pub_year=pub_year,
        raw_xml_sha256=receipt["raw_xml_sha256"],
        raw_xml_bytes=int(receipt["raw_xml_bytes"]),
        abstract_text=abstract_text,
        abstract_sha256=sha256_text(abstract_text),
        results_sections=selected_sections,
        source_text=source_text,
        excerpt_sha256=sha256_text(source_text),
        word_count=len(source_text.split()),
        evidport_sentences=ev_sentences,
    )


def harvest_100_papers(
    data_dir: Path,
    scratch_root: Path,
    *,
    per_domain: int = 20,
) -> PaperCorpusFile:
    """Harvest 100 unique Open Access PMC papers (20 per domain) and write SHA-256 manifest."""
    raw_xml_dir = scratch_root / "raw_pmc_xml"
    raw_xml_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    seen_pmcids: set[str] = set()
    seen_pmids: set[str] = set()
    all_papers: list[PaperRecord] = []

    for domain in DOMAIN_ORDER:
        tier1_q, broad_q = DOMAIN_QUERIES[domain]
        cand_ids: list[str] = []
        for q in (tier1_q, broad_q):
            for pid in search_pmc_ids(q, retmax=140, cache_dir=scratch_root / "esearch_cache"):
                if pid not in cand_ids and pid not in seen_pmcids:
                    cand_ids.append(pid)

        domain_papers: list[PaperRecord] = []
        journal_counts: Counter[str] = Counter()

        for pmcid in cand_ids:
            if len(domain_papers) >= per_domain:
                break
            if pmcid in seen_pmcids:
                continue
            fetched = download_pmc_xml_with_receipt(pmcid, raw_xml_dir)
            if fetched is None:
                continue
            raw_bytes, receipt = fetched
            next_id = f"P{len(all_papers) + len(domain_papers) + 1:03d}"
            parsed = parse_saved_pmc_xml(raw_bytes, receipt, paper_id=next_id, domain=domain)
            if parsed is None or parsed.pmid in seen_pmids:
                continue
            # Ensure rich multi-journal diversity (cap Nature Communications at 7 per domain)
            j_norm = parsed.journal.lower()
            if "nature communications" in j_norm and journal_counts[j_norm] >= 7:
                continue
            if journal_counts[j_norm] >= 8:
                continue

            seen_pmcids.add(parsed.pmcid)
            seen_pmids.add(parsed.pmid)
            journal_counts[j_norm] += 1
            domain_papers.append(parsed)
            print(
                f"[{domain}] {len(domain_papers)}/{per_domain}: {parsed.paper_id} {parsed.pmcid} "
                f"(PMID:{parsed.pmid}, {parsed.journal}, {parsed.pub_year}, {parsed.word_count}w, "
                f"{len(parsed.evidport_sentences)} sents)",
                flush=True,
            )

        if len(domain_papers) < per_domain:
            raise RuntimeError(
                f"Only harvested {len(domain_papers)}/{per_domain} papers for domain {domain}"
            )
        all_papers.extend(domain_papers)

    domain_counts = {d: sum(1 for p in all_papers if p.domain == d) for d in DOMAIN_ORDER}
    corpus = PaperCorpusFile(
        release=RELEASE,
        paper_count=len(all_papers),
        domain_counts=domain_counts,
        papers=all_papers,
    )

    papers_path = data_dir / "papers_100.json"
    papers_bytes = (
        json.dumps(corpus.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    papers_path.write_bytes(papers_bytes)

    manifest = {
        "release": RELEASE,
        "paper_count": len(all_papers),
        "domain_counts": domain_counts,
        "files": {
            "papers_100.json": {
                "sha256": sha256_bytes(papers_bytes),
                "bytes": len(papers_bytes),
            }
        },
        "papers": [
            {
                "paper_id": p.paper_id,
                "domain": p.domain,
                "pmcid": p.pmcid,
                "pmid": p.pmid,
                "doi": p.doi,
                "journal": p.journal,
                "pub_year": p.pub_year,
                "raw_xml_sha256": p.raw_xml_sha256,
                "abstract_sha256": p.abstract_sha256,
                "excerpt_sha256": p.excerpt_sha256,
            }
            for p in all_papers
        ],
    }
    manifest["manifest_self_note"] = (
        "SHA-256 cryptographic seal of data/papers_100.json and 100 raw PMC XML receipts"
    )
    manifest_path = data_dir / "manifest.sha256.json"
    manifest_path.write_bytes(
        (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    )
    return corpus
