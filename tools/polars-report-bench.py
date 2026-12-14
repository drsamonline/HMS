#!/usr/bin/env python3
"""Would polars make HHMS reporting faster? Measure on identical data before adding it.

P1-07 asked for "HMS polars reporting". The premise worth testing is that a
dataframe engine is faster than the database at the aggregation the reports do.
It is not a fair comparison unless both sides answer the same question over the
same rows, so this script builds one SQLite table, asks the same question three
ways, and prints the timings:

  A  SQL:     ``SELECT month, COUNT(*), SUM(amount) FROM visits GROUP BY month``
  B  polars:  fetch every row, then group and aggregate in polars
  C  pandas:  the same, as the older reference

B and C pay for the fetch. That cost is the whole question: a report endpoint
that returns an aggregate to a browser never needs the rows in Python, and a
LAN SQLite server with 40 concurrent desks has no room to hold them.

    python3 tools/polars-report-bench.py                # 200k rows, 5 runs each
    python3 tools/polars-report-bench.py --rows 1000000

Exit 0 always — this is a measurement, not a gate. ``polars`` and ``pandas`` are
optional: a missing one is reported and skipped, never counted as a win.
"""
from __future__ import annotations

import argparse
import random
import sqlite3
import statistics
import sys
import time


def build(rows: int) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE visits (id INTEGER PRIMARY KEY, month TEXT, amount REAL, doctor TEXT)")
    months = [f"2026-{m:02d}" for m in range(1, 13)]
    doctors = [f"DR{i:03d}" for i in range(1, 41)]
    data = [(random.choice(months), round(random.uniform(50, 5000), 2), random.choice(doctors)) for _ in range(rows)]
    conn.executemany("INSERT INTO visits (month, amount, doctor) VALUES (?, ?, ?)", data)
    conn.commit()
    return conn


def timeit(fn, runs: int) -> tuple[float, float]:
    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        out = fn()
        times.append(time.perf_counter() - t0)
    return statistics.mean(times), out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=200_000)
    ap.add_argument("--runs", type=int, default=5)
    args = ap.parse_args()

    conn = build(args.rows)
    print(f"{args.rows:,} visits, {args.runs} runs each, best of the mean\n")

    def sql_way():
        return conn.execute("SELECT month, COUNT(*), SUM(amount) FROM visits GROUP BY month ORDER BY month").fetchall()

    def fetch_rows():
        return conn.execute("SELECT month, amount FROM visits").fetchall()

    rows = fetch_rows()
    print(f"fetch every row into Python: {len(rows):,} rows, "
          f"{sys.getsizeof(rows):,} bytes as a list of tuples\n")

    results = {}
    mean, out = timeit(sql_way, args.runs)
    results["SQL GROUP BY (the reports today)"] = mean
    print(f"A  SQL GROUP BY              {mean * 1000:9.2f} ms")

    try:
        import polars as pl
    except ImportError:
        pl = None
        print("B  polars                    SKIPPED (not installed)")
    if pl is not None:
        def polars_way():
            df = pl.DataFrame(fetch_rows(), schema={"month": pl.String, "amount": pl.Float64}, orient="row")
            return df.group_by("month").agg(pl.len().alias("n"), pl.col("amount").sum()).sort("month").rows()

        mean, out_b = timeit(polars_way, args.runs)
        results[f"polars {pl.__version__}"] = mean
        print(f"B  polars {pl.__version__:<17}{mean * 1000:9.2f} ms")
        # Rounded to the paisa: SQLite's SUM and polars' sum can differ in the last
        # bits of a float, and that is not a disagreement about the report.
        def norm(rows):
            return [(r[0], int(r[1]), round(float(r[2]), 2)) for r in rows]

        assert norm(out) == norm(out_b), "the two answers differ — the comparison is meaningless"

    try:
        import pandas as pd
    except ImportError:
        pd = None
        print("C  pandas                    SKIPPED (not installed)")
    if pd is not None:
        def pandas_way():
            df = pd.DataFrame(fetch_rows(), columns=["month", "amount"])
            return list(df.groupby("month").agg(n=("amount", "size"), total=("amount", "sum")).sort_index().itertuples(index=True))

        mean, _ = timeit(pandas_way, args.runs)
        results[f"pandas {pd.__version__}"] = mean
        print(f"C  pandas {pd.__version__:<17}{mean * 1000:9.2f} ms")

    base = results["SQL GROUP BY (the reports today)"]
    print("\nrelative to SQL:")
    for name, mean in results.items():
        if name.startswith("SQL"):
            continue
        print(f"  {name:28} {mean / base:5.1f}x  ({mean * 1000:.2f} ms vs {base * 1000:.2f} ms)")

    print(
        "\nRead this as: the aggregation is not the cost. Every dataframe engine here pays the\n"
        "fetch first, and the fetch is the part a report endpoint can skip entirely."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
