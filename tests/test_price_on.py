"""'What did it close at on the day I bought it?' — including days with no close."""

import pytest


CLOSES = {
    # A normal week, then a weekend gap, then a holiday gap.
    "2025-10-01": 254.51,   # Wed
    "2025-10-02": 256.18,   # Thu
    "2025-10-03": 258.02,   # Fri   <- Sat 4th / Sun 5th have no close
    "2025-10-06": 256.69,   # Mon
    "2025-10-07": 255.54,   # Tue
}


@pytest.fixture()
def yahoo(app_mod, monkeypatch):
    """Stub yfinance's daily history with the table above."""
    import yfinance as yf

    calls = []

    class FakeHist:
        def __init__(self, data):
            self._d = data
            self.empty = not data

        def __getitem__(self, k):
            assert k == "Close"
            return self

        def dropna(self):
            return self

        def items(self):
            import datetime
            for k, v in sorted(self._d.items()):
                yield datetime.datetime.strptime(k, "%Y-%m-%d"), v

    class FakeTicker:
        def __init__(self, sym):
            self.sym = sym

        def history(self, start=None, end=None, interval=None, auto_adjust=None):
            calls.append((self.sym, start, end, auto_adjust))
            if self.sym == "NODATA":
                return FakeHist({})
            return FakeHist({k: v for k, v in CLOSES.items() if start <= k < end})

    monkeypatch.setattr(yf, "Ticker", FakeTicker)
    app_mod._priceon_cache.clear()
    return calls


def ask(client, symbol="AAPL", day="2025-10-05"):
    return client.get(f"/api/price-on?symbol={symbol}&date={day}").json()


# ------------------------------------------------------------ exact match


def test_a_trading_day_returns_that_days_close(client, yahoo):
    r = ask(client, day="2025-10-03")
    assert r["price"] == 258.02
    assert r["used_date"] == "2025-10-03"
    assert r["exact"] is True
    assert r["note"] is None


def test_monday_after_a_weekend_is_exact(client, yahoo):
    r = ask(client, day="2025-10-06")
    assert (r["price"], r["exact"]) == (256.69, True)


# ------------------------------------------------- markets closed that day


def test_sunday_falls_back_to_the_friday_before(client, yahoo):
    """5 Oct 2025 was a Sunday — the user's own example."""
    r = ask(client, day="2025-10-05")
    assert r["exact"] is False
    assert r["used_date"] == "2025-10-03"
    assert r["price"] == 258.02
    assert r["weekday"] == "Sunday"
    assert "market was closed" in r["note"].lower()
    assert "Friday" in r["note"]


def test_saturday_also_falls_back(client, yahoo):
    r = ask(client, day="2025-10-04")
    assert r["used_date"] == "2025-10-03" and r["exact"] is False


def test_the_fallback_never_looks_into_the_future(client, yahoo):
    """A Sunday must use the Friday before it, not the Monday after."""
    r = ask(client, day="2025-10-05")
    assert r["used_date"] < "2025-10-05"


def test_a_date_before_any_history_uses_the_first_available_day(client, yahoo):
    r = ask(client, day="2025-09-30")
    assert r["used_date"] == "2025-10-01"
    assert r["exact"] is False
    assert "next trading day" in r["note"]


# ------------------------------------------------------------- bad input


def test_future_dates_are_refused(client, yahoo):
    r = client.get("/api/price-on?symbol=AAPL&date=2099-01-01").json()
    assert r["price"] is None
    assert "future" in r["error"]


def test_a_missing_symbol_is_an_error(client, yahoo):
    assert client.get("/api/price-on?date=2025-10-03").status_code == 400


@pytest.mark.parametrize("bad", ["10/05/2025", "not-a-date", "2025-13-45", ""])
def test_a_bad_date_is_an_error(client, yahoo, bad):
    assert client.get(f"/api/price-on?symbol=AAPL&date={bad}").status_code == 400


def test_a_symbol_with_no_history_reports_cleanly(client, yahoo):
    r = ask(client, symbol="NODATA")
    assert r["price"] is None
    assert "No price history" in r["error"]


def test_a_lookup_failure_does_not_raise(client, app_mod, monkeypatch):
    import yfinance as yf

    def boom(*a, **k):
        raise RuntimeError("yahoo down")

    monkeypatch.setattr(yf, "Ticker", boom)
    app_mod._priceon_cache.clear()
    r = ask(client)
    assert r["price"] is None and "yahoo down" in r["error"]


# --------------------------------------------------------- price basis


def test_lookup_uses_unadjusted_prices(client, yahoo):
    """The purchase price must be what was actually paid on the day — the raw
    traded price, matching a brokerage statement, not the split/dividend-adjusted
    figure the value-over-time chart uses."""
    ask(client, day="2025-10-03")
    assert yahoo, "no history call recorded"
    assert all(auto_adjust is False for _, _, _, auto_adjust in yahoo)


def test_results_are_cached(client, yahoo):
    ask(client, day="2025-10-03")
    n = len(yahoo)
    ask(client, day="2025-10-03")
    assert len(yahoo) == n, "a past day's close never changes; it should be cached"


def test_failed_lookups_are_not_cached(client, yahoo):
    ask(client, symbol="NODATA")
    n = len(yahoo)
    ask(client, symbol="NODATA")
    assert len(yahoo) > n, "a failure should be retried, not cached"
