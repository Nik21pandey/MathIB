"""
MathIB Document Sanitizer Engine v3

Strips third-party watermarks, domains, QR codes, logo images, clickable URI
links, and metadata from examination PDFs while preserving all mathematical
equations, diagrams, graphs, and tables. Includes per-page FzErrorLimit
fallback protection so malformed / resource-heavy legacy PDFs never crash.
"""

import hashlib
import io
import re
from typing import Iterable, List, Optional, Set, Tuple

import pymupdf as fitz
from PIL import Image, ImageDraw

# Verified 16-char SHA-256 prefixes of third-party repeating header/QR logo assets
THIRD_PARTY_LOGO_HASHES: Set[str] = {
    "7e706f3b42839a85",  # ILATE large header logo (2215x990)
    "04dec0dc0bcd5655",  # ILATE footer/corner logo (294x112)
    "be5e410c761136a8",  # ILATE variant logo
    "fa115dca628f0a39",  # ILATE secondary stamp
    "f607ff44e9f0e179",  # Third-party branding stamp
    "5a0363aab7e5ca2c",  # Save My Exams QR banner (260x199)
}

BANNED_DOMAINS: Tuple[str, ...] = (
    "ilate.in",
    "www.ilate",
    "exam-mate.com",
    "www.exam-m",
    "savemyexams.com",
    "savemyexams.co.uk",
    "www.savemyexams",
    "xtremepapers",
    "papacambridge",
    "pastpapers.co",
    "gceguide",
    "dynamicpapers",
    "physicsandmathstutor",
    "revisionvillage",
    "crackap",
    "ibdocuments",
    "ibdocs",
    "tychr",
    "clastify",
    "revisiondojo",
)

BANNED_TEXT_PATTERNS: List[re.Pattern] = [
    re.compile(r"(?:https?://)?(?:www\.)?ilate\.in\S*", re.I),
    re.compile(r"\bImagine\s*[•·.\-|]?\s*Inspire\s*[•·.\-|]?\s*Improve\b", re.I),
    re.compile(r"\bI\s*L\s*A\s*T\s*E\b", re.I),
    re.compile(r"(?:https?://)?(?:www\.)?exam-m(?:ate(?:\.com)?)?\S*", re.I),
    re.compile(r"(?:https?://)?(?:www\.)?savemyexams(?:\.[a-z.]+)?\S*", re.I),
    re.compile(r"\bSave\s*My\s*Exams?\b", re.I),
    re.compile(r"(?:https?://)?(?:www\.)?(?:papacambridge|gceguide|xtremepapers|dynamicpapers|physicsandmathstutor|revisionvillage|pastpapers\.co|ibdocuments|ibdocs|crackap|clastify|revisiondojo)\S*", re.I),
]


def _matches_banned_text(text: str) -> bool:
    if not text:
        return False
    low = text.lower()
    if any(dom in low for dom in BANNED_DOMAINS):
        return True
    return any(pat.search(text) for pat in BANNED_TEXT_PATTERNS)


def _get_logo_xrefs(doc: fitz.Document) -> Set[int]:
    """Scan all pages to collect every xref whose embedded bytes match a known third-party logo/QR."""
    bad_xrefs: Set[int] = set()
    checked: Set[int] = set()
    for page_idx in range(len(doc)):
        page = doc[page_idx]
        try:
            images = page.get_images(full=True)
        except Exception:
            continue
        for img_info in images:
            xref = img_info[0]
            if xref in checked:
                continue
            checked.add(xref)
            try:
                extracted = doc.extract_image(xref)
                raw_img = extracted.get("image") if extracted else None
                if not raw_img:
                    continue
                digest = hashlib.sha256(raw_img).hexdigest()[:16]
                if digest in THIRD_PARTY_LOGO_HASHES:
                    bad_xrefs.add(xref)
            except Exception:
                continue
    return bad_xrefs


def _clean_links(page: fitz.Page) -> None:
    """Remove clickable third-party URI links while preserving internal bookmarks/links."""
    try:
        links = page.get_links()
    except Exception:
        return
    for link in links:
        uri = (link.get("uri") or "").lower()
        if uri and any(dom in uri for dom in BANNED_DOMAINS):
            try:
                page.delete_link(link)
            except Exception:
                pass


def _collect_redact_rects(page: fitz.Page) -> List[fitz.Rect]:
    """Collect bounding boxes for third-party watermark words and text lines."""
    rects: List[fitz.Rect] = []
    # Check phrase-level lines in text dict first
    try:
        text_dict = page.get_text("dict")
        for block in text_dict.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                line_text = "".join(span.get("text", "") for span in line.get("spans", []))
                if _matches_banned_text(line_text):
                    rects.append(fitz.Rect(line["bbox"]) + (-1, -1, 1, 1))
                else:
                    for span in line.get("spans", []):
                        stext = span.get("text", "")
                        if _matches_banned_text(stext):
                            rects.append(fitz.Rect(span["bbox"]) + (-1, -1, 1, 1))
    except Exception:
        pass

    # Also check word-level hits in case text spans split a domain across tokens
    try:
        for word_tuple in page.get_text("words"):
            wx0, wy0, wx1, wy1, wtext = word_tuple[:5]
            if _matches_banned_text(wtext):
                rects.append(fitz.Rect(wx0, wy0, wx1, wy1) + (-1, -1, 1, 1))
    except Exception:
        pass

    return rects


def _raster_fallback_clean_page(src_page: fitz.Page, redact_rects: Iterable[fitz.Rect]) -> fitz.Document:
    """
    Create a single clean PDF page document with redacted areas painted white onto
    a 150-DPI image. Used ONLY when PyMuPDF vector apply_redactions throws FzErrorLimit.
    """
    dpi = 150
    scale = dpi / 72.0
    pix = src_page.get_pixmap(dpi=dpi, alpha=False)
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    draw = ImageDraw.Draw(img)
    for r in redact_rects:
        x0 = max(0, int(r.x0 * scale) - 2)
        y0 = max(0, int(r.y0 * scale) - 2)
        x1 = min(pix.width, int(r.x1 * scale) + 2)
        y1 = min(pix.height, int(r.y1 * scale) + 2)
        if x1 > x0 and y1 > y0:
            draw.rectangle([x0, y0, x1, y1], fill=(255, 255, 255))

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    clean_single = fitz.open()
    new_page = clean_single.new_page(width=src_page.rect.width, height=src_page.rect.height)
    new_page.insert_image(src_page.rect, stream=buf.getvalue())
    return clean_single


class DocumentSanitizer:
    """
    Stateless PDF sanitizer for removing third-party branding/watermarks/links/metadata.
    """

    def sanitize(
        self,
        raw_bytes: bytes,
        clean_watermarks: bool = True,
        add_mathib_branding: bool = False,
    ) -> bytes:
        doc = fitz.open(stream=raw_bytes, filetype="pdf")
        replaced_pages: dict = {}

        if clean_watermarks:
            logo_xrefs = _get_logo_xrefs(doc)
            for page_idx in range(len(doc)):
                page = doc[page_idx]
                _clean_links(page)

                if logo_xrefs:
                    for xref in logo_xrefs:
                        try:
                            page.delete_image(xref)
                        except Exception:
                            pass

                redact_rects = _collect_redact_rects(page)
                if redact_rects:
                    applied = False
                    try:
                        for r in redact_rects:
                            page.add_redact_annot(r, fill=(1, 1, 1))
                        page.apply_redactions(
                            images=fitz.PDF_REDACT_IMAGE_NONE,
                            graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                        )
                        applied = True
                    except Exception:
                        # Clean pending redaction annotations before fallback
                        try:
                            for annot in list(page.annots() or []):
                                if annot.type[0] == fitz.PDF_ANNOT_REDACT:
                                    page.delete_annot(annot)
                        except Exception:
                            pass

                    if not applied:
                        try:
                            replaced_pages[page_idx] = _raster_fallback_clean_page(page, redact_rects)
                        except Exception:
                            pass

        # Reassemble cleanly if any page required raster fallback
        if replaced_pages:
            rebuilt = fitz.open()
            for page_idx in range(len(doc)):
                if page_idx in replaced_pages:
                    rebuilt.insert_pdf(replaced_pages[page_idx])
                    replaced_pages[page_idx].close()
                else:
                    rebuilt.insert_pdf(doc, from_page=page_idx, to_page=page_idx)
            doc.close()
            doc = rebuilt

        if add_mathib_branding:
            for page_idx in range(len(doc)):
                page = doc[page_idx]
                try:
                    w = page.rect.width
                    h = page.rect.height
                    page.insert_text(
                        fitz.Point(max(24, w - 165), h - 14),
                        "MathIB Exam Vault",
                        fontsize=7.5,
                        color=(0.55, 0.58, 0.65),
                    )
                except Exception:
                    pass

        # Scrub document metadata cleanly
        try:
            orig_meta = doc.metadata or {}
            title = orig_meta.get("title") or ""
            if _matches_banned_text(title):
                title = ""
            doc.set_metadata({
                "title": title,
                "author": "MathIB",
                "subject": "Mathematics Examination Paper",
                "creator": "MathIB Exam Vault",
                "producer": "MathIB DocumentSanitizer",
                "keywords": "",
            })
        except Exception:
            pass

        try:
            doc.del_xml_metadata()
        except Exception:
            pass

        try:
            result = doc.tobytes(garbage=3, deflate=True)
        except Exception:
            result = doc.tobytes(garbage=0, deflate=True)
        finally:
            doc.close()

        return result
