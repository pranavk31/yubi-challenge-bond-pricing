"""Invariant tests for the bond pricing engine."""

from datetime import date
from decimal import Decimal as D
from itertools import product

import pytest

from src.day_count import days_30_360, year_fraction
from src.pricing import (
    Bond,
    accrued_interest,
    analyze,
    build_schedule,
    clean_price,
    convexity,
    dirty_price,
    macaulay_duration,
    modified_duration,
    price_elasticity,
    solve_ytm,
)

DAY_COUNTS = ("ACT/360", "ACT/365", "30/360")
EPS = D("1e-18")


# --------------------------------------------------------------------------- #
# Day count
# --------------------------------------------------------------------------- #
def test_day_count_leap_year_feb_29():
    # ACT/365: Feb 29 is a real day in the numerator, the basis stays 365.
    assert year_fraction(date(2024, 2, 28), date(2024, 3, 1), "ACT/365") == D(2) / D(365)
    assert year_fraction(date(2023, 2, 28), date(2023, 3, 1), "ACT/365") == D(1) / D(365)
    assert year_fraction(date(2024, 1, 1), date(2025, 1, 1), "ACT/365") == D(366) / D(365)
    assert year_fraction(date(2024, 1, 1), date(2025, 1, 1), "ACT/360") == D(366) / D(360)
    # 30/360 ignores leap days: a calendar year is exactly 1.
    assert year_fraction(date(2024, 1, 1), date(2025, 1, 1), "30/360") == D(1)
    assert days_30_360(date(2024, 2, 29), date(2024, 3, 31)) == 32
    assert days_30_360(date(2024, 1, 31), date(2024, 3, 31)) == 60


def test_day_count_validation():
    with pytest.raises(ValueError):
        year_fraction(date(2024, 1, 1), date(2024, 2, 1), "ACT/ACT")
    with pytest.raises(ValueError):
        year_fraction(date(2024, 2, 1), date(2024, 1, 1), "ACT/365")
    assert year_fraction(date(2024, 1, 1), date(2024, 1, 1), "30/360") == 0


def test_bond_validation():
    with pytest.raises(ValueError):
        Bond(D(100), D("0.05"), 5, date(2030, 1, 15))
    with pytest.raises(TypeError):
        Bond(D(100), 0.05, 2, date(2030, 1, 15))
    with pytest.raises(ValueError):
        Bond(D(-1), D("0.05"), 2, date(2030, 1, 15))


# --------------------------------------------------------------------------- #
# Par-bond parity
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "day_count,frequency,coupon",
    list(product(DAY_COUNTS, (1, 2, 4, 12), (D("0.01"), D("0.05"), D("0.0725")))),
)
def test_par_bond_parity(day_count, frequency, coupon):
    bond = Bond(D(100), coupon, frequency, date(2030, 1, 15), day_count)
    settle = date(2025, 1, 15)  # a coupon date for every supported frequency
    assert accrued_interest(bond, settle) == 0
    assert abs(clean_price(bond, settle, coupon) - D(100)) < EPS
    assert abs(dirty_price(bond, settle, coupon) - D(100)) < EPS
    assert abs(solve_ytm(bond, settle, D(100)) - coupon) < D("1e-10")


def test_premium_and_discount_around_par():
    bond = Bond(D(100), D("0.05"), 2, date(2030, 1, 15), "30/360")
    settle = date(2025, 1, 15)
    assert clean_price(bond, settle, D("0.04")) > D(100)
    assert clean_price(bond, settle, D("0.06")) < D(100)


# --------------------------------------------------------------------------- #
# Strict price-yield monotonicity
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "coupon,frequency,day_count",
    list(product((D(0), D("0.05"), D("0.12")), (1, 2, 4), DAY_COUNTS)),
)
def test_price_yield_strictly_decreasing(coupon, frequency, day_count):
    bond = Bond(D(100), coupon, frequency, date(2035, 1, 15), day_count)
    settle = date(2025, 3, 20)  # mid-period
    yields = [D(i) / D(1000) for i in range(-40, 301, 5)]  # -4% .. +30%
    prices = [dirty_price(bond, settle, y) for y in yields]
    assert all(a > b for a, b in zip(prices, prices[1:]))


# --------------------------------------------------------------------------- #
# Dirty >= clean
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "settle",
    [
        date(2024, 1, 31),
        date(2024, 2, 1),
        date(2024, 2, 29),   # leap day, also end of month
        date(2024, 3, 1),
        date(2024, 7, 30),
        date(2025, 2, 28),
        date(2030, 12, 31),
    ],
)
@pytest.mark.parametrize("day_count", DAY_COUNTS)
@pytest.mark.parametrize("ytm", [D("-0.01"), D("0"), D("0.05"), D("0.2")])
def test_dirty_not_below_clean(settle, day_count, ytm):
    bond = Bond(D(1000), D("0.06"), 2, date(2034, 7, 31), day_count)
    accrued = accrued_interest(bond, settle)
    dirty = dirty_price(bond, settle, ytm)
    clean = clean_price(bond, settle, ytm)
    assert accrued >= 0
    assert accrued <= bond.face * bond.coupon_rate / 2
    assert dirty >= clean
    assert dirty - clean == accrued


def test_dirty_strictly_above_clean_mid_period():
    bond = Bond(D(100), D("0.05"), 2, date(2030, 1, 15), "30/360")
    settle = date(2025, 4, 15)
    assert dirty_price(bond, settle, D("0.05")) > clean_price(bond, settle, D("0.05"))


# --------------------------------------------------------------------------- #
# YTM round trip
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "coupon,frequency,day_count,ytm,settle",
    list(
        product(
            (D(0), D("0.03"), D("0.09")),
            (1, 2, 4),
            DAY_COUNTS,
            (D("-0.02"), D("-0.005"), D("0"), D("0.045"), D("0.25")),
            (date(2025, 1, 15), date(2025, 5, 3), date(2029, 12, 31)),
        )
    ),
)
def test_ytm_round_trip(coupon, frequency, day_count, ytm, settle):
    bond = Bond(D(100), coupon, frequency, date(2032, 2, 29), day_count)
    price = clean_price(bond, settle, ytm)
    solved = solve_ytm(bond, settle, price)
    assert abs(solved - ytm) < D("1e-10")


def test_solver_handles_extreme_prices():
    bond = Bond(D(100), D("0.06"), 2, date(2045, 6, 15), "30/360")
    settle = date(2025, 6, 15)
    for price in (D(5), D(250)):
        y = solve_ytm(bond, settle, price)
        assert abs(clean_price(bond, settle, y) - price) < D("1e-15")


# --------------------------------------------------------------------------- #
# Zero-coupon bonds
# --------------------------------------------------------------------------- #
def test_zero_coupon_bond():
    bond = Bond(D(100), D(0), 2, date(2030, 1, 15), "30/360")
    settle = date(2025, 1, 15)
    y = D("0.04")
    expected = D(100) / (D("1.02") ** 10)
    assert accrued_interest(bond, settle) == 0
    assert abs(dirty_price(bond, settle, y) - expected) < EPS
    assert clean_price(bond, settle, y) == dirty_price(bond, settle, y)
    # Zero-coupon: Macaulay duration equals time to maturity (10 periods / 2).
    assert abs(macaulay_duration(bond, settle, y) - D(5)) < EPS
    assert abs(modified_duration(bond, settle, y) - D(5) / D("1.02")) < EPS
    assert abs(solve_ytm(bond, settle, expected) - y) < D("1e-10")


def test_zero_coupon_mid_period_has_no_accrual():
    bond = Bond(D(100), D(0), 2, date(2030, 1, 15), "ACT/365")
    settle = date(2026, 4, 20)
    assert accrued_interest(bond, settle) == 0
    assert dirty_price(bond, settle, D("0.03")) < D(100)


# --------------------------------------------------------------------------- #
# T = 0 (settlement == maturity)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("coupon", [D(0), D("0.05")])
def test_settlement_equals_maturity(coupon):
    maturity = date(2025, 6, 30)
    bond = Bond(D(100), coupon, 2, maturity, "30/360")
    for y in (D("-0.02"), D("0"), D("0.07")):
        assert dirty_price(bond, maturity, y) == D(100)
        assert clean_price(bond, maturity, y) == D(100)
    assert accrued_interest(bond, maturity) == 0
    assert solve_ytm(bond, maturity, D(100)) == 0
    with pytest.raises(ValueError):
        solve_ytm(bond, maturity, D(95))
    result = analyze(bond, maturity, D(100))
    assert result.dirty_price == D(100)
    assert result.macaulay_duration == 0
    assert result.modified_duration == 0
    assert result.convexity == 0
    assert result.price_elasticity == 0


def test_settlement_after_maturity_rejected():
    bond = Bond(D(100), D("0.05"), 2, date(2025, 6, 30))
    with pytest.raises(ValueError):
        dirty_price(bond, date(2025, 7, 1), D("0.05"))


# --------------------------------------------------------------------------- #
# Feb 29 / leap-year schedules
# --------------------------------------------------------------------------- #
def test_leap_day_maturity_schedule_and_par():
    bond = Bond(D(100), D("0.05"), 2, date(2028, 2, 29), "30/360")
    settle = date(2024, 2, 29)  # leap-day coupon date
    sched = build_schedule(bond, settle)
    assert sched.previous_date == date(2024, 2, 29)
    assert sched.dates[0] == date(2024, 8, 31)
    assert date(2027, 2, 28) in sched.dates  # non-leap February coupon
    assert sched.dates[-1] == date(2028, 2, 29)
    assert sched.n == 8
    assert abs(clean_price(bond, settle, D("0.05")) - D(100)) < EPS


def test_accrued_across_leap_day_act_365():
    bond = Bond(D(100), D("0.05"), 2, date(2028, 2, 29), "ACT/365")
    settle = date(2024, 3, 1)  # one day after the Feb 29 coupon
    days_in_period = (date(2024, 8, 31) - date(2024, 2, 29)).days  # 184
    expected = D("2.5") / D(days_in_period)
    assert abs(accrued_interest(bond, settle) - expected) < D("1e-20")


# --------------------------------------------------------------------------- #
# Negative yields
# --------------------------------------------------------------------------- #
def test_negative_yields():
    bond = Bond(D(100), D("0.01"), 2, date(2032, 1, 15), "30/360")
    settle = date(2025, 1, 15)
    assert clean_price(bond, settle, D("-0.005")) > D(100)

    zero = Bond(D(100), D(0), 1, date(2030, 1, 15), "ACT/365")
    price = dirty_price(zero, settle, D("-0.01"))
    assert price > D(100)
    assert abs(solve_ytm(zero, settle, price) - D("-0.01")) < D("1e-10")

    result = analyze(bond, settle, clean_price(bond, settle, D("-0.02")))
    assert abs(result.ytm - D("-0.02")) < D("1e-10")
    assert result.price_elasticity > 0  # -ModDur * (negative yield)

    with pytest.raises(ValueError):
        dirty_price(bond, settle, D("-2"))  # 1 + y/f <= 0


# --------------------------------------------------------------------------- #
# Risk measures
# --------------------------------------------------------------------------- #
def test_duration_convexity_match_finite_differences():
    bond = Bond(D(100), D("0.06"), 2, date(2032, 3, 15), "30/360")
    settle = date(2025, 5, 10)
    y = D("0.045")
    h = D("1e-6")
    p = dirty_price(bond, settle, y)
    up = dirty_price(bond, settle, y + h)
    dn = dirty_price(bond, settle, y - h)

    fd_modified = -(up - dn) / (2 * h) / p
    fd_convexity = (up - 2 * p + dn) / (h * h) / p

    assert abs(modified_duration(bond, settle, y) - fd_modified) < D("1e-7")
    assert abs(convexity(bond, settle, y) - fd_convexity) < D("1e-7")
    assert abs(
        modified_duration(bond, settle, y)
        - macaulay_duration(bond, settle, y) / (1 + y / 2)
    ) < EPS
    assert abs(
        price_elasticity(bond, settle, y) + modified_duration(bond, settle, y) * y
    ) < EPS


def test_analyze_end_to_end_consistency():
    bond = Bond(D(1000), D("0.0725"), 2, date(2035, 8, 31), "ACT/360")
    settle = date(2026, 3, 14)
    market_clean = D("987.65")
    r = analyze(bond, settle, market_clean)
    assert r.dirty_price == r.clean_price + r.accrued_interest
    assert abs(dirty_price(bond, settle, r.ytm) - r.dirty_price) < D("1e-15")
    assert r.macaulay_duration > r.modified_duration > 0
    assert r.convexity > 0