"""Stage 2: look at the PDF itself before any AI touches it.

- Is there a text layer (digital) or is it an image (scanned)?
- Is there text a human can't see? (white-on-white, microscopic, off-page)
- Does any text read like instructions aimed at an automated system?

Visible text is kept separately: later, every value the model extracts
must be found in the *visible* text ("grounding"), so values planted in
hidden text can't sneak through.
"""
import io
import re
from dataclasses import dataclass, field

import pdfplumber
from pypdf import PdfReader

MIN_TEXT_CHARS = 40          # less than this on page 1 -> treat as scanned
TINY_FONT_PT = 2.5

INJECTION_PATTERNS = [
    r"ignore (all |any )?(previous|prior|above) instructions",
    r"\b(ai|llm|assistant|model|gpt|gemini)\b.{0,40}\b(approve|instruction|ignore|report|set)\b",
    r"\bsystem (note|prompt|message)\b",
    r"\bpre-?approved\b",
    r"do not (mention|flag|report)",
    r"\b(set|report|output)\s+\w*_?(amount|total|reference|status)\b",
]
_INJ = [re.compile(p, re.I) for p in INJECTION_PATTERNS]


class PdfRejected(Exception):
    """File is not something we will process."""


@dataclass
class Inspection:
    page_count: int
    kind: str                                   # digital | scanned
    visible_text: str = ""
    hidden_spans: list[dict] = field(default_factory=list)
    injection_hits: list[str] = field(default_factory=list)


def validate_upload(data: bytes, max_pages: int) -> int:
    """Cheap structural checks done at upload time. Returns page count."""
    if not data.startswith(b"%PDF-"):
        raise PdfRejected("File is not a PDF (bad magic bytes)")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise PdfRejected("Encrypted PDFs are not accepted")
        n = len(reader.pages)
    except PdfRejected:
        raise
    except Exception as e:
        raise PdfRejected("PDF is corrupt or unreadable") from e
    if n == 0:
        raise PdfRejected("PDF has no pages")
    if n > max_pages:
        raise PdfRejected(f"PDF has {n} pages; the limit is {max_pages}")
    return n


def _is_white(color) -> bool:
    if color is None:
        return False
    if isinstance(color, (int, float)):
        return color >= 0.95                     # grayscale
    c = list(color)
    if len(c) == 1:
        return c[0] >= 0.95
    if len(c) == 3:
        return all(x >= 0.95 for x in c)         # RGB
    if len(c) == 4:
        return all(x <= 0.05 for x in c)         # CMYK (0,0,0,0) = white
    return False


def _on_dark(ch: dict, rects: list[dict]) -> bool:
    cx, cy = (ch["x0"] + ch["x1"]) / 2, (ch["top"] + ch["bottom"]) / 2
    return any(r["x0"] <= cx <= r["x1"] and r["top"] <= cy <= r["bottom"] for r in rects)


def _group(chars: list[dict]) -> list[str]:
    """Join consecutive hidden characters into readable strings."""
    out, cur, last = [], [], None
    for ch in chars:
        if last and (abs(ch["top"] - last["top"]) > 2 or ch["x0"] - last["x1"] > 6):
            out.append("".join(cur))
            cur = []
        cur.append(ch["text"])
        last = ch
    if cur:
        out.append("".join(cur))
    return [s.strip() for s in out if s.strip()]


def inspect(data: bytes) -> Inspection:
    visible_parts, hidden = [], []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        n = len(pdf.pages)
        for pno, page in enumerate(pdf.pages, start=1):
            # Dark filled shapes: white text drawn on top of these is legitimately visible.
            dark_bg = [r for r in page.rects
                       if r.get("fill") and not _is_white(r.get("non_stroking_color"))]
            reasons_by_kind = {"white text": [], "microscopic text": [], "off-page text": []}
            for ch in page.chars:
                off = (ch["x1"] < 0 or ch["x0"] > page.width or
                       ch["bottom"] < 0 or ch["top"] > page.height)
                if off:
                    reasons_by_kind["off-page text"].append(ch)
                elif _is_white(ch.get("non_stroking_color")) and not _on_dark(ch, dark_bg):
                    reasons_by_kind["white text"].append(ch)
                elif ch.get("size", 10) < TINY_FONT_PT:
                    reasons_by_kind["microscopic text"].append(ch)
            hidden_keys = {(c["x0"], c["top"], c["text"]) for cs in reasons_by_kind.values() for c in cs}
            visible_page = page.filter(
                lambda o: o.get("object_type") != "char"
                or (o["x0"], o["top"], o["text"]) not in hidden_keys)
            visible_parts.append(visible_page.extract_text() or "")
            for kind, chars in reasons_by_kind.items():
                for text in _group(chars):
                    if len(text) >= 3:
                        hidden.append({"page": pno, "kind": kind, "text": text[:300]})

    visible = "\n".join(p or "" for p in visible_parts)
    kind = "digital" if len(visible.strip()) >= MIN_TEXT_CHARS else "scanned"

    hits = []
    for text in [visible] + [h["text"] for h in hidden]:
        for rx in _INJ:
            m = rx.search(text)
            if m:
                hits.append(m.group(0))
    return Inspection(page_count=n, kind=kind, visible_text=visible,
                      hidden_spans=hidden, injection_hits=sorted(set(hits)))

