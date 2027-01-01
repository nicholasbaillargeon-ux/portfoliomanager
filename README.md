# 📈 Stock Portfolio Manager

A simple, self-contained web app for tracking stock purchases and sales, with live
prices from Yahoo Finance and automatic short-term / long-term tax classification.

Everything lives in one folder. There is no cloud account, no login, and no
subscription — your data sits in a single file (`portfolio.db`) on your own computer.

---

## Opening the app

It is already running, all the time. Just open:

### **http://192.168.1.149:8100**

That works from any computer, tablet, or phone on the home network. Nothing needs to
be started first — the server boots with the machine and restarts itself if it ever
crashes.

> **If your browser says it can't connect,** make sure the address starts with
> `http://` and not `https://`. Some browsers silently upgrade to HTTPS; this app is
> plain HTTP on the local network only.

Bookmark it so it is one click away.

---

## Running it as a service (already set up)

The app is installed as the systemd service **`grandpa-app`**, enabled at boot.

```bash
sudo systemctl status  grandpa-app     # is it running?
sudo systemctl restart grandpa-app     # restart after changing app.py
sudo systemctl stop    grandpa-app     # stop it
sudo systemctl start   grandpa-app     # start it again
journalctl -u grandpa-app -f           # watch the live log
```

The unit file lives at `/etc/systemd/system/grandpa-app.service`, with a
version-controlled copy at `deploy/grandpa-app.service`. If you edit the copy in
`deploy/`, install it with:

```bash
sudo cp ~/grandpa_app/deploy/grandpa-app.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl restart grandpa-app
```

### Testing a change without disturbing the live app

```bash
cd ~/grandpa_app && ./run.sh          # http://localhost:8101
```

That runs a second copy on port 8101. Editing files in `static/` only needs a browser
reload; editing `app.py` needs `sudo systemctl restart grandpa-app` to reach the live
copy on 8100.

---

## What it tracks

Every purchase is entered as its own **lot**, so each block of shares keeps its own
purchase date and cost — which is what the tax rules actually care about.

| Item you asked for | Where it shows up |
| --- | --- |
| Stock name | "Stock" column (under the symbol) — searchable by name when adding |
| Stock symbol | "Stock" column, bold |
| How the overall market is doing | DJIA, S&P 500 and NASDAQ across the top: the level, and the points gained or lost |
| Broker trading account (e.g. *Fidelity Joint Brokerage ...4821*) | optional — "Broker Account" on the Lots/Holdings and Sales tabs |
| Stock purchase date | "Buy Date" |
| Number of shares purchased | "Shares Bought" |
| Stock purchase price | "Buy Price" |
| Stock transaction cost $$ | optional — included in "Total Cost"; sale costs show on the Sales tab |
| Stock price, and how it is doing today | "Current Price", with the move per share beneath it — refreshes every minute |
| Gain/loss today, in dollars | "Daily Gain/Loss" |
| Gain/loss since the purchase | "Overall Gain/Loss %" and "Overall Gain/Loss $" |
| Stock sale date | Sales tab, "Sale Date" |
| Stock sale price | Sales tab, "Sale Price" |
| Number of shares sold | "Shares Sold" |
| Number of shares remaining | "Shares Left" (reaches 0 when fully sold) |
| Total sale proceeds $$ | Sales tab, "Total Proceeds" (after the sale fee) |
| Stock gain / (loss) | "Overall Gain/Loss" while held, "Realized" once sold |
| Short Term (held ≤ 1 year) / Long Term (held > 1 year) | "Short / Long Term" pill on every sale, plus "Term Today" showing what a sale *today* would be |
| *(added)* Portfolio value over time | **📈 Value Over Time** tab — daily chart against money invested |

---

## Sample data

A **sample portfolio** is available to demonstrate every feature — 9 purchases
across 3 broker accounts, with winners, a loser, a partial sale, and two fully-sold
positions covering both Short Term and Long Term. It is *not* loaded by default;
run the command below when you want it.

The purchase and sale prices are the **real closing prices** from Yahoo Finance on
those dates, so the gains and losses are genuine.

```bash
cd ~/grandpa_app
uv run python sample_data.py           # load the sample stocks
uv run python sample_data.py --list    # print the portfolio in the terminal
uv run python sample_data.py --clear   # remove the samples again
```

**`--clear` only removes the sample rows.** They are tagged `[sample]` in their
notes, and anything you entered yourself is left alone — so it is safe to run even
after you have started adding your own stocks.

---

## How to use it

### Add a purchase
1. Click the **➕ Add a Purchase** tab.
2. In the **🔍 Search for a Stock** box, start typing a **company name** — you do not
   need to know the ticker symbol. Type `coca cola` and a list drops down:

   ```
   KO     The Coca-Cola Company               NYSE · Equity
   KOF    Coca-Cola FEMSA, S.A.B. de C.V.     NYSE · Equity
   COKE   Coca-Cola Consolidated, Inc.        NASDAQ · Equity
   ```

   Click the right one (or use ↑ ↓ and press Enter). The symbol, full company name,
   and today's price all fill in automatically.
3. Fill in the broker account and the **purchase date**.
4. The **purchase price fills itself in with what that stock actually closed at on
   that date** — you don't have to look it up. Type over it if you paid something
   different (a limit order, an intraday fill); once you type, the app stops
   changing it.
5. Enter the shares and any commission. The blue box shows your total cost before
   you save. Click **Save Purchase**.

> **Bought on a day the market was shut?** Say 5 October 2025 — that was a Sunday.
> The app uses the previous trading day's close (Friday 3 October, $258.02) and tells
> you so in plain words underneath the price box. Same for holidays: a Christmas Day
> purchase is priced from Christmas Eve.

> US-listed stocks are shown first, so you get NASDAQ's `AAPL` rather than a foreign
> cross-listing of the same company. If you already know the ticker, you can skip the
> search and type it straight into the **Stock Symbol** box — the name and price still
> fill themselves in. The **Edit** window has the same search box if you need to
> correct a symbol later.

The broker and account number stay filled in after saving, so entering several
stocks from the same account is quick.

### Record a sale
On the **Lots/Holdings** tab, click **Sell** next to the stock. The blue box previews the
proceeds, the gain or loss, and whether it is Short Term or Long Term *before* you
save it. Partial sales are fine — sell 40 of 100 shares and the remaining 60 keep
tracking normally. Sell the rest later and the row shows **Sold Out** with 0 left.

You can sell **more** shares than you bought, because reinvested dividends add shares.
The app asks once, in case it was a typing slip. The bought shares are used up first.
For those extra shares, fill in **Dividends Reinvested**:
enter the total dollars from the broker's statement and it counts as their cost, as it
does for taxes. Left at 0, everything received for those shares shows as gain. To add
it later, use **Change** on the Capital Gains tab. A sold-out stock has **Sell More**
for dividend shares sold later.

> The extra shares take the purchase's Short or Long Term label. For taxes, each
> reinvestment starts its own clock, so shares from the last year's dividends are
> Short Term. The broker's 1099-B has the exact split; to match it here, enter those
> reinvestments as their own purchases.

### Capital gains for the year
The **Capital Gains** tab is a year-by-year report of every sale, starting with
2026 (pick the year at the top). It is filled in from the sales you record, which
carry their purchase's date and price with them, so there is nothing to type twice.
Each row stacks the buy figure over the sell figure:

| Stock Symbol | Date (Buy / Sell) | Price (Buy / Sell) | Net (Cost / Proceeds) | Gain/Loss | ST/LT |
|---|---|---|---|---|---|

**Net** is the purchase cost with its fee over the sale proceeds after the fee, so
proceeds minus cost is the gain or loss. On January 1st the report turns over to
the new year by itself, even on a page left open; earlier years stay in the list.

Losses are shown in parentheses. The bottom of the report totals Short Term, Long
Term and the whole year. **Change** corrects a sale (date, shares, price, cost);
**Change the Purchase…** in that window opens the purchase for its buy date or
price. **Delete** removes a sale and puts its shares back in the holding.

### Print
The **Print** buttons on Lots/Holdings, Sales & Taxes and Capital Gains (or Ctrl+P)
print just the tab that is open: no menus, buttons or scorecards, always on a white
page even in dark mode. Holdings and Sales print landscape; the gains report fits
portrait.

### See the value over time
The **📈 Value Over Time** tab charts what the whole portfolio has been worth on
every trading day since your first purchase.

- The **blue line** is what everything is worth — your holdings at each day's closing
  price, *plus* cash you received from sales. Including the cash is deliberate: it
  means selling a stock doesn't make the line fall off a cliff.
- The **grey dashed line** is the money you put in. It steps up each time you buy and
  down each time you sell, so the gap between the two lines *is* your gain.
- **1M / 6M / 1Y / 5Y / All** picks the window. Hover (or focus the chart and use the
  ← → arrow keys) to read any day's exact figures.
- **Show as table** prints the same numbers as a table, if you'd rather read them
  than hover.

Prices are adjusted for stock splits and dividends, so a 4-for-1 split doesn't look
like a 75% crash. On a short window where the money-invested line would be far off
the bottom of the scale, it's left out so the value line isn't squashed flat — the
chart says so when that happens.

### Save, load, and clear
These three live together under **Portfolio file** on the right of the Lots/Holdings
toolbar. They act on the whole portfolio rather than on one row, and keeping them
in their own menu is deliberate — **Clear All** should not sit a pixel away from a
search box.

**Save Portfolio** downloads your entire portfolio — every purchase, every sale,
every broker account and note — as a single file in your Downloads folder, named
something like `portfolio-backup-2026-08-17.json`. Keep it anywhere: a USB stick,
email, cloud drive. It is the whole app's contents in one file.

**Load from a file** reads such a file back in. It asks first whether to **replace** what is
in the app or **add to** it, and shows you what the file contains before doing
anything.

**Clear All** deletes every purchase and sale. It is deliberately awkward: a
dialog tells you exactly how many records will go, and the delete button stays
greyed out until you tick "Yes, I want to delete everything."

**Nothing is ever lost in one click.** Before any clear or load, the app quietly
saves a dated copy of the current portfolio on the server, and offers an **↶ Undo**
button afterwards. Those safety copies live in `~/grandpa_app/backups/` (the last 20
are kept) and can be listed with:

```bash
curl -s http://192.168.1.149:8100/api/snapshots | python3 -m json.tool
```

> Save Portfolio is for *your* copy, kept wherever you like. The automatic snapshots
> are a safety net on the same machine — if the machine dies, only the file you saved
> yourself survives. Both are worth having.

### Fix a mistake
Click **Edit** on any row to change it, or **Delete This Purchase** to remove it
entirely. **Change Sale** on a row corrects a sale from it; the Sales and Capital
Gains tabs have **Change** and **Delete** on every sale. Any one field can be changed
by itself, and everything you leave alone stays as it was. Both sale windows also show
**The Purchase** (date, shares, price, transaction cost), so a wrong buy figure can be
fixed there. It is saved together with the sale, and every other sale from that
purchase is refigured too.

**Editing keeps everything in step.** Change the purchase date (or the stock) and
that day's actual close is shown for reference, but the saved price stays until you
type another. A panel at the bottom of the Edit window shows, before you save:

- the new total cost and cost per share
- how many shares would remain after the sales already recorded
- what the position would be worth at today's price
- **each recorded sale re-costed and re-classified** — and if changing the date
  flips a sale from Short Term to Long Term (or back), it says so in red
- whether a sale would end up dated before the purchase

Once saved, every derived
number updates together: the row, the scorecards, the Short/Long Term totals, the
Sales tab, and the value-over-time chart.

### Finding your way around
- **Tabs** carry a count, so you can see how many purchases and sales there are
  before opening a section. Arrow keys move between tabs once one is focused.
- **Lots/Holdings** counts both on its tab: 57/31 is 57 purchases (lots) of 31
  different stocks, sold-out ones included. Stocks are numbered 1 to 31 in A-Z order;
  every lot of a stock shares its number, and sorting or searching never changes it.
- **Column groups** head the table. The Holdings table is sixteen columns wide;
  the grey strip above the column names says what each run of columns is about
  (*The Purchase*, *Today*, *Since You Bought It*, *Shares*, *Sales & Taxes*).
  When the market has not opened yet today, *Today* names the day the prices are
  from instead.
- **The Stock column stays put** when you scroll sideways, so you never lose track
  of which row you are reading. The column names stay put when you scroll down.
- Stocks start in A to Z order; click **Stock** to reverse them. Click any other
  column heading to sort by it, and again to reverse. An arrow marks the column
  currently sorted.
- The search box filters by stock name or symbol.
- The Sales tab filters by year and by Short/Long Term — handy at tax time.
- **⤓ CSV** downloads the table as a spreadsheet file (opens in Excel).
- `Ctrl-P` prints a clean copy with the buttons hidden.

### Light and dark mode
The icon at the top right switches between them: click once for dark, click again
for light. The choice is remembered in that browser, so it survives a reload.

Until you choose, the app follows whatever your computer is set to — so on a
machine in dark mode it opens dark the first time, with no flash of white.

Dark mode is a *selected* theme rather than an inverted one. Every text-and-
background pair in it was checked for contrast (4.5:1 or better), and the chart's
two series are re-stepped for the dark surface: `#3987e5` for portfolio value and
`#898781` for money invested, which keep the two lines apart for a colourblind
reader as well. The light-mode pair stays `#2a78d6` / `#6f6f6a`. The cost line is
also dashed, so the two are never told apart by colour alone.

---

## Where the prices come from

| Number | Source | Adjusted? |
| --- | --- | --- |
| **Current Price** | Yahoo Finance most recent daily close; while the market is open, the current price | no |
| **Daily Gain/Loss** and the three markets | that price against the official close before it | no |
| **Purchase price** auto-filled from your purchase date | Yahoo Finance close on that day | **no** — the raw price actually traded, matching your brokerage statement |
| **Value Over Time** chart | Yahoo Finance daily closes | **yes** — split & dividend adjusted, so the line stays continuous |

Live prices are cached for 60 seconds and the open page refreshes itself every
minute; **↻ Refresh Prices** forces an immediate re-fetch. A past day's close never
changes, so those lookups are cached for an hour.

> The two adjustment settings are deliberate, not an oversight. Your *purchase price*
> should be the price you really paid. The *chart* needs adjusted prices because each
> lot stores a fixed share count — with raw prices a 4-for-1 split would draw as a 75%
> crash. For a dividend payer the two can differ by a couple of percent on older
> dates.

---

## How the numbers are figured

- **Cost basis** = (shares × purchase price) + transaction cost. The fee is part of
  what you paid, so it is included — this is how the IRS treats it.
- **Cost per share** = total cost ÷ shares. Used to split the basis on partial sales.
- **Total sale proceeds** = (shares sold × sale price) − sale transaction cost.
- **Realized gain/loss** = proceeds − cost basis of just the shares sold.
- **Market value** = closing price × shares still held.
- **Overall gain/loss** = market value − the cost basis of the shares still held. So
  **Total Cost + Overall Gain/Loss = Market Value**, on every row and in the totals.
  A stock with no price is left out of all three totals, and the page says so.
- **Total gain/loss** = unrealized gains − unrealized losses: up $1,000 on some
  stocks and down $100 on others is $900. Gains on shares already sold are on the
  Sales tab.
- **Daily gain/loss** = (closing price − previous close) × shares still held. For
  shares bought that same day it starts from the price you paid.
- **Short Term / Long Term** — held **more than 365 days** counts as Long Term,
  measured from purchase date to sale date. Anything else is Short Term.

> These figures are for your own record keeping. They do not account for wash sales,
> dividends, stock splits, or return-of-capital adjustments — check your broker's
> official 1099-B before filing taxes.

---

## Prices

Prices come from Yahoo Finance through the `yfinance` package. They are cached for
60 seconds so the app does not hammer the service, and the page refreshes itself
every minute while it is open. Click **↻ Refresh Prices** to force an update.

If the internet is down or a symbol is wrong, the price column shows `n/a` and
everything else — your costs, sales, and realized gains — keeps working normally.
An asterisk (`*`) next to a price means it is the last good value that was cached.

---

## The public copy

With `GRANDPA_VISITORS=<folder>` set, as it is on the showcase, every browser gets its
own private portfolio instead of sharing one. A visitor sees the sample stocks until
they change something; from then on their portfolio is a file of their own, named by a
random cookie. **Portfolio file → Copy my private link** opens it on another device.
Anyone holding that link can see and change the portfolio.

Portfolios nobody has opened for 30 days are cleared only if the folder fills up
(2,000 of them). One made like this is never cleared, and prints the key to put after
`#open=` in the address:

```bash
python visitors.py create backup.json
```

Without that setting, as on the home network, nothing here applies.

---

## Your data

Everything is stored in **`~/grandpa_app/portfolio.db`**, a standard SQLite file.

The easiest backup is the **💾 Save Portfolio** button, which hands you a single
readable file. To copy the raw database instead:

```bash
cp ~/grandpa_app/portfolio.db ~/portfolio-backup-$(date +%Y%m%d).db
```

Automatic safety copies taken before a clear or load live in
`~/grandpa_app/backups/`.

To start over, delete it — the app rebuilds an empty one on the next start.

---

## Testing

```bash
./tests/run_all.sh          # everything: correctness, performance, front end
uv run pytest tests/ -q     # just the correctness suite (~3 s)
uv run python tests/bench.py --lots 500
```

`run_all.sh` spins up a scratch server on port 8102 with a throwaway database, so it
never touches the live app or `portfolio.db`.

**344 checks:** 178 backend (pytest) + 166 front-end (jsdom driving the real
`app.js`). Covered: cost basis and fee handling, partial sales, short/long-term
boundaries at 364 / 365 / 366 days, portfolio totals reconciliation, every
validation and guard rail, CSV exports, concurrent read/write safety, restart
persistence, Yahoo-outage fallback, the search box end to end, and the chart —
its value/cash/cost maths, range windowing, tooltip, keyboard parity and
table view, plus save / load / clear — round-trip fidelity, malformed-file
rejection, atomic all-or-nothing loads, automatic snapshots and undo, and the
historical price lookup — weekends, market holidays, future dates, and never
overwriting a price you typed yourself; and edit-cascade — changing a purchase
date keeps the saved price, re-costs its sales and flips their tax term.

Performance at 500 lots (roughly 10× a realistic portfolio):

| | median | p95 |
| --- | --- | --- |
| `GET /api/portfolio` | 49 ms | 59 ms |
| `POST /api/lots` | 2 ms | 3 ms |
| CSV export | 23 ms | 26 ms |
| `GET /api/history` (full 8-year recompute) | 60 ms | 96 ms |
| `GET /api/history` (cached) | 2 ms | 3 ms |
| Symbol search (cached) | 1 ms | 2 ms |

At a realistic 40 lots the portfolio endpoint is **5 ms**. Live Yahoo calls add
~600 ms on a cold quote and ~150 ms on an uncached symbol search; both are cached
afterwards.

---

## Files

```
grandpa_app/
├── app.py              the server: database, calculations, Yahoo Finance, API
├── visitors.py         the public copy: one private portfolio per browser
├── sample_portfolio.json  the stocks a new visitor sees there
├── run.sh              manual start script (port 8101, for testing)
├── sample_data.py      load / clear the sample portfolio
├── backups/            automatic safety copies (before each clear or load)
├── pyproject.toml      dependencies (FastAPI, uvicorn, yfinance)
├── portfolio.db        your data (created on first run)
├── deploy/
│   └── grandpa-app.service   the systemd unit that keeps it always-on
├── tests/
│   ├── run_all.sh      one command to run every benchmark
│   ├── test_*.py       correctness suite (pytest)
│   ├── bench.py        performance benchmark
│   └── frontend.mjs    DOM tests that drive the real page
└── static/
    ├── index.html      the page
    ├── styles.css      the styling (light + dark tokens in one file)
    ├── favicon.svg     the app icon
    └── app.js          the interactive parts
```

Built with FastAPI + SQLite; the front end is plain HTML/CSS/JavaScript with no
build step, so any file can be edited and the change shows up on a page reload.

### A note on theming
`styles.css` declares its colours twice: once on `:root` (light) and once for dark
under **both** `:root[data-theme="dark"]` and a `prefers-color-scheme` media query
guarded by `:root:where(:not([data-theme="light"]))`. The duplication is on purpose
— the media query serves a viewer with no JavaScript, and the `data-theme` scope
has to beat it in both directions so an explicit choice of *light* still wins on a
dark-mode machine. A short inline script in `index.html` stamps `data-theme` before
the stylesheet paints, which is what stops the flash; `app.js` applies the same
thing again on load, because the DOM tests execute `app.js` and not inline page
scripts.
