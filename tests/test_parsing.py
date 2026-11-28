from datetime import date
from decimal import Decimal

import pytest

from app.services.parsing import format_inr, parse_date, parse_money_paise, parse_quantity
from app.services.validation import FAIL, NOT_CHECKED, PASS, validate_po


@pytest.mark.parametrize("raw", ["₹1,24,500.00", "Rs. 124500", "INR 1,24,500", "124,500",
                                 "₹ 1,24,500", "rs 124500.00", "124500", 124500])
def test_indian_currency_formats_same_value(raw):
    assert parse_money_paise(raw) == 12450000


@pytest.mark.parametrize("raw", ["", None, "abc", "1.2.3", "₹", "12,34x"])
def test_bad_money(raw):
    with pytest.raises(ValueError):
        parse_money_paise(raw)


def test_money_never_uses_float():
    assert parse_money_paise("0.1") + parse_money_paise("0.2") == parse_money_paise("0.3")
    assert parse_money_paise("245.50") == 24550


@pytest.mark.parametrize("raw", ["15-11-2026", "15/11/2026", "15.11.2026", "15 Nov 2026",
                                 "15 November 2026", "2026-11-15", "15-Nov-2026", "15-November-2026", "05-11-2026"])
def test_date_formats(raw):
    assert parse_date(raw) == date(2026, 11, 15 if not raw.startswith("05") else 5)


@pytest.mark.parametrize("raw", ["31-02-2026", "11/15/2026", "yesterday", ""])
def test_bad_dates(raw):
    with pytest.raises(ValueError):
        parse_date(raw)


def test_format_inr():
    assert format_inr(12450000) == "₹1,24,500.00"
    assert format_inr(25420000) == "₹2,54,200.00"
    assert format_inr(1234567890) == "₹1,23,45,678.90"
    assert format_inr(5) == "₹0.05"


def test_quantity():
    assert parse_quantity("1,000") == Decimal("1000")
    with pytest.raises(ValueError):
        parse_quantity("1.2345")


def _po(**kw):
    base = {"po_number": "P1", "po_date": "01-01-2026", "vendor_name": "V", "document_total": "100",
            "items": [{"sku": "A", "description": "d", "quantity": "2", "unit_price": "50",
                       "line_total": "100"}]}
    base.update(kw)
    return base


def test_checks_pass_and_tolerance():
    v = validate_po(_po(document_total="101.00"))
    assert v.ok_to_submit and {c.status for c in v.checks} == {PASS}
    v = validate_po(_po(document_total="101.01"))
    assert not v.ok_to_submit and v.failed_checks[0].field == "document_total"


def test_line_maths_tolerance():
    v = validate_po(_po(items=[{"description": "d", "quantity": "2", "unit_price": "50",
                                "line_total": "99"}], document_total="99"))
    assert v.ok_to_submit
    v = validate_po(_po(items=[{"description": "d", "quantity": "2", "unit_price": "50",
                                "line_total": "98.99"}], document_total="98.99"))
    assert [c.field for c in v.failed_checks] == ["items.0.line_total"]


def test_blank_line_total_is_computed():
    v = validate_po(_po(items=[{"description": "d", "quantity": "3", "unit_price": "33.33"}],
                        document_total="99.99"))
    assert v.clean.items[0].line_total_paise == 9999 and v.ok_to_submit


def test_no_items_not_checked():
    v = validate_po(_po(items=[]))
    assert [c.status for c in v.checks] == [NOT_CHECKED]
    assert v.checks[0].message.startswith("Line items not checked")


def test_positive_quantities_and_prices():
    v = validate_po(_po(items=[{"description": "d", "quantity": "0", "unit_price": "-5",
                                "line_total": "0"}]))
    assert {"items.0.quantity", "items.0.unit_price", "items.0.line_total"} <= set(v.errors)
    assert v.checks == [] and not v.ok_to_save
    assert FAIL  # imported for completeness
