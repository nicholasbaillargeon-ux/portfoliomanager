"""Editing: any field of a purchase or a sale can be changed by itself."""

import pytest

LOT = {"symbol": "AAPL", "stock_name": "Apple Inc.", "broker": "Schwab", "acct_last4": "1234",
       "purchase_date": "2025-03-03", "shares": 10.0, "price": 100.0, "fee": 1.0, "notes": "a"}
SALE = {"sale_date": "2025-06-02", "shares_sold": 12.0, "sale_price": 150.0, "sale_fee": 0.0,
        "dividend_cost": 20.0, "notes": "b"}


@pytest.fixture()
def ids(client):
    lot = client.post("/api/lots", json=LOT).json()["id"]
    return lot, client.post(f"/api/lots/{lot}/sales", json=SALE).json()["id"]


def saved(client):
    lot = client.get("/api/portfolio").json()["lots"][0]
    return {k: lot[k] for k in LOT}, {k: lot["sales"][0][k] for k in SALE}


@pytest.mark.parametrize("field,value", [
    ("symbol", "MSFT"), ("stock_name", "Apple"), ("broker", ""), ("acct_last4", "9988"),
    ("purchase_date", "2025-03-04"), ("shares", 3.0), ("price", 0.0), ("fee", 9.95), ("notes", "")])
def test_one_purchase_field(client, ids, field, value):
    assert client.put(f"/api/lots/{ids[0]}", json={field: value}).status_code == 200
    assert saved(client) == ({**LOT, field: value}, SALE)


@pytest.mark.parametrize("field,value", [
    ("sale_date", "2025-06-03"), ("shares_sold", 4.0), ("sale_price", 151.0),
    ("sale_fee", 9.95), ("dividend_cost", 0.0), ("notes", "")])
def test_one_sale_field(client, ids, field, value):
    assert client.put(f"/api/sales/{ids[1]}", json={field: value}).status_code == 200
    assert saved(client) == (LOT, {**SALE, field: value})


def test_nothing_sent_or_null_changes_nothing(client, ids):
    for path in (f"/api/lots/{ids[0]}", f"/api/sales/{ids[1]}"):
        assert client.put(path, json={}).status_code == 200
    assert client.put(f"/api/sales/{ids[1]}", json={"sale_date": None, "shares_sold": None}).status_code == 200
    assert client.put(f"/api/lots/{ids[0]}", json={"purchase_date": None, "symbol": None}).status_code == 200
    assert saved(client) == (LOT, SALE)


@pytest.mark.parametrize("kind,body", [
    (0, {"shares": 0}), (0, {"price": -1}), (0, {"fee": -1}), (0, {"symbol": ""}), (0, {"purchase_date": "soon"}),
    (1, {"shares_sold": 0}), (1, {"sale_price": -1}), (1, {"sale_fee": -1}), (1, {"sale_date": "soon"})])
def test_a_bad_value_is_still_refused(client, ids, kind, body):
    path = ("/api/lots/", "/api/sales/")[kind]
    assert client.put(f"{path}{ids[kind]}", json=body).status_code == 422
    assert saved(client) == (LOT, SALE)


def test_a_sale_left_before_its_purchase_is_not_locked(client, ids):
    client.put(f"/api/lots/{ids[0]}", json={"purchase_date": "2025-07-01"})
    sale = f"/api/sales/{ids[1]}"
    assert client.put(sale, json={"sale_fee": 5}).status_code == 200
    assert client.put(sale, json={"sale_date": "2025-06-10"}).status_code == 400
    assert client.put(sale, json={"sale_date": "2025-07-02"}).status_code == 200


def test_purchase_corrected_from_the_sale_window(client, ids):
    buy = {"shares": 12.5, "price": 90.0, "fee": 0.0, "purchase_date": "2025-03-05"}
    assert client.put(f"/api/sales/{ids[1]}", json={"sale_fee": 2.0, "purchase": buy}).status_code == 200
    assert saved(client) == ({**LOT, **buy}, {**SALE, "sale_fee": 2.0})


def test_new_sale_can_correct_its_purchase(client, ids):
    body = {"sale_date": "2025-02-03", "shares_sold": 1, "sale_price": 9}
    sales = f"/api/lots/{ids[0]}/sales"
    assert client.post(sales, json=body).status_code == 400
    assert client.post(sales, json={**body, "purchase": {"purchase_date": "2025-02-01"}}).status_code == 200
    assert saved(client)[0] == {**LOT, "purchase_date": "2025-02-01"}


def test_sale_and_purchase_are_saved_together_or_not_at_all(client, ids):
    late = {"sale_fee": 2.0, "purchase": {"price": 1.0, "purchase_date": "2025-07-01"}}
    assert client.put(f"/api/sales/{ids[1]}", json=late).status_code == 400
    assert client.put(f"/api/sales/{ids[1]}", json={"purchase": {"shares": 0}}).status_code == 422
    assert client.post(f"/api/lots/{ids[0]}/sales", json={
        "sale_date": "2025-06-02", "shares_sold": 1, "sale_price": 1, "purchase": late["purchase"]}).status_code == 400
    assert saved(client) == (LOT, SALE)
