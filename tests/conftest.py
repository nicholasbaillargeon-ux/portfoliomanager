"""Shared test fixtures.

Every test runs against a throwaway SQLite file and a stubbed quote feed, so the
suite is deterministic, offline-safe, and can never touch the live portfolio.db.
"""

import importlib
import os
import sys
import tempfile

import pytest
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# Prices the stub feed returns. Chosen so gains/losses are easy to verify by hand.
FAKE_QUOTES = {
    "AAPL": {"price": 200.0, "prev_close": 190.0, "day_close": 198.0},
    "MSFT": {"price": 300.0, "prev_close": 300.0, "day_close": 300.0},
    "KO":   {"price":  50.0, "prev_close":  52.0, "day_close":  51.0},
    "^DJI":  {"price": 47916.42, "prev_close": 47713.51, "day_close": 47916.42, "price_date": "2026-12-16"},
    "^GSPC": {"price": 6893.46, "prev_close": 6984.58, "day_close": 6893.46, "price_date": "2026-12-16"},
    "DEAD": {"price": None,  "prev_close": None,  "day_close": None, "error": "no price data"},
}


@pytest.fixture()
def app_mod(monkeypatch):
    """A freshly-imported app module wired to an empty temp database."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.unlink(path)  # let the app create it
    monkeypatch.setenv("GRANDPA_DB", path)
    monkeypatch.delenv("GRANDPA_VISITORS", raising=False)

    import app as app_module
    import visitors
    importlib.reload(visitors)
    app_module = importlib.reload(app_module)

    def fake_get_quotes(symbols, force=False):
        out = {}
        for s in symbols:
            s = s.strip().upper()
            base = {"symbol": s, "price": None, "prev_close": None, "day_close": None,
                    "currency": "USD", "long_name": None, "error": None}
            base.update(FAKE_QUOTES.get(s, {"error": "unknown symbol"}))
            out[s] = base
        return out

    # Keep a handle on the genuine article so the quote-cache tests can exercise
    # the real caching logic rather than this stub.
    app_module.real_get_quotes = app_module.get_quotes
    monkeypatch.setattr(app_module, "get_quotes", fake_get_quotes)
    yield app_module

    for suffix in ("", "-wal", "-shm"):
        try:
            os.unlink(path + suffix)
        except OSError:
            pass


@pytest.fixture()
def client(app_mod):
    with TestClient(app_mod.app) as c:
        yield c


@pytest.fixture()
def buy(client):
    """Helper: create a lot, return its id."""
    def _buy(symbol="AAPL", purchase_date="2024-01-02", shares=100, price=100.0,
             fee=0.0, broker="Fidelity Joint Brokerage", acct_last4="4821", name=""):
        r = client.post("/api/lots", json={
            "symbol": symbol, "stock_name": name, "broker": broker,
            "acct_last4": acct_last4, "purchase_date": purchase_date,
            "shares": shares, "price": price, "fee": fee,
        })
        assert r.status_code == 200, r.text
        return r.json()["id"]
    return _buy


@pytest.fixture()
def sell(client):
    """Helper: record a sale against a lot, return the raw response."""
    def _sell(lot_id, sale_date="2024-06-01", shares=10, price=120.0, fee=0.0):
        return client.post(f"/api/lots/{lot_id}/sales", json={
            "sale_date": sale_date, "shares_sold": shares,
            "sale_price": price, "sale_fee": fee,
        })
    return _sell


def lot_of(client, symbol="AAPL"):
    """Pull one lot out of the computed portfolio."""
    data = client.get("/api/portfolio").json()
    return next(l for l in data["lots"] if l["symbol"] == symbol)
