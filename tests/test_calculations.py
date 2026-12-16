"""The money math: cost basis, proceeds, gain/loss, and term classification."""

import pytest

from conftest import lot_of

M = 0.005  # half a cent — money must agree to the penny


# ----------------------------------------------------------------- cost basis


def test_cost_basis_includes_transaction_fee(client, buy):
    buy(shares=100, price=150.25, fee=4.95)
    l = lot_of(client)
    assert l["total_cost"] == pytest.approx(15029.95, abs=M)
    assert l["cost_per_share"] == pytest.approx(150.2995, abs=1e-6)


def test_zero_fee_cost_basis(client, buy):
    buy(shares=10, price=100.0, fee=0.0)
    l = lot_of(client)
    assert l["total_cost"] == pytest.approx(1000.0, abs=M)
    assert l["cost_per_share"] == pytest.approx(100.0, abs=1e-9)


def test_fractional_shares(client, buy):
    buy(shares=0.5731, price=1234.56, fee=1.0)
    l = lot_of(client)
    assert l["total_cost"] == pytest.approx(0.5731 * 1234.56 + 1.0, abs=M)


# ------------------------------------------------------------- market figures


def test_market_value_and_gain_both_use_the_closing_price(client, buy):
    buy(symbol="AAPL", shares=100, price=100.0, fee=0.0)  # close 198, last trade 200
    l = lot_of(client)
    assert l["day_close"] == 198.0
    assert l["market_value"] == pytest.approx(19800.0, abs=M)
    assert l["unrealized_gain"] == pytest.approx(9800.0, abs=M)
    assert l["unrealized_gain_pct"] == pytest.approx(98.0, abs=1e-6)


def test_unrealized_gain_is_net_of_purchase_fee(client, buy):
    buy(symbol="MSFT", shares=10, price=300.0, fee=25.0)  # live 300 == purchase
    l = lot_of(client, "MSFT")
    # Price is flat, so the only thing underwater is the commission.
    assert l["unrealized_gain"] == pytest.approx(-25.0, abs=M)


def test_todays_change_is_close_against_previous_close(client, buy):
    buy(symbol="KO", shares=100, price=60.0)  # close 51, previous close 52
    l = lot_of(client, "KO")
    assert l["day_change_per_share"] == pytest.approx(-1.0, abs=M)
    assert l["day_change_pct"] == pytest.approx(-100 / 52, abs=1e-6)
    assert l["day_change_total"] == pytest.approx(-100.0, abs=M)
    # Overall is measured from the purchase price, not from yesterday.
    assert l["unrealized_gain"] == pytest.approx(-900.0, abs=M)


@pytest.mark.parametrize("price,price_date,bought,expected", [
    (51.0, "2026-12-16", "2024-01-02", -1.0),   # held overnight: against the last close
    (51.0, "2026-12-16", "2026-12-16", 11.0),   # bought today: against the $40 paid
    (51.0, "2026-12-16", "2026-12-17", 0.0),    # bought after that price was set
    (51.0, "2026-12-11", "2024-01-02", 0.0),    # has not traded this session
    (None, None,         "2024-01-02", None),
])
def test_day_change_per_share(app_mod, price, price_date, bought, expected):
    assert app_mod._day_change(price, 52.0, price_date, "2026-12-16", bought, 40.0) == expected


def test_missing_price_degrades_gracefully(client, buy):
    buy(symbol="DEAD", shares=10, price=5.0)
    l = lot_of(client, "DEAD")
    assert l["day_close"] is None
    assert l["market_value"] is None
    assert l["unrealized_gain"] is None
    # Cost figures still work without a quote.
    assert l["total_cost"] == pytest.approx(50.0, abs=M)


# --------------------------------------------------------------------- sales


def test_full_sale_proceeds_and_realized_gain(client, buy, sell):
    lot = buy(shares=100, price=100.0, fee=10.0)
    assert sell(lot, shares=100, price=150.0, fee=5.0).status_code == 200
    l = lot_of(client)
    s = l["sales"][0]
    assert s["proceeds"] == pytest.approx(100 * 150 - 5, abs=M)          # 14995
    assert s["cost_basis"] == pytest.approx(100 * 100 + 10, abs=M)       # 10010
    assert s["gain"] == pytest.approx(4985.0, abs=M)
    assert l["shares_remaining"] == 0
    assert l["is_closed"] is True


def test_partial_sale_splits_basis_proportionally(client, buy, sell):
    lot = buy(shares=100, price=100.0, fee=10.0)  # cost/share 100.10
    sell(lot, shares=40, price=150.0, fee=0.0)
    l = lot_of(client)
    s = l["sales"][0]
    assert s["cost_basis"] == pytest.approx(40 * 100.10, abs=M)
    assert s["gain"] == pytest.approx(6000.0 - 4004.0, abs=M)
    assert l["shares_remaining"] == pytest.approx(60, abs=1e-9)
    assert l["is_closed"] is False
    # The unsold 60 shares still carry their share of the fee.
    assert l["open_basis"] == pytest.approx(60 * 100.10, abs=M)


def test_multiple_partial_sales_sum_correctly(client, buy, sell):
    lot = buy(shares=100, price=100.0, fee=0.0)
    sell(lot, shares=30, price=110.0)
    sell(lot, shares=20, price=90.0)
    sell(lot, shares=50, price=120.0)
    l = lot_of(client)
    assert len(l["sales"]) == 3
    assert l["shares_sold"] == pytest.approx(100, abs=1e-9)
    assert l["shares_remaining"] == 0
    assert l["is_closed"] is True
    assert l["proceeds_total"] == pytest.approx(3300 + 1800 + 6000, abs=M)
    assert l["realized_gain"] == pytest.approx(300 - 200 + 1000, abs=M)


def test_realized_loss(client, buy, sell):
    lot = buy(shares=50, price=400.0, fee=0.0)
    sell(lot, shares=50, price=380.0, fee=0.0)
    l = lot_of(client)
    assert l["realized_gain"] == pytest.approx(-1000.0, abs=M)
    assert l["short_term_gain"] == pytest.approx(-1000.0, abs=M)


def test_sale_fee_reduces_proceeds(client, buy, sell):
    lot = buy(shares=10, price=100.0, fee=0.0)
    sell(lot, shares=10, price=100.0, fee=7.5)
    l = lot_of(client)
    # Flat price: the fee is the entire loss.
    assert l["proceeds_total"] == pytest.approx(992.5, abs=M)
    assert l["realized_gain"] == pytest.approx(-7.5, abs=M)


def test_closed_lot_has_no_unrealized_exposure(client, buy, sell):
    lot = buy(symbol="AAPL", shares=10, price=100.0)
    sell(lot, shares=10, price=150.0)
    l = lot_of(client)
    assert l["market_value"] == 0
    assert l["unrealized_gain"] == 0


# ------------------------------------------------------- term classification


@pytest.mark.parametrize("buy_date,sell_date,days,expected", [
    ("2024-01-02", "2024-01-02", 0,    "Short Term"),   # same day
    ("2024-01-02", "2024-01-03", 1,    "Short Term"),
    ("2023-01-02", "2023-06-30", 179,  "Short Term"),
    ("2023-01-02", "2024-01-01", 364,  "Short Term"),   # just under a year
    ("2023-01-02", "2024-01-02", 365,  "Short Term"),   # exactly 365 -> short
    ("2023-01-02", "2024-01-03", 366,  "Long Term"),    # 366 -> long
    ("2020-02-01", "2024-02-01", 1461, "Long Term"),    # multi-year, leap years
])
def test_term_classification_boundaries(client, buy, sell, buy_date, sell_date, days, expected):
    lot = buy(purchase_date=buy_date, shares=10, price=100.0)
    assert sell(lot, sale_date=sell_date, shares=10, price=110.0).status_code == 200
    s = lot_of(client)["sales"][0]
    assert s["days_held"] == days
    assert s["term"] == expected


def test_short_and_long_gains_are_bucketed_separately(client, buy, sell):
    short = buy(symbol="AAPL", purchase_date="2024-01-02", shares=10, price=100.0)
    sell(short, sale_date="2024-03-01", shares=10, price=110.0)      # +100 short
    long_ = buy(symbol="MSFT", purchase_date="2020-01-02", shares=10, price=100.0)
    sell(long_, sale_date="2024-03-01", shares=10, price=150.0)      # +500 long

    t = client.get("/api/portfolio").json()["totals"]
    assert t["short_term_gain"] == pytest.approx(100.0, abs=M)
    assert t["long_term_gain"] == pytest.approx(500.0, abs=M)
    assert t["realized_gain"] == pytest.approx(600.0, abs=M)


def test_one_lot_can_produce_both_short_and_long_sales(client, buy, sell):
    """Shares bought together, sold on either side of the one-year mark."""
    lot = buy(purchase_date="2023-01-02", shares=100, price=100.0)
    sell(lot, sale_date="2023-06-01", shares=40, price=110.0)   # short, +400
    sell(lot, sale_date="2024-06-01", shares=60, price=130.0)   # long,  +1800
    l = lot_of(client)
    assert {s["term"] for s in l["sales"]} == {"Short Term", "Long Term"}
    assert l["short_term_gain"] == pytest.approx(400.0, abs=M)
    assert l["long_term_gain"] == pytest.approx(1800.0, abs=M)
    assert l["realized_gain"] == pytest.approx(2200.0, abs=M)


def test_term_if_sold_today_tracks_holding_period(client, buy):
    buy(symbol="AAPL", purchase_date="2000-01-01")
    assert lot_of(client)["term_if_sold_today"] == "Long Term"


# -------------------------------------------------------------------- totals


def test_portfolio_totals_reconcile_with_lots(client, buy, sell):
    a = buy(symbol="AAPL", shares=100, price=100.0, fee=5.0)
    buy(symbol="KO", shares=50, price=60.0, fee=0.0)
    sell(a, shares=25, price=180.0, fee=1.0)

    d = client.get("/api/portfolio").json()
    lots, t = d["lots"], d["totals"]

    assert t["lots"] == 2
    assert t["open_lots"] == 2
    assert t["market_value"] == pytest.approx(sum(l["market_value"] for l in lots), abs=M)
    assert t["unrealized_gain"] == pytest.approx(sum(l["unrealized_gain"] for l in lots), abs=M)
    assert t["realized_gain"] == pytest.approx(sum(l["realized_gain"] for l in lots), abs=M)
    assert t["proceeds_total"] == pytest.approx(sum(l["proceeds_total"] for l in lots), abs=M)
    assert t["total_gain"] == pytest.approx(t["unrealized_gain"] + t["realized_gain"], abs=M)
    assert t["short_term_gain"] + t["long_term_gain"] == pytest.approx(t["realized_gain"], abs=M)
    assert t["fees_paid"] == pytest.approx(5.0 + 1.0, abs=M)


def reconciles(x, cost, gain):
    return x["market_value"] == pytest.approx(x[cost] + x[gain], abs=M)


def test_cost_plus_gain_equals_market_value(client, buy, sell):
    """The sum the owner checks by hand, with everything that used to break it:
    fees, a partial sale, a sold-out lot, and a stock with no price."""
    a = buy(symbol="AAPL", shares=100, price=100.0, fee=5.0)
    b = buy(symbol="MSFT", shares=10, price=250.0)
    buy(symbol="KO", shares=50, price=60.0)
    buy(symbol="DEAD", shares=10, price=5.0)
    sell(a, shares=25, price=180.0, fee=1.0)
    sell(b, shares=10, price=300.0)

    d = client.get("/api/portfolio").json()
    assert all(reconciles(l, "open_basis", "unrealized_gain")
               for l in d["lots"] if l["symbol"] != "DEAD")
    t = d["totals"]
    assert reconciles(t, "cost_open", "unrealized_gain")
    assert t["unpriced"] == ["DEAD"]


def test_total_gain_is_gains_minus_losses(client, buy):
    buy(symbol="AAPL", shares=10, price=98.0)    # close 198: up 1000
    buy(symbol="KO", shares=10, price=61.0)      # close 51: down 100
    t = client.get("/api/portfolio").json()["totals"]
    assert t["unrealized_gains"] == pytest.approx(1000.0, abs=M)
    assert t["unrealized_losses"] == pytest.approx(-100.0, abs=M)
    assert t["unrealized_gain"] == pytest.approx(900.0, abs=M)
    assert (t["lots_up"], t["lots_down"]) == (1, 1)


def test_selling_shares_reduces_shares_left_and_market_value(client, buy, sell):
    lot = buy(symbol="AAPL", shares=100, price=100.0)
    sell(lot, shares=5, price=150.0)
    l = lot_of(client)
    assert l["shares_remaining"] == 95
    assert l["market_value"] == pytest.approx(95 * 198.0, abs=M)


def test_flat_sales_list_matches_nested_sales(client, buy, sell):
    a = buy(symbol="AAPL", shares=10, price=100.0)
    b = buy(symbol="KO", shares=10, price=50.0)
    sell(a, shares=5, price=120.0)
    sell(b, shares=10, price=55.0)
    d = client.get("/api/portfolio").json()
    assert len(d["sales"]) == 2
    assert len(d["sales"]) == sum(len(l["sales"]) for l in d["lots"])


def test_account_label_formats_broker_and_last4(client, buy):
    buy(broker="Fidelity Joint Brokerage", acct_last4="4821")
    assert lot_of(client)["account_label"] == "Fidelity Joint Brokerage ...4821"


def test_account_label_handles_missing_pieces(client, app_mod):
    assert app_mod._account_label("Schwab", "") == "Schwab"
    assert app_mod._account_label("", "1234") == "...1234"
    assert app_mod._account_label("", "") == "—"
