"""High-precision bond pricing on 28-digit Decimal arithmetic.

Features: cash-flow schedules, dirty/clean price, accrued interest, a
safeguarded Newton-Raphson + bisection YTM solver, Macaulay/Modified duration,
convexity and price elasticity. Zero-coupon bonds and settlement == maturity
are handled explicitly.

Valuation (street convention, f = coupons/year, y = annual yield):

    P(y) = sum_j cf_j * (1 + y/f) ** -(w + j),   j = 0 .. n-1

where w is the fraction of the current coupon period still remaining at
settlement. With v = 1/(1+y/f):

    S1 = sum cf_j * t_j * v**t_j            (t_j = w + j)
    S2 = sum cf_j * t_j * (t_j+1) * v**t_j

    dP/dy    = -S1 / (f + y)
    d2P/dy2  =  S2 / (f + y)**2
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Context, Decimal, ROUND_HALF_EVEN, setcontext

from .day_count import normalize_convention, year_fraction

PRECISION = 28
setcontext(Context(prec=PRECISION, rounding=ROUND_HALF_EVEN))

ZERO = Decimal(0)
ONE = Decimal(1)
TWO = Decimal(2)

PRICE_TOL = Decimal("1e-20")      # absolute price tolerance (scaled by price)
BRACKET_TOL = Decimal("1e-26")    # bracket width at which bisection stops
DOMAIN_FLOOR = Decimal("-0.99")   # lowest yield searched, as a multiple of -f
MAX_ITER = 500
MAX_EXPANSIONS = 80


# --------------------------------------------------------------------------- #
# Inputs
# --------------------------------------------------------------------------- #
def _to_decimal(value, name: str) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (bool, float)):
        raise TypeError(f"{name} must be Decimal, int or str (never float)")
    if isinstance(value, (int, str)):
        return Decimal(value)
    raise TypeError(f"{name} must be Decimal, int or str")


@dataclass(frozen=True, slots=True)
class Bond:
    """A fixed-rate bullet bond. ``coupon_rate`` is annual; 0 means zero-coupon."""

    face: Decimal
    coupon_rate: Decimal
    frequency: int
    maturity: date
    day_count: str = "30/360"

    def __post_init__(self) -> None:
        object.__setattr__(self, "face", _to_decimal(self.face, "face"))
        object.__setattr__(
            self, "coupon_rate", _to_decimal(self.coupon_rate, "coupon_rate")
        )
        object.__setattr__(self, "day_count", normalize_convention(self.day_count))
        if self.face <= 0:
            raise ValueError("face must be positive")
        if self.coupon_rate < 0:
            raise ValueError("coupon_rate must be non-negative")
        if (
            not isinstance(self.frequency, int)
            or isinstance(self.frequency, bool)
            or self.frequency <= 0
            or 12 % self.frequency != 0
        ):
            raise ValueError("frequency must be a positive divisor of 12")
        if not isinstance(self.maturity, date):
            raise TypeError("maturity must be a datetime.date")


# --------------------------------------------------------------------------- #
# Schedule
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class Schedule:
    """Everything the valuation loop needs, computed once per (bond, settlement)."""

    frequency: int
    freq: Decimal                 # frequency as Decimal
    coupon: Decimal               # coupon amount per period
    redemption: Decimal           # principal repaid at maturity
    n: int                        # number of remaining coupon payments (0 if T = 0)
    w: Decimal                    # fraction of current period remaining, in [0, 1]
    accrued: Decimal              # accrued interest per bond at settlement
    previous_date: date | None    # last coupon date on/before settlement
    dates: tuple[date, ...]       # future payment dates (ascending)


def _add_months(anchor: date, months: int) -> date:
    """Shift ``anchor`` by whole months, clamping the day and honouring EOM."""
    total = anchor.year * 12 + (anchor.month - 1) + months
    year, month0 = divmod(total, 12)
    month = month0 + 1
    last = calendar.monthrange(year, month)[1]
    anchor_is_eom = anchor.day == calendar.monthrange(anchor.year, anchor.month)[1]
    day = last if anchor_is_eom else min(anchor.day, last)
    return date(year, month, day)


def build_schedule(bond: Bond, settlement: date) -> Schedule:
    """Generate the coupon schedule backward from maturity."""
    if settlement > bond.maturity:
        raise ValueError("settlement date is after maturity")

    freq = Decimal(bond.frequency)
    coupon = bond.face * bond.coupon_rate / freq

    if settlement == bond.maturity:
        # T = 0: only the redemption at t = 0 remains; the last coupon is the
        # seller's, so accrued interest is zero.
        return Schedule(
            frequency=bond.frequency,
            freq=freq,
            coupon=coupon,
            redemption=bond.face,
            n=0,
            w=ZERO,
            accrued=ZERO,
            previous_date=None,
            dates=(),
        )

    step = 12 // bond.frequency
    dates = [bond.maturity]
    k = 0
    while dates[-1] > settlement:
        k += 1
        dates.append(_add_months(bond.maturity, -k * step))
    dates.reverse()

    previous = dates[0]            # <= settlement
    future = tuple(dates[1:])      # all > settlement
    nxt = future[0]

    period = year_fraction(previous, nxt, bond.day_count)
    to_next = year_fraction(settlement, nxt, bond.day_count)
    w = to_next / period
    if w < ZERO:
        w = ZERO
    elif w > ONE:
        w = ONE

    accrued = coupon * (ONE - w)

    return Schedule(
        frequency=bond.frequency,
        freq=freq,
        coupon=coupon,
        redemption=bond.face,
        n=len(future),
        w=w,
        accrued=accrued,
        previous_date=previous,
        dates=future,
    )


# --------------------------------------------------------------------------- #
# Valuation core
# --------------------------------------------------------------------------- #
def _evaluate(s: Schedule, y: Decimal, derivs: bool) -> tuple[Decimal, Decimal, Decimal]:
    """Return (dirty price, S1, S2). S1/S2 are zero unless ``derivs`` is True."""
    if s.n == 0:
        return s.redemption, ZERO, ZERO

    f = s.freq
    base = ONE + y / f
    if base <= 0:
        raise ValueError("yield must be greater than -frequency (1 + y/f > 0)")
    v = ONE / base
    vw = v ** s.w if s.w != 0 else ONE

    if s.coupon == 0:
        # Zero-coupon: a single redemption flow at t = w + n - 1 periods.
        tau = s.w + (s.n - 1)
        pv = s.redemption * vw * (v ** (s.n - 1))
        if not derivs:
            return pv, ZERO, ZERO
        return pv, pv * tau, pv * tau * (tau + ONE)

    coupon = s.coupon
    final = coupon + s.redemption
    last = s.n - 1
    df = vw
    tau = s.w
    pv = ZERO
    s1 = ZERO
    s2 = ZERO

    if derivs:
        for j in range(s.n):
            term = df * (final if j == last else coupon)
            pv += term
            a = term * tau
            s1 += a
            s2 += a * (tau + ONE)
            df *= v
            tau += ONE
    else:
        for j in range(s.n):
            pv += df * (final if j == last else coupon)
            df *= v
    return pv, s1, s2


def _risk(s: Schedule, y: Decimal):
    """Return (dirty, macaulay, modified, convexity) at yield ``y``."""
    p, s1, s2 = _evaluate(s, y, True)
    if s.n == 0:
        return p, ZERO, ZERO, ZERO
    denom = s.freq + y
    macaulay = s1 / (s.freq * p)
    modified = s1 / (p * denom)
    convexity = s2 / (p * denom * denom)
    return p, macaulay, modified, convexity


# --------------------------------------------------------------------------- #
# YTM solver
# --------------------------------------------------------------------------- #
def _solve(s: Schedule, target: Decimal, guess: Decimal | None) -> Decimal:
    """Solve P(y) = target (dirty). Safeguarded Newton with bisection fallback."""
    if target <= 0:
        raise ValueError("price must be positive")
    tol = PRICE_TOL * max(ONE, target)

    if s.n == 0:
        if abs(target - s.redemption) <= tol:
            return ZERO  # yield is indeterminate at T = 0; canonical value
        raise ValueError("at maturity the price must equal the redemption value")

    f = s.freq

    # --- establish a bracket [lo, hi] with P(lo) >= target >= P(hi) ---------
    lo = DOMAIN_FLOOR * f
    if _evaluate(s, lo, False)[0] < target:
        raise ValueError("price is too high: implied yield below the supported floor")
    hi = ONE
    for _ in range(MAX_EXPANSIONS):
        if _evaluate(s, hi, False)[0] <= target:
            break
        lo = hi
        hi *= TWO
    else:
        raise ValueError("price is too low: no yield found")

    x = guess if guess is not None else ZERO
    if not (lo < x < hi):
        x = (lo + hi) / TWO

    for _ in range(MAX_ITER):
        p, s1, _ = _evaluate(s, x, True)
        fx = p - target
        if abs(fx) <= tol:
            return x
        if fx > 0:
            lo = x
        else:
            hi = x
        if hi - lo <= BRACKET_TOL:
            return (lo + hi) / TWO

        deriv = -s1 / (f + x)
        nxt = x - fx / deriv if deriv != 0 else None
        if nxt is None or not (lo < nxt < hi):
            nxt = (lo + hi) / TWO  # bisection safeguard
        x = nxt

    raise RuntimeError("YTM solver failed to converge")


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def accrued_interest(bond: Bond, settlement: date) -> Decimal:
    return build_schedule(bond, settlement).accrued


def dirty_price(bond: Bond, settlement: date, ytm) -> Decimal:
    s = build_schedule(bond, settlement)
    return _evaluate(s, _to_decimal(ytm, "ytm"), False)[0]


def clean_price(bond: Bond, settlement: date, ytm) -> Decimal:
    s = build_schedule(bond, settlement)
    return _evaluate(s, _to_decimal(ytm, "ytm"), False)[0] - s.accrued


def solve_ytm(bond: Bond, settlement: date, market_clean_price, guess=None) -> Decimal:
    """Yield to maturity that reproduces ``market_clean_price``."""
    s = build_schedule(bond, settlement)
    target = _to_decimal(market_clean_price, "clean price") + s.accrued
    g = _to_decimal(guess, "guess") if guess is not None else _default_guess(bond)
    return _solve(s, target, g)


def macaulay_duration(bond: Bond, settlement: date, ytm) -> Decimal:
    return _risk(build_schedule(bond, settlement), _to_decimal(ytm, "ytm"))[1]


def modified_duration(bond: Bond, settlement: date, ytm) -> Decimal:
    return _risk(build_schedule(bond, settlement), _to_decimal(ytm, "ytm"))[2]


def convexity(bond: Bond, settlement: date, ytm) -> Decimal:
    return _risk(build_schedule(bond, settlement), _to_decimal(ytm, "ytm"))[3]


def price_elasticity(bond: Bond, settlement: date, ytm) -> Decimal:
    """Yield elasticity of price: (dP/dy) * (y/P) = -ModifiedDuration * y."""
    y = _to_decimal(ytm, "ytm")
    modified = _risk(build_schedule(bond, settlement), y)[2]
    return ZERO - modified * y


@dataclass(frozen=True, slots=True)
class PricingResult:
    clean_price: Decimal
    accrued_interest: Decimal
    dirty_price: Decimal
    ytm: Decimal
    macaulay_duration: Decimal
    modified_duration: Decimal
    convexity: Decimal
    price_elasticity: Decimal


def _default_guess(bond: Bond) -> Decimal:
    return bond.coupon_rate if bond.coupon_rate > 0 else Decimal("0.05")


def analyze(bond: Bond, settlement: date, market_clean_price, guess=None) -> PricingResult:
    """End-to-end analytics from a clean price: accrued, dirty, YTM and risk."""
    s = build_schedule(bond, settlement)
    clean = _to_decimal(market_clean_price, "clean price")
    dirty = clean + s.accrued
    g = _to_decimal(guess, "guess") if guess is not None else _default_guess(bond)
    y = _solve(s, dirty, g)
    _, macaulay, modified, conv = _risk(s, y)
    return PricingResult(
        clean_price=clean,
        accrued_interest=s.accrued,
        dirty_price=dirty,
        ytm=y,
        macaulay_duration=macaulay,
        modified_duration=modified,
        convexity=conv,
        price_elasticity=ZERO - modified * y,
    )