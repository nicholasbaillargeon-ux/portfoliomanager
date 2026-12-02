"""Symbol search: ranking, caching, and graceful failure.

The Yahoo call is stubbed so ranking is tested deterministically. A live
end-to-end search is exercised separately in tests/test_live.py.
"""

import pytest


RAW = [
    {"symbol": "APC.DE", "shortname": "Apple Inc. R", "longname": "Apple Inc.",
     "exchDisp": "XETRA", "quoteType": "EQUITY", "typeDisp": "Equity"},
    {"symbol": "AAPL", "shortname": "Apple Inc.", "longname": "Apple Inc.",
     "exchDisp": "NASDAQ", "quoteType": "EQUITY", "typeDisp": "Equity"},
    {"symbol": "AAPB", "shortname": "Apple ETF", "longname": "Apple 2X ETF",
     "exchDisp": "NASDAQ", "quoteType": "ETF", "typeDisp": "ETF"},
    {"symbol": "APLE", "shortname": "Apple Hospitality REIT", "longname": "Apple Hospitality REIT, Inc.",
     "exchDisp": "NYSE", "quoteType": "EQUITY", "typeDisp": "Equity"},
    {"symbol": "NOISE", "shortname": "some future", "longname": "",
     "exchDisp": "CME", "quoteType": "FUTURE", "typeDisp": "Future"},
    {"symbol": "", "shortname": "blank", "longname": "", "exchDisp": "", "quoteType": "EQUITY"},
]


@pytest.fixture()
def stub_search(app_mod, monkeypatch):
    """Point yfinance.Search at canned results."""
    import yfinance as yf

    calls = {"n": 0}

    class FakeSearch:
        def __init__(self, q, max_results=10):
            calls["n"] += 1
            self.quotes = list(RAW)

    monkeypatch.setattr(yf, "Search", FakeSearch)
    app_mod._search_cache.clear()
    return calls


def test_search_ranks_us_equities_first(client, stub_search):
    r = client.get("/api/search?q=apple").json()
    syms = [x["symbol"] for x in r["results"]]
    assert syms[0] == "AAPL", syms          # NASDAQ equity beats the XETRA listing
    assert syms.index("AAPL") < syms.index("APC.DE")
    assert syms.index("APLE") < syms.index("AAPB")  # equities before ETFs


def test_search_drops_unusable_rows(client, stub_search):
    syms = [x["symbol"] for x in client.get("/api/search?q=apple").json()["results"]]
    assert "NOISE" not in syms   # futures are filtered out
    assert "" not in syms        # blank symbols are filtered out


def test_search_result_shape(client, stub_search):
    r = client.get("/api/search?q=apple").json()["results"][0]
    assert set(r) == {"symbol", "name", "exchange", "type"}
    assert r["name"] == "Apple Inc."
    assert r["exchange"] == "NASDAQ"
    assert "_rank" not in r      # internal sort key must not leak to the client


def test_exact_ticker_match_is_promoted(client, stub_search):
    assert client.get("/api/search?q=AAPL").json()["results"][0]["symbol"] == "AAPL"


def test_search_respects_limit(client, stub_search):
    assert len(client.get("/api/search?q=apple&limit=2").json()["results"]) == 2


def test_short_and_empty_queries_short_circuit(client, stub_search):
    assert client.get("/api/search?q=").json()["results"] == []
    assert client.get("/api/search").json()["results"] == []
    assert stub_search["n"] == 0   # never hit the network


def test_search_is_cached(client, stub_search):
    client.get("/api/search?q=apple")
    assert stub_search["n"] == 1
    r = client.get("/api/search?q=APPLE").json()   # case-insensitive cache key
    assert stub_search["n"] == 1
    assert r.get("cached") is True


def test_search_failure_is_reported_not_raised(client, app_mod, monkeypatch):
    import yfinance as yf

    def boom(*a, **k):
        raise RuntimeError("yahoo is down")

    monkeypatch.setattr(yf, "Search", boom)
    app_mod._search_cache.clear()
    r = client.get("/api/search?q=apple")
    assert r.status_code == 200          # the UI must stay usable
    assert r.json()["results"] == []
    assert "yahoo is down" in r.json()["error"]


def test_lookup_endpoint_still_works_for_typed_tickers(client, app_mod, monkeypatch):
    monkeypatch.setattr(app_mod, "get_quotes",
                        lambda syms, force=False: {"AAPL": {"price": 200.0, "day_close": 198.0,
                                                            "long_name": "Apple Inc.", "error": None}})
    r = client.get("/api/lookup/aapl").json()
    assert r["symbol"] == "AAPL" and r["price"] == 200.0
