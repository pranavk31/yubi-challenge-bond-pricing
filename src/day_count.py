"""Exact Decimal day-count fractions.

Supported conventions
---------------------
ACT/360 : actual days / 360
ACT/365 : actual days / 365 (Fixed). Leap days are real days, so a span that
          contains Feb 29 is one day longer in the numerator, never in the basis.
30/360  : US Bond Basis (30U). D1 = min(D1, 30); if D1 == 30 and D2 == 31 then
          D2 = 30.

All arithmetic uses a private 28-digit context so results never depend on the
caller's ambient decimal context.
"""

from __future__ import annotations

from datetime import date
from decimal import Context, Decimal, ROUND_HALF_EVEN

ACT_360 = "ACT/360"
ACT_365 = "ACT/365"
THIRTY_360 = "30/360"

SUPPORTED_CONVENTIONS = (ACT_360, ACT_365, THIRTY_360)

_CTX = Context(prec=28, rounding=ROUND_HALF_EVEN)


def normalize_convention(convention: str) -> str:
    """Canonicalise a convention name ('act/365', 'ACT / 365' -> 'ACT/365')."""
    if not isinstance(convention, str):
        raise TypeError("day-count convention must be a string")
    key = convention.replace(" ", "").upper()
    if key not in SUPPORTED_CONVENTIONS:
        raise ValueError(
            f"unsupported day-count convention {convention!r}; "
            f"expected one of {SUPPORTED_CONVENTIONS}"
        )
    return key


def days_actual(start: date, end: date) -> int:
    """Actual calendar days between two dates (end - start)."""
    return (end - start).days


def days_30_360(start: date, end: date) -> int:
    """Day count under 30/360 US Bond Basis."""
    d1, d2 = start.day, end.day
    if d1 == 31:
        d1 = 30
    if d2 == 31 and d1 == 30:
        d2 = 30
    return (
        360 * (end.year - start.year)
        + 30 * (end.month - start.month)
        + (d2 - d1)
    )


def year_fraction(start: date, end: date, convention: str) -> Decimal:
    """Exact Decimal year fraction between ``start`` and ``end``."""
    if end < start:
        raise ValueError("end date must not precede start date")
    conv = normalize_convention(convention)
    if conv == THIRTY_360:
        return _CTX.divide(Decimal(days_30_360(start, end)), Decimal(360))
    basis = 360 if conv == ACT_360 else 365
    return _CTX.divide(Decimal(days_actual(start, end)), Decimal(basis))