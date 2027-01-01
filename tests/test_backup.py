"""Save / load / clear the whole portfolio, and the snapshots that make it safe."""

import json
import os

import pytest


@pytest.fixture()
def backups(app_mod, tmp_path, monkeypatch):
    """Point server-side snapshots at a temp directory."""
    monkeypatch.setattr(app_mod, "BACKUP_DIR", str(tmp_path / "backups"))
    return tmp_path / "backups"


def seeded(buy, sell):
    lot = buy(symbol="AAPL", purchase_date="2023-03-15", shares=100, price=150.25, fee=4.95,
              broker="Fidelity Joint Brokerage", acct_last4="4821", name="Apple Inc.")
    sell(lot, sale_date="2024-06-01", shares=40, price=230.0, fee=4.95)
    return lot


# -------------------------------------------------------------------- save


def test_backup_downloads_as_a_file(client, buy, sell):
    seeded(buy, sell)
    buy(symbol="KO", purchase_date="2021-03-15", shares=200, price=43.68, fee=0)
    r = client.get("/api/backup")
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    assert ".json" in r.headers["content-disposition"]

    d = r.json()
    assert d["format"] == "grandpa-portfolio"
    assert d["version"] == 1
    assert d["counts"] == {"lots": 2, "sales": 1}
    assert d["exported_at"]
    assert len(d["lots"]) == 2


def test_backup_captures_every_field(client, buy, sell):
    seeded(buy, sell)
    lot = client.get("/api/backup").json()["lots"][0]
    assert lot["stock_name"] == "Apple Inc."
    assert lot["symbol"] == "AAPL"
    assert lot["broker"] == "Fidelity Joint Brokerage"
    assert lot["acct_last4"] == "4821"
    assert lot["purchase_date"] == "2023-03-15"
    assert lot["shares"] == 100
    assert lot["price"] == 150.25
    assert lot["fee"] == 4.95
    s = lot["sales"][0]
    assert (s["sale_date"], s["shares_sold"], s["sale_price"], s["sale_fee"]) == \
           ("2024-06-01", 40, 230.0, 4.95)


def test_backup_of_an_empty_portfolio_is_valid(client):
    d = client.get("/api/backup").json()
    assert d["lots"] == []
    assert d["counts"] == {"lots": 0, "sales": 0}


# ------------------------------------------------------------ round trip


def test_save_clear_restore_returns_identical_data(client, buy, sell, backups):
    seeded(buy, sell)
    buy(symbol="KO", purchase_date="2021-03-15", shares=200, price=43.68, fee=0)
    before = client.get("/api/backup").json()

    assert client.post("/api/clear").json()["deleted"] == {"lots": 2, "sales": 1}
    assert client.get("/api/portfolio").json()["lots"] == []

    assert client.post("/api/restore", json={"data": before, "mode": "replace"}).status_code == 200
    after = client.get("/api/backup").json()

    strip = lambda d: [                                    # ids and timestamps are re-issued
        {k: v for k, v in l.items() if k != "purchased_recorded_at"}
        | {"sales": [{k: v for k, v in s.items() if k != "recorded_at"} for s in l["sales"]]}
        for l in d["lots"]]
    assert strip(after) == strip(before)


def test_restored_portfolio_computes_the_same_totals(client, buy, sell, backups):
    seeded(buy, sell)
    before = client.get("/api/portfolio").json()["totals"]
    backup = client.get("/api/backup").json()
    client.post("/api/clear")
    client.post("/api/restore", json={"data": backup, "mode": "replace"})
    after = client.get("/api/portfolio").json()["totals"]
    for k in ("realized_gain", "short_term_gain", "long_term_gain", "proceeds_total",
              "cost_open", "fees_paid"):
        assert after[k] == pytest.approx(before[k], abs=0.005), k


def test_merge_mode_adds_without_deleting(client, buy, sell, backups):
    seeded(buy, sell)
    backup = client.get("/api/backup").json()
    client.post("/api/restore", json={"data": backup, "mode": "merge"})
    d = client.get("/api/portfolio").json()
    assert len(d["lots"]) == 2
    assert len(d["sales"]) == 2


def test_replace_mode_is_the_default(client, buy, sell, backups):
    seeded(buy, sell)
    backup = client.get("/api/backup").json()
    client.post("/api/restore", json={"data": backup})
    assert len(client.get("/api/portfolio").json()["lots"]) == 1


# ------------------------------------------------------------------ clear


def test_clear_removes_everything(client, buy, sell, backups):
    seeded(buy, sell)
    buy(symbol="KO", purchase_date="2021-03-15", shares=200, price=43.68, fee=0)
    r = client.post("/api/clear").json()
    assert r["deleted"] == {"lots": 2, "sales": 1}
    d = client.get("/api/portfolio").json()
    assert d["lots"] == [] and d["sales"] == []
    assert d["totals"]["market_value"] == 0


def test_clear_on_an_empty_portfolio_is_harmless(client, backups):
    r = client.post("/api/clear").json()
    assert r["deleted"] == {"lots": 0, "sales": 0}
    assert r["snapshot"] is None      # nothing worth snapshotting


def test_clear_takes_a_snapshot_first(client, buy, sell, backups):
    seeded(buy, sell)
    snap = client.post("/api/clear").json()["snapshot"]
    assert snap and snap.endswith(".json")
    assert (backups / snap).exists()
    saved = json.loads((backups / snap).read_text())
    assert saved["counts"] == {"lots": 1, "sales": 1}


def test_clear_invalidates_the_chart_history(client, buy, sell, backups, app_mod, monkeypatch):
    monkeypatch.setattr(app_mod, "_daily_closes",
                        lambda symbols, start: {s: {"2024-06-03": 100.0} for s in symbols})
    seeded(buy, sell)
    assert client.get("/api/history?range=max").json()["points"]
    client.post("/api/clear")
    assert client.get("/api/history?range=max").json()["points"] == []


# -------------------------------------------------------- undo / snapshots


def test_undo_after_clear_restores_everything(client, buy, sell, backups):
    seeded(buy, sell)
    before = client.get("/api/portfolio").json()
    snap = client.post("/api/clear").json()["snapshot"]

    r = client.post(f"/api/snapshots/{snap}/restore")
    assert r.status_code == 200
    assert r.json()["restored"] == {"lots": 1, "sales": 1}

    after = client.get("/api/portfolio").json()
    assert len(after["lots"]) == len(before["lots"])
    assert after["lots"][0]["symbol"] == before["lots"][0]["symbol"]
    assert after["totals"]["realized_gain"] == pytest.approx(before["totals"]["realized_gain"])


def test_restore_snapshots_are_listed_newest_first(client, buy, sell, backups):
    seeded(buy, sell)
    client.post("/api/clear")
    seeded(buy, sell)
    client.post("/api/clear")
    snaps = client.get("/api/snapshots").json()["snapshots"]
    assert len(snaps) >= 2
    assert all(s["name"].endswith(".json") for s in snaps)
    assert snaps == sorted(snaps, key=lambda s: s["name"], reverse=True)


def test_restore_also_snapshots_what_it_replaces(client, buy, sell, backups):
    seeded(buy, sell)
    backup = client.get("/api/backup").json()
    r = client.post("/api/restore", json={"data": backup, "mode": "replace"}).json()
    assert r["snapshot"] and (backups / r["snapshot"]).exists()
    assert r["previous"] == {"lots": 1, "sales": 1}


def test_old_snapshots_are_pruned(client, buy, backups, app_mod, monkeypatch):
    monkeypatch.setattr(app_mod, "KEEP_SNAPSHOTS", 3)
    buy(symbol="AAPL")
    for _ in range(6):
        app_mod.write_snapshot("test")
    kept = [f for f in os.listdir(backups) if f.endswith(".json")]
    assert len(kept) <= 3


def test_snapshot_names_cannot_escape_the_backup_directory(client, backups):
    for bad in ("nope.json", "....json", "secrets.txt"):
        assert client.post(f"/api/snapshots/{bad}/restore").status_code == 404


def test_snapshot_listing_is_empty_before_anything_is_saved(client, backups):
    assert client.get("/api/snapshots").json()["snapshots"] == []


# ------------------------------------------------------- bad input safety


@pytest.mark.parametrize("payload,fragment", [
    ({"hello": "world"}, "does not look like"),
    ({"format": "grandpa-portfolio", "version": 1}, "no 'lots' list"),
    ({"format": "grandpa-portfolio", "version": 99, "lots": []}, "newer version"),
    ({"format": "grandpa-portfolio", "version": 1, "lots": ["nope"]}, "not a stock record"),
])
def test_malformed_backups_are_rejected_with_a_readable_message(client, backups, payload, fragment):
    r = client.post("/api/restore", json={"data": payload})
    assert r.status_code == 400
    assert fragment in r.json()["detail"]


@pytest.mark.parametrize("lot,fragment", [
    ({"symbol": "AAPL", "purchase_date": "07/04/2024", "shares": 1, "price": 1}, "purchase_date"),
    ({"symbol": "AAPL", "purchase_date": "2024-01-02", "shares": -1, "price": 1}, "shares"),
    ({"symbol": "AAPL", "purchase_date": "2024-01-02", "shares": 10, "price": 100,
      "sales": [{"sale_date": "2020-01-01", "shares_sold": 1, "sale_price": 110}]},
     "dated before its purchase"),
])
def test_invalid_entries_are_rejected(client, backups, lot, fragment):
    r = client.post("/api/restore", json={
        "data": {"format": "grandpa-portfolio", "version": 1, "lots": [lot]}})
    assert r.status_code == 400
    assert fragment in r.json()["detail"]


def test_a_bad_backup_leaves_the_existing_portfolio_untouched(client, buy, sell, backups):
    """Validate everything before writing anything — no half-loaded portfolios."""
    seeded(buy, sell)
    before = client.get("/api/backup").json()

    bad = {"format": "grandpa-portfolio", "version": 1, "lots": [
        {"symbol": "KO", "purchase_date": "2021-03-15", "shares": 10, "price": 40},
        {"symbol": "BAD", "purchase_date": "nonsense", "shares": 1, "price": 1},
    ]}
    assert client.post("/api/restore", json={"data": bad, "mode": "replace"}).status_code == 400

    after = client.get("/api/backup").json()
    assert after["counts"] == before["counts"]
    assert after["lots"][0]["symbol"] == "AAPL"


def test_restored_lots_are_validated_like_typed_ones(client, backups):
    """Symbols are upper-cased and account numbers reduced on the way in."""
    client.post("/api/restore", json={"data": {
        "format": "grandpa-portfolio", "version": 1, "lots": [
            {"symbol": " ko ", "purchase_date": "2021-03-15", "shares": 5,
             "price": 40, "acct_last4": "X-999-4821", "stock_name": ""}]}})
    l = client.get("/api/portfolio").json()["lots"][0]
    assert l["symbol"] == "KO"
    assert l["acct_last4"] == "4821"
    assert l["stock_name"] == "KO"


def test_a_backup_with_dividend_shares_sold_loads_again(client, buy, sell, backups):
    lot = buy(symbol="KO", purchase_date="2021-03-15", shares=100, price=50, fee=0)
    client.post(f"/api/lots/{lot}/sales", json={"sale_date": "2024-06-01", "shares_sold": 103.2,
                                                "sale_price": 60, "dividend_cost": 170})
    data = client.get("/api/backup").json()
    assert client.post("/api/restore", json={"data": data}).status_code == 200
    l = client.get("/api/portfolio").json()["lots"][0]
    assert l["shares_sold"] == pytest.approx(103.2) and l["extra_shares"] == pytest.approx(3.2)
    assert l["sales"][0]["dividend_cost"] == 170
