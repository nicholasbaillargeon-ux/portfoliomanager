"""Performance benchmark.

    uv run python tests/bench.py [--lots N]

Runs against a throwaway database with a stubbed quote feed, so it measures the
app's own work (SQL, math, JSON) rather than Yahoo's latency. The live Yahoo
round-trip is timed separately at the end.
"""

import argparse
import concurrent.futures
import importlib
import os
import statistics
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

builtins_range = range            # `range` is shadowed by a query-param name below

BUDGETS = {                       # what "running smoothly" has to mean, in ms
    "portfolio_p95_500_lots": 400,
    "history_p95": 3000,
    "history_cached_p95": 60,
    "portfolio_p95_50_lots": 100,
    "write_p95": 100,
    "csv_p95": 500,
    "search_cached_p95": 10,
}

results = []


def timed(fn, n=30):
    """Run fn n times, return (median_ms, p95_ms)."""
    samples = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000)
    samples.sort()
    return statistics.median(samples), samples[min(len(samples) - 1, int(len(samples) * 0.95))]


def report(name, median, p95, budget=None):
    ok = budget is None or p95 <= budget
    flag = "     " if budget is None else ("PASS " if ok else "SLOW ")
    budget_s = f"  (budget {budget} ms)" if budget else ""
    print(f"{flag}{name:<42} median {median:7.1f} ms   p95 {p95:7.1f} ms{budget_s}")
    results.append(ok)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lots", type=int, default=500)
    args = ap.parse_args()

    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.unlink(path)
    os.environ["GRANDPA_DB"] = path

    import app as app_module
    m = importlib.reload(app_module)

    # Stub the quote feed: 60 distinct symbols, all instantly priced.
    # Keep the genuine function so the live section below measures the network.
    real_get_quotes = m.get_quotes
    SYMBOLS = [f"SYM{i:03d}" for i in range(60)]
    m.get_quotes = lambda symbols, force=False: {
        s.upper(): {"symbol": s.upper(), "price": 150.0, "prev_close": 148.0,
                    "day_close": 149.0, "error": None} for s in symbols}

    from fastapi.testclient import TestClient
    client = TestClient(m.app)

    print(f"\n{'=' * 78}\nPERFORMANCE BENCHMARK — {args.lots} lots\n{'=' * 78}\n")

    # ---------------------------------------------------------- write speed
    def add_lot(i):
        return client.post("/api/lots", json={
            "symbol": SYMBOLS[i % len(SYMBOLS)], "stock_name": f"Test Company {i}",
            "broker": f"Broker {i % 5}", "acct_last4": f"{1000 + i % 9000}",
            "purchase_date": f"20{20 + i % 5:02d}-{1 + i % 12:02d}-{1 + i % 28:02d}",
            "shares": 10 + i % 90, "price": 50.0 + i % 200, "fee": 4.95,
        })

    t0 = time.perf_counter()
    for i in range(args.lots):
        assert add_lot(i).status_code == 200
    seed = time.perf_counter() - t0
    print(f"      seeded {args.lots} lots in {seed:.2f}s "
          f"({args.lots / seed:,.0f} inserts/sec, {seed / args.lots * 1000:.1f} ms each)\n")

    # A sale on every third lot.
    n_sales = 0
    for i in range(1, args.lots + 1, 3):
        r = client.post(f"/api/lots/{i}/sales", json={
            "sale_date": "2025-06-01", "shares_sold": 5,
            "sale_price": 175.0, "sale_fee": 1.0})
        n_sales += r.status_code == 200
    print(f"      recorded {n_sales} sales\n")

    # ------------------------------------------------------- read benchmarks
    med, p95 = timed(lambda: client.get("/api/portfolio"), n=30)
    report(f"GET /api/portfolio ({args.lots} lots, {n_sales} sales)", med, p95,
           BUDGETS["portfolio_p95_500_lots"])

    payload = len(client.get("/api/portfolio").content)
    print(f"      response payload {payload / 1024:,.0f} KB\n")

    med, p95 = timed(lambda: client.get("/api/export.csv?what=holdings"), n=10)
    report("GET /api/export.csv (holdings)", med, p95, BUDGETS["csv_p95"])
    med, p95 = timed(lambda: client.get("/api/export.csv?what=sales"), n=10)
    report("GET /api/export.csv (sales)", med, p95, BUDGETS["csv_p95"])

    med, p95 = timed(lambda: client.get("/"), n=30)
    report("GET / (index page)", med, p95)

    # ------------------------------------------------------ write benchmarks
    counter = [args.lots]

    def one_write():
        counter[0] += 1
        add_lot(counter[0])

    med, p95 = timed(one_write, n=30)
    report("POST /api/lots (single purchase)", med, p95, BUDGETS["write_p95"])

    # -------------------------------------------------------- chart history
    # Stub the daily-close feed: 8 years of synthetic prices per symbol.
    all_days = []
    for yr in builtins_range(2018, 2027):
        for mo in builtins_range(1, 13):
            for dy in (1, 8, 15, 22):
                all_days.append(f"{yr}-{mo:02d}-{dy:02d}")
    m._daily_closes = lambda symbols, start: {
        s: {d: 100.0 + (i % 200) for i, d in enumerate(all_days) if d >= start} for s in symbols}
    m._history_cache.clear()

    med, p95 = timed(lambda: client.get("/api/history?range=max&refresh=true"), n=5)
    report("GET /api/history (uncached, full recompute)", med, p95, BUDGETS["history_p95"])
    med, p95 = timed(lambda: client.get("/api/history?range=1y"), n=30)
    report("GET /api/history (cached)", med, p95, BUDGETS["history_cached_p95"])
    pts = client.get("/api/history?range=max").json()["points"]
    print(f"      {len(pts)} points, payload "
          f"{len(client.get('/api/history?range=max').content) / 1024:,.0f} KB\n")

    # --------------------------------------------------------- search speed
    m._search_cache.clear()
    m._search_cache["apple|10"] = (time.time(), [{"symbol": "AAPL", "name": "Apple Inc.",
                                                  "exchange": "NASDAQ", "type": "Equity"}])
    med, p95 = timed(lambda: client.get("/api/search?q=apple&limit=10"), n=50)
    report("GET /api/search (cache hit)", med, p95, BUDGETS["search_cached_p95"])

    med, p95 = timed(lambda: client.get("/api/search?q=a"), n=50)
    report("GET /api/search (too short, short-circuits)", med, p95, BUDGETS["search_cached_p95"])

    # ---------------------------------------------------------- concurrency
    print()
    for workers in (4, 16, 32):
        def hit(_):
            t0 = time.perf_counter()
            r = client.get("/api/portfolio")
            return (time.perf_counter() - t0) * 1000, r.status_code

        t0 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            out = list(pool.map(hit, range(workers * 3)))
        wall = time.perf_counter() - t0
        lat = sorted(x[0] for x in out)
        bad = [c for _, c in out if c != 200]
        print(f"      {workers:>2} concurrent readers: {len(out)} requests in {wall:.2f}s "
              f"({len(out) / wall:,.0f} req/s), median {statistics.median(lat):.0f} ms, "
              f"errors {len(bad)}")
        results.append(not bad)

    # mixed read/write contention
    def mixed(i):
        if i % 4 == 0:
            counter[0] += 1
            return add_lot(counter[0]).status_code
        return client.get("/api/portfolio").status_code

    t0 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        codes = list(pool.map(mixed, range(64)))
    wall = time.perf_counter() - t0
    bad = [c for c in codes if c != 200]
    print(f"      mixed read/write (16 threads): 64 ops in {wall:.2f}s, errors {len(bad)}")
    results.append(not bad)

    # ------------------------------------------------------ size & footprint
    db_kb = os.path.getsize(path) / 1024
    total_rows = args.lots + 30 + n_sales
    print(f"\n      database {db_kb:,.0f} KB for ~{total_rows:,} rows "
          f"({db_kb * 1024 / max(total_rows, 1):.0f} bytes/row)")

    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        print(f"      peak process memory {rss:,.0f} MB")
    except Exception:
        pass

    # ------------------------------------------------- live Yahoo round trip
    print(f"\n{'-' * 78}\nLIVE YAHOO FINANCE (network — not part of the pass/fail budget)\n{'-' * 78}")
    m._search_cache.clear()          # drop the fake entry seeded above
    m._quote_cache.clear()
    for label, fn in [
        ("quote fetch, 1 symbol  (cold)", lambda: m._fetch_one("AAPL")),
        ("quote fetch, 5 symbols (cold)", lambda: real_get_quotes(
            ["AAPL", "MSFT", "KO", "JNJ", "PG"], force=True)),
        ("quote fetch, 5 symbols (cached)", lambda: real_get_quotes(
            ["AAPL", "MSFT", "KO", "JNJ", "PG"])),
    ]:
        t0 = time.perf_counter()
        try:
            fn()
            print(f"      {label:<34} {(time.perf_counter() - t0) * 1000:8.0f} ms")
        except Exception as e:
            print(f"      {label:<34} FAILED: {e}")

    t0 = time.perf_counter()
    try:
        n = len(m.api_search(q="apple", limit=10)["results"])
        print(f"      {'symbol search, uncached':<34} {(time.perf_counter() - t0) * 1000:8.0f} ms  ({n} results)")
        t0 = time.perf_counter()
        m.api_search(q="apple", limit=10)
        print(f"      {'symbol search, cached':<34} {(time.perf_counter() - t0) * 1000:8.0f} ms")
    except Exception as e:
        print(f"      symbol search FAILED: {e}")

    for suffix in ("", "-wal", "-shm"):
        try:
            os.unlink(path + suffix)
        except OSError:
            pass

    ok = all(results)
    print(f"\n{'=' * 78}\n{'ALL BENCHMARKS WITHIN BUDGET' if ok else 'SOME BENCHMARKS EXCEEDED BUDGET'}\n{'=' * 78}\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
