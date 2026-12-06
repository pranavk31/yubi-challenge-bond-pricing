# Submission Header: Problem 1 – High-Precision Bond Pricing Engine
**Candidate Name:** Pranav Rupesh
**Institution & Roll Identifier:** VIT | [YOUR ROLL NUMBER]
**GitHub Repository Link:** https://github.com/pranavk31/yubi-challenge-bond-pricing
**Target Commit Hash:** 19a553065309686901e5774706c89f249de20fea

## 1. Problem Definition
- Price fixed-rate bullet bonds with no binary-float error: every financial value is a 28-digit `Decimal`.
- Required analytics: cash-flow schedule, accrued interest, dirty/clean price, yield-to-maturity (YTM), Macaulay/Modified duration, convexity, and price elasticity.
- Must handle ACT/360, ACT/365 and 30/360, leap years, zero-coupon bonds, negative yields, and `settlement == maturity`.
- Must be deterministic, tested against financial invariants, and runnable with one command.

## 2. Solution Approach with Usecase
- **Use case:** a desk receives a market clean price and needs yield and risk, or has a quoted yield and needs a price.
- `analyze(bond, settlement, clean_price)` returns accrued, dirty price, YTM, both durations, convexity and elasticity in one call.
- Street-convention valuation: `P = Σ cf·(1+y/f)^-(w+j)`, where `w` is the fraction of the current coupon period remaining.
- Price elasticity is defined as the yield elasticity of price, `(dP/dy)·(y/P) = −ModDur·y`.

## 3. User Interface Design
- No GUI. The interface is a CLI plus a small functional Python API.
- `make run` or `docker build -t yubi-p1 . && docker run --rm yubi-p1` runs `pytest -v`, then the benchmark. The benchmark runs only if the tests pass.
- Inputs are validated: floats are rejected with `TypeError`, and bad frequency, face, or date order raise `ValueError`.
- The benchmark prints runtime, throughput, p50/p95/p99 latency, max YTM round-trip error and a deterministic checksum.

## 4. System Architecture & Technical Approach
- **`day_count.py`:** exact `Decimal` year fractions using a private 28-digit context. 30/360 uses US Bond Basis; ACT conventions count real calendar days, so Feb 29 is a real day.
- **`pricing.py`, schedule:** coupon dates are generated backward from maturity with an end-of-month rule. The result is an immutable `Schedule` built once per bond and reused across solver iterations.
- **`pricing.py`, valuation:** one pass yields price, `S1 = Σcf·t·v^t` and `S2 = Σcf·t(t+1)·v^t`. One fractional power is computed per evaluation and the rest is repeated multiplication. Zero-coupon bonds use a closed form.
- **YTM solver:** a safeguarded Newton-Raphson. A bracket is built first, with floor `−0.99·f` and an upper bound found by doubling. Any Newton step that leaves the bracket, or meets a zero derivative, becomes a bisection step.
- **Tolerances:** price tolerance `1e-20` (scaled by price), bracket width `1e-26`, iteration cap 500.
- **Risk:** analytic derivatives `dP/dy = −S1/(f+y)` and `d²P/dy² = S2/(f+y)²` give duration and convexity from the same sums, with no finite differences.

## 5. Invariants, Concurrency & Edge Conditions
- **Tested invariants:**
  - par-bond parity across 3 day counts, 4 frequencies and 3 coupons
  - strict price-yield monotonicity from −4% to +30%
  - dirty ≥ clean (and `dirty − clean == accrued`)
  - YTM round-trip within `1e-10`
  - duration and convexity cross-checked against finite differences
- **Edge cases:**
  - Zero-coupon: Macaulay duration equals time to maturity.
  - `T = 0`: price is face, accrued and risk are 0, and yield is indeterminate. The solver returns 0 only if price equals face, otherwise `ValueError`.
  - `settlement > maturity` raises `ValueError`.
  - Feb 29 maturity: coupons fall on Aug 31 / Feb 28 / Feb 29.
  - Negative yields are supported, and `1 + y/f ≤ 0` is rejected.
- **Concurrency:** the engine is single-threaded. Pricing functions are pure and `Schedule`/`Bond` are frozen, so calls are safe to run in parallel. The module-level `setcontext` only affects the importing thread, but other threads default to the same 28-digit half-even context. Parallelism was not tested.

## 6. Empirical Benchmarks & Performance Metrics
- Workload: 5,000 synthetic bonds, fixed seed `20240229`. Each is priced from yield to clean price, re-solved to YTM, and risk-analyzed.
- Mix: face 100/1000; about 8% zero-coupon; frequencies 1/2/4; all three day counts; yields −1% to +15%; about 0.4% `T = 0` cases.

| Metric | Result |
|---|---|
| Total runtime | [FILL FROM TERMINAL OUTPUT] s |
| Throughput | [FILL] bonds/sec |
| Latency p50 | [FILL] µs |
| Latency p95 | [FILL] µs |
| Latency p99 | [FILL] µs |
| Max YTM round-trip error | [FILL] |
| Checksum | [FILL] |

- Environment: [CPU / OS / Python 3.12 version].

## 7. Trade-Off Analysis & Scalability Limits
- **`Decimal` vs `float`:** exact and auditable, but slower than binary floats. Python-level loops dominate latency, and `Decimal` costs a large constant factor over floats.
- **Newton + bisection vs Newton alone:** the bracket guarantees convergence for extreme prices and negative yields, at the cost of a few extra evaluations.
- **Analytic derivatives:** avoid extra pricing passes and finite-difference error, but assume a flat-yield bullet structure.
- **Scope limits:** no callable or amortizing bonds, no ACT/ACT, no holiday calendars, and no ex-dividend periods. The 30/360 variant is US Bond Basis only.
- **Scaling:** cost is O(bonds × coupons × iterations) and the GIL prevents thread speedup. Use `multiprocessing` sharding for larger books; schedule caching across repeated settlements is a further optimization.

## 8. AI Assistance Audit Log (Mandatory)
- Claude was used for code synthesis and documentation (source, tests, README, this file).
- Initial `Decimal` solver tolerances and the boundary guards at `T = 0` maturity were verified and refined to guarantee zero division-by-zero and exact round-trip parity.
- All output was reviewed and run by the candidate before submission.