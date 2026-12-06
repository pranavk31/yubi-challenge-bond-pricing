# Yubi Engineering Challenge: Problem 1, High-Precision Bond Pricing Engine

A dependency-free (apart from `pytest`) bond pricing engine built entirely on
28-digit `decimal.Decimal` arithmetic. No binary floats touch any financial value.

## Run (single command)

```bash
make run
```

or, with Docker:

```bash
docker build -t yubi-p1 . && docker run --rm yubi-p1
```

Both run the test suite first (`pytest -v`) and, only if it passes, the
5,000-bond benchmark (`python -m src.main`).

## Layout

```
.
├── Dockerfile
├── Makefile
├── README.md
├── requirements.txt
├── src/
│   ├── __init__.py
│   ├── day_count.py     # exact Decimal day-count fractions
│   ├── pricing.py       # schedules, prices, YTM solver, risk measures
│   └── main.py          # deterministic 5,000-bond benchmark
└── tests/
    ├── __init__.py
    └── test_invariants.py
```

## Architecture

**`day_count.py`** returns exact `Decimal` year fractions for `ACT/360`,
`ACT/365` (Fixed) and `30/360` (US Bond Basis). Leap days are handled naturally
by the actual-day count (Feb 29 is a real day); the 30/360 rules follow the
standard D1/D2 adjustments. Division uses a private 28-digit context, so results
do not depend on ambient state.

**`pricing.py`** has four layers:

1. **Schedule** (`build_schedule`): coupon dates are generated *backward from
   maturity* in steps of `12 / frequency` months with an end-of-month rule
   (e.g. a Feb 29 maturity yields Aug 31 / Feb 28 / Feb 29 coupons). The result
   is an immutable `Schedule` holding the number of remaining coupons `n`, the
   fraction `w` of the current period remaining, the per-period coupon, and
   accrued interest. A schedule is built once per bond and reused by every
   solver iteration.
2. **Valuation** (`_evaluate`): street-convention discounting,
   `P = sum cf_j * (1 + y/f)^-(w + j)`. Only one fractional power is computed
   per evaluation; the rest is repeated multiplication. Price, `S1 = sum cf*t*df`
   and `S2 = sum cf*t*(t+1)*df` come out of a single pass, which gives the
   analytic first and second derivatives for free. Zero-coupon bonds use a
   closed form (one flow), and `T = 0` short-circuits.
3. **YTM solver** (`solve_ytm`): a safeguarded Newton-Raphson. A guaranteed
   bracket `[lo, hi]` is established first (price is strictly decreasing in
   yield; `lo = -0.99 * f` is the lowest sane yield, `hi` is found by doubling).
   Each Newton step that leaves the bracket, or hits a zero derivative, is
   replaced by a bisection step. Because the price is convex in yield, Newton is
   monotone on one side of the root and converges quadratically. Negative yields
   are fully supported.
4. **Risk** (`analyze`): Macaulay duration, modified duration, convexity and price
   elasticity, all from the same `S1`/`S2` sums.

**`main.py`** generates 5,000 synthetic bonds from a fixed seed (mixed face
values, coupons including zero-coupon, frequencies, day counts, negative and
positive yields, plus a handful of `settlement == maturity` cases). Each bond is
priced end to end (yield -> clean price -> YTM re-solve -> risk) and timed with
`perf_counter_ns`. It prints total runtime, throughput (bonds/sec), p50/p95/p99
latency (microseconds), the max yield round-trip error and a deterministic checksum.

## Conventions and assumptions

* Cash flows strictly after the settlement date are future flows. A coupon dated
  on the settlement date belongs to the seller (accrued interest = 0).
* The fraction of the current period remaining is
  `w = DC(settle, next) / DC(prev, next)`; accrued interest is
  `coupon_per_period * (1 - w)`. With this, a bond priced at yield = coupon on
  a coupon date is exactly par under every supported day count.
* Because `w` is a ratio, `ACT/360` and `ACT/365` give identical period
  fractions (the denominator cancels); they differ in `year_fraction` itself.
* Yield is a bond-equivalent yield compounded at the coupon frequency.
* `T = 0` (`settlement == maturity`): dirty = clean = face, accrued = 0, all
  risk measures 0. Yield is indeterminate there; the solver returns `0` if the
  price equals face and raises `ValueError` otherwise. `settlement > maturity`
  raises `ValueError`.
* Zero-coupon bonds still use a compounding frequency (default semiannual in the
  generator) for their yield quote.
* Price elasticity is the yield elasticity of price,
  `(dP/dy) * (y / P) = -ModifiedDuration * y`.
* Duration is in years, convexity in years squared.