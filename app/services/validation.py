"""Server-side PO validation. Used for every save and re-run on every submit,
regardless of what the browser (or an API client) claims.

Two levels:
  * errors  -> block saving (missing/unparseable/non-positive values)
  * checks  -> shown on the form and detail page; a FAILED check blocks submit.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.services.parsing import format_inr, parse_date, parse_money_paise, parse_quantity

TOLERANCE_PAISE = 100  # ₹1

PASS, FAIL, NOT_CHECKED = "pass", "fail", "not_checked"


@dataclass
class CleanItem:
    sku: str
    description: str
    quantity: Decimal
    unit_price_paise: int
    line_total_paise: int


@dataclass
class CleanPO:
    po_number: str
    po_date: date
    vendor_name: str
    document_total_paise: int
    items: list[CleanItem]

    @property
    def calculated_total_paise(self) -> int:
        return sum(i.line_total_paise for i in self.items)


@dataclass
class Check:
    name: str
    status: str
    message: str
    field: str | None = None


@dataclass
class ValidationResult:
    errors: dict[str, str] = field(default_factory=dict)
    checks: list[Check] = field(default_factory=list)
    clean: CleanPO | None = None

    @property
    def ok_to_save(self) -> bool:
        return not self.errors and self.clean is not None

    @property
    def failed_checks(self) -> list[Check]:
        return [c for c in self.checks if c.status == FAIL]

    @property
    def ok_to_submit(self) -> bool:
        return self.ok_to_save and not self.failed_checks

    def field_flags(self) -> dict[str, str]:
        """Every field that should be highlighted in the form, with a message."""
        flags = dict(self.errors)
        for c in self.failed_checks:
            if c.field and c.field not in flags:
                flags[c.field] = c.message
        return flags


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def validate_po(raw: dict) -> ValidationResult:
    """raw = {po_number, po_date, vendor_name, document_total, items: [{sku,
    description, quantity, unit_price, line_total}]} with string or number values."""
    r = ValidationResult()

    po_number = _s(raw.get("po_number")).upper()
    vendor = " ".join(_s(raw.get("vendor_name")).split())
    if not po_number:
        r.errors["po_number"] = "PO number is required."
    elif len(po_number) > 64:
        r.errors["po_number"] = "PO number is too long (max 64 characters)."
    if not vendor:
        r.errors["vendor_name"] = "Vendor name is required."
    elif len(vendor) > 200:
        r.errors["vendor_name"] = "Vendor name is too long."

    po_date = None
    try:
        po_date = parse_date(raw.get("po_date"))
    except ValueError as e:
        r.errors["po_date"] = ("PO date is required." if str(e) == "missing" else
                               "Enter the date as DD-MM-YYYY (e.g. 15-11-2026 or 15 Nov 2026).")

    doc_total = None
    try:
        doc_total = parse_money_paise(raw.get("document_total"))
        if doc_total <= 0:
            r.errors["document_total"] = "PO total must be greater than zero."
    except ValueError as e:
        r.errors["document_total"] = ("PO total is required." if str(e) == "missing" else
                                      "PO total is not a valid amount (e.g. ₹1,24,500.00).")

    items: list[CleanItem] = []
    raw_items = raw.get("items") or []
    for idx, it in enumerate(raw_items):
        it = it or {}
        values = [_s(it.get(k)) for k in ("sku", "description", "quantity", "unit_price", "line_total")]
        if not any(values):
            continue  # completely blank row in the form
        n = len(items)  # index among kept rows, matches the re-rendered form
        sku, desc = values[0], " ".join(values[1].split())
        if not desc:
            r.errors[f"items.{n}.description"] = "Description is required."
        if len(sku) > 64:
            r.errors[f"items.{n}.sku"] = "SKU is too long."
        qty = price = total = None
        try:
            qty = parse_quantity(it.get("quantity"))
            if qty <= 0:
                r.errors[f"items.{n}.quantity"] = "Quantity must be positive."
        except ValueError:
            r.errors[f"items.{n}.quantity"] = "Quantity must be a positive number."
        try:
            price = parse_money_paise(it.get("unit_price"))
            if price <= 0:
                r.errors[f"items.{n}.unit_price"] = "Unit price must be positive."
        except ValueError:
            r.errors[f"items.{n}.unit_price"] = "Unit price must be a positive amount."
        if values[4]:
            try:
                total = parse_money_paise(it.get("line_total"))
                if total <= 0:
                    r.errors[f"items.{n}.line_total"] = "Line total must be positive."
            except ValueError:
                r.errors[f"items.{n}.line_total"] = "Line total is not a valid amount."
        elif qty is not None and price is not None:
            # Convenience for manual entry: a blank line total is computed.
            total = int((qty * price).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        else:
            r.errors[f"items.{n}.line_total"] = "Line total is required."
        items.append(CleanItem(sku, desc, qty, price, total))  # type: ignore[arg-type]

    if r.errors:
        return r

    clean = CleanPO(po_number, po_date, vendor, doc_total, items)  # type: ignore[arg-type]
    r.clean = clean

    # Check: line maths (qty x unit price = line total, within ₹1)
    if items:
        bad = []
        for n, it in enumerate(items):
            expected = it.quantity * it.unit_price_paise
            if abs(expected - it.line_total_paise) > TOLERANCE_PAISE:
                bad.append(n)
                r.checks.append(Check(
                    "line_maths", FAIL,
                    f"Line {n + 1}: {it.quantity} x {format_inr(it.unit_price_paise)} = "
                    f"{format_inr(int(expected.quantize(Decimal('1'))))}, "
                    f"but line total is {format_inr(it.line_total_paise)}.",
                    f"items.{n}.line_total"))
        if not bad:
            r.checks.append(Check("line_maths", PASS,
                                  "Every line total equals quantity x unit price (within ₹1)."))
        # Check: PO maths (sum of lines = document total, within ₹1)
        calc = clean.calculated_total_paise
        if abs(calc - doc_total) > TOLERANCE_PAISE:
            r.checks.append(Check(
                "po_maths", FAIL,
                f"Line items add up to {format_inr(calc)} but the PO total is "
                f"{format_inr(doc_total)} (difference {format_inr(abs(calc - doc_total))}).",
                "document_total"))
        else:
            r.checks.append(Check("po_maths", PASS,
                                  f"Line items add up to the PO total ({format_inr(calc)})."))
    else:
        r.checks.append(Check("line_items", NOT_CHECKED,
                              "Line items not checked: this PO has no line items, so the totals "
                              "could not be verified."))
    return r
