/* Grandpa's Stock Portfolio Manager — front end */

const $ = (id) => document.getElementById(id);
let DATA = { lots: [], sales: [], totals: {}, accounts: [] };
let sortState = { holdings: { key: "symbol", dir: 1 }, sales: { key: "sale_date", dir: -1 } };

/* ------------------------------------------------------------ formatting */

const usd = (v, dash = "—") =>
  v === null || v === undefined || Number.isNaN(v)
    ? dash
    : (v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const usdSigned = (v) =>
  v === null || v === undefined || Number.isNaN(v)
    ? "—"
    : (v >= 0 ? "+$" : "-$") + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const num = (v, d = 4) =>
  v === null || v === undefined || Number.isNaN(v)
    ? "—"
    // A real but tiny share count must not read as "0".
    : Number(v).toLocaleString("en-US", { maximumFractionDigits: d === 4 && v && Math.abs(v) < 0.00005 ? 6 : d });

const pct = (v) => (v === null || v === undefined || Number.isNaN(v) ? "" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`);

const cls = (v) => (v === null || v === undefined ? "muted" : v > 0 ? "pos" : v < 0 ? "neg" : "");

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/** Today in the VIEWER's timezone. toISOString() gives the UTC date, which is
    already tomorrow for the Americas late in the evening — that made the purchase
    date default to a future day and the price lookup rightly refuse it. */
function todayISO() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

const prettyDate = (iso) => {
  if (!iso) return "—";
  const [y, m, d] = iso.split("-");
  return `${m}/${d}/${y}`;
};

/* ------------------------------------------------- back to the showcase */

/**
 * Where the showcase lives, or null when there isn't one.
 *
 * The page cannot be told this by the server: behind the combined showcase,
 * nginx strips the /portfolio-manager/app/ prefix, so the app only ever sees
 * "/" either way. The BROWSER is the only one holding the real path, which is
 * why this is decided here and not in app.py.
 *
 * Served standalone the path is "/" and this app owns the root, so a link to
 * "/" would reload the page rather than go anywhere — hence null. Served under
 * any prefix, something else owns the root, and that something is the showcase.
 */
function showcaseHref(pathname = location.pathname) {
  const p = String(pathname || "/");
  return p === "/" || p === "" ? null : "/";
}

function wireShowcaseLink() {
  const a = $("showcaseLink");
  if (!a) return;
  const href = showcaseHref();
  if (!href) return;              // standalone: leave it hidden
  a.href = href;
  a.hidden = false;
}

/* ----------------------------------------------------------------- theme */

/**
 * Light / dark. The chosen theme is stamped on <html data-theme> — the same
 * attribute an inline <script> in index.html sets before first paint — and
 * remembered per browser. With nothing remembered we follow the OS setting,
 * so the first visit already looks right.
 */
const THEME_KEY = "gp-theme";

function storedTheme() {
  try {
    const v = localStorage.getItem(THEME_KEY);
    return v === "light" || v === "dark" ? v : null;
  } catch (e) {
    return null;                        // private mode / blocked storage
  }
}

function systemTheme() {
  try {
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  } catch (e) {
    return "light";
  }
}

/** Read a themed custom property, falling back to the light value. */
function themeColor(name, fallback) {
  try {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  } catch (e) {
    return fallback;
  }
}

/** The chart's SVG reads the CSS variables directly; the legend and tooltip
    swatches are inline styles, so they need re-reading when the theme flips. */
function syncChartColors() {
  CHART.COLORS.value = themeColor("--series-value", "#2a78d6");
  CHART.COLORS.cost = themeColor("--series-cost", "#6f6f6a");
  SERIES[0].color = CHART.COLORS.value;
  SERIES[1].color = CHART.COLORS.cost;
}

function applyTheme(theme, persist = false) {
  const next = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", next);
  if (persist) {
    try { localStorage.setItem(THEME_KEY, next); } catch (e) {}
  }
  const btn = $("themeBtn");
  if (btn) {
    const to = next === "dark" ? "light" : "dark";
    btn.setAttribute("aria-pressed", String(next === "dark"));
    btn.setAttribute("aria-label", `Switch to ${to} mode`);
    btn.title = `Switch to ${to} mode`;
  }
  syncChartColors();
  // The SVG is static markup, so redraw it to pick up the new swatch colours.
  if (CHART.data && !$("tab-chart").hidden) renderChart();
  return next;
}

function currentTheme() {
  return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
}

function toast(msg, isErr = false) {
  const t = $("toast");
  t.textContent = msg;
  t.className = "show" + (isErr ? " err" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.className = ""), isErr ? 5000 : 2600);
}

/* ------------------------------------------------------------------- API */

/**
 * Make a request path relative to wherever this page is actually served from.
 * Call sites keep writing "/api/portfolio" because that reads as the route it
 * is; dropping the leading slash is what lets the same build serve standalone
 * at "/" and behind the showcase proxy at "/portfolio-manager/app/".
 */
const url = (path) => String(path).replace(/^\//, "");

/**
 * How many requests are in flight. Incremented in api() rather than at each
 * call site, so a new endpoint cannot forget to show that it is working — and
 * a failed request still decrements, because the finally block owns it.
 */
let inflight = 0;

function setBusy(delta) {
  inflight = Math.max(0, inflight + delta);
  const bar = $("loadbar");
  if (bar) bar.hidden = inflight === 0;
}

async function api(path, opts = {}) {
  setBusy(1);
  try {
    return await apiRaw(path, opts);
  } finally {
    setBusy(-1);
  }
}

async function apiRaw(path, opts = {}) {
  const res = await fetch(url(path), {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!res.ok) {
    let msg = `Error ${res.status}`;
    try {
      const j = await res.json();
      if (typeof j.detail === "string") msg = j.detail;
      else if (Array.isArray(j.detail)) msg = j.detail.map((d) => `${d.loc?.slice(-1)[0]}: ${d.msg}`).join("; ");
    } catch (_) {}
    throw new Error(msg);
  }
  return res.status === 204 ? null : res.json();
}

let firstLoadDone = false;

async function load(refresh = false) {
  const btn = $("refreshBtn");
  btn.disabled = true;
  btn.textContent = refresh ? "↻ Refreshing…" : btn.textContent;
  if (!firstLoadDone) renderSkeleton();
  loadMarkets(refresh);
  try {
    DATA = await api(`/api/portfolio${refresh ? "?refresh=true" : ""}`);
    firstLoadDone = true;
    render();
    // Keep the chart in step with the table. The server caches history by a
    // portfolio fingerprint, so an unchanged portfolio costs a few milliseconds.
    if (CHART.data && !$("tab-chart").hidden) loadHistory(CHART.range);
    else if (CHART.data) CHART.data = null;
  } catch (e) {
    toast(e.message, true);
    // A first load that failed must not leave the skeleton up pretending to be
    // data that is still coming — clear to the real empty state.
    if (!firstLoadDone) {
      $("cards").innerHTML = "";
      $("holdingsBody").innerHTML = "";
      $("holdingsEmpty").hidden = false;
      $("holdingsTable").parentElement.hidden = true;
      $("asof").textContent = "Could not reach the price feed";
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "↻ Refresh Prices";
  }
}

/* ------------------------------------------------------------- skeletons */

/**
 * The shape of the page before any data exists. Only ever drawn once, for the
 * first load: a refresh already has real figures on screen and replacing them
 * with grey boxes would be a downgrade, not feedback.
 */
function renderSkeleton() {
  $("cards").innerHTML = Array.from({ length: 5 }, (_, i) =>
    `<div class="card${i < 2 ? " card-hero" : ""}">
       <div class="label skeleton">Loading</div>
       <div class="value skeleton">$000,000.00</div>
       <div class="sub skeleton">loading</div>
     </div>`).join("");

  const cols = $("holdingsTable").querySelectorAll("thead tr:not(.colgroups) th").length;
  $("holdingsBody").innerHTML = Array.from({ length: 5 }, () =>
    `<tr>${Array.from({ length: cols },
      (_, c) => `<td${c === 0 ? ' class="ta-l"' : ""}><span class="skeleton">0,000.00</span></td>`).join("")}</tr>`
  ).join("");
  $("holdingsEmpty").hidden = true;
  $("holdingsTable").parentElement.hidden = false;
}

/* ---------------------------------------------------------------- render */

function render() {
  $("asof").textContent = "Prices as of " + DATA.as_of;
  renderCards();
  renderPrivate();
  renderGains(); // before the counts: it settles which tax year they count
  renderTabCounts();
  renderHoldings();
  renderSales();
  const dl = $("brokerList");
  dl.innerHTML = [...new Set(DATA.lots.map((l) => l.broker).filter(Boolean))]
    .map((b) => `<option value="${esc(b)}">`)
    .join("");
}

/** "Today" when the latest prices are from today, otherwise the day they are
    from: on a Sunday the move on screen is Friday's, and should say so. */
function sessionLabel(iso) {
  if (!iso || iso === todayISO()) return "Today";
  return new Date(iso + "T00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
}

/** The trading day written out in full: "Friday, Dec 18". Always the date, even
    when that day is today: the owner asked for the date on this card. */
function dayLongLabel(iso) {
  return new Date((iso || todayISO()) + "T00:00").toLocaleDateString("en-US", { weekday: "long", month: "short", day: "numeric" });
}

function renderMarkets(markets) {
  $("markets").innerHTML = markets
    .map((m) => {
      const rail = m.change > 0 ? " is-pos" : m.change < 0 ? " is-neg" : "";
      const level = (v) => v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      const move = m.change == null ? "No price right now"
        : `${m.change >= 0 ? "+" : "-"}${level(Math.abs(m.change))} (${pct(m.change_pct)})`;
      return `<div class="market card${rail}" title="${esc(m.full_name)}">
        <div class="label">${esc(m.name)}</div>
        <div class="value">${m.value == null ? "—" : level(m.value)}</div>
        <div class="move ${cls(m.change)}">${move}
          <span class="when">${m.change == null ? "" : sessionLabel(m.date)}</span></div>
      </div>`;
    })
    .join("");
}

/** Separate from the portfolio so a slow or missing index never holds it up. */
async function loadMarkets(refresh = false) {
  try {
    renderMarkets((await api(`/api/markets${refresh ? "?refresh=true" : ""}`)).markets);
  } catch (e) {
    if (!$("markets").querySelector(".move")) $("markets").innerHTML = "";
  }
}

function renderCards() {
  const t = DATA.totals;
  const day = sessionLabel(t.session_date);
  const missing = t.unpriced?.length ? ` · no price for ${esc(t.unpriced.join(", "))}, not counted` : "";
  // The first two tiles are the headline figures and are rendered wider: a flat
  // grid of equal tiles gives the reader nothing to land on first.
  const cards = [
    {
      label: "Market Value",
      value: usd(t.market_value),
      sub: `${usd(t.cost_open)} invested ${t.unrealized_gain < 0 ? "−" : "+"} ${usd(Math.abs(t.unrealized_gain))} ${t.unrealized_gain < 0 ? "loss" : "gain"}${missing}`,
      hero: true, key: true,
    },
    {
      label: "Total Gain / Loss",
      value: usdSigned(t.unrealized_gain),
      sub: `gains minus losses${t.unrealized_gain_pct != null ? ` · ${pct(t.unrealized_gain_pct)}` : ""}`,
      color: cls(t.unrealized_gain), hero: true,
    },
    // The day's net result: every holding's gain that day minus every loss.
    { label: dayLongLabel(t.session_date), value: usdSigned(t.day_change_total), color: cls(t.day_change_total) },
    { label: "Unrealized Gains", value: usd(t.unrealized_gains), sub: `${t.lots_up} purchase(s) up`, color: cls(t.unrealized_gains) },
    { label: "Unrealized Losses", value: usd(t.unrealized_losses), sub: `${t.lots_down} purchase(s) down`, color: cls(t.unrealized_losses) },
  ];

  $("cards").innerHTML = cards
    .map((c) => {
      const rail = c.key ? " is-key" : c.color === "pos" ? " is-pos" : c.color === "neg" ? " is-neg" : "";
      return `<div class="card${c.hero ? " card-hero" : ""}${rail}">
        <div class="label">${c.label}</div>
        <div class="value ${c.color || ""}">${c.value}</div>
        <div class="sub">${c.sub || "&nbsp;"}</div>
      </div>`;
    })
    .join("");
}

/** On the public copy every visitor has their own portfolio: say so while it is
    still the sample, and offer the link that opens it on another device. */
function renderPrivate() {
  $("sampleNote").hidden = !DATA.sample;
  $("linkBtn").hidden = !DATA.private;
}

async function copyPrivateLink() {
  try {
    const { key } = await api("/api/link", { method: "POST" });
    const link = `${location.origin}${location.pathname}#open=${key}`;
    try {
      await navigator.clipboard.writeText(link);
      toast("Link copied. Anyone who has it can see and change this portfolio.");
    } catch (_) {
      prompt("Your private link. Anyone who has it can see and change this portfolio.", link);
    }
    load();
  } catch (e) {
    toast(e.message, true);
  }
}

/** The key travels after the #, which browsers never send, so it stays out of
    every server log. It is dropped from the address bar once used, so copying
    the address later does not hand the portfolio over. */
async function openPrivateLink() {
  const key = (location.hash.match(/^#open=([0-9a-f]{32})$/) || [])[1];
  if (!key) return;
  history.replaceState(null, "", location.pathname + location.search);
  try {
    await api("/open", { method: "POST", body: JSON.stringify({ key }) });
  } catch (e) {
    toast(e.message, true);
  }
}

/** Row counts on the tabs, so a section's size is visible before you open it. */
function renderTabCounts() {
  const set = (id, n) => { const el = $(id); if (el) el.textContent = n ? String(n) : ""; };
  // Lots over holdings: "57/31" is 57 purchases of 31 different stocks.
  const lots = DATA.lots.length, stocks = stockNumbers().size;
  set("countHoldings", lots && `${lots}/${stocks}`);
  $("countHoldings").title = `${lots} lot(s) of ${stocks} different stock(s)`;
  set("countSales", DATA.sales.length);
  set("countGains", DATA.sales.filter((s) => s.sale_date.startsWith(gainsYear())).length);
}

/** Each stock's number, 1 to however many there are, in A-Z order. Taken from the
    whole portfolio, so sorting or searching the table never renumbers a stock,
    and every lot of one stock carries the same number. */
function stockNumbers() {
  const symbols = [...new Set(DATA.lots.map((l) => l.symbol))].sort((a, b) => a.localeCompare(b));
  return new Map(symbols.map((s, i) => [s, i + 1]));
}

function sortRows(rows, state) {
  const { key, dir } = state;
  return [...rows].sort((a, b) => {
    let x = a[key], y = b[key];
    if (x === null || x === undefined) return 1;
    if (y === null || y === undefined) return -1;
    if (typeof x === "string") return x.localeCompare(y) * dir;
    return (x - y) * dir;
  });
}

function renderHoldings() {
  const q = $("hFilter").value.trim().toLowerCase();
  const show = $("hShow").value;
  let rows = DATA.lots.filter((l) => {
    if (show === "open" && l.is_closed) return false;
    if (show === "closed" && !l.is_closed) return false;
    if (!q) return true;
    return `${l.symbol} ${l.stock_name} ${l.account_label} ${l.notes}`.toLowerCase().includes(q);
  });
  rows = sortRows(rows, sortState.holdings);
  const numbers = stockNumbers();

  $("holdingsEmpty").hidden = DATA.lots.length > 0;
  $("holdingsTable").parentElement.hidden = DATA.lots.length === 0;

  $("dayGroup").textContent = sessionLabel(DATA.totals.session_date);
  $("holdingsBody").innerHTML = rows
    .map((l) => {
      const priceCell =
        l.day_close == null
          ? `<span class="muted" title="${esc(l.quote_error || "no data")}">n/a</span>`
          : usd(l.day_close) + (l.quote_stale ? ' <span class="muted" title="cached">*</span>' : "");
      const move = l.day_change_per_share;
      // A sold-out row has nothing left to gain or lose; a dash says that
      // better than a column of zeros.
      const held = (v, show) => (l.is_closed ? "—" : show(v));
      const tone = (v) => (l.is_closed ? "muted" : cls(v));
      return `<tr class="${l.is_closed ? "closed" : ""}">
        <td class="ta-l"><span class="stock-no">${numbers.get(l.symbol)}.</span> <span class="sym">${esc(l.symbol)}</span><br><span class="name">${esc(l.stock_name)}</span></td>
        <td class="ta-l">${esc(l.account_label)}</td>
        <td>${prettyDate(l.purchase_date)}</td>
        <td>${num(l.shares)}</td>
        <td>${usd(l.price)}</td>
        <td>${usd(l.open_basis)}${l.shares_sold ? `<div class="name">of ${usd(l.total_cost)} paid</div>` : ""}</td>
        <td>${priceCell}${move == null ? "" : `<div class="move ${cls(move)}">${usdSigned(move)} (${pct(l.day_change_pct)})</div>`}</td>
        <td class="${tone(l.day_change_total)}">${held(l.day_change_total, usdSigned)}</td>
        <td class="${tone(l.unrealized_gain_pct)}">${held(l.unrealized_gain_pct, (v) => pct(v) || "—")}</td>
        <td class="${tone(l.unrealized_gain)}">${held(l.unrealized_gain, usdSigned)}</td>
        <td>${usd(l.market_value)}</td>
        <td>${l.shares_sold ? `<a href="#" class="btn-ghost" data-sales="${l.id}">${num(l.shares_sold)}</a>${l.extra_shares ? `<div class="name">${num(l.extra_shares)} from dividends</div>` : ""}` : "0"}</td>
        <td><strong>${num(l.shares_remaining)}</strong></td>
        <td class="${cls(l.realized_gain)}">${l.shares_sold ? usdSigned(l.realized_gain) : "—"}</td>
        <td>${
          l.is_closed
            ? '<span class="pill pill-closed">Sold Out</span>'
            : `<span class="pill ${l.term_if_sold_today === "Long Term" ? "pill-long" : "pill-short"}"
                 title="${l.days_held_to_date} days held">${l.term_if_sold_today}</span>`
        }</td>
        <td style="white-space:nowrap">
          ${l.is_closed
            ? `<button class="btn-sm" data-sell="${l.id}" title="Sell shares that came from reinvested dividends">Sell More</button>`
            : `<button class="btn-sm btn-primary" data-sell="${l.id}">Sell</button>`}
          ${l.sales.length ? `<button class="btn-sm" data-changesale="${l.id}" title="Correct the date, shares, price or transaction cost of a sale">Change Sale</button>` : ""}
          <button class="btn-sm" data-edit="${l.id}" title="Correct the purchase">Edit</button>
        </td>
      </tr>`;
    })
    .join("");

  // Total cost + overall gain must equal market value, so a stock with no price
  // is left out of all three rather than counted in one of them.
  const priced = rows.filter((r) => r.market_value != null);
  const sum = (f) => priced.reduce((a, r) => a + (f(r) || 0), 0);
  const cost = sum((r) => r.open_basis);
  const gain = sum((r) => r.unrealized_gain);
  const dayTotal = sum((r) => r.day_change_total);
  const realized = rows.reduce((a, r) => a + r.realized_gain, 0);
  const skipped = rows.length - priced.length;
  $("holdingsFoot").innerHTML = rows.length
    ? `<tr>
        <td class="ta-l">${rows.length} row(s)${skipped ? `<div class="name">${skipped} with no price, not counted</div>` : ""}</td>
        <td></td><td></td><td></td><td></td>
        <td>${usd(cost)}</td>
        <td></td>
        <td class="${cls(dayTotal)}">${usdSigned(dayTotal)}</td>
        <td class="${cls(gain)}">${cost ? pct((gain / cost) * 100) : ""}</td>
        <td class="${cls(gain)}">${usdSigned(gain)}</td>
        <td>${usd(sum((r) => r.market_value))}</td>
        <td></td><td></td>
        <td class="${cls(realized)}">${usdSigned(realized)}</td>
        <td></td><td></td>
      </tr>`
    : "";
}

function renderSales() {
  const term = $("sTerm").value;
  const year = $("sYear").value;

  const years = [...new Set(DATA.sales.map((s) => s.sale_date.slice(0, 4)))].sort().reverse();
  const sel = $("sYear");
  if (sel.dataset.years !== years.join(",")) {
    sel.dataset.years = years.join(",");
    sel.innerHTML = `<option value="all">All years</option>` + years.map((y) => `<option value="${y}">${y}</option>`).join("");
    sel.value = year && (year === "all" || years.includes(year)) ? year : "all";
  }

  let rows = DATA.sales.filter(
    (s) => (term === "all" || s.term === term) && (sel.value === "all" || s.sale_date.startsWith(sel.value))
  );
  rows = sortRows(rows, sortState.sales);

  $("salesEmpty").hidden = DATA.sales.length > 0;
  $("salesTable").parentElement.hidden = DATA.sales.length === 0;

  $("salesBody").innerHTML = rows
    .map(
      (s) => `<tr>
      <td class="ta-l"><span class="sym">${esc(s.symbol)}</span><br><span class="name">${esc(s.stock_name)}</span></td>
      <td class="ta-l">${esc(s.account_label)}</td>
      <td>${prettyDate(s.purchase_date)}</td>
      <td>${usd(s.purchase_price)}</td>
      <td>${prettyDate(s.sale_date)}</td>
      <td>${num(s.shares_sold)}</td>
      <td>${usd(s.sale_price)}</td>
      <td>${usd(s.sale_fee)}</td>
      <td>${usd(s.proceeds)}</td>
      <td>${usd(s.cost_basis)}</td>
      <td class="${cls(s.gain)}">${usdSigned(s.gain)}<div class="name">${pct(s.gain_pct)}</div></td>
      <td>${num(s.days_held, 0)}</td>
      <td><span class="pill ${s.term === "Long Term" ? "pill-long" : "pill-short"}">${s.term}</span></td>
      <td style="white-space:nowrap">
        <button class="btn-sm" data-editsale="${s.id}">Change</button>
        <button class="btn-sm btn-danger" data-delsale="${s.id}">Delete</button>
      </td>
    </tr>`
    )
    .join("");

  const sum = (f) => rows.reduce((a, r) => a + (f(r) || 0), 0);
  const st = rows.filter((r) => r.term === "Short Term").reduce((a, r) => a + r.gain, 0);
  const lt = rows.filter((r) => r.term === "Long Term").reduce((a, r) => a + r.gain, 0);
  $("salesFoot").innerHTML = rows.length
    ? `<tr>
        <td class="ta-l">${rows.length} sale(s)</td><td></td><td></td><td></td><td></td>
        <td>${num(sum((r) => r.shares_sold))}</td><td></td>
        <td>${usd(sum((r) => r.sale_fee))}</td>
        <td>${usd(sum((r) => r.proceeds))}</td>
        <td>${usd(sum((r) => r.cost_basis))}</td>
        <td class="${cls(sum((r) => r.gain))}">${usdSigned(sum((r) => r.gain))}</td>
        <td></td>
        <td class="ta-l" style="white-space:normal">
          <span class="pill pill-short">Short ${usdSigned(st)}</span>
          <span class="pill pill-long">Long ${usdSigned(lt)}</span>
        </td>
        <td></td>
      </tr>`
    : "";
}

/* -------------------------------------------------------- capital gains */

/* One tax year of sales, starting with 2026: the year the app began keeping
   them. Each row is a recorded sale, carrying its purchase's date and price, so
   selling shares on the Holdings tab is all it takes to fill this in. */

const GAINS_FIRST_YEAR = 2026;

/** Accounting style for a tax report: losses in parentheses. */
const usdAcct = (v) =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : v < 0 ? `(${usd(-v)})` : usd(v);

const currentGainsYear = () => String(Math.max(GAINS_FIRST_YEAR, +todayISO().slice(0, 4)));

/** The year that was current at the last render, so a change can be noticed. */
let gainsNow = null;

function gainsYears() {
  const now = currentGainsYear();
  const ys = new Set([String(now)]);
  for (const s of DATA?.sales || []) {
    const y = s.sale_date.slice(0, 4);
    if (+y >= GAINS_FIRST_YEAR) ys.add(y);
  }
  return [...ys].sort().reverse();
}

/** The year picked in the report, defaulting to this year. */
function gainsYear() {
  const v = $("gYear").value;
  return v || currentGainsYear();
}

/** On January 1st the report turns over to the new year by itself, even on a
    page left open overnight. Waits at most an hour at a time: browsers can't
    hold a timer for months, and a computer that slept through midnight then
    catches up soon after it wakes. */
function startYearTimer() {
  const now = new Date();
  const wait = new Date(now.getFullYear() + 1, 0, 1) - now;
  setTimeout(() => {
    if (DATA && gainsNow !== currentGainsYear()) {
      renderGains();
      renderTabCounts();
    }
    startYearTimer();
  }, Math.min(wait + 50, 3600000));
}

function renderGains() {
  const years = gainsYears();
  const sel = $("gYear");
  // New year: move on from the year that just ended, but leave alone someone
  // who had picked a different year to look at.
  const now = currentGainsYear();
  const rollOver = gainsNow !== null && gainsNow !== now && sel.value === gainsNow;
  gainsNow = now;
  if (sel.dataset.years !== years.join(",")) {
    const keep = sel.value;
    sel.dataset.years = years.join(",");
    sel.innerHTML = years.map((y) => `<option value="${y}">${y}</option>`).join("");
    sel.value = years.includes(keep) ? keep : years[0];
  }
  if (rollOver) sel.value = now;
  const year = sel.value;
  $("gainsTitle").textContent = `${year} Capital Gains/Losses`;
  $("gainsStamp").textContent = `Printed ${prettyDate(todayISO())}`;

  const rows = DATA.sales
    .filter((s) => s.sale_date.startsWith(year))
    .sort((a, b) => a.sale_date.localeCompare(b.sale_date) || a.symbol.localeCompare(b.symbol) || a.id - b.id);

  $("gainsEmpty").hidden = rows.length > 0;
  $("gainsEmptyTitle").textContent = `No sales in ${year} yet.`;
  $("gainsTable").parentElement.hidden = rows.length === 0;

  const pair = (a, b) => `<div>${a}</div><div>${b}</div>`;
  $("gainsBody").innerHTML = rows
    .map((s) => {
      const t = s.term === "Long Term" ? "LT" : "ST";
      return `<tr>
        <td class="ta-l"><span class="sym">${esc(s.symbol)}</span><div class="name">${num(s.shares_sold)} sh</div></td>
        <td class="pair">${pair(prettyDate(s.purchase_date), prettyDate(s.sale_date))}</td>
        <td class="pair">${pair(usd(s.purchase_price), usd(s.sale_price))}</td>
        <td class="pair">${pair(usd(s.cost_basis), usd(s.proceeds))}</td>
        <td class="${cls(s.gain)}">${usdAcct(s.gain)}</td>
        <td><span class="pill ${t === "LT" ? "pill-long" : "pill-short"}" title="${s.term}">${t}</span></td>
        <td class="no-print actions">
          <button class="btn-sm" data-editsale="${s.id}">Change</button>
          <button class="btn-sm btn-danger" data-delsale="${s.id}">Delete</button>
        </td>
      </tr>`;
    })
    .join("");

  const total = (f, rs = rows) => rs.reduce((a, r) => a + (f(r) || 0), 0);
  const st = rows.filter((r) => r.term === "Short Term");
  const lt = rows.filter((r) => r.term === "Long Term");
  const line = (label, rs, strong) => {
    const g = total((r) => r.gain, rs);
    return `<tr${strong ? ' class="grand"' : ""}>
      <td class="ta-l" colspan="3">${label}</td>
      <td class="pair">${pair(usd(total((r) => r.cost_basis, rs)), usd(total((r) => r.proceeds, rs)))}</td>
      <td class="${cls(g)}">${usdAcct(g)}</td>
      <td></td><td class="no-print"></td>
    </tr>`;
  };
  $("gainsFoot").innerHTML = rows.length
    ? line(`Short Term (${st.length})`, st) + line(`Long Term (${lt.length})`, lt) +
      line(`${year} Total · ${rows.length} sale(s)`, rows, true)
    : "";
}

/* -------------------------------------------------------------- sorting */

function wireSort(tableId, stateKey, rerender) {
  const heads = $(tableId).querySelectorAll("th[data-sort]");
  // Mark which column is sorted and which way, so the arrow in the header is
  // driven by state rather than by whichever cell was clicked last.
  const paint = () => {
    const st = sortState[stateKey];
    heads.forEach((th) => {
      if (th.dataset.sort === st.key) th.setAttribute("aria-sort", st.dir > 0 ? "ascending" : "descending");
      else th.removeAttribute("aria-sort");
    });
  };
  heads.forEach((th) => {
    th.addEventListener("click", () => {
      const key = th.dataset.sort;
      const st = sortState[stateKey];
      st.dir = st.key === key ? -st.dir : 1;
      st.key = key;
      paint();
      rerender();
    });
  });
  paint();
}

/* ----------------------------------------------------------------- tabs */

const TABS = ["holdings", "chart", "sales", "gains", "add"];

const tabButtons = [...document.querySelectorAll(".tab")];

function selectTab(tab) {
  tabButtons.forEach((t) => {
    const on = t === tab;
    t.setAttribute("aria-selected", String(on));
    t.tabIndex = on ? 0 : -1;
  });
  TABS.forEach((n) => ($(`tab-${n}`).hidden = n !== tab.dataset.tab));
  // The chart needs a real width to lay out, so draw it once it is visible.
  if (tab.dataset.tab === "chart") {
    if (!CHART.data) loadHistory();
    else renderChart();
  }
}

tabButtons.forEach((tab, i) => {
  tab.tabIndex = tab.getAttribute("aria-selected") === "true" ? 0 : -1;
  tab.addEventListener("click", () => selectTab(tab));
  // A tablist is one stop in the tab order; the arrow keys move within it.
  tab.addEventListener("keydown", (e) => {
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    let next = null;
    if (step) next = tabButtons[(i + step + tabButtons.length) % tabButtons.length];
    else if (e.key === "Home") next = tabButtons[0];
    else if (e.key === "End") next = tabButtons[tabButtons.length - 1];
    if (!next) return;
    e.preventDefault();
    selectTab(next);
    next.focus();
  });
});

/* -------------------------------------------------------------- add form */

function addReadout() {
  const sh = parseFloat($("a_shares").value);
  const pr = parseFloat($("a_price").value);
  const fee = parseFloat($("a_fee").value) || 0;
  if (!(sh > 0) || !(pr >= 0)) {
    $("addReadout").innerHTML = "Enter shares and price to see the total cost.";
    return;
  }
  const total = sh * pr + fee;
  $("addReadout").innerHTML =
    `${num(sh)} shares × ${usd(pr)} = <b>${usd(sh * pr)}</b>` +
    (fee ? ` &nbsp;+&nbsp; ${usd(fee)} transaction cost` : "") +
    `<br>Total cost out of pocket: <b>${usd(total)}</b> &nbsp;·&nbsp; cost per share <b>${usd(total / sh)}</b>`;
}
["a_shares", "a_price", "a_fee"].forEach((id) => $(id).addEventListener("input", addReadout));

/* ------------------------------------------------- symbol search combobox */

/**
 * Turn an <input> + <ul> pair into a type-ahead symbol picker.
 * Typing a company name or ticker queries /api/search; choosing a result calls
 * onPick({symbol, name}).
 */
function attachSymbolSearch(inputId, listId, onPick) {
  const input = $(inputId);
  const list = $(listId);
  let results = [];
  let active = -1;
  let timer = null;
  let seq = 0;

  const close = () => {
    list.hidden = true;
    list.innerHTML = "";
    input.setAttribute("aria-expanded", "false");
    active = -1;
  };

  const message = (text) => {
    results = [];
    active = -1;
    list.innerHTML = `<li class="msg">${esc(text)}</li>`;
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
  };

  const draw = () => {
    if (!results.length) return;
    list.innerHTML = results
      .map(
        (r, i) => `<li role="option" data-i="${i}" aria-selected="${i === active}">
          <span class="combo-sym">${esc(r.symbol)}</span>
          <span class="combo-name">${esc(r.name)}</span>
          <span class="combo-meta">${esc(r.exchange)}${r.exchange && r.type ? " · " : ""}${esc(r.type)}</span>
        </li>`
      )
      .join("");
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
  };

  const choose = (i) => {
    const r = results[i];
    if (!r) return;
    close();
    input.value = `${r.symbol} — ${r.name}`;
    onPick(r);
  };

  async function run(q) {
    const mine = ++seq;
    message("Searching…");
    try {
      const res = await api(`/api/search?q=${encodeURIComponent(q)}&limit=10`);
      if (mine !== seq) return; // a newer keystroke already superseded this one
      results = res.results || [];
      if (!results.length) {
        message(res.error ? "Search unavailable — type the symbol directly." : `No matches for “${q}”.`);
      } else {
        active = 0;
        draw();
      }
    } catch (e) {
      if (mine === seq) message("Search unavailable — type the symbol directly.");
    }
  }

  input.addEventListener("input", () => {
    const q = input.value.trim();
    clearTimeout(timer);
    if (q.length < 2) {
      close();
      return;
    }
    timer = setTimeout(() => run(q), 300); // debounce so we search on pause, not per keystroke
  });

  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape") return close();
    if (!results.length) {
      // Enter on a raw ticker with no list open: treat it as the symbol.
      if (e.key === "Enter" && input.value.trim()) {
        e.preventDefault();
        clearTimeout(timer);
        run(input.value.trim());
      }
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      active = (active + (e.key === "ArrowDown" ? 1 : -1) + results.length) % results.length;
      draw();
      list.querySelector(`[data-i="${active}"]`)?.scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter") {
      e.preventDefault();
      choose(active);
    }
  });

  list.addEventListener("mousedown", (e) => {
    const li = e.target.closest("li[data-i]");
    if (li) {
      e.preventDefault();
      choose(+li.dataset.i);
    }
  });

  input.addEventListener("blur", () => setTimeout(close, 150));
  return { close, clear: () => { input.value = ""; close(); } };
}

const addSearch = attachSymbolSearch("a_search", "a_results", async (r) => {
  $("a_symbol").value = r.symbol;
  $("a_stock_name").value = r.name;
  $("lookupHint").textContent = `${r.symbol} — ${r.name}. Getting the price…`;
  priceTouchedByHand = false;      // a new stock: our fill is welcome again
  await fillPrice(r.symbol);
});

attachSymbolSearch("e_search", "e_results", async (r) => {
  $("e_symbol").value = r.symbol;
  $("e_stock_name").value = r.name;
  await editShowHistoricalPrice();
});

/** Look up the current price for a symbol, and note what it is trading at now. */
async function fillPrice(sym) {
  try {
    const r = await api(`/api/lookup/${encodeURIComponent(sym)}`);
    if (r.stock_name && !$("a_stock_name").value) $("a_stock_name").value = r.stock_name;
    if (r.price != null) {
      $("lookupHint").textContent = `${r.stock_name || sym} — trading at ${usd(r.price)} right now.`;
    } else {
      $("lookupHint").textContent = `No price found for ${sym}. Double-check the symbol.`;
    }
  } catch (e) {
    $("lookupHint").textContent = "Could not reach Yahoo Finance — you can still enter the price yourself.";
  }
  // The price box should reflect the PURCHASE date, not today.
  fillHistoricalPrice();
}

/* ------------------------------- the price on the day you actually bought */

// Once the price box has been typed in by hand, stop overwriting it.
let priceTouchedByHand = false;
let priceOnSeq = 0;

$("a_price").addEventListener("input", () => { priceTouchedByHand = true; });

/**
 * Fill the purchase price with the stock's closing price on the purchase date.
 * Weekends and holidays have no close, so the server falls back to the previous
 * trading day and tells us which one it used.
 */
async function fillHistoricalPrice() {
  const sym = $("a_symbol").value.trim().toUpperCase();
  const day = $("a_purchase_date").value;
  const hint = $("priceHint");
  if (!sym || !day) return;
  if (priceTouchedByHand && $("a_price").value) {
    hint.textContent = "Using the price you typed.";
    return;
  }

  const mine = ++priceOnSeq;
  hint.textContent = `Looking up what ${sym} closed at on ${prettyDate(day)}…`;
  try {
    const r = await api(`/api/price-on?symbol=${encodeURIComponent(sym)}&date=${encodeURIComponent(day)}`);
    if (mine !== priceOnSeq) return;      // a newer date/symbol already superseded this
    if (r.price == null) {
      hint.textContent = r.error || `No closing price found for ${sym} on ${prettyDate(day)}.`;
      return;
    }
    $("a_price").value = r.price.toFixed(2);
    priceTouchedByHand = false;           // this was filled by us, not typed
    addReadout();
    hint.textContent = r.exact
      ? `${sym} closed at ${usd(r.price)} on ${prettyDate(r.used_date)}. Change it if you paid something else.`
      : `${r.note} ${sym} closed at ${usd(r.price)} that day.`;
  } catch (e) {
    if (mine === priceOnSeq) hint.textContent = "Could not reach Yahoo Finance — type the price yourself.";
  }
}

// Changing either the symbol or the date re-fetches the price for that day.
$("a_purchase_date").addEventListener("change", fillHistoricalPrice);
$("a_symbol").addEventListener("change", () => {
  const sym = $("a_symbol").value.trim().toUpperCase();
  if (sym) fillPrice(sym);
});

$("addForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  const body = {
    symbol: f.symbol.value.trim().toUpperCase(),
    stock_name: f.stock_name.value.trim(),
    broker: f.broker.value.trim(),
    acct_last4: f.acct_last4.value.trim(),
    purchase_date: f.purchase_date.value,
    shares: parseFloat(f.shares.value),
    price: parseFloat(f.price.value),
    fee: parseFloat(f.fee.value) || 0,
    notes: f.notes.value.trim(),
  };
  try {
    await api("/api/lots", { method: "POST", body: JSON.stringify(body) });
    const keepBroker = body.broker,
      keepAcct = body.acct_last4;
    f.reset();
    addSearch.clear();
    f.broker.value = keepBroker;
    f.acct_last4.value = keepAcct;
    f.purchase_date.value = todayISO();
    $("lookupHint").textContent = "Type at least 2 letters, then click a result or press Enter.";
    $("priceHint").textContent = "Filled in from the closing price on your purchase date.";
    priceTouchedByHand = false;
    $("a_search").focus();
    addReadout();
    toast(`Added ${body.shares} shares of ${body.symbol}`);
    await load();
    document.querySelector('.tab[data-tab="holdings"]').click();
  } catch (err) {
    toast(err.message, true);
  }
});

$("addForm").addEventListener("reset", () => setTimeout(addReadout, 0));

/* ----------------------------------------------------------- sell dialog */

let sellLot = null;

/* Reinvested dividends add shares that were never entered as a purchase, so a
   sale may go past the number bought. Their cost is the dividend amount, which
   counts only when there are extra shares. Say so, and ask once before saving, because it could also be a typing slip. */
const extraShares = (sh, available) => Math.max(0, +(sh - Math.max(0, available)).toFixed(6));
const extraNote = (extra, cost) =>
  `<br><b>${num(extra)}</b> more than you bought: counted as shares from reinvested dividends, ` +
  (cost ? `which cost <b>${usd(cost)}</b>.` : `with no cost. Enter the dividend amount to get the right gain.`);
const dividendTyped = (prefix) => parseFloat($(`${prefix}_dividend`).value) || 0;
const unusedDividendNote = (prefix, extra) => (!extra && dividendTyped(prefix)
  ? `<br>The dividend amount is not counted: this sale has no shares beyond those purchased.` : "");

/* Both sale windows also show the purchase, so shares bought, buy date, price
   and fee can be corrected on the spot. prefix is "s" (new sale) or "se". */
function fillBuyBoxes(prefix, lot, otherSales) {
  $(`${prefix}_buy_date`).value = lot.purchase_date;
  $(`${prefix}_buy_shares`).value = lot.shares;
  $(`${prefix}_buy_price`).value = lot.price;
  $(`${prefix}_buy_fee`).value = lot.fee;
  $(`${prefix}_buy_note`).innerHTML = "Change these only if the purchase was entered wrong." +
    (otherSales ? ` <b>${otherSales} other sale${otherSales === 1 ? "" : "s"}</b> from this purchase will be refigured too.` : "");
}
const readBuyBoxes = (prefix, lot) => ({
  purchase_date: typedOr(`${prefix}_buy_date`, lot.purchase_date),
  shares: typedOr(`${prefix}_buy_shares`, lot.shares),
  price: typedOr(`${prefix}_buy_price`, lot.price),
  fee: parseFloat($(`${prefix}_buy_fee`).value) || 0,
});
const costPerShare = (buy) => (buy.shares > 0 ? (buy.shares * buy.price + buy.fee) / buy.shares : 0);
/* Shares of the purchase open to this sale, by the number bought now showing. */
const sharesOpen = (buy, soldElsewhere) => Math.max(0, +(buy.shares - soldElsewhere).toFixed(6));
/* Only what changed on the purchase; nothing at all when nothing did. */
const purchaseChanges = (buy, lot) => {
  const changed = onlyChanges(buy, lot);
  return Object.keys(changed).length ? { purchase: changed } : {};
};
const beforePurchaseNote = (days) =>
  (days < 0 ? `<br><b class="neg">The sale would be before the purchase.</b>` : "");
const confirmExtra = (sh, available, symbol) => {
  const extra = extraShares(sh, available);
  return !extra || confirm(
    `This sells ${num(extra)} more ${symbol} than the purchase has left.\n\n` +
    `Are the extra shares from reinvested dividends?`);
};

function openSell(lot) {
  sellLot = lot;
  $("sellTitle").textContent = `Sell ${lot.symbol} — ${lot.stock_name}`;
  $("s_sale_date").value = todayISO();
  $("s_shares").value = lot.shares_remaining || "";
  $("s_price").value = lot.day_close != null ? lot.day_close.toFixed(2) : "";
  $("s_fee").value = 0;
  $("s_dividend").value = 0;
  $("s_notes").value = "";
  fillBuyBoxes("s", lot, lot.sales.length);
  sellReadout();
  $("sellDlg").showModal();
}

function sellReadout() {
  const lot = sellLot;
  if (!lot) return;
  const sh = parseFloat($("s_shares").value);
  const pr = parseFloat($("s_price").value);
  const fee = parseFloat($("s_fee").value) || 0;
  const d = $("s_sale_date").value;
  const buy = readBuyBoxes("s", lot);
  const open = sharesOpen(buy, lot.shares_sold);
  $("s_sale_date").min = buy.purchase_date;
  $("s_avail").textContent = open
    ? `${num(open)} shares left. You can enter more if dividends were reinvested.`
    : `Every share you bought is already sold. Only record another sale here if dividends were reinvested. To correct a sale you already entered, press Cancel, then Change Sale.`;
  if (!(sh > 0) || !(pr >= 0) || !d) {
    $("sellReadout").textContent = "Fill in the date, shares and sale price to preview this sale.";
    return;
  }
  const proceeds = sh * pr - fee;
  const extra = extraShares(sh, open);
  const divCost = extra ? dividendTyped("s") : 0;
  const basis = costPerShare(buy) * (sh - extra) + divCost;
  const gain = proceeds - basis;
  const days = Math.round((new Date(d + "T00:00") - new Date(buy.purchase_date + "T00:00")) / 86400000);
  const term = days > 365 ? "Long Term" : "Short Term";
  const left = open - sh;
  $("sellReadout").innerHTML =
    `Total sale proceeds: <b>${usd(proceeds)}</b>` +
    (fee ? ` &nbsp;(after ${usd(fee)} transaction cost)` : "") +
    `<br>Cost basis of shares sold: <b>${usd(basis)}</b>` +
    `<br>Gain / loss: <b class="${cls(gain)}">${usdSigned(gain)}</b>` +
    `<br>Held ${days} day(s) → <span class="pill ${term === "Long Term" ? "pill-long" : "pill-short"}">${term}</span>` +
    `<br>Shares remaining after this sale: <b>${num(Math.max(0, +left.toFixed(6)))}</b>` +
    (extra ? extraNote(extra, divCost) : unusedDividendNote("s", extra)) +
    beforePurchaseNote(days);
}
["s_shares", "s_price", "s_fee", "s_dividend", "s_sale_date",
  "s_buy_date", "s_buy_shares", "s_buy_price", "s_buy_fee"].forEach((id) => $(id).addEventListener("input", sellReadout));

$("sellForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const buy = readBuyBoxes("s", sellLot);
  const body = {
    sale_date: $("s_sale_date").value,
    shares_sold: parseFloat($("s_shares").value),
    sale_price: parseFloat($("s_price").value),
    sale_fee: parseFloat($("s_fee").value) || 0,
    dividend_cost: dividendTyped("s"),
    notes: $("s_notes").value.trim(),
    ...purchaseChanges(buy, sellLot),
  };
  if (!confirmExtra(body.shares_sold, sharesOpen(buy, sellLot.shares_sold), sellLot.symbol)) return;
  try {
    await api(`/api/lots/${sellLot.id}/sales`, { method: "POST", body: JSON.stringify(body) });
    $("sellDlg").close();
    toast(`Recorded sale of ${body.shares_sold} ${sellLot.symbol}`);
    CHART.data = null;
    await load();
  } catch (err) {
    toast(err.message, true);
  }
});

/* ----------------------------------------------------------- edit dialog */

let editLot = null;

/* Editing, for purchases and sales alike: each box stands on its own. One that
   was emptied keeps its saved value, and only what changed is sent, so no field
   can hold up a change to another. */
const typedOr = (id, saved) => {
  const v = $(id).value.trim();
  if (v === "") return saved;
  return typeof saved === "number" ? parseFloat(v) : v;
};
const onlyChanges = (now, saved) =>
  Object.fromEntries(Object.entries(now).filter(([k, v]) => v !== (saved[k] ?? "")));

/* Editing a purchase changes everything downstream — the cost basis, the
   unrealized gain, and the Short/Long Term verdict on sales already recorded
   against it. Keep the whole dialog in step as the fields change, and show what
   the change actually does before it is saved. */

let editPriceSeq = 0;

/** Say what the stock closed at on the date showing. For reference only: the
    price in the box is what was paid, and only the user changes it. */
async function editShowHistoricalPrice() {
  const sym = $("e_symbol").value.trim().toUpperCase();
  const day = $("e_purchase_date").value;
  const hint = $("e_priceHint");
  const mine = ++editPriceSeq;
  editReadout();
  if (!sym || !day) { hint.innerHTML = "&nbsp;"; return; }

  hint.textContent = `Looking up ${sym} on ${prettyDate(day)}…`;
  let said;
  try {
    const r = await api(`/api/price-on?symbol=${encodeURIComponent(sym)}&date=${encodeURIComponent(day)}`);
    said = r.price == null
      ? r.error || `No closing price for ${sym} on ${prettyDate(day)}.`
      : `${sym} closed at ${usd(r.price)} on ${prettyDate(r.used_date)}.`;
  } catch (e) {
    said = "Could not look up that day's closing price.";
  }
  if (mine === editPriceSeq) hint.textContent = `${said} Your price was not changed.`;
}

/** Show what this edit does to the cost, the gain, and every recorded sale. */
function editReadout() {
  const box = $("editReadout");
  if (!editLot) return;
  const shares = typedOr("e_shares", editLot.shares);
  const price = typedOr("e_price", editLot.price);
  const fee = parseFloat($("e_fee").value) || 0;
  const buyDate = typedOr("e_purchase_date", editLot.purchase_date);
  if (!(shares > 0) || !(price >= 0) || !buyDate) {
    box.textContent = "Fill in the date, shares and price to see what changes.";
    return;
  }

  const totalCost = shares * price + fee;
  const perShare = totalCost / shares;
  const sold = editLot.sales.reduce((a, s) => a + s.shares_sold, 0);
  const remaining = shares - sold;

  const parts = [
    `${num(shares)} shares × ${usd(price)}${fee ? ` + ${usd(fee)} cost` : ""} = ` +
    `<b>${usd(totalCost)}</b> &nbsp;·&nbsp; ${usd(perShare)} per share`,
  ];

  if (remaining < -1e-9) {
    parts.push(`${num(sold)} sold, <b>${num(+(-remaining).toFixed(6))}</b> more than bought ` +
      `(shares from reinvested dividends)`);
  } else {
    if (sold > 0) parts.push(`${num(sold)} sold, <b>${num(+remaining.toFixed(6))}</b> would remain`);
    // Unrealized gain on what is still held, at the latest closing price.
    if (editLot.day_close != null && remaining > 1e-9) {
      const unreal = editLot.day_close * remaining - perShare * remaining;
      parts.push(`At today's ${usd(editLot.day_close)}, the ${num(+remaining.toFixed(6))} shares held ` +
        `would show <b class="${cls(unreal)}">${usdSigned(unreal)}</b>`);
    }
  }

  // Every recorded sale is re-costed and re-classified against the new date.
  // Bought shares are used up first, oldest sale first, the same as the server.
  let left = shares;
  for (const s of [...editLot.sales].sort((a, b) => a.sale_date.localeCompare(b.sale_date) || a.id - b.id)) {
    const fromBought = Math.min(s.shares_sold, left);
    left -= fromBought;
    const basis = perShare * fromBought + (remaining < -1e-9 ? s.dividend_cost : 0);
    const gain = s.proceeds - basis;
    const days = Math.round(
      (new Date(s.sale_date + "T00:00") - new Date(buyDate + "T00:00")) / 86400000);
    const term = days > 365 ? "Long Term" : "Short Term";
    const changed = term !== s.term;
    parts.push(
      `Sale of ${num(s.shares_sold)} on ${prettyDate(s.sale_date)}: ` +
      `<b class="${cls(gain)}">${usdSigned(gain)}</b> · ` +
      `<span class="pill ${term === "Long Term" ? "pill-long" : "pill-short"}">${term}</span>` +
      (changed ? ` <b class="neg">(was ${esc(s.term)})</b>` : "") +
      (days < 0 ? ` <b class="neg">— sale would be before the purchase!</b>` : ""));
  }

  const heldDays = Math.round((new Date() - new Date(buyDate + "T00:00")) / 86400000);
  if (remaining > 1e-9) {
    const t = heldDays > 365 ? "Long Term" : "Short Term";
    parts.push(`Held ${heldDays} day(s) so far → sold today it would be ` +
      `<span class="pill ${t === "Long Term" ? "pill-long" : "pill-short"}">${t}</span>`);
  }

  box.innerHTML = parts.join("<br>");
}

function openEdit(lot) {
  editLot = lot;
  editPriceSeq++;               // a lookup still running belongs to the last one opened
  $("e_priceHint").innerHTML = "&nbsp;";
  $("e_search").value = "";
  $("e_results").hidden = true;
  $("e_symbol").value = lot.symbol;
  $("e_stock_name").value = lot.stock_name;
  $("e_broker").value = lot.broker;
  $("e_acct_last4").value = lot.acct_last4;
  $("e_purchase_date").value = lot.purchase_date;
  $("e_shares").value = lot.shares;
  $("e_price").value = lot.price;
  $("e_fee").value = lot.fee;
  $("e_notes").value = lot.notes;
  editReadout();
  $("editDlg").showModal();
}

// Any field that feeds the maths re-runs the preview; changing the stock or the
// date also shows that day's closing price beside the saved one.
["e_shares", "e_price", "e_fee"].forEach((id) => $(id).addEventListener("input", editReadout));
["e_purchase_date", "e_symbol"].forEach((id) => $(id).addEventListener("change", editShowHistoricalPrice));

$("editForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = onlyChanges({
    symbol: typedOr("e_symbol", editLot.symbol).toUpperCase(),
    stock_name: $("e_stock_name").value.trim(),
    broker: $("e_broker").value.trim(),
    acct_last4: $("e_acct_last4").value.trim(),
    purchase_date: typedOr("e_purchase_date", editLot.purchase_date),
    shares: typedOr("e_shares", editLot.shares),
    price: typedOr("e_price", editLot.price),
    fee: parseFloat($("e_fee").value) || 0,
    notes: $("e_notes").value.trim(),
  }, editLot);
  try {
    await api(`/api/lots/${editLot.id}`, { method: "PUT", body: JSON.stringify(body) });
    $("editDlg").close();
    toast("Purchase updated");
    // Everything derived from this lot has to be recomputed, not just its row:
    // totals, the scorecards, the Short/Long Term verdict on its sales, and the
    // value-over-time chart. Dropping the cached history forces the chart to
    // rebuild from the new purchase date.
    CHART.data = null;
    await load();
  } catch (err) {
    toast(err.message, true);
  }
});

$("editDelete").addEventListener("click", async () => {
  const extra = editLot.sales.length ? ` and its ${editLot.sales.length} recorded sale(s)` : "";
  if (!confirm(`Delete the ${editLot.symbol} purchase from ${prettyDate(editLot.purchase_date)}${extra}?\n\nThis cannot be undone.`))
    return;
  try {
    await api(`/api/lots/${editLot.id}`, { method: "DELETE" });
    $("editDlg").close();
    toast("Purchase deleted");
    await load();
  } catch (err) {
    toast(err.message, true);
  }
});

/* ------------------------------------------------------ change a sale */

let editSale = null;

function openSaleEdit(sale) {
  editSale = sale;
  const lot = DATA.lots.find((l) => l.id === sale.lot_id);
  editSale.lot = lot;
  editSale.soldElsewhere = lot.sales.filter((x) => x.id !== sale.id).reduce((a, x) => a + x.shares_sold, 0);
  $("saleEditTitle").textContent = `Change the ${sale.symbol} sale`;
  fillBuyBoxes("se", lot, lot.sales.length - 1);
  $("se_sale_date").value = sale.sale_date;
  $("se_shares").value = sale.shares_sold;
  $("se_price").value = sale.sale_price;
  $("se_fee").value = sale.sale_fee;
  $("se_dividend").value = sale.dividend_cost;
  $("se_notes").value = sale.notes || "";
  saleEditReadout();
  $("saleEditDlg").showModal();
}

function saleEditReadout() {
  const s = editSale;
  if (!s) return;
  const sh = typedOr("se_shares", s.shares_sold);
  const pr = typedOr("se_price", s.sale_price);
  const fee = parseFloat($("se_fee").value) || 0;
  const d = typedOr("se_sale_date", s.sale_date);
  const buy = readBuyBoxes("se", s.lot);
  const open = sharesOpen(buy, s.soldElsewhere);
  $("se_avail").textContent = `${num(open)} shares bought and not sold elsewhere. You can enter more if dividends were reinvested.`;
  // No limit while both dates are as saved: an old mistake there must not block
  // a fix to something else.
  $("se_sale_date").min = d !== s.sale_date || buy.purchase_date !== s.purchase_date ? buy.purchase_date : "";
  if (!(sh > 0) || !(pr >= 0) || !d) {
    $("saleEditReadout").textContent = "Fill in the date, shares and sale price to see the result.";
    return;
  }
  const proceeds = sh * pr - fee;
  const extra = extraShares(sh, open);
  const divCost = extra ? dividendTyped("se") : 0;
  const basis = costPerShare(buy) * (sh - extra) + divCost;
  const gain = proceeds - basis;
  const days = Math.round((new Date(d + "T00:00") - new Date(buy.purchase_date + "T00:00")) / 86400000);
  const term = days > 365 ? "Long Term" : "Short Term";
  $("saleEditReadout").innerHTML =
    `Cost basis <b>${usd(basis)}</b> · Sale proceeds <b>${usd(proceeds)}</b>` +
    `<br>Gain (loss): <b class="${cls(gain)}">${usdAcct(gain)}</b> · ` +
    `<span class="pill ${term === "Long Term" ? "pill-long" : "pill-short"}">${term}</span>` +
    (term !== s.term ? ` <b class="neg">(was ${esc(s.term)})</b>` : "") +
    (extra ? extraNote(extra, divCost) : unusedDividendNote("se", extra)) +
    beforePurchaseNote(days);
}
["se_shares", "se_price", "se_fee", "se_dividend", "se_sale_date",
  "se_buy_date", "se_buy_shares", "se_buy_price", "se_buy_fee"].forEach((id) => $(id).addEventListener("input", saleEditReadout));

$("saleEditForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const shares = typedOr("se_shares", editSale.shares_sold);
  const buy = readBuyBoxes("se", editSale.lot);
  const open = sharesOpen(buy, editSale.soldElsewhere);
  const body = { ...onlyChanges({
    sale_date: typedOr("se_sale_date", editSale.sale_date),
    shares_sold: shares,
    sale_price: typedOr("se_price", editSale.sale_price),
    sale_fee: parseFloat($("se_fee").value) || 0,
    dividend_cost: dividendTyped("se"),
    notes: $("se_notes").value.trim(),
  }, editSale), ...purchaseChanges(buy, editSale.lot) };
  // Only ask when this edit adds extra shares; fixing a fee or a date does not.
  const extraBefore = extraShares(editSale.shares_sold, sharesOpen(editSale.lot, editSale.soldElsewhere));
  if (extraShares(shares, open) > extraBefore && !confirmExtra(shares, open, editSale.symbol)) return;
  try {
    await api(`/api/sales/${editSale.id}`, { method: "PUT", body: JSON.stringify(body) });
    $("saleEditDlg").close();
    toast("Sale updated");
    CHART.data = null;
    await load();
  } catch (err) {
    toast(err.message, true);
  }
});

$("saleEditDelete").addEventListener("click", async () => {
  const s = editSale;
  if (!confirm(`Delete the sale of ${s.shares_sold} ${s.symbol} on ${prettyDate(s.sale_date)}?\n\nThe shares go back into the purchase.`)) return;
  try {
    await api(`/api/sales/${s.id}`, { method: "DELETE" });
    $("saleEditDlg").close();
    toast("Sale deleted");
    CHART.data = null;
    await load();
  } catch (err) {
    toast(err.message, true);
  }
});

$("saleEditLot").addEventListener("click", () => {
  const lot = DATA.lots.find((l) => l.id === editSale.lot_id);
  $("saleEditDlg").close();
  if (lot) openEdit(lot);
});

/* ------------------------------------------------------------- printing */

/* Print whichever tab is showing (the CSS hides the rest of the page). Always
   on white: a dark-mode page printed as-is wastes a cartridge. */
let themeBeforePrint = null;
window.addEventListener("beforeprint", () => {
  themeBeforePrint = currentTheme();
  if (themeBeforePrint === "dark") applyTheme("light");
});
window.addEventListener("afterprint", () => {
  if (themeBeforePrint === "dark") applyTheme("dark");
  themeBeforePrint = null;
});

/* --------------------------------------------------- per-lot sales popup */

function openLotSales(lot) {
  $("salesDlgTitle").textContent = `${lot.symbol} — sales from the ${prettyDate(lot.purchase_date)} purchase`;
  $("salesDlgBody").innerHTML = `<table><thead><tr>
      <th class="no-sort ta-l">Sale Date</th><th class="no-sort">Shares</th><th class="no-sort">Price</th>
      <th class="no-sort">Proceeds</th><th class="no-sort">Gain/Loss</th><th class="no-sort">Term</th><th class="no-sort"></th>
    </tr></thead><tbody>${lot.sales
      .map(
        (s) => `<tr>
        <td class="ta-l">${prettyDate(s.sale_date)}</td>
        <td>${num(s.shares_sold)}</td>
        <td>${usd(s.sale_price)}</td>
        <td>${usd(s.proceeds)}</td>
        <td class="${cls(s.gain)}">${usdSigned(s.gain)}</td>
        <td><span class="pill ${s.term === "Long Term" ? "pill-long" : "pill-short"}">${s.term}</span></td>
        <td><button type="button" class="btn-sm" data-editsale="${s.id}">Change</button></td>
      </tr>`
      )
      .join("")}</tbody></table>`;
  $("salesDlg").showModal();
}

/* =========================================================================
   Portfolio value over time
   -------------------------------------------------------------------------
   Emphasis form: the value line is the subject (one validated categorical
   hue), the money-you-put-in line is context (de-emphasis gray, dashed).
   Hand-drawn SVG so the page stays dependency-free.
   ========================================================================= */

const CHART = {
  range: "1y",
  data: null,
  loading: false,
  tableMode: false,
  hover: null,
  geom: null,
  COLORS: { value: "#2a78d6", cost: "#6f6f6a" },
};

const SERIES = [
  { key: "total", name: "Portfolio value", color: CHART.COLORS.value, dash: "" },
  { key: "cost", name: "Money invested", color: CHART.COLORS.cost, dash: "5 4" },
];

/** Round a range up to human tick values (1, 2, 2.5, 5, 10 x 10^n). */
function niceTicks(min, max, count = 5) {
  if (!(max > min)) { max = min + 1; }
  const raw = (max - min) / count;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10) * mag;
  const lo = Math.floor(min / step) * step;
  const hi = Math.ceil(max / step) * step;
  const out = [];
  for (let v = lo; v <= hi + step / 2; v += step) out.push(+v.toFixed(10));
  return out;
}

const axisMoney = (v) =>
  Math.abs(v) >= 1e6 ? `$${(v / 1e6).toFixed(v % 1e6 ? 1 : 0)}M`
    : Math.abs(v) >= 1e3 ? `$${Math.round(v / 1e3)}k`
      : `$${Math.round(v)}`;

function axisDate(iso, span) {
  const [y, m, d] = iso.split("-").map(Number);
  const mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][m - 1];
  if (span > 900) return `${mon} '${String(y).slice(2)}`;   // multi-year
  if (span > 120) return `${mon} ${String(y).slice(2)}`;
  return `${mon} ${d}`;
}

const longDate = (iso) => {
  const [y, m, d] = iso.split("-").map(Number);
  return `${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][m - 1]} ${d}, ${y}`;
};

let historySeq = 0;

async function loadHistory(range = CHART.range) {
  const mine = ++historySeq;
  CHART.range = range;
  CHART.loading = true;
  $("chartWrap").classList.add("loading");     // hold the old frame, no skeleton flash
  document.querySelectorAll(".range-btn").forEach((b) =>
    b.setAttribute("aria-pressed", String(b.dataset.range === range)));
  let result;
  try {
    result = await api(`/api/history?range=${encodeURIComponent(range)}`);
  } catch (e) {
    result = { points: [], error: e.message };
  }
  // Clicking 1Y then 5Y quickly must not let the slower 1Y response win.
  if (mine !== historySeq) return;
  CHART.data = result;
  CHART.loading = false;
  $("chartWrap").classList.remove("loading");
  renderChart();
}

function renderChart() {
  const d = CHART.data;
  if (!d) return;
  const pts = d.points || [];

  if (!pts.length) {
    renderLegend();
    $("chartSvg").innerHTML =
      `<div class="chart-empty"><p><strong>${d.error ? "Chart unavailable" : "Nothing to chart yet"}</strong></p>
       <p>${esc(d.error || "Add a purchase and the value history will appear here.")}</p></div>`;
    $("chartValue").textContent = "—";
    $("chartSub").textContent = "";
    $("chartNote").textContent = "";
    $("chartTable").innerHTML = "";
    return;
  }

  const s = d.summary;
  $("chartValue").textContent = usd(s.end_value);
  const up = s.change >= 0;
  $("chartSub").innerHTML =
    `<span class="${up ? "pos" : "neg"}">${usdSigned(s.change)} ${s.change_pct != null ? `(${pct(s.change_pct)})` : ""}</span>` +
    ` since ${esc(longDate(s.start_date))}`;

  drawChart(pts);          // decides whether the cost line earns its place
  renderLegend();
  renderChartTable(pts);

  const missing = (d.missing_symbols || []).length;
  $("chartNote").textContent =
    "Value = what your holdings are worth at each day's closing price, plus cash received from sales — " +
    "so selling a stock does not make the line drop. Prices are adjusted for splits and dividends." +
    (CHART.showCost ? "" :
      ` Money invested (${usd(pts[pts.length - 1].cost)}) is far below this window, so it is left off the` +
      ` scale here — pick 1Y or All to see it. The table view still lists it.`) +
    (missing ? ` (${missing} symbol${missing > 1 ? "s" : ""} had no price history and are excluded.)` : "");
}

function renderLegend() {
  const ul = $("chartLegend");
  ul.innerHTML = "";
  // A legend lists what is actually drawn. One series needs no legend box.
  const drawn = CHART.showCost === false ? SERIES.slice(0, 1) : SERIES;
  if (drawn.length < 2) { ul.innerHTML = ""; return; }
  for (const sr of drawn) {
    const li = document.createElement("li");
    const key = document.createElement("span");
    key.className = "key";
    key.style.borderTopColor = sr.color;
    if (sr.dash) key.style.borderTopStyle = "dashed";
    const label = document.createElement("span");
    label.textContent = sr.name;          // untrusted-safe by construction
    li.append(key, label);
    ul.appendChild(li);
  }
}

function drawChart(pts) {
  const host = $("chartSvg");
  const W = Math.max(320, host.clientWidth || $("chartWrap").clientWidth || 900);
  const H = Math.min(420, Math.max(260, Math.round(W * 0.36)));

  // One shared axis — never a second y-scale. But if stretching the axis down to
  // a flat cost line squashes the value series into a sliver (a 1-month window
  // where cost has not changed), the reference line costs more than it explains:
  // drop it for that window and say so, rather than show a useless flat chart.
  const vLo = Math.min(...pts.map((p) => p.total)), vHi = Math.max(...pts.map((p) => p.total));
  const cLo = Math.min(...pts.map((p) => p.cost)), cHi = Math.max(...pts.map((p) => p.cost));
  const bothSpan = Math.max(vHi, cHi) - Math.min(vLo, cLo);
  const showCost = bothSpan > 0 ? (vHi - vLo) / bothSpan >= 0.30 : true;
  CHART.showCost = showCost;

  const lo = showCost ? Math.min(vLo, cLo) : vLo;
  const hi = showCost ? Math.max(vHi, cHi) : vHi;
  const ticks = niceTicks(lo, hi, 5);
  const yMin = ticks[0], yMax = ticks[ticks.length - 1];

  // The right margin has to actually fit the end labels, or they get clipped.
  // Below ~520px there is no room for them at all — the legend, hero number and
  // tooltip still carry both series, so drop them rather than crowd the plot.
  const last = pts[pts.length - 1];
  const endLabels = W >= 520;
  const widest = showCost ? Math.max(usd(last.total).length, usd(last.cost).length)
                          : usd(last.total).length;
  const M = {
    t: 16,
    r: endLabels ? Math.round(widest * 7.3) + 16 : 18,
    b: 34,
    l: Math.max(...ticks.map((t) => axisMoney(t).length)) * 8 + 14,
  };
  const iw = W - M.l - M.r;
  const ih = H - M.t - M.b;

  const X = (i) => M.l + (pts.length === 1 ? iw / 2 : (i / (pts.length - 1)) * iw);
  const Y = (v) => M.t + ih - ((v - yMin) / (yMax - yMin || 1)) * ih;

  CHART.geom = { X, Y, W, H, M, iw, ih, pts };

  const line = (key) => pts.map((p, i) => `${i ? "L" : "M"}${X(i).toFixed(1)},${Y(p[key]).toFixed(1)}`).join("");
  const area = `${line("total")}L${X(pts.length - 1).toFixed(1)},${Y(yMin).toFixed(1)}L${X(0).toFixed(1)},${Y(yMin).toFixed(1)}Z`;

  const spanDays = Math.round(
    (new Date(pts[pts.length - 1].date + "T00:00") - new Date(pts[0].date + "T00:00")) / 86400000);
  const nX = Math.max(2, Math.min(6, Math.floor(iw / 110)));
  const xIdx = Array.from({ length: nX }, (_, i) => Math.round((i / (nX - 1)) * (pts.length - 1)));

  // Nudge the two end labels apart if the lines finish close together.
  let yv = Y(last.total), yc = Y(last.cost);
  if (Math.abs(yv - yc) < 15) { const m = (yv + yc) / 2; yv = m - 8; yc = m + 8; }

  const svg = `
<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" tabindex="0"
     aria-label="Portfolio value over time. ${esc(longDate(pts[0].date))} to ${esc(longDate(last.date))}. Value ${esc(usd(last.total))}, money invested ${esc(usd(last.cost))}.">
  <g class="grid" fill="none" stroke="var(--grid)" stroke-width="1">
    ${ticks.map((t) => `<line x1="${M.l}" x2="${M.l + iw}" y1="${Y(t).toFixed(1)}" y2="${Y(t).toFixed(1)}"/>`).join("")}
  </g>
  <g class="y-axis" font-size="12" fill="var(--ink-soft)" text-anchor="end" style="font-variant-numeric:tabular-nums">
    ${ticks.map((t) => `<text x="${M.l - 10}" y="${(Y(t) + 4).toFixed(1)}">${axisMoney(t)}</text>`).join("")}
  </g>
  <g class="x-axis" font-size="12" fill="var(--ink-soft)" text-anchor="middle">
    ${xIdx.map((i, k) => {
      // Pin the outer labels inward so they cannot bleed past the plot edges.
      const anchor = k === 0 ? "start" : k === xIdx.length - 1 ? "end" : "middle";
      return `<text x="${X(i).toFixed(1)}" y="${M.t + ih + 22}" text-anchor="${anchor}">${axisDate(pts[i].date, spanDays)}</text>`;
    }).join("")}
  </g>
  <path d="${area}" fill="var(--series-value-soft)"/>
  ${showCost ? `<path d="${line("cost")}" fill="none" stroke="var(--series-cost)" stroke-width="2"
        stroke-dasharray="5 4" stroke-linejoin="round" stroke-linecap="round"/>` : ""}
  <path d="${line("total")}" fill="none" stroke="var(--series-value)" stroke-width="2"
        stroke-linejoin="round" stroke-linecap="round"/>
  ${endLabels ? `<g class="end-labels" font-size="12" font-weight="700" style="font-variant-numeric:tabular-nums">
    <text x="${M.l + iw + 8}" y="${(yv + 4).toFixed(1)}" fill="var(--series-value)">${usd(last.total)}</text>
    ${showCost ? `<text x="${M.l + iw + 8}" y="${(yc + 4).toFixed(1)}" fill="var(--series-cost)">${usd(last.cost)}</text>` : ""}
  </g>` : ""}
  <g id="crosshair" style="display:none">
    <line y1="${M.t}" y2="${M.t + ih}" stroke="var(--ink-soft)" stroke-width="1"/>
    <circle r="5" fill="var(--series-value)" stroke="var(--mark-ring)" stroke-width="2"/>
    <circle r="5" fill="var(--series-cost)" stroke="var(--mark-ring)" stroke-width="2"/>
  </g>
  <rect id="chartHit" x="${M.l}" y="${M.t}" width="${iw}" height="${ih}" fill="transparent" style="cursor:crosshair"/>
</svg>`;

  host.innerHTML = svg;
  wireHover(host.querySelector("svg"));
}

function wireHover(svg) {
  const hit = svg.querySelector("#chartHit");
  const cross = svg.querySelector("#crosshair");
  const tip = $("chartTip");
  const { X, Y, M, ih, pts } = CHART.geom;

  const show = (i) => {
    const p = pts[i];
    if (!p) return;
    CHART.hover = i;
    const x = X(i);
    cross.style.display = "";
    cross.querySelector("line").setAttribute("x1", x);
    cross.querySelector("line").setAttribute("x2", x);
    const [cv, cc] = cross.querySelectorAll("circle");
    cv.setAttribute("cx", x); cv.setAttribute("cy", Y(p.total));
    cc.setAttribute("cx", x); cc.setAttribute("cy", Y(p.cost));
    cc.style.display = CHART.showCost === false ? "none" : "";

    // Build with textContent — series/label text is never concatenated as HTML.
    tip.innerHTML = "";
    const head = document.createElement("div");
    head.className = "tip-date";
    head.textContent = longDate(p.date);
    tip.appendChild(head);

    const row = (name, val, color, dashed) => {
      const r = document.createElement("div");
      r.className = "tip-row";
      const k = document.createElement("span");
      k.className = "tip-key";
      k.style.borderTopColor = color;
      if (dashed) k.style.borderTopStyle = "dashed";
      const n = document.createElement("span");
      n.className = "tip-name";
      n.textContent = name;
      const v = document.createElement("span");
      v.className = "tip-val";
      v.textContent = val;
      r.append(k, n, v);
      tip.appendChild(r);
    };
    row("Portfolio value", usd(p.total), CHART.COLORS.value, false);
    row("Money invested", usd(p.cost), CHART.COLORS.cost, true);

    const sep = document.createElement("div");
    sep.className = "tip-sep";
    tip.appendChild(sep);

    const g = document.createElement("div");
    g.className = "tip-row";
    const gn = document.createElement("span");
    gn.className = "tip-name";
    gn.textContent = "Gain / loss";
    const gv = document.createElement("span");
    gv.className = "tip-val " + (p.gain >= 0 ? "pos" : "neg");
    gv.textContent = usdSigned(p.gain);
    g.append(gn, gv);
    tip.appendChild(g);

    if (p.cash > 0) {
      const c = document.createElement("div");
      c.className = "tip-row";
      const cn = document.createElement("span");
      cn.className = "tip-name";
      cn.textContent = "of which cash from sales";
      const cvv = document.createElement("span");
      cvv.className = "tip-val";
      cvv.textContent = usd(p.cash);
      c.append(cn, cvv);
      tip.appendChild(c);
    }

    tip.hidden = false;
    const wrap = $("chartWrap").getBoundingClientRect();
    const tw = tip.offsetWidth;
    let left = x + 16;
    if (left + tw > wrap.width) left = x - tw - 16;
    tip.style.left = `${Math.max(0, left)}px`;
    tip.style.top = `${Math.max(0, Math.min(Y(p.total) - 20, ih))}px`;
  };

  const hide = () => {
    CHART.hover = null;
    cross.style.display = "none";
    tip.hidden = true;
  };

  // The crosshair finds the X: snap to the nearest point, never demand a hit on the line.
  const nearest = (evt) => {
    const box = svg.getBoundingClientRect();
    const px = (evt.clientX - box.left) * (CHART.geom.W / box.width);
    let best = 0, bestD = Infinity;
    for (let i = 0; i < pts.length; i++) {
      const dd = Math.abs(X(i) - px);
      if (dd < bestD) { bestD = dd; best = i; }
    }
    return best;
  };

  hit.addEventListener("pointermove", (e) => show(nearest(e)));
  hit.addEventListener("pointerleave", hide);
  svg.addEventListener("blur", hide);
  // Same details on keyboard focus as on hover.
  svg.addEventListener("focus", () => show(CHART.hover ?? pts.length - 1));
  svg.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight" && e.key !== "Home" && e.key !== "End") return;
    e.preventDefault();
    const cur = CHART.hover ?? pts.length - 1;
    const next = e.key === "Home" ? 0 : e.key === "End" ? pts.length - 1
      : Math.max(0, Math.min(pts.length - 1, cur + (e.key === "ArrowRight" ? 1 : -1)));
    show(next);
  });
}

/** The table-view twin: every value the chart shows, reachable without hovering. */
function renderChartTable(pts) {
  const host = $("chartTable");
  const step = Math.max(1, Math.ceil(pts.length / 40));
  const rows = pts.filter((_, i) => i % step === 0 || i === pts.length - 1);
  host.innerHTML = `<div class="table-scroll"><table>
    <caption class="ta-l muted" style="padding:8px 0; font-size:13px">
      Portfolio value over time — ${rows.length} of ${pts.length} data points</caption>
    <thead><tr>
      <th class="no-sort ta-l">Date</th><th class="no-sort">Holdings</th>
      <th class="no-sort">Cash from sales</th><th class="no-sort">Portfolio value</th>
      <th class="no-sort">Money invested</th><th class="no-sort">Gain / loss</th>
    </tr></thead><tbody>
    ${rows.map((p) => `<tr>
      <td class="ta-l">${prettyDate(p.date)}</td>
      <td>${usd(p.holdings)}</td>
      <td>${p.cash ? usd(p.cash) : "—"}</td>
      <td><strong>${usd(p.total)}</strong></td>
      <td>${usd(p.cost)}</td>
      <td class="${cls(p.gain)}">${usdSigned(p.gain)}</td>
    </tr>`).join("")}
    </tbody></table></div>`;
}

document.querySelectorAll(".range-btn").forEach((b) =>
  b.addEventListener("click", () => loadHistory(b.dataset.range)));

$("tableToggle").addEventListener("click", () => {
  CHART.tableMode = !CHART.tableMode;
  $("tableToggle").setAttribute("aria-pressed", String(CHART.tableMode));
  $("tableToggle").textContent = CHART.tableMode ? "Show as chart" : "Show as table";
  $("chartWrap").hidden = CHART.tableMode;
  $("chartTable").hidden = !CHART.tableMode;
});

let chartResizeTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(chartResizeTimer);
  chartResizeTimer = setTimeout(() => {
    if (!$("tab-chart").hidden && CHART.data?.points?.length) drawChart(CHART.data.points);
  }, 150);
});

/* =========================================================================
   Save / load / clear the whole portfolio
   ========================================================================= */

/** Offer a one-click undo until it is used or dismissed. */
function offerUndo(text, snapshot) {
  if (!snapshot) return;
  $("undoText").textContent = text;
  $("undoBar").hidden = false;
  $("undoBar").dataset.snapshot = snapshot;
}

$("undoDismiss").addEventListener("click", () => ($("undoBar").hidden = true));

$("undoBtn").addEventListener("click", async () => {
  const snap = $("undoBar").dataset.snapshot;
  if (!snap) return;
  $("undoBtn").disabled = true;
  try {
    const r = await api(`/api/snapshots/${encodeURIComponent(snap)}/restore`, { method: "POST" });
    $("undoBar").hidden = true;
    toast(`Restored ${r.restored.lots} purchase(s) and ${r.restored.sales} sale(s)`);
    CHART.data = null;
    await load();
  } catch (e) {
    toast(e.message, true);
  } finally {
    $("undoBtn").disabled = false;
  }
});

/* ------------------------------------------------------- save (download) */

$("saveBtn").addEventListener("click", () => {
  const n = DATA.lots.length;
  if (!n) { toast("There is nothing to save yet.", true); return; }
  // Content-Disposition on /api/backup makes the browser save the file.
  const a = document.createElement("a");
  a.href = url("/api/backup");
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
  toast(`Saved ${n} purchase(s) and ${DATA.sales.length} sale(s) to your Downloads folder`);
});

/* ------------------------------------------------------------ load (file) */

let pendingRestore = null;

$("loadBtn").addEventListener("click", () => $("loadFile").click());

$("loadFile").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  e.target.value = "";                 // let the same file be picked again later
  if (!file) return;
  let parsed;
  try {
    parsed = JSON.parse(await file.text());
  } catch (_) {
    toast("That file is not a valid backup file.", true);
    return;
  }
  if (parsed?.format !== "grandpa-portfolio" || !Array.isArray(parsed.lots)) {
    toast("That does not look like a Stock Portfolio backup file.", true);
    return;
  }
  pendingRestore = parsed;
  const c = parsed.counts || {};
  const when = parsed.exported_at ? String(parsed.exported_at).slice(0, 10) : "an earlier date";
  $("restoreSummary").textContent =
    `${file.name} holds ${parsed.lots.length} purchase(s)` +
    `${c.sales ? ` and ${c.sales} sale(s)` : ""}, saved on ${when}.`;
  $("restoreMode").value = "replace";
  $("restoreDlg").showModal();
});

$("restoreGo").addEventListener("click", async () => {
  if (!pendingRestore) return;
  const mode = $("restoreMode").value;
  $("restoreGo").disabled = true;
  try {
    const r = await api("/api/restore", {
      method: "POST",
      body: JSON.stringify({ data: pendingRestore, mode }),
    });
    $("restoreDlg").close();
    pendingRestore = null;
    toast(`Loaded ${r.restored.lots} purchase(s) and ${r.restored.sales} sale(s)`);
    if (r.previous?.lots) {
      offerUndo(`Replaced ${r.previous.lots} purchase(s).`, r.snapshot);
    }
    CHART.data = null;
    await load();
  } catch (e) {
    toast(e.message, true);
  } finally {
    $("restoreGo").disabled = false;
  }
});

/* ----------------------------------------------------------------- clear */

$("clearBtn").addEventListener("click", () => {
  const n = DATA.lots.length;
  if (!n) { toast("The portfolio is already empty."); return; }
  $("clearSummary").textContent =
    `You are about to delete ${n} purchase(s) and ${DATA.sales.length} sale(s).`;
  $("clearConfirm").checked = false;
  $("clearGo").disabled = true;
  $("clearDlg").showModal();
});

$("clearConfirm").addEventListener("change", (e) => {
  $("clearGo").disabled = !e.target.checked;
});

$("clearGo").addEventListener("click", async () => {
  $("clearGo").disabled = true;
  try {
    const r = await api("/api/clear", { method: "POST" });
    $("clearDlg").close();
    toast(`Deleted ${r.deleted.lots} purchase(s) and ${r.deleted.sales} sale(s)`);
    offerUndo(`Deleted ${r.deleted.lots} purchase(s) and ${r.deleted.sales} sale(s).`, r.snapshot);
    CHART.data = null;
    await load();
  } catch (e) {
    toast(e.message, true);
    $("clearGo").disabled = false;
  }
});

/* ------------------------------------------------------- event delegation */

document.addEventListener("click", async (e) => {
  const t = e.target.closest("[data-sell],[data-edit],[data-sales],[data-delsale],[data-editsale],[data-changesale],[data-print],[data-close]");
  if (!t) return;
  if (t.dataset.close !== undefined) {
    t.closest("dialog").close();
    return;
  }
  if (t.dataset.print !== undefined) {
    window.print();
    return;
  }
  if (t.dataset.editsale) {
    if ($("salesDlg").open) $("salesDlg").close();
    openSaleEdit(DATA.sales.find((x) => x.id == t.dataset.editsale));
  }
  if (t.dataset.changesale) {
    // One sale opens straight away; with several, the list says which is which.
    const lot = DATA.lots.find((l) => l.id == t.dataset.changesale);
    if (lot.sales.length === 1) openSaleEdit(DATA.sales.find((x) => x.id === lot.sales[0].id));
    else openLotSales(lot);
  }
  if (t.dataset.sell) openSell(DATA.lots.find((l) => l.id == t.dataset.sell));
  if (t.dataset.edit) openEdit(DATA.lots.find((l) => l.id == t.dataset.edit));
  if (t.dataset.sales) {
    e.preventDefault();
    openLotSales(DATA.lots.find((l) => l.id == t.dataset.sales));
  }
  if (t.dataset.delsale) {
    const s = DATA.sales.find((x) => x.id == t.dataset.delsale);
    if (!confirm(`Delete the sale of ${s.shares_sold} ${s.symbol} on ${prettyDate(s.sale_date)}?`)) return;
    try {
      await api(`/api/sales/${s.id}`, { method: "DELETE" });
      toast("Sale deleted");
      await load();
    } catch (err) {
      toast(err.message, true);
    }
  }
});

/* ---------------------------------------------------------------- wiring */

wireShowcaseLink();

// Theme first: applyTheme() touches CHART/SERIES, which are declared further
// up with const, so this cannot run from beside the theme functions.
applyTheme(storedTheme() || systemTheme());
$("themeBtn").addEventListener("click", () => {
  applyTheme(currentTheme() === "dark" ? "light" : "dark", true);
});

// The Portfolio-file menu is a <details>: close it once something in it is
// chosen, on Escape, and when the click lands anywhere else.
{
  const menu = $("fileMenu");
  if (menu) {
    menu.addEventListener("click", (e) => {
      if (e.target.closest(".menu-pop button, .menu-pop .btn")) menu.open = false;
    });
    document.addEventListener("click", (e) => {
      if (menu.open && !menu.contains(e.target)) menu.open = false;
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && menu.open) menu.open = false;
    });
  }
}

$("refreshBtn").addEventListener("click", () => load(true));
$("hFilter").addEventListener("input", renderHoldings);
$("hShow").addEventListener("change", renderHoldings);
$("sTerm").addEventListener("change", renderSales);
$("sYear").addEventListener("change", renderSales);
$("gYear").addEventListener("change", () => { renderGains(); renderTabCounts(); });
wireSort("holdingsTable", "holdings", renderHoldings);
wireSort("salesTable", "sales", renderSales);

$("linkBtn").addEventListener("click", copyPrivateLink);
// A link pasted into a tab that already has the app open only changes the hash.
window.addEventListener("hashchange", () => openPrivateLink().then(() => load()));

$("a_purchase_date").value = todayISO();
openPrivateLink().then(() => load());
startYearTimer();
setInterval(() => load(), 60000); // keep prices fresh while the page is open
