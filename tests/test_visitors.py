"""The public copy: every browser has its own portfolio and nobody sees another's."""

import importlib
import json
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from conftest import ROOT

LOT = {"symbol": "KO", "purchase_date": "2024-01-02", "shares": 7, "price": 50}


@pytest.fixture()
def public(monkeypatch, tmp_path):
    monkeypatch.setenv("GRANDPA_VISITORS", str(tmp_path))
    import visitors
    import app
    importlib.reload(visitors)
    importlib.reload(app)
    monkeypatch.setattr(app, "get_quotes", lambda syms, force=False: {
        s: {"symbol": s, "day_close": 10.0, "prev_close": 9.0, "price_date": "2026-12-16"} for s in syms})
    monkeypatch.setattr(app, "_daily_closes", lambda syms, start: {
        s: {"2026-12-15": 10.0, "2026-12-16": 10.0} for s in syms})
    yield app
    monkeypatch.undo()
    importlib.reload(visitors)


def browser(app, visit=True):
    c = TestClient(app.app)
    if visit:
        c.get("/")
    return c


def symbols(c):
    return sorted(l["symbol"] for l in c.get("/api/portfolio").json()["lots"])


def homes(app):
    return [e for e in os.scandir(app.visitors.ROOT) if e.is_dir()]


def test_a_new_visitor_sees_the_sample_and_leaves_nothing_behind(public):
    d = browser(public).get("/api/portfolio").json()
    assert len(d["lots"]) == 9 and len(d["sales"]) == 3
    assert all("[sample]" in l["notes"] for l in d["lots"])
    assert d["private"] and d["sample"]
    assert homes(public) == []


def test_one_visitors_changes_never_reach_another(public):
    a, b = browser(public), browser(public)
    a.post("/api/clear")
    a.post("/api/lots", json=LOT)
    assert symbols(a) == ["KO"]
    assert a.get("/api/portfolio").json()["sample"] is False
    assert len(symbols(b)) == 9
    assert len(symbols(browser(public))) == 9
    assert len(symbols(browser(public, visit=False))) == 9

    # Undo copies, downloads and the chart are theirs alone too.
    assert len(a.get("/api/snapshots").json()["snapshots"]) == 1
    name = a.get("/api/snapshots").json()["snapshots"][0]["name"]
    b.post("/api/lots", json=LOT)
    assert b.get("/api/snapshots").json()["snapshots"] == []
    assert b.post(f"/api/snapshots/{name}/restore").status_code == 404
    assert b.get("/api/backup").json()["counts"]["lots"] == 10
    assert "AAPL" not in a.get("/api/export?what=holdings").text


def test_charts_are_not_shared_between_portfolios_of_the_same_size(public):
    a, b = browser(public), browser(public)
    for c, shares in ((a, 7), (b, 900)):
        c.post("/api/clear")
        c.post("/api/lots", json={**LOT, "shares": shares})
    assert a.get("/api/history").json()["points"][-1]["holdings"] == 70
    assert b.get("/api/history").json()["points"][-1]["holdings"] == 9000


def test_saving_without_a_cookie_is_refused_and_changes_nothing(public):
    c = browser(public, visit=False)
    for call in (lambda: c.post("/api/lots", json=LOT), lambda: c.post("/api/clear"),
                 lambda: c.post("/api/link")):
        r = call()
        assert r.status_code == 400 and "cookie" in r.json()["detail"]
    assert len(symbols(c)) == 9


def test_a_private_link_opens_the_same_portfolio_elsewhere(public):
    a, phone = browser(public), browser(public)
    a.post("/api/clear")
    a.post("/api/lots", json=LOT)
    key = a.post("/api/link").json()["key"]
    assert phone.post("/open", json={"key": key}).status_code == 200
    assert symbols(phone) == ["KO"]
    # The key is not readable from the folder names.
    assert all(key not in e.name for e in homes(public))


@pytest.mark.parametrize("key", ["0" * 32, "", "../../etc", "sample.db"])
def test_a_made_up_link_opens_nothing(public, key):
    c = browser(public)
    assert c.post("/open", json={"key": key}).status_code == 404
    assert len(symbols(c)) == 9


def test_a_returning_visitor_keeps_the_same_key(public):
    c = browser(public)
    before = c.cookies[public.visitors.COOKIE]
    r = c.get("/")
    assert c.cookies[public.visitors.COOKIE] == before
    assert "httponly" in r.headers["set-cookie"].lower()
    assert "path=" not in r.headers["set-cookie"].lower()
    secure = c.get("/", headers={"cf-visitor": '{"scheme":"https"}'}).headers["set-cookie"]
    assert "secure" in secure.lower()


def test_idle_portfolios_make_room_but_a_kept_one_never_does(public, monkeypatch):
    monkeypatch.setattr(public.visitors, "MAX_VISITORS", 2)
    kept, idle = browser(public), browser(public)
    for c in (kept, idle):
        c.post("/api/lots", json=LOT)
    assert browser(public).post("/api/lots", json=LOT).status_code == 400
    v = public.visitors
    open(os.path.join(v.folder(kept.cookies[v.COOKIE]), "keep"), "w").close()
    for e in homes(public):
        os.utime(e.path, (0, 0))
    assert browser(public).post("/api/lots", json=LOT).status_code == 200
    assert len(symbols(kept)) == 10
    assert len(symbols(idle)) == 9          # back to the sample


def test_the_command_line_makes_a_lasting_portfolio(tmp_path):
    data = {"format": "grandpa-portfolio", "version": 1, "lots": [LOT]}
    env = {**os.environ, "GRANDPA_VISITORS": str(tmp_path)}
    out = subprocess.run([sys.executable, "visitors.py", "create", "-"], cwd=ROOT, env=env,
                         input=json.dumps(data), capture_output=True, text=True, check=True).stdout.strip()
    import visitors
    home = tmp_path / os.path.basename(visitors.folder(out))
    assert (home / "keep").exists() and (home / "portfolio.db").exists()


def test_the_owners_copy_has_no_visitors(client):
    assert "set-cookie" not in client.get("/").headers
    d = client.get("/api/portfolio").json()
    assert d["private"] is False and d["sample"] is False
    assert client.post("/api/link").status_code == 404
    assert client.post("/open", json={"key": "0" * 32}).status_code == 404


def test_a_saved_portfolio_from_an_older_version_still_works_after_an_update(public):
    import sqlite3
    a = browser(public)
    a.post("/api/lots", json=LOT)
    path = public.visitors.all_saved()[0]
    c = sqlite3.connect(path)
    c.execute("ALTER TABLE sales DROP COLUMN dividend_cost")
    c.commit(); c.close()
    importlib.reload(public)            # the container starting on the new version
    lots = a.get("/api/portfolio").json()["lots"]
    lot = next(l for l in lots if l["symbol"] == "KO" and l["shares"] == 7)
    r = a.post(f"/api/lots/{lot['id']}/sales", json={
        "sale_date": "2025-01-02", "shares_sold": 7.5, "sale_price": 60, "dividend_cost": 20})
    assert r.status_code == 200
