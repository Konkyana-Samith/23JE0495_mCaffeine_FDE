"""Parsing and formatting of Indian money, quantities and day-month-year dates.

All money is converted to integer paise using Decimal; floats are never used.
"""
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_CURRENCY_PREFIX = re.compile(r"^\s*(₹|rs\.?|inr)\s*", re.IGNORECASE)
_NUMBER = re.compile(r"^-?\d[\d,]*(\.\d+)?$|^-?\.\d+$")

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def _clean_number(raw) -> str:
    if raw is None:
        raise ValueError("missing")
    s = str(raw).strip()
    if not s:
        raise ValueError("missing")
    s = _CURRENCY_PREFIX.sub("", s)
    s = s.replace("₹", "").replace(" ", "").replace(" ", "")
    s = re.sub(r"/-$", "", s)  # "Rs. 1,000/-" style
    if not _NUMBER.match(s):
        raise ValueError("not a number")
    return s.replace(",", "")


def parse_money_paise(raw) -> int:
    """'₹1,24,500.00', 'Rs. 124500', 'INR 1,24,500', '124,500' -> 12450000."""
    try:
        value = Decimal(_clean_number(raw))
    except InvalidOperation:
        raise ValueError("not a number")
    return int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def parse_quantity(raw) -> Decimal:
    try:
        value = Decimal(_clean_number(raw))
    except InvalidOperation:
        raise ValueError("not a number")
    if value != value.quantize(Decimal("0.001")):
        raise ValueError("at most 3 decimal places")
    return value


def parse_date(raw) -> date:
    """Day-month-year: 15-11-2026, 15/11/2026, 15.11.2026, 15 Nov 2026.
    ISO 2026-11-15 is also accepted (unambiguous)."""
    if raw is None or not str(raw).strip():
        raise ValueError("missing")
    s = str(raw).strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{4})", s)
    if m:
        return date(int(m[3]), int(m[2]), int(m[1]))
    m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?[\s\-/.]*([A-Za-z]{3,9})\.?,?[\s\-/.]*(\d{4})", s)
    if m and m[2][:3].lower() in MONTHS:
        return date(int(m[3]), MONTHS[m[2][:3].lower()], int(m[1]))
    raise ValueError("unrecognised date")


def format_inr(paise: int | None) -> str:
    """12450000 -> '₹1,24,500.00' (Indian digit grouping)."""
    if paise is None:
        return ""
    neg = paise < 0
    paise = abs(int(paise))
    rupees, p = divmod(paise, 100)
    s = str(rupees)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    return f"{'-' if neg else ''}₹{s}.{p:02d}"


def paise_to_plain(paise: int | None) -> str:
    """For form inputs: 12450000 -> '124500.00'."""
    if paise is None:
        return ""
    neg = paise < 0
    r, p = divmod(abs(int(paise)), 100)
    return f"{'-' if neg else ''}{r}.{p:02d}"


def format_qty(q: Decimal | None) -> str:
    if q is None:
        return ""
    q = Decimal(q)
    return str(q.quantize(Decimal("1"))) if q == q.to_integral() else str(q.normalize())


def format_date(d: date | None) -> str:
    return d.strftime("%d-%m-%Y") if d else ""


def format_ts(ts: datetime | None) -> str:
    """Timestamps are stored in UTC; shown in IST for Indian users."""
    if ts is None:
        return ""
    from zoneinfo import ZoneInfo
    return ts.astimezone(ZoneInfo("Asia/Kolkata")).strftime("%d-%m-%Y %H:%M:%S IST")
