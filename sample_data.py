"""
Load a sample portfolio so you can see the app working.

    uv run python sample_data.py           # add the sample stocks
    uv run python sample_data.py --clear   # remove them again
    uv run python sample_data.py --list    # show what is in the app now

Purchase and sale prices are the REAL closing prices from Yahoo Finance on those
dates, so every gain and loss you see is genuine.

Every sample row is tagged in its notes field with "[sample]", and --clear
removes only those rows — anything you entered yourself is left alone.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta

import urllib.error
import urllib.request
import json

BASE = "http://127.0.0.1:8100"
TAG = "[sample]"

# A deliberately varied portfolio: three broker accounts, winners and losers,
# long-term and short-term holdings, one partial sale, and two closed positions.
LOTS = [
    # symbol, name,                 broker,                      acct,   buy date,     shares, fee,  note
    ("AAPL", "Apple Inc.",          "Fidelity Joint Brokerage",  "4821", "2019-06-03", 100,  4.95, "long-term winner, still held"),
    ("KO",   "The Coca-Cola Company","Fidelity Joint Brokerage", "4821", "2021-03-15", 200,  4.95, "dividend holding"),
    ("MSFT", "Microsoft Corporation","Fidelity Joint Brokerage", "4821", "2022-01-10",  50,  0.00, "partially sold"),
    ("NVDA", "NVIDIA Corporation",  "Fidelity Joint Brokerage",  "4821", "2026-02-02",  40,  0.00, "recent buy, short term"),
    ("JNJ",  "Johnson & Johnson",   "Schwab Rollover IRA",       "9088", "2023-09-05",  75,  0.00, ""),
    ("T",    "AT&T Inc.",           "Schwab Rollover IRA",       "9088", "2018-04-02", 300,  6.95, "underwater"),
    ("INTC", "Intel Corporation",   "Schwab Rollover IRA",       "9088", "2026-03-10", 150,  0.00, "sold same year"),
    ("PG",   "Procter & Gamble",    "Vanguard Individual",       "3310", "2025-11-12",  60,  0.00, ""),
    ("DIS",  "The Walt Disney Company","Vanguard Individual",    "3310", "2024-05-20",  80,  0.00, "fully sold"),
]

# symbol, sale date, shares sold, fee
SALES = [
    ("MSFT", "2025-04-14",  20, 0.00),   # held > 1 year  -> Long Term
    ("DIS",  "2026-06-15",  80, 0.00),   # held > 1 year  -> Long Term, closes the lot
    ("INTC", "2026-07-01", 150, 0.00),   # held < 1 year  -> Short Term, closes the lot
]


def http(method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or "null")
    except urllib.error.HTTPError as e:
        detail = e.read().decode()[:200]
        raise SystemExit(f"  ! {method} {path} failed ({e.code}): {detail}")
    except urllib.error.URLError as e:
        raise SystemExit(
            f"  ! Cannot reach the app at {BASE} — is it running?\n"
            f"    Start it with:  sudo systemctl start grandpa-app\n"
            f"    ({e.reason})")


def close_on(symbol: str, day: str) -> float | None:
    """The actual closing price on `day` (or the next trading day after it)."""
    import yfinance as yf

    start = datetime.strptime(day, "%Y-%m-%d")
    hist = yf.Ticker(symbol).history(
        start=start.strftime("%Y-%m-%d"),
        end=(start + timedelta(days=8)).strftime("%Y-%m-%d"),
        interval="1d",
    )
    if hist is None or hist.empty:
        return None
    closes = hist["Close"].dropna()
    return round(float(closes.iloc[0]), 2) if len(closes) else None


def cmd_add() -> int:
    print(f"Loading sample portfolio into {BASE}\n")
    existing = {l["symbol"] for l in http("GET", "/api/portfolio")["lots"]}

    ids: dict[str, int] = {}
    for symbol, name, broker, acct, buy_date, shares, fee, note in LOTS:
        if symbol in existing:
            print(f"  - {symbol:5} already present, skipping")
            continue
        price = close_on(symbol, buy_date)
        if price is None:
            print(f"  ! {symbol:5} no price data for {buy_date}, skipping")
            continue
        r = http("POST", "/api/lots", {
            "symbol": symbol, "stock_name": name, "broker": broker,
            "acct_last4": acct, "purchase_date": buy_date,
            "shares": shares, "price": price, "fee": fee,
            "notes": f"{TAG} {note}".strip(),
        })
        ids[symbol] = r["id"]
        print(f"  + {symbol:5} {shares:>4g} shares @ ${price:>8,.2f} on {buy_date}"
              f"  ({broker} ...{acct})")

    print()
    for symbol, sale_date, shares, fee in SALES:
        if symbol not in ids:
            continue
        price = close_on(symbol, sale_date)
        if price is None:
            print(f"  ! {symbol:5} no price data for {sale_date}, skipping sale")
            continue
        http("POST", f"/api/lots/{ids[symbol]}/sales", {
            "sale_date": sale_date, "shares_sold": shares,
            "sale_price": price, "sale_fee": fee, "notes": TAG,
        })
        print(f"  + SOLD {symbol:5} {shares:>4g} shares @ ${price:>8,.2f} on {sale_date}")

    print()
    return cmd_list()


def cmd_clear() -> int:
    d = http("GET", "/api/portfolio")
    targets = [l for l in d["lots"] if TAG in (l.get("notes") or "")]
    if not targets:
        print("No sample rows found — nothing to remove.")
        return 0
    for l in targets:
        http("DELETE", f"/api/lots/{l['id']}")
        print(f"  - removed {l['symbol']} ({l['purchase_date']})")
    kept = len(d["lots"]) - len(targets)
    print(f"\nRemoved {len(targets)} sample purchase(s)."
          f"{f' Kept {kept} of your own.' if kept else ''}")
    return 0


def cmd_list() -> int:
    d = http("GET", "/api/portfolio")
    if not d["lots"]:
        print("The portfolio is empty.")
        return 0

    t = d["totals"]
    print(f"{'SYMBOL':<7}{'ACCOUNT':<35}{'BOUGHT':<12}{'SHARES':>8}{'COST':>12}"
          f"{'PRICE':>10}{'VALUE':>13}{'GAIN/LOSS':>14}  TERM")
    print("-" * 126)
    for l in d["lots"]:
        px = f"${l['live_price']:,.2f}" if l["live_price"] is not None else "n/a"
        val = f"${l['market_value']:,.2f}" if l["market_value"] is not None else "—"
        # A closed lot has no unrealized exposure left, so show what it actually
        # made when it was sold.
        g = l["realized_gain"] if l["is_closed"] else l["unrealized_gain"]
        gain = f"{'+' if g >= 0 else '-'}${abs(g):,.2f}" if g is not None else "—"
        term = "SOLD OUT" if l["is_closed"] else l["term_if_sold_today"]
        print(f"{l['symbol']:<7}{l['account_label']:<35}{l['purchase_date']:<12}"
              f"{l['shares_remaining']:>8g}{l['total_cost']:>12,.2f}{px:>10}{val:>13}"
              f"{gain:>14}  {term}")

    if d["sales"]:
        print(f"\n{'SALES':<7}{'SOLD':<12}{'SHARES':>8}{'PRICE':>10}{'PROCEEDS':>13}"
              f"{'GAIN/LOSS':>14}{'HELD':>8}  TERM")
        print("-" * 100)
        for s in d["sales"]:
            print(f"{s['symbol']:<7}{s['sale_date']:<12}{s['shares_sold']:>8g}"
                  f"{s['sale_price']:>10,.2f}{s['proceeds']:>13,.2f}"
                  f"{format(s['gain'], '+,.2f'):>14}"
                  f"{str(s['days_held']) + 'd':>8}  {s['term']}")

    print(f"\n  Market value      {t['market_value']:>15,.2f}")
    print(f"  Unrealized        {t['unrealized_gain']:>+15,.2f}")
    print(f"  Realized          {t['realized_gain']:>+15,.2f}"
          f"   (short {t['short_term_gain']:+,.2f} / long {t['long_term_gain']:+,.2f})")
    print(f"  Total gain/loss   {t['total_gain']:>+15,.2f}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clear", action="store_true", help="remove the sample rows")
    ap.add_argument("--list", action="store_true", help="show the current portfolio")
    ap.add_argument("--url", default=BASE, help=f"app address (default {BASE})")
    a = ap.parse_args()
    BASE = a.url.rstrip("/")
    sys.exit(cmd_clear() if a.clear else cmd_list() if a.list else cmd_add())
