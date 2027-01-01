"""
Grandpa's Stock Portfolio Manager
=================================

A small, self-contained web app for tracking stock purchases and sales.

Backend  : FastAPI + SQLite (single file database, no server to install)
Prices   : Yahoo Finance via the `yfinance` package (daily closes)
Frontend : static/index.html (plain HTML/CSS/JS, nothing to build)

Run it with:   ./run.sh        (or: uv run uvicorn app:app --port 8090)
"""

from __future__ import annotations

import builtins
import csv
import io
import json
import hashlib
import os
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any, Iterable

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator

import visitors

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("GRANDPA_DB", os.path.join(HERE, "portfolio.db"))
STATIC_DIR = os.path.join(HERE, "static")

app = FastAPI(title="Grandpa's Stock Portfolio Manager")


@app.middleware("http")
async def _who(req: Request, call_next):
    if visitors.on():
        visitors.visitor.set(visitors.valid(req.cookies.get(visitors.COOKIE)))
    return await call_next(req)


@app.exception_handler(visitors.NoRoom)
async def _no_room(_, exc):
    return JSONResponse({"detail": str(exc)}, 400)


def _remember(res: Response, req: Request, key: str) -> None:
    # No path: the browser scopes the cookie to wherever the app is mounted.
    res.set_cookie(visitors.COOKIE, key, max_age=visitors.COOKIE_SECONDS, path=None,
                   httponly=True, samesite="lax",
                   secure="https" in req.headers.get("cf-visitor", ""))


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS lots (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_name     TEXT    NOT NULL,
    symbol         TEXT    NOT NULL,
    broker         TEXT    NOT NULL DEFAULT '',
    acct_last4     TEXT    NOT NULL DEFAULT '',
    purchase_date  TEXT    NOT NULL,
    shares         REAL    NOT NULL,
    price          REAL    NOT NULL,
    fee            REAL    NOT NULL DEFAULT 0,
    notes          TEXT    NOT NULL DEFAULT '',
    created_at     TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sales (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    lot_id      INTEGER NOT NULL REFERENCES lots(id) ON DELETE CASCADE,
    sale_date   TEXT    NOT NULL,
    shares_sold REAL    NOT NULL,
    sale_price  REAL    NOT NULL,
    sale_fee    REAL    NOT NULL DEFAULT 0,
    dividend_cost REAL  NOT NULL DEFAULT 0,
    notes       TEXT    NOT NULL DEFAULT '',
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_sales_lot ON sales(lot_id);
"""


@contextmanager
def db(write: bool = False, path: str | None = None):
    """A database transaction.

    Pass write=True for anything that reads a value and then writes based on it
    (selling shares, resizing a lot). That opens the transaction with BEGIN
    IMMEDIATE, which takes the write lock up front so two requests cannot both
    read "40 shares remain" and both sell them.
    """
    if path is None:
        path = visitors.database(write) if visitors.on() else DB_PATH
    conn = sqlite3.connect(path, timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


def init_db(path: str) -> None:
    conn = sqlite3.connect(path, timeout=30.0, isolation_level=None)
    try:
        # WAL lets readers work while a write is in flight — the page refreshes
        # every minute, so reads and writes overlap constantly.
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.executescript(SCHEMA)
    finally:
        conn.close()
    upgrade_db(path)


def upgrade_db(path: str) -> None:
    """Add the columns newer than the file. Does nothing to an up-to-date one."""
    conn = sqlite3.connect(path, timeout=30.0, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        if "dividend_cost" not in {r[1] for r in conn.execute("PRAGMA table_info(sales)")}:
            conn.execute("ALTER TABLE sales ADD COLUMN dividend_cost REAL NOT NULL DEFAULT 0")
        conn.execute("COMMIT")
    finally:
        conn.close()


if not visitors.on():
    init_db(DB_PATH)      # the public copy makes its sample below, once import exists


# --------------------------------------------------------------------------
# Yahoo Finance quotes (cached, so we do not hammer the API)
# --------------------------------------------------------------------------

_quote_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_quote_lock = threading.Lock()
CACHE_SECONDS = 60


def _fi(fast_info: Any, key: str) -> Any:
    """Read a field off yfinance's FastInfo, which is dict-like on some
    versions and attribute-only on others."""
    try:
        return fast_info[key]
    except Exception:
        return getattr(fast_info, key, None)


def _fetch_one(symbol: str) -> dict[str, Any]:
    """Pull the latest daily close, and the one before it, for one symbol.

    While the market is open Yahoo's newest daily bar IS the current price, so
    this one number serves as both "price now" and "closing price".
    """
    out: dict[str, Any] = {
        "symbol": symbol,
        "price": None,        # most recent trade, only used if there are no daily bars
        "prev_close": None,   # the close before `day_close`
        "day_close": None,    # latest daily closing price on record
        "price_date": None,   # the trading day `day_close` belongs to
        "error": None,
    }
    try:
        import yfinance as yf

        t = yf.Ticker(symbol)

        # Both closes come from the same daily series. fast_info.previous_close
        # is NOT the official close: it is the last after-hours trade, which put
        # AMD's "previous close" $2.35 a share out and the day's gain with it.
        # auto_adjust=False keeps an ex-dividend day from shifting the old close.
        try:
            hist = t.history(period="5d", interval="1d", auto_adjust=False)
            if hist is not None and not hist.empty:
                closes = hist["Close"].dropna()
                if len(closes):
                    out["day_close"] = out["price"] = _num(closes.iloc[-1])
                    out["price_date"] = closes.index[-1].strftime("%Y-%m-%d")
                if len(closes) > 1:
                    out["prev_close"] = _num(closes.iloc[-2])
        except Exception:
            pass

        if out["day_close"] is None:
            try:
                fi = t.fast_info
                out["price"] = _num(_fi(fi, "last_price"))
                out["prev_close"] = _num(_fi(fi, "regular_market_previous_close"))
            except Exception:
                pass

        if out["price"] is None:
            out["error"] = "no price data"
    except Exception as exc:  # yfinance missing, offline, bad symbol...
        out["error"] = str(exc)[:200] or "lookup failed"
    return out


def _num(v: Any) -> float | None:
    try:
        if v is None:
            return None
        f = float(v)
        if f != f:  # NaN
            return None
        return f
    except (TypeError, ValueError):
        return None


def get_quotes(symbols: Iterable[str], force: bool = False) -> dict[str, dict[str, Any]]:
    """Return {SYMBOL: quote}. Cached for CACHE_SECONDS unless force=True."""
    symbols = sorted({s.strip().upper() for s in symbols if s and s.strip()})
    now = time.time()
    result: dict[str, dict[str, Any]] = {}
    stale: list[str] = []

    with _quote_lock:
        for s in symbols:
            hit = _quote_cache.get(s)
            if hit and not force and now - hit[0] < CACHE_SECONDS:
                result[s] = hit[1]
            else:
                stale.append(s)

    if stale:
        with ThreadPoolExecutor(max_workers=min(8, len(stale))) as pool:
            for q in pool.map(_fetch_one, stale):
                sym = q["symbol"]
                result[sym] = q
                with _quote_lock:
                    # Keep a previous good quote if this refresh failed.
                    old = _quote_cache.get(sym)
                    if q.get("error") and old and old[1].get("price") is not None:
                        # Whole, not field by field: a price from one day
                        # beside a previous close from another is a wrong gain.
                        q = {**old[1], "error": q["error"], "stale": True}
                        result[sym] = q
                    _quote_cache[sym] = (now, q)
    return result


# --------------------------------------------------------------------------
# Request models
# --------------------------------------------------------------------------


def _valid_date(v: str) -> str:
    v = (v or "").strip()
    try:
        datetime.strptime(v, "%Y-%m-%d")
    except ValueError:
        raise ValueError("date must look like YYYY-MM-DD")
    return v


class LotIn(BaseModel):
    stock_name: str = Field(default="", max_length=120)
    symbol: str = Field(min_length=1, max_length=20)
    broker: str = Field(default="", max_length=120)
    # Generous limit: people paste a whole account number, and the validator
    # below reduces it to the last 4 characters rather than rejecting it.
    acct_last4: str = Field(default="", max_length=64)
    purchase_date: str
    shares: float = Field(gt=0)
    price: float = Field(ge=0)
    fee: float = Field(default=0, ge=0)
    notes: str = Field(default="", max_length=500)

    @field_validator("purchase_date")
    @classmethod
    def _d(cls, v: str) -> str:
        return _valid_date(v)

    @field_validator("symbol")
    @classmethod
    def _s(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("acct_last4")
    @classmethod
    def _a(cls, v: str) -> str:
        return "".join(ch for ch in (v or "") if ch.isalnum())[-4:]


class SaleIn(BaseModel):
    sale_date: str
    shares_sold: float = Field(gt=0)
    sale_price: float = Field(ge=0)
    sale_fee: float = Field(default=0, ge=0)
    # What reinvested dividends paid for shares sold beyond those bought.
    dividend_cost: float = Field(default=0, ge=0)
    notes: str = Field(default="", max_length=500)

    @field_validator("sale_date")
    @classmethod
    def _d(cls, v: str) -> str:
        return _valid_date(v)


class _Edit(BaseModel):
    """An edit: every field is optional, and one left out (or null) stays as saved."""

    @model_validator(mode="before")
    @classmethod
    def _drop_nulls(cls, data: Any) -> Any:
        return {k: v for k, v in data.items() if v is not None} if isinstance(data, dict) else data

    def changes(self) -> dict[str, Any]:
        return {k: v.strip() if isinstance(v, str) else v
                for k, v in self.model_dump(exclude_unset=True).items()}


# Same limits and clean-up as adding one; only "required" is lifted.
class LotEdit(_Edit, LotIn):
    symbol: str | None = Field(default=None, min_length=1, max_length=20)
    purchase_date: str | None = None
    shares: float | None = Field(default=None, gt=0)
    price: float | None = Field(default=None, ge=0)


class SaleEdit(_Edit, SaleIn):
    sale_date: str | None = None
    shares_sold: float | None = Field(default=None, gt=0)
    sale_price: float | None = Field(default=None, ge=0)
    purchase: LotEdit | None = None     # corrections made in the sale window

    def changes(self) -> dict[str, Any]:
        return {k: v for k, v in super().changes().items() if k != "purchase"}


class SaleNew(SaleIn):
    purchase: LotEdit | None = None


# --------------------------------------------------------------------------
# Calculations
# --------------------------------------------------------------------------


def _days_held(buy: str, sell: str) -> int:
    b = datetime.strptime(buy, "%Y-%m-%d").date()
    s = datetime.strptime(sell, "%Y-%m-%d").date()
    return (s - b).days


def classify_term(buy_date: str, sell_date: str) -> str:
    """IRS rule of thumb: more than one year held => Long Term."""
    return "Long Term" if _days_held(buy_date, sell_date) > 365 else "Short Term"


def _day_change(price: float | None, prev_close: float | None, price_date: str | None,
                session: str | None, purchase_date: str, paid: float) -> float | None:
    """How much one share moved in the latest trading session, for this owner."""
    if price is None:
        return None
    if price_date:
        if session and price_date < session:
            return 0.0                  # did not trade this session
        if purchase_date > price_date:
            return 0.0                  # not owned yet when that price was set
        if purchase_date == price_date:
            return price - paid         # bought that day: the gain starts at the price paid
    return price - prev_close if prev_close is not None else None


def build_lot(row: sqlite3.Row, sale_rows: list[sqlite3.Row], quote: dict[str, Any] | None,
              session: str | None = None) -> dict[str, Any]:
    shares = float(row["shares"])
    price = float(row["price"])
    fee = float(row["fee"])

    total_cost = shares * price + fee              # what left the account at purchase
    cost_per_share = total_cost / shares if shares else 0.0

    sales: list[dict[str, Any]] = []
    shares_sold_total = 0.0
    proceeds_total = 0.0
    realized_total = 0.0
    short_term_gain = 0.0
    long_term_gain = 0.0

    # Reinvested dividends add shares that were never entered as a purchase, so a
    # lot may sell more than was bought. The bought shares are used up first, in
    # date order; the extra ones cost whatever dividend amount was entered with the
    # sale. That amount only counts while the lot really has extra shares.
    bought_part: dict[int, float] = {}
    left = shares
    for s in sorted(sale_rows, key=lambda r: (r["sale_date"], r["id"])):
        bought_part[s["id"]] = min(float(s["shares_sold"]), left)
        left -= bought_part[s["id"]]
    has_extra = sum(float(s["shares_sold"]) for s in sale_rows) > shares + 1e-9

    for s in sale_rows:
        sold = float(s["shares_sold"])
        sp = float(s["sale_price"])
        sfee = float(s["sale_fee"])
        proceeds = sold * sp - sfee                # net money received
        basis = cost_per_share * bought_part[s["id"]]   # purchase cost of those shares
        if has_extra:
            basis += float(s["dividend_cost"])
        gain = proceeds - basis
        term = classify_term(row["purchase_date"], s["sale_date"])

        shares_sold_total += sold
        proceeds_total += proceeds
        realized_total += gain
        if term == "Long Term":
            long_term_gain += gain
        else:
            short_term_gain += gain

        sales.append({
            "id": s["id"],
            "lot_id": row["id"],
            "symbol": row["symbol"],
            "stock_name": row["stock_name"],
            "broker": row["broker"],
            "acct_last4": row["acct_last4"],
            "account_label": _account_label(row["broker"], row["acct_last4"]),
            "purchase_date": row["purchase_date"],
            "purchase_price": price,
            "sale_date": s["sale_date"],
            "shares_sold": sold,
            "extra_shares": round(sold - bought_part[s["id"]], 6),
            "sale_price": sp,
            "sale_fee": sfee,
            "dividend_cost": float(s["dividend_cost"]),
            "proceeds": proceeds,
            "cost_basis": basis,
            "gain": gain,
            "gain_pct": (gain / basis * 100) if basis else None,
            "days_held": _days_held(row["purchase_date"], s["sale_date"]),
            "term": term,
            "notes": s["notes"],
        })

    shares_remaining = round(max(0.0, shares - shares_sold_total), 6)
    extra_shares = round(max(0.0, shares_sold_total - shares), 6)

    q = quote or {}
    # ONE price drives every figure on the row. Value used to come from the live
    # price and the gain from the daily close, so cost + gain could miss value.
    close = _num(q.get("day_close"))
    if close is None:
        close = _num(q.get("price"))
    prev_close = _num(q.get("prev_close"))
    is_closed = shares_remaining <= 1e-9

    # Value and gain on what is still held: open_basis + unrealized == market_value.
    market_value = 0.0 if is_closed else (close * shares_remaining if close is not None else None)
    open_basis = cost_per_share * shares_remaining
    unrealized = (market_value - open_basis) if market_value is not None else None

    day_change_ps = _day_change(close, prev_close, q.get("price_date"), session,
                                row["purchase_date"], price)
    day_change_total = day_change_ps * shares_remaining if day_change_ps is not None else None
    day_base = close - day_change_ps if day_change_ps is not None else None

    today = date.today().isoformat()
    return {
        "id": row["id"],
        "stock_name": row["stock_name"],
        "symbol": row["symbol"],
        "broker": row["broker"],
        "acct_last4": row["acct_last4"],
        "account_label": _account_label(row["broker"], row["acct_last4"]),
        "purchase_date": row["purchase_date"],
        "shares": shares,
        "price": price,
        "fee": fee,
        "notes": row["notes"],

        "total_cost": total_cost,
        "cost_per_share": cost_per_share,

        "day_close": close,
        "prev_close": prev_close,
        "price_date": q.get("price_date"),
        "quote_error": q.get("error"),
        "quote_stale": bool(q.get("stale")),

        "market_value": market_value,
        "open_basis": open_basis,
        "unrealized_gain": unrealized,
        "unrealized_gain_pct": (unrealized / open_basis * 100) if (unrealized is not None and open_basis) else None,

        "day_change_per_share": day_change_ps,
        "day_change_pct": (day_change_ps / day_base * 100) if day_base else None,
        "day_change_total": day_change_total,

        "shares_sold": shares_sold_total,
        "shares_remaining": shares_remaining,
        "extra_shares": extra_shares,          # sold beyond what was bought
        "is_closed": is_closed,
        "proceeds_total": proceeds_total,
        "realized_gain": realized_total,
        "short_term_gain": short_term_gain,
        "long_term_gain": long_term_gain,
        "total_gain": realized_total + (unrealized or 0.0),

        "days_held_to_date": _days_held(row["purchase_date"], today),
        "term_if_sold_today": classify_term(row["purchase_date"], today),
        "sales": sales,
    }


def _account_label(broker: str, last4: str) -> str:
    broker = (broker or "").strip()
    last4 = (last4 or "").strip()
    if broker and last4:
        return f"{broker} ...{last4}"
    return broker or (f"...{last4}" if last4 else "—")


def load_portfolio(force_refresh: bool = False) -> dict[str, Any]:
    with db() as conn:
        lot_rows = conn.execute(
            "SELECT * FROM lots ORDER BY symbol, purchase_date, id"
        ).fetchall()
        sale_rows = conn.execute(
            "SELECT * FROM sales ORDER BY sale_date, id"
        ).fetchall()

    by_lot: dict[int, list[sqlite3.Row]] = {}
    for s in sale_rows:
        by_lot.setdefault(s["lot_id"], []).append(s)

    # A Yahoo outage must never take down the page: your costs, sales and
    # realized gains do not depend on a live quote, so fall back to no prices.
    quotes: dict[str, dict[str, Any]] = {}
    if lot_rows:
        try:
            quotes = get_quotes([r["symbol"] for r in lot_rows], force=force_refresh)
        except Exception as exc:
            quotes = {r["symbol"]: {"symbol": r["symbol"], "error": str(exc)[:200] or "price feed unavailable"}
                      for r in lot_rows}

    # The latest trading day any holding has a price for. A thinly traded stock
    # whose last price is older than this has not moved today.
    session = max((q["price_date"] for q in quotes.values() if q.get("price_date")), default=None)
    lots = [build_lot(r, by_lot.get(r["id"], []), quotes.get(r["symbol"]), session)
            for r in lot_rows]

    # A stock with no price has a cost but no value. Counting one without the
    # other is what makes cost + gain miss market value, so the open totals
    # leave it out of both and name it in `unpriced`.
    priced = [l for l in lots if l["market_value"] is not None]
    gains = [l["unrealized_gain"] for l in priced if l["unrealized_gain"] > 0]
    losses = [l["unrealized_gain"] for l in priced if l["unrealized_gain"] < 0]

    totals = {
        "lots": len(lots),
        "open_lots": sum(1 for l in lots if not l["is_closed"]),
        "cost_open": sum(l["open_basis"] for l in priced),
        "market_value": sum(l["market_value"] for l in priced),
        "unrealized_gain": sum(gains) + sum(losses),
        "unrealized_gains": sum(gains),
        "unrealized_losses": sum(losses),
        "lots_up": len(gains),
        "lots_down": len(losses),
        "unpriced": sorted({l["symbol"] for l in lots if l["market_value"] is None}),
        "day_change_total": sum(l["day_change_total"] or 0.0 for l in lots),
        "realized_gain": sum(l["realized_gain"] for l in lots),
        "short_term_gain": sum(l["short_term_gain"] for l in lots),
        "long_term_gain": sum(l["long_term_gain"] for l in lots),
        "proceeds_total": sum(l["proceeds_total"] for l in lots),
        "fees_paid": sum(l["fee"] for l in lots) + sum(s["sale_fee"] for l in lots for s in l["sales"]),
        "session_date": session,
    }
    totals["total_gain"] = totals["unrealized_gain"] + totals["realized_gain"]
    totals["unrealized_gain_pct"] = (
        totals["unrealized_gain"] / totals["cost_open"] * 100 if totals["cost_open"] else None
    )

    return {
        "lots": lots,
        "sales": [s for l in lots for s in l["sales"]],
        "totals": totals,
        # Tells the page to say whose portfolio this is. Never set on the owner's copy.
        "private": visitors.on(),
        "sample": visitors.on() and visitors.saved(visitors.visitor.get()) is None,
        "as_of": datetime.now().strftime("%Y-%m-%d %I:%M:%S %p"),
        "accounts": sorted({l["account_label"] for l in lots if l["account_label"] != "—"}),
    }


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------


@app.get("/api/portfolio")
def api_portfolio(refresh: bool = False):
    return load_portfolio(force_refresh=refresh)


INDICES = [
    ("^DJI", "DJIA", "Dow Jones Industrial Average"),
    ("^GSPC", "S&P 500", "Standard & Poor's 500"),
    ("^IXIC", "NASDAQ", "Nasdaq Composite"),
]


@app.get("/api/markets")
def api_markets(refresh: bool = False):
    """How the overall market is doing: index level, and points up or down."""
    try:
        quotes = get_quotes([s for s, _, _ in INDICES], force=refresh)
    except Exception:
        quotes = {}
    out = []
    for symbol, name, full_name in INDICES:
        q = quotes.get(symbol) or {}
        value = _num(q.get("day_close"))
        if value is None:
            value = _num(q.get("price"))
        prev = _num(q.get("prev_close"))
        change = value - prev if value is not None and prev else None
        out.append({
            "symbol": symbol, "name": name, "full_name": full_name,
            "value": value, "change": change,
            "change_pct": change / prev * 100 if change is not None else None,
            "date": q.get("price_date"), "stale": bool(q.get("stale")),
        })
    return {"markets": out}


@app.get("/api/lookup/{symbol}")
def api_lookup(symbol: str):
    """Used by the Add form to auto-fill the company name and today's price."""
    sym = symbol.strip().upper()
    if not sym:
        raise HTTPException(400, "symbol required")
    q = get_quotes([sym]).get(sym, {})
    name = q.get("long_name")
    if not name:
        try:
            import yfinance as yf

            info = yf.Ticker(sym).get_info()
            name = info.get("longName") or info.get("shortName")
        except Exception:
            name = None
    return {
        "symbol": sym,
        "stock_name": name,
        "price": q.get("price"),
        "day_close": q.get("day_close"),
        "error": q.get("error"),
    }


_search_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
SEARCH_CACHE_SECONDS = 600

# Home exchanges first, so typing "apple" offers NASDAQ:AAPL rather than a
# foreign cross-listing of the same company.
_EXCHANGE_RANK = {
    "NASDAQ": 0, "NYSE": 0, "NYSEArca": 1, "NYSEAmerican": 1, "AMEX": 1,
    "BATS": 1, "OTC Markets": 3, "Other OTC": 3,
}
_TYPE_RANK = {"EQUITY": 0, "ETF": 1, "MUTUALFUND": 2, "INDEX": 3}


@app.get("/api/search")
def api_search(q: str = "", limit: int = 10):
    """Type-ahead symbol search by ticker OR company name."""
    q = (q or "").strip()
    if len(q) < 1:
        return {"query": q, "results": []}

    key = f"{q.lower()}|{limit}"
    now = time.time()
    hit = _search_cache.get(key)
    if hit and now - hit[0] < SEARCH_CACHE_SECONDS:
        return {"query": q, "results": hit[1], "cached": True}

    results: list[dict[str, Any]] = []
    try:
        import yfinance as yf

        quotes = yf.Search(q, max_results=max(limit * 3, 15)).quotes or []
        for r in quotes:
            sym = (r.get("symbol") or "").strip()
            if not sym:
                continue
            qtype = (r.get("quoteType") or "").upper()
            if qtype not in _TYPE_RANK:
                continue
            results.append({
                "symbol": sym,
                "name": r.get("longname") or r.get("shortname") or sym,
                "exchange": r.get("exchDisp") or "",
                "type": r.get("typeDisp") or qtype.title(),
                "_rank": (
                    _TYPE_RANK.get(qtype, 5),
                    _EXCHANGE_RANK.get(r.get("exchDisp") or "", 2),
                    0 if sym.upper() == q.upper() else 1,   # exact ticker match wins
                    len(sym),
                ),
            })
        results.sort(key=lambda r: r["_rank"])
        for r in results:
            r.pop("_rank", None)
        results = results[:limit]
    except Exception as exc:
        return {"query": q, "results": [], "error": str(exc)[:200] or "search failed"}

    _search_cache[key] = (now, results)
    return {"query": q, "results": results}


_priceon_cache: dict[str, tuple[float, dict[str, Any]]] = {}
PRICEON_CACHE_SECONDS = 3600      # a past day's close never changes


@app.get("/api/price-on")
def api_price_on(symbol: str = "", date_: str = Query("", alias="date")):
    """What did this stock close at on this date?

    Markets are shut at weekends and on holidays, so if the requested day has no
    close we fall back to the most recent trading day on or before it and say so.

    These are RAW (unadjusted) closes — the price actually paid on the day, which
    is what a brokerage statement shows. (The value-over-time chart separately
    uses split/dividend-adjusted prices so its line stays continuous.)
    """
    sym = (symbol or "").strip().upper()
    want = (date_ or "").strip()
    if not sym:
        raise HTTPException(400, "symbol required")
    try:
        want_d = datetime.strptime(want, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(400, "date must look like YYYY-MM-DD")

    today = date.today()
    if want_d > today:
        return {"symbol": sym, "requested_date": want, "price": None, "used_date": None,
                "exact": False, "error": "That date is in the future."}

    key = f"{sym}|{want}"
    now = time.time()
    hit = _priceon_cache.get(key)
    if hit and now - hit[0] < PRICEON_CACHE_SECONDS:
        return hit[1]

    out: dict[str, Any] = {
        "symbol": sym, "requested_date": want, "price": None, "used_date": None,
        "exact": False, "weekday": want_d.strftime("%A"), "note": None, "error": None,
    }
    try:
        import yfinance as yf

        # A 10-day window each side covers weekends plus any holiday run.
        start = (want_d - timedelta(days=10)).isoformat()
        end = min(today, want_d + timedelta(days=10)) + timedelta(days=1)
        hist = yf.Ticker(sym).history(start=start, end=end.isoformat(),
                                      interval="1d", auto_adjust=False)
        closes: dict[str, float] = {}
        if hist is not None and not hist.empty:
            for ts, v in hist["Close"].dropna().items():
                closes[ts.strftime("%Y-%m-%d")] = float(v)

        if not closes:
            out["error"] = f"No price history found for {sym} around {want}."
        elif want in closes:
            out.update(price=round(closes[want], 4), used_date=want, exact=True)
        else:
            before = [d for d in closes if d < want]
            after = [d for d in closes if d > want]
            if before:
                used = max(before)
                out.update(price=round(closes[used], 4), used_date=used, exact=False)
                out["note"] = (f"The market was closed on {want_d.strftime('%A, %b %-d, %Y')}. "
                               f"Using the previous trading day, "
                               f"{datetime.strptime(used, '%Y-%m-%d').strftime('%A, %b %-d, %Y')}.")
            elif after:
                used = min(after)
                out.update(price=round(closes[used], 4), used_date=used, exact=False)
                out["note"] = (f"No trading on or before {want}. Using the next trading day, "
                               f"{datetime.strptime(used, '%Y-%m-%d').strftime('%A, %b %-d, %Y')}.")
            else:
                out["error"] = f"No price history found for {sym} around {want}."
    except Exception as exc:
        out["error"] = str(exc)[:200] or "lookup failed"

    if out.get("price") is not None:
        _priceon_cache[key] = (now, out)
    return out


@app.post("/api/lots")
def api_add_lot(lot: LotIn):
    with db(write=True) as conn:
        cur = conn.execute(
            """INSERT INTO lots (stock_name, symbol, broker, acct_last4, purchase_date,
                                 shares, price, fee, notes)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (lot.stock_name.strip() or lot.symbol, lot.symbol, lot.broker.strip(),
             lot.acct_last4, lot.purchase_date, lot.shares, lot.price, lot.fee,
             lot.notes.strip()),
        )
        return {"id": cur.lastrowid}


def _save_changes(conn: sqlite3.Connection, table: str, row_id: int, changes: dict[str, Any]) -> None:
    """Write only the given columns. Names come from the edit models, never the request."""
    if changes:
        conn.execute(f"UPDATE {table} SET {', '.join(f'{c}=?' for c in changes)} WHERE id=?",
                     (*changes.values(), row_id))


def _save_purchase(conn: sqlite3.Connection, lot: sqlite3.Row, edit: LotEdit | None) -> None:
    changes = edit.changes() if edit else {}
    if changes.get("stock_name") == "":
        changes["stock_name"] = changes.get("symbol", lot["symbol"])
    _save_changes(conn, "lots", lot["id"], changes)


def _check_sale_day(sale_day: str, edit: LotEdit | None, bought: str) -> None:
    """Against the purchase date as it will be once this save is done."""
    bought = (edit and edit.purchase_date) or bought
    if sale_day < bought:
        raise HTTPException(400, f"Sale date cannot be before the purchase date ({bought}).")


@app.put("/api/lots/{lot_id}")
def api_update_lot(lot_id: int, lot: LotEdit):
    """Correct a purchase. Only the fields sent are checked and changed."""
    with db(write=True) as conn:
        row = conn.execute("SELECT id, symbol FROM lots WHERE id = ?", (lot_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Purchase not found")
        _save_purchase(conn, row, lot)
    return {"ok": True}


@app.delete("/api/lots/{lot_id}")
def api_delete_lot(lot_id: int):
    with db(write=True) as conn:
        conn.execute("DELETE FROM sales WHERE lot_id = ?", (lot_id,))
        cur = conn.execute("DELETE FROM lots WHERE id = ?", (lot_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "Purchase not found")
    return {"ok": True}


@app.post("/api/lots/{lot_id}/sales")
def api_add_sale(lot_id: int, sale: SaleNew):
    """Record a sale, with any corrections to its purchase: both are saved or neither."""
    with db(write=True) as conn:
        lot = conn.execute("SELECT * FROM lots WHERE id = ?", (lot_id,)).fetchone()
        if not lot:
            raise HTTPException(404, "Purchase not found")
        _check_sale_day(sale.sale_date, sale.purchase, lot["purchase_date"])
        _save_purchase(conn, lot, sale.purchase)
        # No upper limit on shares: reinvested dividends add to what was bought.
        cur = conn.execute(
            """INSERT INTO sales (lot_id, sale_date, shares_sold, sale_price, sale_fee,
                                  dividend_cost, notes)
               VALUES (?,?,?,?,?,?,?)""",
            (lot_id, sale.sale_date, sale.shares_sold, sale.sale_price, sale.sale_fee,
             sale.dividend_cost, sale.notes.strip()),
        )
        return {"id": cur.lastrowid}


@app.put("/api/sales/{sale_id}")
def api_update_sale(sale_id: int, sale: SaleEdit):
    """Correct a recorded sale. Only the fields sent are checked and changed.
    The buy side belongs to the purchase, so `purchase` changes every sale from it."""
    changes = sale.changes()
    with db(write=True) as conn:
        row = conn.execute(
            """SELECT l.id, l.symbol, l.purchase_date, s.sale_date FROM sales s
               JOIN lots l ON l.id = s.lot_id WHERE s.id = ?""", (sale_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Sale not found")
        # A date that is already wrong must not stop a fix to something else.
        day = changes.get("sale_date", row["sale_date"])
        bought = (sale.purchase and sale.purchase.purchase_date) or row["purchase_date"]
        if day != row["sale_date"] or bought != row["purchase_date"]:
            _check_sale_day(day, sale.purchase, row["purchase_date"])
        _save_purchase(conn, row, sale.purchase)
        _save_changes(conn, "sales", sale_id, changes)
    return {"ok": True}


@app.delete("/api/sales/{sale_id}")
def api_delete_sale(sale_id: int):
    with db(write=True) as conn:
        cur = conn.execute("DELETE FROM sales WHERE id = ?", (sale_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "Sale not found")
    return {"ok": True}


# --------------------------------------------------------------------------
# Portfolio value over time
# --------------------------------------------------------------------------

_history_cache: dict[str, tuple[float, dict[str, Any]]] = {}
HISTORY_CACHE_SECONDS = 900          # 15 min: daily closes barely move intraday
MAX_POINTS = 360                     # keep the JSON (and the SVG) manageable

RANGES = {"1m": 31, "6m": 183, "1y": 365, "5y": 1826, "max": None}


def _daily_closes(symbols: list[str], start: str) -> dict[str, dict[str, float]]:
    """{SYMBOL: {'YYYY-MM-DD': close}} from `start` to today."""
    def fetch(sym: str) -> tuple[str, dict[str, float]]:
        try:
            import yfinance as yf

            # auto_adjust=True back-adjusts for splits and dividends. That matters:
            # this app stores a fixed share count per lot, so raw prices would show
            # a 4-for-1 split as a 75% crash in the chart. Adjusted prices keep the
            # line continuous, and the most recent price is unadjusted either way,
            # so today's value still matches the live quote.
            hist = yf.Ticker(sym).history(start=start, interval="1d", auto_adjust=True)
            if hist is None or hist.empty:
                return sym, {}
            closes = hist["Close"].dropna()
            return sym, {d.strftime("%Y-%m-%d"): float(v) for d, v in closes.items()}
        except Exception:
            return sym, {}

    out: dict[str, dict[str, float]] = {}
    if not symbols:
        return out
    with ThreadPoolExecutor(max_workers=min(8, len(symbols))) as pool:
        for sym, series in pool.map(fetch, symbols):
            out[sym] = series
    return out


def _build_history() -> dict[str, Any]:
    """Walk every trading day since the first purchase and value the portfolio."""
    with db() as conn:
        lots = [dict(r) for r in conn.execute("SELECT * FROM lots ORDER BY purchase_date").fetchall()]
        sales = [dict(r) for r in conn.execute("SELECT * FROM sales").fetchall()]

    if not lots:
        return {"points": [], "symbols": [], "start": None, "end": None, "error": None}

    start = min(l["purchase_date"] for l in lots)
    symbols = sorted({l["symbol"] for l in lots})
    closes = _daily_closes(symbols, start)

    missing = [s for s in symbols if not closes.get(s)]
    trading_days = sorted({d for series in closes.values() for d in series})
    if not trading_days:
        return {"points": [], "symbols": symbols, "start": start, "end": None,
                "error": "no price history available"}

    today = date.today().isoformat()
    if trading_days[-1] < today:
        trading_days.append(today)          # carry the last close forward to today

    sales_by_lot: dict[int, list[dict[str, Any]]] = {}
    for s in sales:
        sales_by_lot.setdefault(s["lot_id"], []).append(s)

    last_price = {s: None for s in symbols}
    points: list[dict[str, Any]] = []

    for day in trading_days:
        for s in symbols:
            px = closes.get(s, {}).get(day)
            if px is not None:
                last_price[s] = px          # forward-fill across holidays/halts

        holdings = 0.0
        cost = 0.0
        cash = 0.0
        held_any = False
        priced_any = False

        for lot in lots:
            if lot["purchase_date"] > day:
                continue
            lot_cost = lot["shares"] * lot["price"] + lot["fee"]
            cost_per_share = lot_cost / lot["shares"] if lot["shares"] else 0.0
            cost += lot_cost

            sold = 0.0
            for s in sales_by_lot.get(lot["id"], []):
                if s["sale_date"] <= day:
                    sold += s["shares_sold"]
                    cash += s["shares_sold"] * s["sale_price"] - s["sale_fee"]
            # Money that came back out is no longer invested. Shares sold beyond
            # those bought (reinvested dividends) were never in this line.
            cost -= cost_per_share * min(sold, lot["shares"])

            held = lot["shares"] - sold
            if held > 1e-9:
                held_any = True
                px = last_price.get(lot["symbol"])
                if px is not None:
                    holdings += held * px
                    priced_any = True
                # A symbol with no history at all contributes nothing and is
                # listed in `missing_symbols` — it must not blank the chart.

        # Only skip the leading days before ANY price is known. Once the series
        # has started, a temporarily unpriced holding just contributes zero.
        if held_any and not priced_any and not points:
            continue

        points.append({
            "date": day,
            "holdings": round(holdings, 2),
            "cash": round(cash, 2),
            "total": round(holdings + cash, 2),
            "cost": round(cost, 2),
            "gain": round(holdings + cash - cost, 2),
        })

    return {"points": points, "symbols": symbols, "start": start,
            "end": points[-1]["date"] if points else None,
            "missing_symbols": missing, "error": None}


def _portfolio_fingerprint() -> str:
    with db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(MAX(id), 0) AS m FROM lots").fetchone()
        srow = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(MAX(id), 0) AS m FROM sales").fetchone()
    return f"{row['n']}-{row['m']}-{srow['n']}-{srow['m']}-{date.today().isoformat()}"


@app.get("/api/history")
def api_history(range: str = "1y", refresh: bool = False):
    """Portfolio value over time, for the chart."""
    rng = range if range in RANGES else "1y"

    # Two visitors can hold portfolios with the same counts, so whose it is has
    # to be part of the key or one would be shown the other's chart.
    key = f"{visitors.database(False)}|" if visitors.on() else ""
    key += _portfolio_fingerprint()
    now = time.time()
    hit = _history_cache.get(key)
    if hit and not refresh and now - hit[0] < HISTORY_CACHE_SECONDS:
        full = hit[1]
    else:
        try:
            full = _build_history()
        except Exception as exc:
            return {"range": rng, "points": [], "error": str(exc)[:200] or "history unavailable"}
        _history_cache[key] = (now, full)
        if len(_history_cache) > 64:                     # keep the cache tiny
            for k in sorted(_history_cache, key=lambda k: _history_cache[k][0])[:-64]:
                _history_cache.pop(k, None)

    points = full["points"]
    days = RANGES[rng]
    if days and points:
        cutoff = (date.today() - timedelta(days=days)).isoformat()
        windowed = [p for p in points if p["date"] >= cutoff]
        points = windowed or points[-2:]

    # Downsample evenly, always keeping the first and last point.
    if len(points) > MAX_POINTS:
        stride = len(points) / MAX_POINTS
        # `range` is the query parameter here, so reach for the builtin explicitly.
        idx = sorted({int(i * stride) for i in builtins.range(MAX_POINTS)} | {len(points) - 1})
        points = [points[i] for i in idx if i < len(points)]

    first, last = (points[0], points[-1]) if points else (None, None)
    return {
        "range": rng,
        "ranges": list(RANGES),
        "points": points,
        "symbols": full.get("symbols", []),
        "missing_symbols": full.get("missing_symbols", []),
        "error": full.get("error"),
        "summary": None if not points else {
            "start_date": first["date"],
            "end_date": last["date"],
            "start_value": first["total"],
            "end_value": last["total"],
            "change": round(last["total"] - first["total"], 2),
            "change_pct": (round((last["total"] - first["total"]) / first["total"] * 100, 2)
                           if first["total"] else None),
            "cost": last["cost"],
            "gain": last["gain"],
            "high": max(p["total"] for p in points),
            "low": min(p["total"] for p in points),
        },
    }


# --------------------------------------------------------------------------
# Save, restore, and clear the whole portfolio
# --------------------------------------------------------------------------

BACKUP_DIR = os.environ.get("GRANDPA_BACKUPS", os.path.join(HERE, "backups"))


def backup_dir() -> str:
    return visitors.backups() if visitors.on() else BACKUP_DIR



BACKUP_FORMAT = "grandpa-portfolio"
BACKUP_VERSION = 1
KEEP_SNAPSHOTS = 20


def export_portfolio() -> dict[str, Any]:
    """Everything in the database, as a plain nested structure."""
    with db() as conn:
        lots = [dict(r) for r in conn.execute("SELECT * FROM lots ORDER BY id").fetchall()]
        sales = [dict(r) for r in conn.execute("SELECT * FROM sales ORDER BY id").fetchall()]

    by_lot: dict[int, list[dict[str, Any]]] = {}
    for s in sales:
        by_lot.setdefault(s["lot_id"], []).append(s)

    out_lots = []
    for l in lots:
        out_lots.append({
            "stock_name": l["stock_name"], "symbol": l["symbol"],
            "broker": l["broker"], "acct_last4": l["acct_last4"],
            "purchase_date": l["purchase_date"], "shares": l["shares"],
            "price": l["price"], "fee": l["fee"], "notes": l["notes"],
            "purchased_recorded_at": l["created_at"],
            "sales": [{
                "sale_date": s["sale_date"], "shares_sold": s["shares_sold"],
                "sale_price": s["sale_price"], "sale_fee": s["sale_fee"],
                "dividend_cost": s["dividend_cost"],
                "notes": s["notes"], "recorded_at": s["created_at"],
            } for s in by_lot.get(l["id"], [])],
        })

    return {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "counts": {"lots": len(out_lots), "sales": len(sales)},
        "lots": out_lots,
    }


def import_portfolio(payload: dict[str, Any], mode: str = "replace",
                     path: str | None = None) -> dict[str, int]:
    """Load a backup back in. mode='replace' wipes first; 'merge' adds to what is there."""
    if not isinstance(payload, dict) or payload.get("format") != BACKUP_FORMAT:
        raise HTTPException(400, "That does not look like a Stock Portfolio backup file.")
    if int(payload.get("version", 0)) > BACKUP_VERSION:
        raise HTTPException(400, "That backup was made by a newer version of this app.")

    raw_lots = payload.get("lots")
    if not isinstance(raw_lots, list):
        raise HTTPException(400, "The backup file has no 'lots' list.")

    # Validate everything through the same models the forms use, before touching
    # the database — a bad file must not leave a half-loaded portfolio behind.
    staged: list[tuple[LotIn, list[SaleIn]]] = []
    for i, rl in enumerate(raw_lots, 1):
        if not isinstance(rl, dict):
            raise HTTPException(400, f"Entry {i} in the backup is not a stock record.")
        try:
            lot = LotIn(**{k: rl.get(k) for k in LotIn.model_fields if rl.get(k) is not None})
        except Exception as exc:
            raise HTTPException(400, f"Entry {i} ({rl.get('symbol', '?')}) is not valid: "
                                     f"{_first_error(exc)}")
        sales: list[SaleIn] = []
        for j, rs in enumerate(rl.get("sales") or [], 1):
            try:
                sale = SaleIn(**{k: rs.get(k) for k in SaleIn.model_fields if rs.get(k) is not None})
            except Exception as exc:
                raise HTTPException(400, f"Sale {j} of entry {i} ({rl.get('symbol', '?')}) "
                                         f"is not valid: {_first_error(exc)}")
            if sale.sale_date < lot.purchase_date:
                raise HTTPException(400, f"Sale {j} of entry {i} ({lot.symbol}) is dated before "
                                         f"its purchase.")
            sales.append(sale)
        staged.append((lot, sales))

    with db(write=True, path=path) as conn:
        if mode == "replace":
            conn.execute("DELETE FROM sales")
            conn.execute("DELETE FROM lots")
        n_lots = n_sales = 0
        for lot, sales in staged:
            cur = conn.execute(
                """INSERT INTO lots (stock_name, symbol, broker, acct_last4, purchase_date,
                                     shares, price, fee, notes)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (lot.stock_name.strip() or lot.symbol, lot.symbol, lot.broker.strip(),
                 lot.acct_last4, lot.purchase_date, lot.shares, lot.price, lot.fee,
                 lot.notes.strip()))
            n_lots += 1
            for s in sales:
                conn.execute(
                    """INSERT INTO sales (lot_id, sale_date, shares_sold, sale_price, sale_fee,
                                          dividend_cost, notes)
                       VALUES (?,?,?,?,?,?,?)""",
                    (cur.lastrowid, s.sale_date, s.shares_sold, s.sale_price, s.sale_fee, s.dividend_cost,
                     s.notes.strip()))
                n_sales += 1

    _history_cache.clear()
    return {"lots": n_lots, "sales": n_sales}


def _build_sample() -> None:
    """What a visitor sees before they change anything. Rebuilt at every start,
    so it always matches sample_portfolio.json."""
    os.makedirs(visitors.ROOT, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        try:
            os.unlink(visitors.sample_path() + suffix)
        except OSError:
            pass
    for saved in visitors.all_saved():      # portfolios saved by an older version
        try:
            upgrade_db(saved)
        except sqlite3.Error:
            print(f"could not upgrade {saved}", file=sys.stderr)
    init_db(visitors.sample_path())
    with open(os.path.join(HERE, "sample_portfolio.json")) as fh:
        import_portfolio(json.load(fh), path=visitors.sample_path())


def _first_error(exc: Exception) -> str:
    errs = getattr(exc, "errors", None)
    if callable(errs):
        try:
            e = errs()[0]
            return f"{e['loc'][-1]}: {e['msg']}"
        except Exception:
            pass
    return str(exc)[:120]


def write_snapshot(reason: str = "manual") -> str | None:
    """Save a timestamped copy on the server. Returns its filename."""
    data = export_portfolio()
    if not data["lots"]:
        return None
    os.makedirs(backup_dir(), exist_ok=True)
    # Millisecond precision plus a collision counter: two operations in the same
    # second must not overwrite each other's safety copy.
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    name = f"portfolio-{stamp}-{reason}.json"
    n = 1
    while os.path.exists(os.path.join(backup_dir(), name)):
        name = f"portfolio-{stamp}-{reason}-{n}.json"
        n += 1
    with open(os.path.join(backup_dir(), name), "w") as fh:
        json.dump(data, fh, indent=2)

    # Keep the directory from growing without bound.
    snaps = sorted(f for f in os.listdir(backup_dir()) if f.endswith(".json"))
    for old in snaps[:-KEEP_SNAPSHOTS]:
        try:
            os.unlink(os.path.join(backup_dir(), old))
        except OSError:
            pass
    return name


class RestoreIn(BaseModel):
    data: dict[str, Any]
    mode: str = "replace"


@app.get("/api/backup")
def api_backup():
    """Download the whole portfolio as one JSON file."""
    data = export_portfolio()
    body = json.dumps(data, indent=2)
    fname = f"portfolio-backup-{date.today().isoformat()}.json"
    return StreamingResponse(
        iter([body]),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.post("/api/restore")
def api_restore(body: RestoreIn):
    mode = body.mode if body.mode in ("replace", "merge") else "replace"
    before = export_portfolio()["counts"]
    snapshot = write_snapshot("before-restore")
    counts = import_portfolio(body.data, mode)
    return {"ok": True, "mode": mode, "restored": counts, "previous": before,
            "snapshot": snapshot}


@app.post("/api/clear")
def api_clear():
    """Delete every purchase and sale — after quietly saving a snapshot first."""
    snapshot = write_snapshot("before-clear")
    with db(write=True) as conn:
        n_sales = conn.execute("SELECT COUNT(*) AS n FROM sales").fetchone()["n"]
        n_lots = conn.execute("SELECT COUNT(*) AS n FROM lots").fetchone()["n"]
        conn.execute("DELETE FROM sales")
        conn.execute("DELETE FROM lots")
    _history_cache.clear()
    return {"ok": True, "deleted": {"lots": n_lots, "sales": n_sales}, "snapshot": snapshot}


@app.get("/api/snapshots")
def api_snapshots():
    """The automatic safety copies taken before a clear or restore."""
    if not os.path.isdir(backup_dir()):
        return {"snapshots": []}
    out = []
    for f in sorted(os.listdir(backup_dir()), reverse=True):
        if not f.endswith(".json"):
            continue
        p = os.path.join(backup_dir(), f)
        try:
            with open(p) as fh:
                meta = json.load(fh)
            out.append({
                "name": f,
                "exported_at": meta.get("exported_at"),
                "counts": meta.get("counts", {}),
                "size_kb": round(os.path.getsize(p) / 1024, 1),
            })
        except Exception:
            continue
    return {"snapshots": out}


@app.post("/api/snapshots/{name}/restore")
def api_restore_snapshot(name: str):
    safe = os.path.basename(name)                       # never escape the backup dir
    path = os.path.join(backup_dir(), safe)
    if not safe.endswith(".json") or not os.path.isfile(path):
        raise HTTPException(404, "That saved copy no longer exists.")
    with open(path) as fh:
        data = json.load(fh)
    write_snapshot("before-undo")
    counts = import_portfolio(data, "replace")
    return {"ok": True, "restored": counts, "from": safe}


class OpenIn(BaseModel):
    key: str


@app.post("/api/link")
def api_link():
    """The visitor's own key, for opening this portfolio on another device."""
    if not visitors.on():
        raise HTTPException(404, "Not found")
    with db(write=True):
        pass                    # the sample becomes theirs, so the link has something to open
    return {"key": visitors.visitor.get()}


# Beside the page rather than under /api/, so the cookie it sets gets the same
# browser path as the one the page itself sets.
@app.post("/open")
def open_link(body: OpenIn, req: Request, res: Response):
    key = visitors.valid(body.key)
    if not visitors.on() or not visitors.saved(key):
        raise HTTPException(404, "That private link does not open a portfolio any more.")
    _remember(res, req, key)
    return {"ok": True}


CSV_COLUMNS = [
    ("stock_name", "Stock Name"),
    ("symbol", "Symbol"),
    ("account_label", "Broker Account"),
    ("purchase_date", "Purchase Date"),
    ("shares", "Shares Purchased"),
    ("price", "Purchase Price"),
    ("open_basis", "Total Cost (shares still held)"),
    ("day_close", "Current Price"),
    ("day_change_per_share", "Daily Gain/Loss (per share)"),
    ("day_change_total", "Daily Gain/Loss"),
    ("unrealized_gain_pct", "Overall Gain/Loss %"),
    ("unrealized_gain", "Overall Gain/Loss"),
    ("shares_sold", "Shares Sold"),
    ("shares_remaining", "Shares Remaining"),
    ("market_value", "Market Value"),
    ("proceeds_total", "Total Sale Proceeds"),
    ("realized_gain", "Realized Gain/Loss"),
    ("short_term_gain", "Short Term Gain/Loss"),
    ("long_term_gain", "Long Term Gain/Loss"),
    ("term_if_sold_today", "Term If Sold Today"),
]

SALE_COLUMNS = [
    ("stock_name", "Stock Name"),
    ("symbol", "Symbol"),
    ("account_label", "Broker Account"),
    ("purchase_date", "Purchase Date"),
    ("purchase_price", "Purchase Price"),
    ("sale_date", "Sale Date"),
    ("shares_sold", "Shares Sold"),
    ("sale_price", "Sale Price"),
    ("sale_fee", "Transaction Cost"),
    ("dividend_cost", "Reinvested Dividends ($)"),
    ("proceeds", "Total Sale Proceeds"),
    ("cost_basis", "Cost Basis"),
    ("gain", "Gain/Loss"),
    ("days_held", "Days Held"),
    ("term", "Short/Long Term"),
]


@app.get("/api/export")
def api_export(what: str = "holdings"):
    data = load_portfolio()
    buf = io.StringIO()
    w = csv.writer(buf)
    if what == "sales":
        cols, rows = SALE_COLUMNS, data["sales"]
    else:
        cols, rows = CSV_COLUMNS, data["lots"]
    w.writerow([label for _, label in cols])
    for r in rows:
        w.writerow([_csv_cell(r.get(k)) for k, _ in cols])
    buf.seek(0)
    fname = f"portfolio_{what}_{date.today().isoformat()}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


def _csv_cell(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 4)
    return "" if v is None else v


# --------------------------------------------------------------------------
# Static site
# --------------------------------------------------------------------------


# Cloudflare fronts the public deploy and caches .css/.js for four hours,
# overriding the origin's Cache-Control. HTML is not cached (cf-cache-status
# DYNAMIC), so after a deploy a visitor gets the NEW page against the PREVIOUS
# build's stylesheet and script — observed live: age 2762s, the page asking for
# .skeleton rules the cached CSS did not have yet.
#
# Purging needs Cloudflare credentials this app does not have, so the fix is
# the one that needs nothing: give each build its own asset URL. A URL the edge
# has never seen cannot be served stale, and the old entry simply ages out.
def _asset_version() -> str:
    """Short digest of the files the page actually loads.

    Content-based, not a timestamp: rebuilding without editing anything keeps
    the same URL, so an unchanged deploy does not throw away a warm cache.
    """
    h = hashlib.sha256()
    for name in ("app.js", "styles.css", "favicon.svg"):
        try:
            with open(os.path.join(STATIC_DIR, name), "rb") as fh:
                h.update(fh.read())
        except OSError:
            # A missing asset is the page's problem to show, not a reason to
            # fail the whole route; it just does not contribute to the digest.
            continue
    return h.hexdigest()[:10]


@app.get("/")
def index(req: Request):
    with open(os.path.join(STATIC_DIR, "index.html"), encoding="utf-8") as fh:
        html = fh.read()
    v = _asset_version()
    # The URLs stay relative — only a query is appended — so the sub-path mount
    # behind the showcase keeps working exactly as before.
    for name in ("static/app.js", "static/styles.css", "static/favicon.svg"):
        html = html.replace(f'"{name}"', f'"{name}?v={v}"')
    res = HTMLResponse(html)
    if visitors.on():           # renewed on every visit, so a regular never loses it
        _remember(res, req, visitors.visitor.get() or visitors.new_key())
    return res


if visitors.on():
    _build_sample()

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8090)))
