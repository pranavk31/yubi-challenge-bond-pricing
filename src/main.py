"""Deterministic benchmark: price 5,000 synthetic bonds end to end."""

from __future__ import annotations

import math
import random
import time
from datetime import date, timedelta
from decimal import Decimal

from .day_count import SUPPORTED_CONVENTIONS
from .pricing import Bond, analyze, clean_price

SEED = 20240229
BOND_COUNT = 5_000
BASE_DATE = date(2025, 1, 2)

ZERO = Decimal(0)
BPS = Decimal(10_000)


def generate_portfolio(count: int, seed: int):
    """Return a list of (bond, settlement, true_yield) from a fixed seed."""
    rng = random.Random(seed)
    portfolio = []
    for _ in range(count):
        face = Decimal(rng.choice((100, 1000)))
        if rng.random() < 0.08:
            coupon = ZERO  # zero-coupon
        else:
            coupon = Decimal(rng.randrange(25, 1225, 25)) / BPS
        frequency = rng.choice((1, 2, 2, 4))
        day_count = rng.choice(SUPPORTED_CONVENTIONS)
        settlement = BASE_DATE + timedelta(days=rng.randrange(0, 730))
        if rng.random() < 0.004:
            maturity = settlement  # T = 0 edge case
        else:
            maturity = settlement + timedelta(days=rng.randrange(30, 30 * 365))
        ytm = Decimal(rng.randrange(-100, 1500)) / BPS  # -1.00% .. +14.99%
        bond = Bond(face, coupon, frequency, maturity, day_count)
        portfolio.append((bond, settlement, ytm))
    return portfolio


def percentile(sorted_values: list[int], pct: float) -> float:
    """Nearest-rank percentile of an ascending list."""
    rank = max(1, math.ceil(pct / 100.0 * len(sorted_values)))
    return sorted_values[rank - 1]


def main() -> None:
    portfolio = generate_portfolio(BOND_COUNT, SEED)

    latencies_ns: list[int] = []
    checksum = ZERO
    max_roundtrip_err = ZERO
    t0 = time.perf_counter_ns()
    for bond, settlement, true_yield in portfolio:
        start = time.perf_counter_ns()
        clean = clean_price(bond, settlement, true_yield)   # yield -> price
        result = analyze(bond, settlement, clean)           # price -> YTM + risk
        latencies_ns.append(time.perf_counter_ns() - start)

        checksum += result.ytm + result.modified_duration + result.convexity
        if bond.maturity != settlement:  # YTM is indeterminate at T = 0
            err = abs(result.ytm - true_yield)
            if err > max_roundtrip_err:
                max_roundtrip_err = err
    total_s = (time.perf_counter_ns() - t0) / 1e9

    latencies_ns.sort()
    p50 = percentile(latencies_ns, 50) / 1e3
    p95 = percentile(latencies_ns, 95) / 1e3
    p99 = percentile(latencies_ns, 99) / 1e3

    print("=" * 56)
    print("Yubi P1 - High-Precision Bond Pricing Engine")
    print("=" * 56)
    print(f"Seed:                  {SEED}")
    print(f"Bonds priced:          {len(portfolio):,}")
    print(f"Total runtime:         {total_s:.3f} s")
    print(f"Throughput:            {len(portfolio) / total_s:,.1f} bonds/sec")
    print(f"Latency p50:           {p50:,.1f} us")
    print(f"Latency p95:           {p95:,.1f} us")
    print(f"Latency p99:           {p99:,.1f} us")
    print(f"Max YTM round-trip err: {max_roundtrip_err:.3E}")
    print(f"Checksum:              {checksum.quantize(Decimal('1e-12'))}")


if __name__ == "__main__":
    main()