"""PDF reading: Level 1 (header + total) and Level 2 (line items) from the text
layer of digital PDFs, using PyMuPDF.

Unreadable PDFs (no text layer, or a garbled one) are detected and reported;
we never fill the form with guessed data. Every extracted value still goes
through the normal server-side validation before it can be saved or submitted.
"""
import logging
import re
from dataclasses import dataclass, field

import pymupdf

from app.services.parsing import format_date, paise_to_plain, parse_date, parse_money_paise

log = logging.getLogger("app.extraction")

METHOD_TEXT = "text_layer"
METHOD_UNREADABLE = "unreadable_manual"
METHOD_MANUAL = "manual"
METHOD_LABELS = {
    METHOD_TEXT: "Automatic (PDF text layer)",
    METHOD_UNREADABLE: "Manual entry (PDF text unreadable)",
    METHOD_MANUAL: "Manual entry",
}

MONEY = r"(?:₹|Rs\.?|INR)?\s?\d[\d,]*(?:\.\d{1,2})?"
DATE = r"\d{1,2}\s*[-/.]\s*\d{1,2}\s*[-/.]\s*\d{4}|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+\d{4}"

PO_NUMBER_RE = re.compile(
    r"(?:P\.?\s?O\.?\s*(?:Number|No\.?|Num\.?|#)|Purchase\s+Order\s+(?:Number|No\.?|#)"
    r"|Order\s+(?:Number|No\.?|#))\s*[:#\-]?\s*([A-Z0-9][A-Z0-9\-/_.]*\d[A-Z0-9\-/_]*)", re.I)
PO_DATE_RE = re.compile(rf"(?:P\.?\s?O\.?\s*Date|Order\s+Date|Date)\s*[:\-]?\s*({DATE})", re.I)
ANY_DATE_RE = re.compile(rf"\b({DATE})\b")
VENDOR_RE = re.compile(r"(?:Vendor|Supplier)(?:\s+Name)?\s*[:\-]\s*([^\n]+)", re.I)
TOTAL_RES = [
    re.compile(rf"(?:P\.?\s?O\.?\s+TOTAL|GRAND\s+TOTAL|TOTAL\s+AMOUNT|NET\s+TOTAL|TOTAL\s+VALUE)\s*[:\-]?\s*({MONEY})", re.I),
    re.compile(rf"(?<!SUB)(?<!SUB\s)\bTOTAL\b\s*[:\-]?\s*({MONEY})", re.I),
]
ITEM_ROW_RE = re.compile(
    rf"^(?:\d{{1,3}}\.?\s+)?"                                 # optional Sr. no.
    rf"(?P<sku>[A-Za-z0-9][A-Za-z0-9\-_/.]*\d[A-Za-z0-9\-_/.]*)\s+"
    rf"(?P<desc>.+?)\s+"
    rf"(?P<qty>\d[\d,]*(?:\.\d+)?)\s+"
    rf"(?:[A-Za-z]{{1,5}}\s+)?"                               # optional unit (Nos, Pcs)
    rf"(?P<price>{MONEY})\s+(?P<total>{MONEY})$")
MONEY_TOKEN_RE = re.compile(r"(?:₹|Rs\.?|INR)\s?\d|\d[\d,]*\.\d{2}\b")

# Words we expect on any purchase order. A garbled text layer has plenty of
# characters but none of these, so "is there text?" alone is not enough.
ANCHOR_WORDS = {"purchase", "order", "vendor", "supplier", "date", "total", "qty", "quantity",
                "description", "amount", "price", "unit", "sku", "item", "invoice", "payment",
                "delivery", "gst", "gstin", "rate", "terms", "signatory", "number"}


@dataclass
class ExtractionResult:
    method: str
    readable: bool
    message: str
    fields: dict = field(default_factory=dict)
    items: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)


class InvalidPDF(Exception):
    pass


def assess_text(text: str) -> tuple[bool, str, dict]:
    """Decide whether a text layer is usable. Returns (readable, reason, stats)."""
    chars = [c for c in text if not c.isspace()]
    words = {w.lower() for w in re.findall(r"[A-Za-z]{2,}", text)}
    anchors = words & ANCHOR_WORDS
    good = sum(1 for c in chars if (c.isascii() and c.isprintable()) or c == "₹")
    ratio = good / len(chars) if chars else 0.0
    stats = {"chars": len(chars), "plain_ratio": round(ratio, 3), "anchor_words": sorted(anchors)}
    if len(chars) < 20:
        return False, "The PDF has no text layer (it looks like a scanned image).", stats
    if ratio < 0.85 or len(anchors) < 2:
        return False, ("The PDF's text layer is garbled (the characters do not form recognisable "
                       "words), so it cannot be read automatically."), stats
    return True, "", stats


def _rows(page) -> list[list[tuple]]:
    """Group words into visual rows by vertical position, left to right."""
    words = sorted(page.get_text("words"), key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    rows: list[list[tuple]] = []
    for w in words:
        cy = (w[1] + w[3]) / 2
        if rows and abs(((rows[-1][0][1] + rows[-1][0][3]) / 2) - cy) <= 3:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w[0]) for r in rows]


def _money_plain(raw: str) -> str:
    try:
        return paise_to_plain(parse_money_paise(raw))
    except ValueError:
        return raw.strip()


def extract_items(doc) -> list[dict]:
    items: list[dict] = []
    for page in doc:
        in_table = False
        desc_x = None
        for row in _rows(page):
            text = " ".join(w[4] for w in row)
            low = text.lower()
            if not in_table:
                if "description" in low and ("qty" in low or "quantity" in low):
                    in_table = True
                    desc_x = next((w[0] for w in row if w[4].lower().startswith("description")), None)
                continue
            if re.search(r"\btotal\b", low):
                in_table = False
                continue
            m = ITEM_ROW_RE.match(text)
            if m:
                items.append({
                    "sku": m["sku"], "description": m["desc"].strip(),
                    "quantity": m["qty"].replace(",", ""),
                    "unit_price": _money_plain(m["price"]), "line_total": _money_plain(m["total"]),
                })
            elif items and not MONEY_TOKEN_RE.search(text) and (
                    desc_x is None or row[0][0] >= desc_x - 5):
                # Description wrapped onto the next line.
                items[-1]["description"] += " " + text.strip()
    return items


def extract_header(text: str) -> dict:
    fields: dict = {}
    if m := PO_NUMBER_RE.search(text):
        fields["po_number"] = m[1].strip().rstrip(".").upper()
    m = PO_DATE_RE.search(text) or ANY_DATE_RE.search(text)
    if m:
        try:
            fields["po_date"] = format_date(parse_date(" ".join(m[1].split())))
        except ValueError:
            pass
    if m := VENDOR_RE.search(text):
        vendor = re.split(r"\s{3,}", m[1].strip())[0].strip(" :")
        if vendor:
            fields["vendor_name"] = vendor
    for rx in TOTAL_RES:
        if m := rx.search(text):
            fields["document_total"] = _money_plain(m[1])
            break
    return fields


def extract_pdf(data: bytes) -> ExtractionResult:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as e:  # PyMuPDF raises several exception types
        raise InvalidPDF(str(e))
    with doc:
        if doc.is_encrypted:
            raise InvalidPDF("encrypted PDF")
        text = "\n".join(p.get_text() for p in doc)
        readable, reason, stats = assess_text(text)
        if not readable:
            log.info("PDF unreadable: %s stats=%s", reason, stats)
            return ExtractionResult(METHOD_UNREADABLE, False,
                                    reason + " Please enter the PO details by hand.", stats=stats)
        fields = extract_header(text)
        items = extract_items(doc)

    res = ExtractionResult(METHOD_TEXT, True, "Details were read from the PDF. Please review "
                           "every value before saving.", fields=fields, items=items, stats=stats)
    labels = {"po_number": "PO number", "po_date": "PO date", "vendor_name": "vendor name",
              "document_total": "PO total"}
    missing = [labels[k] for k in labels if not fields.get(k)]
    if missing:
        res.warnings.append("Could not find " + ", ".join(missing) + " in the PDF; please fill in.")
    if not items:
        res.warnings.append("No line items were found automatically; add them by hand.")
    log.info("PDF extracted: fields=%s items=%d", sorted(fields), len(items))
    return res
