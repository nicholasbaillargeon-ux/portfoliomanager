"""API contract: CRUD, validation, guard rails, exports, and static assets."""

import csv
import io
import re

import pytest

from conftest import lot_of


# ---------------------------------------------------------------- happy path


def test_empty_portfolio_is_valid(client):
    d = client.get("/api/portfolio").json()
    assert d["lots"] == [] and d["sales"] == []
    assert d["totals"]["lots"] == 0
    assert d["totals"]["market_value"] == 0
    assert d["as_of"]


def test_create_read_update_delete_lot(client, buy):
    lot = buy(symbol="AAPL", shares=10, price=100.0)

    r = client.put(f"/api/lots/{lot}", json={
        "symbol": "MSFT", "stock_name": "Microsoft", "broker": "Schwab IRA",
        "acct_last4": "9988", "purchase_date": "2024-02-02",
        "shares": 20, "price": 250.0, "fee": 1.0,
    })
    assert r.status_code == 200
    l = lot_of(client, "MSFT")
    assert (l["shares"], l["price"], l["broker"]) == (20, 250.0, "Schwab IRA")

    assert client.delete(f"/api/lots/{lot}").status_code == 200
    assert client.get("/api/portfolio").json()["lots"] == []


def test_delete_lot_cascades_to_its_sales(client, buy, sell):
    lot = buy(shares=10, price=100.0)
    sell(lot, shares=5, price=120.0)
    assert len(client.get("/api/portfolio").json()["sales"]) == 1
    client.delete(f"/api/lots/{lot}")
    d = client.get("/api/portfolio").json()
    assert d["lots"] == [] and d["sales"] == []


def test_delete_sale_restores_remaining_shares(client, buy, sell):
    lot = buy(shares=100, price=100.0)
    sale_id = sell(lot, shares=40, price=120.0).json()["id"]
    assert lot_of(client)["shares_remaining"] == pytest.approx(60)
    assert client.delete(f"/api/sales/{sale_id}").status_code == 200
    l = lot_of(client)
    assert l["shares_remaining"] == pytest.approx(100)
    assert l["realized_gain"] == 0
    assert l["is_closed"] is False


def test_symbol_is_normalised_to_uppercase(client, buy):
    buy(symbol="  aapl  ")
    assert lot_of(client)["symbol"] == "AAPL"


def test_stock_name_falls_back_to_symbol(client, buy):
    buy(symbol="AAPL", name="")
    assert lot_of(client)["stock_name"] == "AAPL"


def test_account_number_is_reduced_to_last_four_digits(client, buy):
    buy(acct_last4="X-999-4821")
    assert lot_of(client)["acct_last4"] == "4821"


# ------------------------------------------------------------- guard rails


def test_can_sell_more_than_bought_when_dividends_were_reinvested(client, buy, sell):
    lot = buy(shares=100, price=50.0, fee=10.0)
    assert sell(lot, shares=103.2, price=60.0, fee=0).status_code == 200
    l = lot_of(client)
    s = l["sales"][0]
    assert l["shares_remaining"] == 0 and l["is_closed"] is True
    assert l["extra_shares"] == s["extra_shares"] == pytest.approx(3.2)
    assert s["cost_basis"] == pytest.approx(5010)         # what was paid, no more
    assert s["gain"] == pytest.approx(103.2 * 60 - 5010)
    assert l["open_basis"] == 0 and l["market_value"] == 0


def test_extra_shares_fall_on_the_latest_sale_whatever_order_they_were_entered(client, buy, sell):
    lot = buy(shares=100, price=50.0, fee=0)
    sell(lot, sale_date="2025-06-01", shares=45, price=60.0)
    sell(lot, sale_date="2024-06-01", shares=60, price=60.0)
    by_date = {s["sale_date"]: s for s in lot_of(client)["sales"]}
    assert by_date["2024-06-01"]["cost_basis"] == pytest.approx(3000)
    assert by_date["2025-06-01"]["cost_basis"] == pytest.approx(2000)
    assert by_date["2025-06-01"]["extra_shares"] == pytest.approx(5)


def test_dividend_shares_can_be_sold_after_the_lot_is_sold_out(client, buy, sell):
    lot = buy(shares=100, price=50.0)
    sell(lot, sale_date="2024-06-01", shares=100, price=60.0, fee=0)
    assert sell(lot, sale_date="2024-06-03", shares=0.75, price=60.0, fee=0).status_code == 200
    s = next(s for s in lot_of(client)["sales"] if s["sale_date"] == "2024-06-03")
    assert s["cost_basis"] == 0 and s["gain"] == pytest.approx(45) and s["gain_pct"] is None


def test_selling_exactly_the_remaining_shares_is_allowed(client, buy, sell):
    lot = buy(shares=100, price=100.0)
    sell(lot, shares=60, price=120.0)
    assert sell(lot, shares=40, price=120.0).status_code == 200
    assert lot_of(client)["shares_remaining"] == 0


def test_sale_cannot_predate_purchase(client, buy, sell):
    lot = buy(purchase_date="2024-01-02")
    r = sell(lot, sale_date="2023-12-31", shares=1, price=1.0)
    assert r.status_code == 400
    assert "before the purchase date" in r.json()["detail"]


def test_sale_on_the_purchase_date_is_allowed(client, buy, sell):
    lot = buy(purchase_date="2024-01-02", shares=10, price=100.0)
    assert sell(lot, sale_date="2024-01-02", shares=10, price=101.0).status_code == 200


def test_editing_shares_below_what_is_sold_leaves_extra_shares(client, buy, sell):
    lot = buy(shares=100, price=100.0)
    sell(lot, shares=40, price=120.0)
    r = client.put(f"/api/lots/{lot}", json={
        "symbol": "AAPL", "purchase_date": "2024-01-02",
        "shares": 39, "price": 100.0, "fee": 0,
    })
    assert r.status_code == 200
    l = lot_of(client)
    assert l["shares_remaining"] == 0 and l["extra_shares"] == pytest.approx(1)


def test_editing_shares_down_to_exactly_sold_amount_is_allowed(client, buy, sell):
    lot = buy(shares=100, price=100.0)
    sell(lot, shares=40, price=120.0)
    r = client.put(f"/api/lots/{lot}", json={
        "symbol": "AAPL", "purchase_date": "2024-01-02",
        "shares": 40, "price": 100.0, "fee": 0,
    })
    assert r.status_code == 200
    assert lot_of(client)["shares_remaining"] == 0


@pytest.mark.parametrize("payload,field", [
    ({"symbol": "AAPL", "purchase_date": "2024-01-02", "shares": 0,    "price": 10}, "shares"),
    ({"symbol": "AAPL", "purchase_date": "2024-01-02", "shares": -5,   "price": 10}, "shares"),
    ({"symbol": "AAPL", "purchase_date": "2024-01-02", "shares": 5, "price": -10},   "price"),
    ({"symbol": "AAPL", "purchase_date": "2024-01-02", "shares": 5, "price": 10, "fee": -1}, "fee"),
    ({"symbol": "AAPL", "purchase_date": "01/02/2024", "shares": 5, "price": 10}, "purchase_date"),
    ({"symbol": "AAPL", "purchase_date": "not-a-date", "shares": 5, "price": 10}, "purchase_date"),
    ({"symbol": "",     "purchase_date": "2024-01-02", "shares": 5, "price": 10}, "symbol"),
])
def test_invalid_lot_payloads_are_rejected(client, payload, field):
    r = client.post("/api/lots", json=payload)
    assert r.status_code == 422
    assert any(field in d["loc"] for d in r.json()["detail"])


@pytest.mark.parametrize("payload", [
    {"sale_date": "2024-06-01", "shares_sold": 0,  "sale_price": 10},
    {"sale_date": "2024-06-01", "shares_sold": -1, "sale_price": 10},
    {"sale_date": "2024-06-01", "shares_sold": 1,  "sale_price": -10},
    {"sale_date": "06/01/2024", "shares_sold": 1,  "sale_price": 10},
])
def test_invalid_sale_payloads_are_rejected(client, buy, payload):
    lot = buy()
    assert client.post(f"/api/lots/{lot}/sales", json=payload).status_code == 422


def test_missing_records_return_404(client):
    assert client.delete("/api/lots/999").status_code == 404
    assert client.delete("/api/sales/999").status_code == 404
    assert client.post("/api/lots/999/sales", json={
        "sale_date": "2024-06-01", "shares_sold": 1, "sale_price": 10}).status_code == 404
    assert client.put("/api/lots/999", json={
        "symbol": "AAPL", "purchase_date": "2024-01-02",
        "shares": 1, "price": 1, "fee": 0}).status_code == 404


def test_zero_price_purchase_is_allowed(client, buy):
    """Gifted or inherited shares can legitimately have a $0 entry price."""
    buy(shares=10, price=0.0)
    assert lot_of(client)["total_cost"] == 0


# ------------------------------------------------------------------ exports


def _rows(text):
    return list(csv.DictReader(io.StringIO(text)))


def test_holdings_csv_has_every_requested_column(client, buy, sell):
    lot = buy(symbol="AAPL", shares=100, price=100.0, fee=5.0)
    sell(lot, shares=40, price=150.0)
    r = client.get("/api/export?what=holdings")
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    assert r.headers["content-type"].startswith("text/csv")

    rows = _rows(r.text)
    assert len(rows) == 1
    row = rows[0]
    for gone in ["Transaction Cost", "Real-Time Price"]:
        assert gone not in row
    for col in ["Stock Name", "Symbol", "Broker Account", "Purchase Date",
                "Shares Purchased", "Purchase Price", "Current Price",
                "Daily Gain/Loss", "Overall Gain/Loss %", "Overall Gain/Loss", "Shares Sold",
                "Shares Remaining", "Total Sale Proceeds", "Realized Gain/Loss",
                "Short Term Gain/Loss", "Long Term Gain/Loss"]:
        assert col in row, f"missing column {col}"
    assert row["Symbol"] == "AAPL"
    assert float(row["Shares Remaining"]) == 60


def test_sales_csv_has_broker_and_term(client, buy, sell):
    lot = buy(purchase_date="2020-01-02", shares=10, price=100.0)
    sell(lot, sale_date="2024-01-02", shares=10, price=150.0)
    rows = _rows(client.get("/api/export?what=sales").text)
    assert len(rows) == 1
    assert rows[0]["Broker Account"] == "Fidelity Joint Brokerage ...4821"
    assert rows[0]["Short/Long Term"] == "Long Term"
    assert float(rows[0]["Total Sale Proceeds"]) == 1500.0


def test_csv_export_on_empty_portfolio_returns_headers_only(client):
    text = client.get("/api/export?what=holdings").text
    assert len(_rows(text)) == 0
    assert "Symbol" in text.splitlines()[0]


# ------------------------------------------------------------------ markets


def test_markets_report_level_and_change(client):
    m = {x["name"]: x for x in client.get("/api/markets").json()["markets"]}
    assert list(m) == ["DJIA", "S&P 500", "NASDAQ"]
    assert m["DJIA"]["value"] == 47916.42
    assert m["DJIA"]["change"] == pytest.approx(202.91)
    assert m["DJIA"]["change_pct"] == pytest.approx(202.91 / 47713.51 * 100)
    assert m["S&P 500"]["change"] < 0
    # The stub has no NASDAQ: it is still listed, with nothing made up.
    assert (m["NASDAQ"]["value"], m["NASDAQ"]["change"]) == (None, None)


def test_markets_survive_a_price_feed_outage(client, app_mod, monkeypatch):
    def down(*a, **k):
        raise RuntimeError("no network")
    monkeypatch.setattr(app_mod, "get_quotes", down)
    r = client.get("/api/markets")
    assert r.status_code == 200
    assert [x["value"] for x in r.json()["markets"]] == [None] * 3


# ------------------------------------------------------------ static assets


@pytest.mark.parametrize("path", ["/", "/static/index.html", "/static/app.js", "/static/styles.css"])
def test_static_assets_are_served(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert len(r.content) > 0


def test_index_page_wires_up_the_javascript(client):
    body = client.get("/").text
    assert re.search(r'src="static/app\.js\?v=[0-9a-f]+"', body)
    assert re.search(r'href="static/styles\.css\?v=[0-9a-f]+"', body)
    assert "Stock Portfolio Manager" in body


def test_assets_are_versioned_so_a_cdn_cannot_serve_a_stale_pair(client):
    """Cloudflare caches .css/.js for four hours and ignores the origin's
    Cache-Control, while leaving HTML uncached — so a deploy otherwise serves
    new markup against the previous build's styles. Each build stamps its own
    asset URLs, which the edge has never seen and therefore cannot have stale."""
    body = client.get("/").text
    versions = set(re.findall(r'static/[a-z.]+\?v=([0-9a-f]+)', body))
    assert len(versions) == 1, f"every asset should carry one build stamp, got {versions}"
    # Content-addressed, so an unchanged rebuild keeps its warm cache.
    assert client.get("/").text == body
    # Stamping must not have rooted the URLs; the sub-path mount depends on
    # them staying relative. (test_front_end_urls_are_relative_... owns that
    # check in full — a naive "/static/" search here only matched the comment
    # in index.html that explains the rule.)
    assert 'src="/static/' not in body and 'href="/static/' not in body


def test_front_end_urls_are_relative_so_the_app_survives_a_sub_path(client):
    """The showcase serves this app at /portfolio-manager/app/ with the prefix
    stripped by nginx. A rooted "/static/..." or "/api/..." would escape that
    prefix and 404 against the showcase root, so the page must not contain one.
    This is the whole reason the URLs look relative — see index.html."""
    body = client.get("/").text
    rooted = re.findall(r'(?:src|href)="(/(?:static|api)/[^"]*)"', body)
    assert rooted == [], f"rooted asset/API URLs would break the sub-path mount: {rooted}"

    js = client.get("/static/app.js").text
    # Every request goes through url(), which strips the leading slash; a raw
    # fetch("/api/...") or a.href = "/api/..." would bypass it.
    assert 'fetch(url(path)' in js, "api() must route its path through url()"
    bypass = re.findall(r'fetch\("/[^"]*"|\.href = "/api[^"]*"', js)
    assert bypass == [], f"request paths bypassing url(): {bypass}"


# ------------------------------------------------------------ editing a sale


def _sale_body(**kw):
    body = {"sale_date": "2026-03-02", "shares_sold": 10, "sale_price": 120.0, "sale_fee": 0.0}
    body.update(kw)
    return body


def test_update_sale_recosts_it_and_returns_shares(client, buy, sell):
    lot = buy(shares=100, price=100.0, purchase_date="2025-01-02")
    sid = sell(lot, sale_date="2026-02-01", shares=40, price=90.0).json()["id"]

    r = client.put(f"/api/sales/{sid}", json=_sale_body(
        sale_date="2026-03-02", shares_sold=25, sale_price=130.0, sale_fee=5.0, notes=" fixed "))
    assert r.status_code == 200, r.text

    l = lot_of(client)
    assert l["shares_sold"] == 25 and l["shares_remaining"] == 75
    s = client.get("/api/portfolio").json()["sales"][0]
    assert (s["sale_date"], s["shares_sold"], s["sale_price"], s["sale_fee"], s["notes"]) == \
        ("2026-03-02", 25, 130.0, 5.0, "fixed")
    assert s["proceeds"] == pytest.approx(25 * 130 - 5)
    assert s["cost_basis"] == pytest.approx(2500)
    assert s["gain"] == pytest.approx(745)
    assert s["term"] == "Long Term"          # 2025-01-02 -> 2026-03-02 is over a year


def test_update_sale_can_grow_past_the_shares_bought(client, buy, sell):
    lot = buy(shares=100, price=100.0)
    a = sell(lot, shares=60).json()["id"]
    sell(lot, shares=30)
    assert client.put(f"/api/sales/{a}", json=_sale_body(shares_sold=70)).status_code == 200
    r = client.put(f"/api/sales/{a}", json=_sale_body(shares_sold=71))
    assert r.status_code == 200
    l = lot_of(client)
    assert l["shares_remaining"] == 0 and l["extra_shares"] == pytest.approx(1)
    assert sum(s["cost_basis"] for s in l["sales"]) == pytest.approx(l["total_cost"])


def test_update_sale_rejects_a_date_before_the_purchase(client, buy, sell):
    lot = buy(purchase_date="2025-05-01")
    sid = sell(lot, sale_date="2025-06-01").json()["id"]
    r = client.put(f"/api/sales/{sid}", json=_sale_body(sale_date="2025-04-30"))
    assert r.status_code == 400
    assert client.get("/api/portfolio").json()["sales"][0]["sale_date"] == "2025-06-01"


def test_update_missing_sale_is_404(client):
    assert client.put("/api/sales/999", json=_sale_body()).status_code == 404


def test_update_sale_validates_its_fields(client, buy, sell):
    lot = buy()
    sid = sell(lot).json()["id"]
    assert client.put(f"/api/sales/{sid}", json=_sale_body(shares_sold=0)).status_code == 422
    assert client.put(f"/api/sales/{sid}", json=_sale_body(sale_price=-1)).status_code == 422
    assert client.put(f"/api/sales/{sid}", json=_sale_body(sale_date="not-a-date")).status_code in (400, 422)


def test_reinvested_dividends_are_the_cost_of_the_extra_shares(client, buy, sell):
    lot = buy(shares=100, price=50.0)
    sid = client.post(f"/api/lots/{lot}/sales", json=_sale_body(
        shares_sold=103.2, sale_price=60.0, dividend_cost=170.0)).json()["id"]
    s = lot_of(client)["sales"][0]
    assert s["cost_basis"] == pytest.approx(5170) and s["gain"] == pytest.approx(6192 - 5170)
    client.put(f"/api/sales/{sid}", json=_sale_body(shares_sold=103.2, sale_price=60.0, dividend_cost=180.0))
    assert lot_of(client)["sales"][0]["cost_basis"] == pytest.approx(5180)
    assert client.put(f"/api/sales/{sid}", json=_sale_body(dividend_cost=-1)).status_code == 422


def test_the_dividend_amount_is_ignored_without_extra_shares(client, buy):
    lot = buy(shares=100, price=50.0)
    client.post(f"/api/lots/{lot}/sales", json=_sale_body(shares_sold=40, dividend_cost=170.0))
    assert lot_of(client)["sales"][0]["cost_basis"] == pytest.approx(2000)


def test_a_database_from_before_the_dividend_box_is_upgraded(app_mod, tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    c = sqlite3.connect(path)
    c.executescript(app_mod.SCHEMA.replace("    dividend_cost REAL  NOT NULL DEFAULT 0,\n", ""))
    c.execute("INSERT INTO lots (id, stock_name, symbol, purchase_date, shares, price) VALUES (1,'KO','KO','2024-01-02',10,50)")
    c.execute("INSERT INTO sales (lot_id, sale_date, shares_sold, sale_price) VALUES (1,'2025-01-02',4,60)")
    c.commit(); c.close()
    app_mod.upgrade_db(path); app_mod.upgrade_db(path)
    c = sqlite3.connect(path)
    assert c.execute("SELECT shares_sold, sale_price, dividend_cost FROM sales").fetchall() == [(4, 60, 0)]
