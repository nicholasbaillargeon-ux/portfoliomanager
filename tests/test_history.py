"""Portfolio value over time — the data behind the chart.

Prices are stubbed with a simple synthetic series so every expected value can be
worked out by hand.
"""

import pytest


@pytest.fixture()
def prices(app_mod, monkeypatch):
    """AAPL climbs $1/day from $100; KO sits flat at $50."""
    days = [f"2024-01-{d:02d}" for d in range(1, 32)] + [f"2024-02-{d:02d}" for d in range(1, 29)]

    def fake_closes(symbols, start):
        out = {}
        for s in symbols:
            if s == "AAPL":
                out[s] = {d: 100.0 + i for i, d in enumerate(days) if d >= start}
            elif s == "KO":
                out[s] = {d: 50.0 for d in days if d >= start}
            else:
                out[s] = {}
        return out

    monkeypatch.setattr(app_mod, "_daily_closes", fake_closes)
    app_mod._history_cache.clear()
    return days


def hist(client, rng="max"):
    return client.get(f"/api/history?range={rng}").json()


# ------------------------------------------------------------------- basics


def test_empty_portfolio_returns_an_empty_series(client):
    d = hist(client)
    assert d["points"] == []
    assert d["summary"] is None
    assert d["error"] is None


def test_value_tracks_the_daily_close(client, buy, prices):
    buy(symbol="AAPL", purchase_date="2024-01-01", shares=10, price=100.0, fee=0)
    pts = hist(client)["points"]
    first = pts[0]
    assert first["date"] == "2024-01-01"
    assert first["holdings"] == pytest.approx(1000.0)      # 10 x $100
    assert first["cost"] == pytest.approx(1000.0)
    assert first["gain"] == pytest.approx(0.0)

    # Day 11 (index 10): price is $110, so the position is worth $1,100.
    assert pts[10]["holdings"] == pytest.approx(1100.0)
    assert pts[10]["gain"] == pytest.approx(100.0)


def test_purchase_fee_shows_up_as_an_immediate_small_loss(client, buy, prices):
    buy(symbol="AAPL", purchase_date="2024-01-01", shares=10, price=100.0, fee=9.95)
    first = hist(client)["points"][0]
    assert first["cost"] == pytest.approx(1009.95)
    assert first["gain"] == pytest.approx(-9.95)


def test_lot_contributes_nothing_before_its_purchase_date(client, buy, prices):
    buy(symbol="KO", purchase_date="2024-01-01", shares=10, price=50.0, fee=0)
    buy(symbol="AAPL", purchase_date="2024-01-15", shares=10, price=114.0, fee=0)
    pts = {p["date"]: p for p in hist(client)["points"]}
    assert pts["2024-01-14"]["cost"] == pytest.approx(500.0)     # KO only
    assert pts["2024-01-15"]["cost"] == pytest.approx(500.0 + 1140.0)
    assert pts["2024-01-14"]["holdings"] == pytest.approx(500.0)
    assert pts["2024-01-15"]["holdings"] == pytest.approx(500.0 + 10 * 114.0)


# -------------------------------------------------------------------- sales


def test_selling_moves_value_from_holdings_to_cash_without_a_cliff(client, buy, sell, prices):
    """The whole point of tracking cash: a sale must not look like a loss."""
    lot = buy(symbol="AAPL", purchase_date="2024-01-01", shares=10, price=100.0, fee=0)
    sell(lot, sale_date="2024-01-11", shares=10, price=110.0, fee=0)
    pts = {p["date"]: p for p in hist(client)["points"]}

    before, after = pts["2024-01-10"], pts["2024-01-11"]
    assert before["holdings"] == pytest.approx(1090.0)
    assert before["cash"] == 0
    assert after["holdings"] == pytest.approx(0.0)      # nothing held any more
    assert after["cash"] == pytest.approx(1100.0)       # ...but the money is here
    # Total does not collapse when the position closes.
    assert after["total"] == pytest.approx(1100.0)
    assert abs(after["total"] - before["total"]) < 15


def test_cost_falls_when_shares_are_sold(client, buy, sell, prices):
    lot = buy(symbol="AAPL", purchase_date="2024-01-01", shares=10, price=100.0, fee=0)
    sell(lot, sale_date="2024-01-11", shares=4, price=110.0, fee=0)
    pts = {p["date"]: p for p in hist(client)["points"]}
    assert pts["2024-01-10"]["cost"] == pytest.approx(1000.0)
    assert pts["2024-01-11"]["cost"] == pytest.approx(600.0)     # 6 shares still invested
    assert pts["2024-01-11"]["holdings"] == pytest.approx(6 * 110.0)
    assert pts["2024-01-11"]["cash"] == pytest.approx(4 * 110.0)


def test_partial_sale_keeps_the_rest_tracking(client, buy, sell, prices):
    lot = buy(symbol="AAPL", purchase_date="2024-01-01", shares=10, price=100.0, fee=0)
    sell(lot, sale_date="2024-01-06", shares=5, price=105.0, fee=0)
    pts = {p["date"]: p for p in hist(client)["points"]}
    assert pts["2024-01-20"]["holdings"] == pytest.approx(5 * 119.0)


# ------------------------------------------------------- ranges & shaping


def test_range_windows_the_series(client, buy, prices):
    buy(symbol="AAPL", purchase_date="2024-01-01", shares=1, price=100.0, fee=0)
    full = hist(client, "max")["points"]
    assert len(full) >= 30
    assert full[0]["date"] == "2024-01-01"


def test_unknown_range_falls_back_instead_of_erroring(client, buy, prices):
    buy(symbol="AAPL", purchase_date="2024-01-01", shares=1, price=100.0, fee=0)
    d = client.get("/api/history?range=banana").json()
    assert d["range"] == "1y"
    assert d["points"]


def test_series_is_downsampled_below_the_point_cap(client, buy, app_mod, prices):
    buy(symbol="AAPL", purchase_date="2024-01-01", shares=1, price=100.0, fee=0)
    pts = hist(client)["points"]
    assert len(pts) <= app_mod.MAX_POINTS
    # First and last always survive downsampling.
    assert pts[0]["date"] == "2024-01-01"
    assert pts[-1]["date"] == hist(client)["summary"]["end_date"]


def test_summary_matches_the_endpoints_of_the_series(client, buy, prices):
    buy(symbol="AAPL", purchase_date="2024-01-01", shares=10, price=100.0, fee=0)
    d = hist(client)
    s, pts = d["summary"], d["points"]
    assert s["start_value"] == pts[0]["total"]
    assert s["end_value"] == pts[-1]["total"]
    assert s["change"] == pytest.approx(pts[-1]["total"] - pts[0]["total"])
    assert s["high"] == max(p["total"] for p in pts)
    assert s["low"] == min(p["total"] for p in pts)


def test_every_point_is_internally_consistent(client, buy, sell, prices):
    lot = buy(symbol="AAPL", purchase_date="2024-01-01", shares=10, price=100.0, fee=5)
    buy(symbol="KO", purchase_date="2024-01-03", shares=20, price=50.0, fee=0)
    sell(lot, sale_date="2024-01-20", shares=6, price=119.0, fee=1)
    for p in hist(client)["points"]:
        assert p["total"] == pytest.approx(p["holdings"] + p["cash"], abs=0.02)
        assert p["gain"] == pytest.approx(p["total"] - p["cost"], abs=0.02)


# ------------------------------------------------------ caching & failure


def test_history_is_cached_until_the_portfolio_changes(client, buy, app_mod, monkeypatch, prices):
    calls = []
    orig = app_mod._daily_closes

    def counting(symbols, start):
        calls.append(tuple(symbols))
        return orig(symbols, start)

    monkeypatch.setattr(app_mod, "_daily_closes", counting)
    app_mod._history_cache.clear()

    buy(symbol="AAPL", purchase_date="2024-01-01", shares=1, price=100.0, fee=0)
    hist(client)
    hist(client)
    hist(client, "1y")
    assert len(calls) == 1, f"recomputed {len(calls)} times"

    buy(symbol="KO", purchase_date="2024-01-05", shares=1, price=50.0, fee=0)
    hist(client)
    assert len(calls) == 2, "adding a purchase must invalidate the cached history"


def test_symbols_without_price_history_are_reported_not_fatal(client, buy, prices):
    buy(symbol="AAPL", purchase_date="2024-01-01", shares=10, price=100.0, fee=0)
    buy(symbol="NOPRICE", purchase_date="2024-01-01", shares=10, price=5.0, fee=0)
    d = hist(client)
    assert "NOPRICE" in d["missing_symbols"]
    assert d["points"], "a dead symbol must not empty the whole chart"


def test_price_feed_failure_returns_an_error_not_a_500(client, buy, app_mod, monkeypatch):
    buy(symbol="AAPL", purchase_date="2024-01-01", shares=1, price=100.0, fee=0)

    def boom(symbols, start):
        raise RuntimeError("yahoo unreachable")

    monkeypatch.setattr(app_mod, "_daily_closes", boom)
    app_mod._history_cache.clear()
    r = client.get("/api/history?range=1y")
    assert r.status_code == 200
    assert r.json()["points"] == []
    assert "yahoo unreachable" in r.json()["error"]


def test_no_price_data_at_all_is_reported_cleanly(client, buy, app_mod, monkeypatch):
    buy(symbol="AAPL", purchase_date="2024-01-01", shares=1, price=100.0, fee=0)
    monkeypatch.setattr(app_mod, "_daily_closes", lambda symbols, start: {s: {} for s in symbols})
    app_mod._history_cache.clear()
    d = client.get("/api/history?range=1y").json()
    assert d["points"] == []
    assert d["error"] == "no price history available"


def test_selling_dividend_shares_never_takes_the_cost_below_zero(client, buy, sell, prices):
    lot = buy(symbol="AAPL", purchase_date="2024-01-01", shares=10, price=100.0, fee=0)
    sell(lot, sale_date="2024-01-11", shares=10.5, price=110.0, fee=0)
    p = {p["date"]: p for p in hist(client)["points"]}["2024-01-11"]
    assert p["cost"] == 0 and p["holdings"] == 0
    assert p["cash"] == pytest.approx(10.5 * 110.0)
