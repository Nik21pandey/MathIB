"""
MathIB Universal Paper Separation, Watermark-Scrubbing, Pairing & GCS Sync Pipeline

Features:
- Discovers all PDFs in backend/ingestion_staging/
- Deduplicates by SHA-256 content hash
- Excludes non-math files, commercial textbooks, and redundant merged books whose separated files already exist
- Extracts clean titles from PDF cover sheets (especially SaveMyExams hash-named PDFs)
- Auto-pairs Question Papers with their exact Mark Schemes across IBDP, MYP, IGCSE 0580/0607/0606, A-Level 9709, Edexcel 4MA1
- Strips ALL external text watermarks, margin stamps, third-party logo/QR images, clickable URLs, and metadata via DocumentSanitizer v2
- Compresses & renders first-page PNG thumbnails
- Uploads concurrently to GCS bucket mathib-vault-us (skipping already-uploaded blobs unless --force-reupload)
- Merges cleanly with existing verified 87 papers and writes both backend & frontend official_papers.json

Usage:
  python ingest_all_papers_to_gcs.py --dry-run
  python ingest_all_papers_to_gcs.py
"""

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
STAGING_DIR = BACKEND_DIR / "ingestion_staging"
BACKEND_CATALOG = BACKEND_DIR / "apps" / "papers" / "seed" / "official_papers.json"
FRONTEND_CATALOG = ROOT / "frontend" / "src" / "data" / "official_papers.json"
DEFAULT_KEY_PATH = Path(r"c:\Users\nikhi\Downloads\mathib-production-a1bc3b73dc9d.json")

BUCKET_NAME = "mathib-vault-us"
PROJECT_ID = "mathib-production"

sys.path.insert(0, str(BACKEND_DIR))

import pymupdf as fitz
from apps.papers.sanitizer import DocumentSanitizer
from apps.papers.pdf_utils import extract_pdf_info

SKIP_PATH_FRAGMENTS = (
    "cp physics",
    "physics_data_booklet",
    "vdoc.pub",
    "stocks-to-riches",
    "the-catcher-in-the-rye",
    "intelligent-investor",
    "pathfinder-for-olympiad",
    "mastering_amc",
    "_compress",
    "haese",
    "course companion",
    "coursebook",
    "workbook",
    "mathematics - mathematics",
    "grade 7 mathematics.pdf",
    "intl_mathematics",
    "ilate_backup_2_igcse_0580_0607_and_g10_im2\\",
    "ilate_backup_2_igcse_0580_0607_and_g10_im2/",
)

# Redundant giant compendiums already split into individual subfolder papers
SKIP_MERGED_EXACT = {
    "old higher level core 2006-19.pdf",
    "old standard level 2006-19.pdf",
    "ilate_0580_past_papers_2022-2026_question_papers.pdf",
    "ilate_0580_past_papers_2022-2026_mark_schemes.pdf",
    "2025 paper 2 qp_merged.pdf",
    "2025 paper 4 qp_merged.pdf",
    "2025 paper 4 ms_merged.pdf",
    "2025 paper 6 qp_merged.pdf",
    "2025 paper 6 ms_merged.pdf",
    "im p6 20 old.pdf",
    "im old 17-14 20p2.pdf",
    "im old 17-14 20p2 ms.pdf",
    "im old 17-14 20p4.pdf",
    "im old 17-14 20p4 ms.pdf",
    "im old 20p p4 qp.pdf",
    "0580 core p1 20 ms.pdf",
    "0580 core p1 20 qp.pdf",
    "0580 core p3 20 ms.pdf",
    "0580 core p3 20 qp.pdf",
    "add maths p1 25p ms.pdf",
    "add maths p1 25p qp.pdf",
    "add maths p2 25p ms.pdf",
    "add maths p2 25p qp.pdf",
    "edexcel (9-1) 1h 12 ms.pdf",
    "edexcel (9-1) 1h 12 qp.pdf",
    "edexcel (9-1) 2h 12 ms.pdf",
    "edexcel (9-1) 2h 12 qp.pdf",
    "edexcel 1h 10 ms.pdf",
    "edexcel 1h 10 qp.pdf",
    "edexcel 2h 10 ms.pdf",
    "edexcel 2h 10 qp.pdf",
    "as level prob & stat 1 20p.pdf",
    "as level pure math 1 20p.pdf",
    "a level pure math 2 ms.pdf",
    "a level pure math 2 qp.pdf",
    "a level pure math 3 ms.pdf",
    "a level pure math 3 qp.pdf",
    "ai hl 2024 p 1 & 2.pdf",
    "ai hl 2024 p 1 & 2 ms.pdf",
}

SKIP_STUDENT_DRAFTS = (
    "arnav",
    "ayaan",
    "annika",
    "shreya narang",
    "sharduls",
    "rr 10g",
)


def slugify_clean(text: str, max_len: int = 72) -> str:
    s = html.unescape(text).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return (s[:max_len].strip("-")) or "paper"


def clean_display_text(text: str) -> str:
    s = html.unescape(text)
    s = s.replace("&amp-", "& ")
    s = re.sub(r"^ILATE[_\s]+", "", s, flags=re.I)
    s = re.sub(r"\s*\(\d+\)\s*$", "", s)
    s = s.replace("_", " ")
    s = s.replace("Extented", "Extended").replace("Algebric", "Algebraic")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def should_skip_path(p: Path) -> Optional[str]:
    rel = str(p.relative_to(STAGING_DIR)).lower().replace("\\", "/")
    name = p.name.lower()
    if any(frag.replace("\\", "/") in rel for frag in SKIP_PATH_FRAGMENTS):
        return "excluded_book_or_non_math"
    if name in SKIP_MERGED_EXACT:
        return "already_split_compendium"
    if "pastpapers" in name or "past papers" in name:
        if any(y in name for y in ("25-21", "24-21", "21-24", "2006-19", "2022-2026")):
            return "already_split_compendium"
    if any(st in rel for st in SKIP_STUDENT_DRAFTS):
        return "personal_student_draft"
    if re.search(r"\s*\(\d+\)\.pdf$", name):
        # Skip duplicate copy "(1).pdf" if non-(1) twin exists in same folder
        base_candidate = p.with_name(re.sub(r"\s*\(\d+\)(\.pdf)$", r"\1", p.name, flags=re.I))
        if base_candidate.exists():
            return "duplicate_filename_copy"
    # Merged multi-paper bundles in IB/IM/0580 subfolders (>40p and filename starts with P2/P4/IM/0580 or mentions ' 20P'/' 15P')
    if re.search(r"\b(15p|20p|25p|12\s*qp|12\s*ms|10\s*qp|10\s*ms)\b", name) and "ilate" not in name:
        return "already_split_compendium"
    if "checkpoints/combined pdfs" in rel or "im old" in name and p.stat().st_size > 4_000_000:
        return "large_merged_pack"
    return None


def inspect_sme_title(p: Path) -> Tuple[str, str, int]:
    """Read SaveMyExams Page 1 metadata to recover genuine Topic Title & Difficulty."""
    try:
        doc = fitz.open(p)
        n_pages = len(doc)
        lines = [l.strip() for l in doc[0].get_text("text").splitlines() if l.strip()]
        doc.close()
    except Exception:
        return (clean_display_text(p.stem), p.parent.name, 1)

    section = p.parent.parent.name if p.parent.parent.name != "SaveMyExam" else p.parent.name
    topic = p.parent.name
    difficulty = ""

    # Look for 'Section', <val>, 'Topic', <val>, 'Difficulty', <val>
    for i, ln in enumerate(lines[:-1]):
        if ln == "Section":
            section = lines[i + 1]
        elif ln == "Topic":
            topic = lines[i + 1]
        elif ln == "Difficulty":
            difficulty = lines[i + 1]

    if "notes" in p.parent.name.lower() or "chapter-wise" in str(p).lower().replace("\\", "/"):
        # Revision notes PDFs: full book uses filename stem, chapter-wise uses lines[4]
        if p.stem.isdigit() and len(lines) > 4:
            cand = lines[4]
            if cand.lower() in ("contents", "your notes") and len(lines) > 5:
                cand = lines[5]
            return (f"{cand} · IGCSE Revision Notes"[:120], p.parent.name, n_pages)
        return (f"{clean_display_text(p.stem)} · IGCSE Revision Notes"[:120], p.parent.name, n_pages)

    # Question sheet with hash filename or topic sheet
    is_non_calc = "non calculator" in str(p).lower() or "noncal" in p.name.lower()
    calc_tag = " · Non-Calc" if is_non_calc else ""
    if difficulty:
        title = f"{topic} ({difficulty}{calc_tag}) · {section}"
    elif lines and "Algebraic Fractions" in lines[0:6]:
        title = f"{lines[4]}{calc_tag} · {section}" if len(lines) > 4 else topic
    else:
        raw_t = p.stem
        if len(raw_t) >= 12 and " " not in raw_t:
            raw_t = topic
        title = f"{clean_display_text(raw_t)}{calc_tag} · {section}"
    return (title[:120], section, n_pages)


def classify_pdf(p: Path) -> Dict[str, Any]:
    """
    Classify any clean staging PDF into canonical metadata, category, QP vs MS role,
    and deterministic pairing key.
    """
    rel = str(p.relative_to(STAGING_DIR)).replace("\\", "/")
    rel_l = rel.lower()
    name = p.name
    stem = p.stem
    stem_l = stem.lower()

    is_ms = bool(
        re.search(r"(_markscheme|_ms\b|_rms_|_msc_|mark[\s_-]?scheme|\bms\b|\bans\b|-rms-)", stem_l)
        or (
            ("/ms/" in rel_l or "/ans/" in rel_l)
            and not re.search(r"([_-]qp\b|[_-]qs\b|-que-|question[\s_-]?paper)", stem_l)
        )
    )

    # Check Edexcel 4MA1
    if "ilate/edexcel" in rel_l or "4ma1" in stem_l:
        paper_m = re.search(r"\b(1h|2h|1f|2f)\b", stem_l)
        paper_num = f"Paper {paper_m.group(1).upper()}" if paper_m else "Paper 1H"
        yr_m = re.search(r"(20\d{2})", stem_l)
        if yr_m:
            year = int(yr_m.group(1))
        else:
            short_yr_m = re.search(r"[_-]([msw])(\d{2})[_-]", stem_l)
            year = (2000 + int(short_yr_m.group(2))) if short_yr_m else 2022

        date_m = re.search(r"(20\d{6})", stem_l)
        season = "May/June"
        if any(k in stem_l for k in ("november", "_w", "-w")):
            season = "Oct/Nov"
        elif any(k in stem_l for k in ("january", "jan-", "jan_")):
            season = "Jan"
        elif date_m:
            mm = int(date_m.group(1)[4:6])
            season = "Jan" if mm <= 3 else ("Oct/Nov" if mm >= 10 else "May/June")

        return {
            "path": p,
            "rel": rel,
            "is_ms": is_ms,
            "pair_key": f"edexcel::{paper_num}::{year}::{season}",
            "curriculum": "Pearson Edexcel IGCSE Mathematics A (4MA1)",
            "subject": "Mathematics",
            "category": "past-year-papers",
            "paperNumber": paper_num,
            "year": year,
            "season": season,
            "zone": "Higher" if "H" in paper_num else "Foundation",
            "title": f"Edexcel IGCSE 4MA1 {paper_num} · {season} {year}",
        }

    # Check Cambridge official code (0580, 0607, 0606, 9709, 1112, 1113, 0862)
    cam_m = re.search(
        r"(0580|0607|0606|9709|1112|1113|0862)[_-]([msw])(\d{2})[_-](qp|ms)[_-](\d{1,2}(?:\s*\([^)]+\)\d?)?|\d{2})",
        stem_l,
    )
    if cam_m:
        code, sess_c, yy, role, comp = cam_m.groups()
        year = 2000 + int(yy)
        season = {"m": "Feb/March", "s": "May/June", "w": "Oct/Nov"}[sess_c]
        comp_digits = re.sub(r"[^0-9]", "", comp)
        p_digit = comp_digits[0] if comp_digits else "1"
        v_digit = comp_digits[1] if len(comp_digits) > 1 else ""
        paper_num = f"Paper {p_digit}"
        zone = f"Variant {v_digit}" if v_digit else "Standard"
        curr_map = {
            "0580": ("Cambridge IGCSE Mathematics (0580)", "Mathematics"),
            "0607": ("Cambridge IGCSE International Mathematics (0607)", "International Mathematics"),
            "0606": ("Cambridge IGCSE Additional Mathematics (0606)", "Additional Mathematics"),
            "9709": ("Cambridge AS & A-Level Mathematics (9709)", "Mathematics"),
            "1112": ("Cambridge Lower Secondary Checkpoint", "Mathematics"),
            "1113": ("Cambridge Lower Secondary Checkpoint", "Mathematics"),
            "0862": ("Cambridge Lower Secondary Checkpoint", "Mathematics"),
        }
        curriculum, subject = curr_map[code]
        code_fmt = f"{code}/{comp_digits}" if comp_digits else code
        return {
            "path": p,
            "rel": rel,
            "is_ms": role == "ms",
            "pair_key": f"cam::{code}::{year}::{sess_c}::{comp_digits}",
            "curriculum": curriculum,
            "subject": subject,
            "category": "past-year-papers",
            "paperNumber": paper_num,
            "year": year,
            "season": season,
            "zone": zone,
            "title": f"{code_fmt} {paper_num} · {season} {year}",
        }

    # Check IBDP Official Past Papers (2021-2025 + Old HL/SL)
    if "ibdp past papers" in rel_l:
        track = "IBDP Mathematics AA HL"
        if "aa sl" in rel_l or "standard_level" in rel_l or "old standard level" in rel_l:
            track = "IBDP Mathematics AA SL" if "202" in rel_l else "IBDP Mathematics SL (2006–2019)"
        elif "ai hl" in rel_l or "applications_and_interpretation" in rel_l and "_hl" in stem_l:
            track = "IBDP Mathematics AI HL"
        elif "ai sl" in rel_l or ("applications_and_interpretation" in rel_l and "_sl" in stem_l):
            track = "IBDP Mathematics AI SL"
        elif "old higher level" in rel_l:
            track = "IBDP Mathematics HL (2006–2019)"

        yr_m = re.search(r"(199\d|20[0-2]\d)", rel_l)
        year = int(yr_m.group(1)) if yr_m else 2023
        season = "Oct/Nov" if any(k in rel_l for k in ("nov", "oct")) else "May/June"
        p_m = re.search(r"paper[_\s-]*([123])", stem_l)
        paper_num = f"Paper {p_m.group(1)}" if p_m else "Paper 1"
        tz_m = re.search(r"(tz[012])", stem_l)
        zone = tz_m.group(1).upper() if tz_m else "Timezone 0"
        short_track = track.replace("IBDP Mathematics ", "")
        pair_key = f"ibdp::{slugify_clean(track)}::{year}::{season}::{paper_num}::{zone}"
        return {
            "path": p,
            "rel": rel,
            "is_ms": is_ms,
            "pair_key": pair_key,
            "curriculum": track,
            "subject": "Mathematics",
            "category": "past-year-papers",
            "paperNumber": paper_num,
            "year": year,
            "season": season,
            "zone": zone,
            "title": f"{short_track} {paper_num} · {season} {year} ({zone})",
        }

    # Check ILATE Backup 1 & 2 Curated Mock Papers & Worksheets
    if "ilate_backup_" in rel_l:
        base_stem = re.sub(r"(_Markscheme|_MS)$", "", stem, flags=re.I)
        if "myp" in stem_l:
            curriculum = "IB Middle Years Programme (MYP)"
            yr = 2026
        elif "aa_hl" in stem_l:
            curriculum = "IBDP Mathematics AA HL"
            yr = 2026
        elif "ai_sl" in stem_l:
            curriculum = "IBDP Mathematics AI SL"
            yr = 2026
        elif "0607" in stem_l:
            curriculum = "Cambridge IGCSE International Mathematics (0607)"
            yr = 2026
        else:
            curriculum = "Cambridge IGCSE Mathematics (0580)"
            yr = 2026

        p_m = re.search(r"Paper[_\s]*([1234])", base_stem, flags=re.I)
        paper_num = f"Paper {p_m.group(1)}" if p_m else "Worksheet"
        title_clean = clean_display_text(base_stem)
        category = "topical-past-papers" if "worksheet" in stem_l else "past-year-papers"
        return {
            "path": p,
            "rel": rel,
            "is_ms": is_ms,
            "pair_key": f"backup::{base_stem.lower()}",
            "curriculum": curriculum,
            "subject": "Mathematics",
            "category": category,
            "paperNumber": paper_num,
            "year": yr,
            "season": "Predicted 2026",
            "zone": "Practice",
            "title": title_clean,
        }

    # Check SaveMyExams Topic Questions & Notes
    if "savemyexam" in rel_l:
        title_clean, section, _ = inspect_sme_title(p)
        is_note = "notes" in rel_l
        return {
            "path": p,
            "rel": rel,
            "is_ms": False,
            "pair_key": f"sme::{rel_l}",
            "curriculum": "Cambridge IGCSE Mathematics (0580)",
            "subject": section or "Mathematics",
            "category": "topical-past-papers",
            "paperNumber": "Revision Notes" if is_note else "Topical Qs",
            "year": 2025,
            "season": "Topical",
            "zone": "Extended",
            "title": title_clean,
        }

    # Check IBDP Topical Packs & Topicwise / ASB / Exam-Mate Topic Wise / Root worksheets
    if any(k in rel_l for k in ("aa hl papers", "aa sl papers", "ai hl papers", "ai sl papers", "ilate/topicwise", "topic wise", "asb worksheet", "im p2 & p4 75", "math/")):
        base_stem = re.sub(r"[\s_-]+(markscheme|ms|qs|qp|ans)\b", "", stem, flags=re.I).strip()
        base_stem_norm = re.sub(r"\s+\bN\b\s*$", "", base_stem, flags=re.I).strip()
        base_key = slugify_clean(f"{p.parent.name}-{base_stem_norm}")
        curr = "Cambridge IGCSE Mathematics (0580)"
        if "aa hl" in rel_l or "aahl" in stem_l:
            curr = "IBDP Mathematics AA HL"
        elif "aa sl" in rel_l or "aa_sl" in stem_l:
            curr = "IBDP Mathematics AA SL"
        elif "ai hl" in rel_l:
            curr = "IBDP Mathematics AI HL"
        elif "ai sl" in rel_l:
            curr = "IBDP Mathematics AI SL"
        elif "0607" in rel_l or "im " in rel_l or "p2 75" in stem_l:
            curr = "Cambridge IGCSE International Mathematics (0607)"
        elif "a level" in rel_l or "as level" in rel_l:
            curr = "Cambridge AS & A-Level Mathematics (9709)"
        elif "0606" in rel_l or "add math" in rel_l:
            curr = "Cambridge IGCSE Additional Mathematics (0606)"

        p_m = re.search(r"\b(?:Paper|P)\s*([1-6])\b", stem, flags=re.I)
        paper_num = f"Paper {p_m.group(1)}" if p_m else "Topical Pack"
        return {
            "path": p,
            "rel": rel,
            "is_ms": is_ms,
            "pair_key": f"topical::{p.parent.name.lower()}::{base_key}",
            "curriculum": curr,
            "subject": "Mathematics",
            "category": "topical-past-papers",
            "paperNumber": paper_num,
            "year": 2025,
            "season": "Topical",
            "zone": "Standard",
            "title": clean_display_text(base_stem or stem),
        }

    return None


def _worker_sanitize(
    task: Tuple[str, Optional[str], str, str, bool, int]
) -> Tuple[int, Optional[bytes], Optional[bytes], int, Optional[bytes], Optional[str]]:
    """Process a single QP (+ optional MS) in a worker process with pickle-safe error capture."""
    qp_path_str, ms_path_str, blob_qp, blob_ms, already_in_gcs, idx = task
    try:
        if already_in_gcs:
            with fitz.open(qp_path_str) as doc:
                page_count = len(doc) or 1
            return idx, b"", None, page_count, None, None

        sanitizer = DocumentSanitizer()
        raw_qp = Path(qp_path_str).read_bytes()
        cleaned_qp = sanitizer.sanitize(raw_qp, clean_watermarks=True)
        page_count, thumb_bytes = extract_pdf_info(cleaned_qp)

        cleaned_ms = None
        if ms_path_str:
            raw_ms = Path(ms_path_str).read_bytes()
            cleaned_ms = sanitizer.sanitize(raw_ms, clean_watermarks=True)

        return idx, cleaned_qp, cleaned_ms, page_count or 1, thumb_bytes, None
    except Exception as exc:
        return idx, None, None, 1, None, f"{type(exc).__name__}: {exc}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Classify and report plan without uploading")
    parser.add_argument("--force-reupload", action="store_true", help="Re-upload even if blob path already exists in GCS")
    parser.add_argument("--limit", type=int, default=0, help="Limit total upload items (0 = all)")
    parser.add_argument("--workers", type=int, default=4, help="Parallel sanitize workers")
    args = parser.parse_args()

    print(f"Scanning {STAGING_DIR} ...")
    all_pdfs = sorted(STAGING_DIR.rglob("*.pdf"))
    print(f"Discovered {len(all_pdfs)} total PDF files.")

    # Load existing 87 official papers to preserve & avoid duplicating
    existing_papers: List[Dict[str, Any]] = []
    if BACKEND_CATALOG.exists():
        existing_papers = json.loads(BACKEND_CATALOG.read_text(encoding="utf-8"))
    existing_titles = {p["title"].lower(): p for p in existing_papers}
    existing_urls = {p.get("pdfUrl", "") for p in existing_papers}

    seen_hashes = set()
    skipped_reasons = Counter()
    classified_items = []

    for p in all_pdfs:
        reason = should_skip_path(p)
        if reason:
            skipped_reasons[reason] += 1
            continue
        try:
            h = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
        except Exception:
            skipped_reasons["unreadable_pdf"] += 1
            continue
        if h in seen_hashes:
            skipped_reasons["sha256_duplicate"] += 1
            continue
        seen_hashes.add(h)

        meta = classify_pdf(p)
        if not meta:
            skipped_reasons["unclassified"] += 1
            continue
        meta["sha"] = h
        classified_items.append(meta)

    # Pair QPs and MSs by pair_key
    buckets_qp = defaultdict(list)
    buckets_ms = defaultdict(list)
    for item in classified_items:
        if item["is_ms"]:
            buckets_ms[item["pair_key"]].append(item)
        else:
            buckets_qp[item["pair_key"]].append(item)

    upload_units = []
    orphan_ms_count = 0

    for key, qlist in buckets_qp.items():
        qp_item = qlist[0]
        ms_item = buckets_ms[key][0] if buckets_ms.get(key) else None

        # Skip if exact same title already in existing 87 (unless MS missing and we just found one!)
        t_low = qp_item["title"].lower()
        if t_low in existing_titles:
            skipped_reasons["already_in_official_87"] += 1
            continue

        # Also check Cambridge code match in existing 87 (e.g. '0580/42 Paper 4 ... May/June 2024')
        cam_sig = re.match(r"^(\d{4}/\d{2})\s+", qp_item["title"])
        if cam_sig and any(
            cam_sig.group(1) in ex_t and str(qp_item["year"]) in ex_t and qp_item["season"].lower() in ex_t
            for ex_t in existing_titles
        ):
            skipped_reasons["already_in_official_87"] += 1
            continue

        slug_curr = slugify_clean(qp_item["curriculum"], 30)
        slug_base = slugify_clean(f"{qp_item['title']}-{qp_item['sha'][:6]}", 64)
        blob_qp = f"papers/{slug_curr}/{qp_item['year']}/{slug_base}_qp.pdf"
        blob_ms = f"markschemes/{slug_curr}/{qp_item['year']}/{slug_base}_ms.pdf" if ms_item else None
        blob_thumb = f"thumbnails/{slug_curr}/{qp_item['year']}/{slug_base}_thumb.png"

        upload_units.append(
            {
                "qp": qp_item,
                "ms": ms_item,
                "blob_qp": blob_qp,
                "blob_ms": blob_ms,
                "blob_thumb": blob_thumb,
            }
        )

    for key in buckets_ms:
        if key not in buckets_qp:
            orphan_ms_count += len(buckets_ms[key])

    if args.limit > 0:
        upload_units = upload_units[: args.limit]

    # Disambiguate any duplicate titles across upload units cleanly
    used_titles = {t.lower() for t in existing_titles}
    for u in upload_units:
        raw_t = u["qp"]["title"]
        cand = raw_t
        suffix_num = 2
        while cand.lower() in used_titles:
            cand = f"{raw_t} ({suffix_num})"
            suffix_num += 1
        u["qp"]["title"] = cand
        used_titles.add(cand.lower())

    # Summary statistics
    curr_counts = Counter(u["qp"]["curriculum"] for u in upload_units)
    cat_counts = Counter(u["qp"]["category"] for u in upload_units)
    paired_counts = sum(1 for u in upload_units if u["ms"] is not None)

    print("\n=== DRY RUN / INGESTION MANIFEST ===")
    print(f"Existing preserved papers: {len(existing_papers)}")
    print(f"New unique papers to process: {len(upload_units)} (Paired with MS: {paired_counts}, Single QP/Topical: {len(upload_units) - paired_counts})")
    print(f"Unmatched standalone MS skipped: {orphan_ms_count}")
    print(f"Skipped breakdown: {dict(skipped_reasons)}")
    print(f"By Category: {dict(cat_counts)}")
    print("By Curriculum:")
    for c, n in curr_counts.most_common():
        print(f"  {c}: {n}")

    print("\nSample New Items (first 15):")
    for u in upload_units[:15]:
        ms_tag = "+MS" if u["ms"] else "   "
        print(f"  [{u['qp']['category'][:7]}] [{ms_tag}] {u['qp']['curriculum']} | {u['qp']['title']}")

    if args.dry_run:
        print("\nDry run complete (--dry-run). No GCS uploads or catalog writes performed.")
        return

    # Connect to GCS
    key_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or str(DEFAULT_KEY_PATH)
    if not os.path.exists(key_path):
        raise FileNotFoundError(f"GCS service account JSON not found at {key_path}")

    from google.cloud import storage
    from google.oauth2 import service_account

    creds = service_account.Credentials.from_service_account_file(key_path)
    gcs_client = storage.Client(credentials=creds, project=PROJECT_ID)
    bucket = gcs_client.bucket(BUCKET_NAME)

    existing_gcs_blobs = set()
    if not args.force_reupload:
        print(f"\nFetching existing GCS blob list from {BUCKET_NAME}...")
        existing_gcs_blobs = {b.name for b in gcs_client.list_blobs(bucket)}
        print(f"Found {len(existing_gcs_blobs)} existing blobs in GCS.")

    def upload_one_gcs(blob_path: str, data: bytes, content_type: str) -> str:
        last_exc = None
        for attempt in range(3):
            try:
                blob = bucket.blob(blob_path)
                blob.upload_from_string(data, content_type=content_type, timeout=120)
                return f"https://storage.googleapis.com/{BUCKET_NAME}/{blob_path}"
            except Exception as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(1.0 * (attempt + 1))
        raise last_exc

    t0 = time.perf_counter()
    new_catalog_entries: List[Dict[str, Any]] = []
    errors = 0

    # Prepare worker tasks
    next_id = max([int(p.get("id", 0)) for p in existing_papers] or [200]) + 1

    # Process in clean batches to keep memory bounded on Windows
    batch_size = 40
    total = len(upload_units)
    for b_start in range(0, total, batch_size):
        batch = upload_units[b_start : b_start + batch_size]
        already_flags = [
            (not args.force_reupload)
            and (u["blob_qp"] in existing_gcs_blobs)
            and (not u["blob_ms"] or u["blob_ms"] in existing_gcs_blobs)
            and (u["blob_thumb"] in existing_gcs_blobs)
            for u in batch
        ]
        worker_inputs = [
            (
                str(u["qp"]["path"]),
                str(u["ms"]["path"]) if u["ms"] else None,
                u["blob_qp"],
                u["blob_ms"] or "",
                already_flags[idx],
                idx,
            )
            for idx, u in enumerate(batch)
        ]

        sanitized_results = {}
        if all(already_flags):
            for w_in in worker_inputs:
                r_idx, c_qp, c_ms, pg_cnt, thumb_b, err = _worker_sanitize(w_in)
                sanitized_results[r_idx] = (c_qp, c_ms, pg_cnt, thumb_b, err)
        else:
            with ProcessPoolExecutor(max_workers=args.workers) as ppool:
                for res in ppool.map(_worker_sanitize, worker_inputs):
                    r_idx, c_qp, c_ms, pg_cnt, thumb_b, err = res
                    sanitized_results[r_idx] = (c_qp, c_ms, pg_cnt, thumb_b, err)

        # Upload sanitized bytes concurrently to GCS
        with ThreadPoolExecutor(max_workers=12) as tpool:
            future_map = {}
            for idx, u in enumerate(batch):
                c_qp, c_ms, pg_cnt, thumb_b, err = sanitized_results[idx]
                if err:
                    errors += 1
                    print(f"  WARN sanitize error [{u['qp']['title']}]: {err}", flush=True)
                    continue
                if c_qp and (args.force_reupload or u["blob_qp"] not in existing_gcs_blobs):
                    future_map[tpool.submit(upload_one_gcs, u["blob_qp"], c_qp, "application/pdf")] = ("qp", idx)
                if u["blob_ms"] and c_ms and (args.force_reupload or u["blob_ms"] not in existing_gcs_blobs):
                    future_map[tpool.submit(upload_one_gcs, u["blob_ms"], c_ms, "application/pdf")] = ("ms", idx)
                if thumb_b and (args.force_reupload or u["blob_thumb"] not in existing_gcs_blobs):
                    future_map[tpool.submit(upload_one_gcs, u["blob_thumb"], thumb_b, "image/png")] = ("thumb", idx)

            for fut in as_completed(future_map):
                try:
                    fut.result()
                except Exception as exc:
                    errors += 1
                    print(f"  WARN GCS upload error: {exc}", flush=True)

        for idx, u in enumerate(batch):
            c_qp, c_ms, pg_cnt, thumb_b, err = sanitized_results[idx]
            if err:
                continue
            already_ok = already_flags[idx]
            has_ms = bool(u["blob_ms"] and (c_ms or already_ok))
            has_thumb = bool(thumb_b or already_ok)
            qp_meta = u["qp"]
            new_catalog_entries.append(
                {
                    "id": next_id,
                    "title": qp_meta["title"],
                    "curriculum": qp_meta["curriculum"],
                    "subject": qp_meta["subject"],
                    "category": qp_meta["category"],
                    "paperNumber": qp_meta["paperNumber"],
                    "year": qp_meta["year"],
                    "season": qp_meta["season"],
                    "zone": qp_meta["zone"],
                    "totalPages": pg_cnt,
                    "pdfUrl": f"https://storage.googleapis.com/{BUCKET_NAME}/{u['blob_qp']}",
                    "markschemeUrl": (
                        f"https://storage.googleapis.com/{BUCKET_NAME}/{u['blob_ms']}"
                        if has_ms
                        else None
                    ),
                    "thumbnailUrl": (
                        f"https://storage.googleapis.com/{BUCKET_NAME}/{u['blob_thumb']}"
                        if has_thumb
                        else None
                    ),
                }
            )
            next_id += 1

        done = min(b_start + batch_size, total)
        elapsed = time.perf_counter() - t0
        print(f"  Processed & synced {done}/{total} items ({elapsed:.1f}s elapsed, errors={errors})", flush=True)

    # Backfill 'category': 'past-year-papers' on existing preserved items if absent
    combined_catalog = []
    for ex in existing_papers:
        entry = dict(ex)
        entry.setdefault("category", "past-year-papers")
        combined_catalog.append(entry)
    combined_catalog.extend(new_catalog_entries)

    BACKEND_CATALOG.write_text(json.dumps(combined_catalog, indent=2), encoding="utf-8")
    FRONTEND_CATALOG.write_text(json.dumps(combined_catalog, indent=2), encoding="utf-8")
    print(f"\nCOMPLETE! Wrote {len(combined_catalog)} clean papers to:")
    print(f"  - {BACKEND_CATALOG}")
    print(f"  - {FRONTEND_CATALOG}")


if __name__ == "__main__":
    main()
