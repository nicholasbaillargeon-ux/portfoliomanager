"""Resilience: persistence, concurrency, quote caching, and outage behaviour."""

import concurrent.futures
import importlib
import os
import sqlite3
import tempfile

import pytest
from fastapi.testclient import TestClient


# ------------------------------------------------------------- persistence


def test_data_survives_a_restart(monkeypatch):
    """Simulates `systemctl restart`: same DB file, brand new process state."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.unlink(path)
    monkeypatch.setenv("GRANDPA_DB", path)

    import app as app_module
    m1 = importlib.reload(app_module)
    with TestClient(m1.app) as c:
        lot = c.post("/api/lots", json={
            "symbol": "KO", "stock_name": "Coca-Cola", "broker": "Fidelity Joint Brokerage",
            "acct_last4": "4821", "purchase_date": "2020-02-05",
            "shares": 25, "price": 60.10, "fee": 0,
        }).json()["id"]
        c.post(f"/api/lots/{lot}/sales", json={
            "sale_date": "2024-03-01", "shares_sold": 10, "sale_price": 62.0, "sale_fee": 0})

    m2 = importlib.reload(app_module)          # "restart"
    monkeypatch.setattr(m2, "get_quotes", lambda syms, force=False: {})
    with TestClient(m2.app) as c:
        d = c.get("/api/portfolio").json()
        assert len(d["lots"]) == 1
        l = d["lots"][0]
        assert l["symbol"] == "KO"
        assert l["shares_remaining"] == pytest.approx(15)
        assert l["sales"][0]["term"] == "Long Term"

    os.unlink(path)


def test_schema_is_created_on_a_fresh_database(app_mod):
    with app_mod.db() as conn:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert {"lots", "sales"} <= tables


def test_foreign_key_cascade_is_enforced_at_the_db_level(app_mod, client, buy, sell):
    lot = buy(shares=10, price=100.0)
    sell(lot, shares=5, price=110.0)
    with app_mod.db() as conn:
        conn.execute("DELETE FROM lots WHERE id = ?", (lot,))
    with app_mod.db() as conn:
        orphans = conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
    assert orphans == 0, "sales were orphaned when their lot was deleted"


# ------------------------------------------------------------- concurrency


def test_concurrent_writes_do_not_lose_or_corrupt_rows(client, app_mod):
    """20 simultaneous purchases must all land — SQLite lock contention check."""
    def add(i):
        return client.post("/api/lots", json={
            "symbol": "AAPL", "stock_name": f"lot {i}", "broker": "Fidelity",
            "acct_last4": "4821", "purchase_date": "2024-01-02",
            "shares": 1, "price": 100.0, "fee": 0,
        }).status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
        codes = list(pool.map(add, range(20)))

    assert codes.count(200) == 20, f"{20 - codes.count(200)} writes failed: {set(codes)}"
    assert len(client.get("/api/portfolio").json()["lots"]) == 20


def test_concurrent_reads_are_consistent(client, buy, sell):
    lot = buy(shares=100, price=100.0)
    sell(lot, shares=40, price=150.0)

    def read(_):
        d = client.get("/api/portfolio").json()
        return (d["lots"][0]["shares_remaining"], round(d["totals"]["realized_gain"], 2))

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        results = set(pool.map(read, range(32)))
    assert len(results) == 1, f"reads disagreed: {results}"


def test_concurrent_sales_never_use_the_purchase_cost_twice(client, buy):
    """Sales may pass the shares bought, but the cost is only ever counted once."""
    lot = buy(shares=10, price=100.0)

    def try_sell(_):
        return client.post(f"/api/lots/{lot}/sales", json={
            "sale_date": "2024-06-01", "shares_sold": 10, "sale_price": 120.0, "sale_fee": 0,
        }).status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        assert list(pool.map(try_sell, range(8))) == [200] * 8

    l = client.get("/api/portfolio").json()["lots"][0]
    assert l["shares_remaining"] == 0 and l["shares_sold"] == 80
    assert sum(s["cost_basis"] for s in l["sales"]) == pytest.approx(l["total_cost"])


# ------------------------------------------------------ quote layer safety


def test_quote_cache_avoids_repeat_network_calls(app_mod, monkeypatch):
    calls = []

    def fake_fetch(sym):
        calls.append(sym)
        return {"symbol": sym, "price": 10.0, "prev_close": 9.0, "day_close": 9.5, "error": None}

    monkeypatch.setattr(app_mod, "_fetch_one", fake_fetch)
    app_mod._quote_cache.clear()

    app_mod.real_get_quotes(["AAPL", "MSFT"])
    app_mod.real_get_quotes(["AAPL", "MSFT"])
    app_mod.real_get_quotes(["aapl", " msft "])   # normalised to the same keys
    assert sorted(calls) == ["AAPL", "MSFT"], f"cache missed: {calls}"

    app_mod.real_get_quotes(["AAPL"], force=True)  # forced refresh bypasses the cache
    assert calls.count("AAPL") == 2


def test_failed_refresh_keeps_the_last_good_price(app_mod, monkeypatch):
    state = {"fail": False}

    def fake_fetch(sym):
        if state["fail"]:
            return {"symbol": sym, "price": None, "prev_close": None,
                    "day_close": None, "error": "network down"}
        return {"symbol": sym, "price": 123.45, "prev_close": 120.0,
                "day_close": 122.0, "error": None}

    monkeypatch.setattr(app_mod, "_fetch_one", fake_fetch)
    app_mod._quote_cache.clear()

    assert app_mod.real_get_quotes(["AAPL"])["AAPL"]["price"] == 123.45
    state["fail"] = True
    q = app_mod.real_get_quotes(["AAPL"], force=True)["AAPL"]
    assert q["price"] == 123.45, "lost the cached price during an outage"
    assert q["stale"] is True


def test_total_yahoo_outage_still_serves_the_portfolio(app_mod, monkeypatch, buy, client):
    buy(symbol="AAPL", shares=10, price=100.0, fee=1.0)

    def explode(*a, **k):
        raise RuntimeError("no network")

    monkeypatch.setattr(app_mod, "get_quotes", explode)
    r = client.get("/api/portfolio")
    # The endpoint must not 500 the whole page just because Yahoo is unreachable.
    assert r.status_code == 200, f"portfolio died during an outage: {r.status_code}"
    l = r.json()["lots"][0]
    assert l["total_cost"] == pytest.approx(1001.0)
    assert l["day_close"] is None


def test_fetch_one_takes_both_closes_from_the_daily_series(app_mod, monkeypatch):
    """Yahoo's fast_info.previous_close is an after-hours trade, not the close."""
    import pandas as pd
    import yfinance as yf

    class Ticker:
        fast_info = {"last_price": 999.0, "previous_close": 413.44}

        def __init__(self, symbol): pass

        def history(self, **kw):
            return pd.DataFrame({"Close": [415.79, 454.45, float("nan")]},
                                index=pd.to_datetime(["2026-12-15", "2026-12-16", "2026-12-17"]))

    monkeypatch.setattr(yf, "Ticker", Ticker)
    q = app_mod._fetch_one("AMD")
    assert (q["day_close"], q["prev_close"], q["price_date"]) == (454.45, 415.79, "2026-12-16")
    assert q["error"] is None


def test_fetch_one_never_raises_on_a_bad_symbol(app_mod):
    out = app_mod._fetch_one("NOT-A-REAL-TICKER-XYZQ")
    assert out["symbol"] == "NOT-A-REAL-TICKER-XYZQ"
    assert out["price"] is None
    assert out["error"]


def test_fastinfo_accessor_handles_both_shapes(app_mod):
    class DictLike(dict):
        pass

    class AttrOnly:
        last_price = 42.0

    assert app_mod._fi(DictLike(last_price=7.0), "last_price") == 7.0
    assert app_mod._fi(AttrOnly(), "last_price") == 42.0
    assert app_mod._fi(AttrOnly(), "nope") is None


@pytest.mark.parametrize("value,expected", [
    (None, None), ("", None), ("abc", None), (float("nan"), None),
    (5, 5.0), ("7.25", 7.25), (0, 0.0),
])
def test_number_coercion_is_defensive(app_mod, value, expected):
    assert app_mod._num(value) == expected


# ------------------------------------------------------------ data hygiene


def test_text_fields_are_stored_verbatim_not_executed(client, buy):
    """SQL-injection-shaped input must round-trip as plain text."""
    buy(symbol="AAPL", name="Robert'); DROP TABLE lots;--", broker="O'Brien & Sons")
    d = client.get("/api/portfolio").json()
    assert len(d["lots"]) == 1
    assert d["lots"][0]["stock_name"] == "Robert'); DROP TABLE lots;--"
    assert d["lots"][0]["broker"] == "O'Brien & Sons"


def test_very_long_text_is_rejected_rather_than_truncated_silently(client):
    r = client.post("/api/lots", json={
        "symbol": "AAPL", "stock_name": "x" * 500, "purchase_date": "2024-01-02",
        "shares": 1, "price": 1, "fee": 0,
    })
    assert r.status_code == 422


def test_database_file_is_a_plain_readable_sqlite_file(app_mod, buy, client):
    buy(symbol="AAPL")
    conn = sqlite3.connect(app_mod.DB_PATH)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT COUNT(*) FROM lots").fetchone()[0] == 1
    finally:
        conn.close()
