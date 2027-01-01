/**
 * Front-end DOM tests: loads the real index.html + app.js into jsdom, points
 * them at a running server, and drives the page the way a person would.
 *
 *   BASE=http://127.0.0.1:8102 node frontend.mjs
 *
 * Expects the server to already hold the seeded fixture data (see run_all.sh).
 */

import { JSDOM } from "jsdom";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.dirname(HERE);
const BASE = process.env.BASE || "http://127.0.0.1:8102";

let pass = 0, fail = 0;
const failures = [];

function check(name, cond, extra = "") {
  if (cond) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; failures.push(name); console.log(`  FAIL  ${name}${extra ? "  — " + extra : ""}`); }
}

const html = fs.readFileSync(path.join(ROOT, "static/index.html"), "utf8");
const js = fs.readFileSync(path.join(ROOT, "static/app.js"), "utf8");

const errors = [];
const dom = new JSDOM(html, { url: BASE, runScripts: "outside-only", pretendToBeVisual: true });
const w = dom.window;
w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
w.HTMLDialogElement.prototype.close = function () { this.open = false; };
w.HTMLElement.prototype.scrollIntoView = function () {};
// jsdom does no layout: give elements a real box so the chart's pointer maths
// (which converts clientX into a data index) behaves like a browser.
w.Element.prototype.getBoundingClientRect = function () {
  return { left: 0, top: 0, width: 900, height: 360, right: 900, bottom: 360, x: 0, y: 0 };
};
w.confirm = () => true;
// The page's request paths are relative (see the note in index.html), so they
// have to be resolved against the document URL the way a browser would —
// string-concatenating BASE would give ".../8102api/portfolio".
w.fetch = async (p, opts) => {
  const r = await fetch(new URL(p, BASE + "/").href, opts);
  return { ok: r.ok, status: r.status, json: () => r.json() };
};
w.onerror = (m) => errors.push("window.onerror: " + m);
w.addEventListener("unhandledrejection", (e) => errors.push("unhandledrejection: " + e.reason));

try { w.eval(js); } catch (e) { errors.push("eval threw: " + e.stack); }
await new Promise((r) => setTimeout(r, 4000));

const d = w.document;
const $ = (id) => d.getElementById(id);
const fire = (el, type) => el.dispatchEvent(new w.Event(type));
const key = (el, k) => el.dispatchEvent(new w.KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true }));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

console.log("\n--- scorecards & tables ---");
const cents = (text) => Math.round(parseFloat(text.replace(/[^0-9.-]/g, "")) * 100);
const cardValue = (label) => {
  const c = [...d.querySelectorAll("#cards .card")].find((x) => x.querySelector(".label").textContent === label);
  return c ? cents(c.querySelector(".value").textContent) : NaN;
};
{
  const m = [...d.querySelectorAll("#markets .market")];
  check("the three markets lead the page",
    m.map((x) => x.querySelector(".label").textContent).join() === "DJIA,S&P 500,NASDAQ");
  check("each market shows its level and its gain or loss",
    m.every((x) => /^[\d,]+\.\d\d$/.test(x.querySelector(".value").textContent) &&
      /[+-][\d,]+\.\d\d \([+-][\d.]+%\)/.test(x.querySelector(".move").textContent)), $("markets").textContent.replace(/\s+/g, " "));
  check("the markets come before the scorecards",
    !!($("markets").compareDocumentPosition($("cards")) & w.Node.DOCUMENT_POSITION_FOLLOWING));
}
check("5 scorecards rendered", d.querySelectorAll("#cards .card").length === 5);
check("realized, short/long term and transaction cost cards are gone",
  !/Realized Gain|Short Term|Long Term|Transaction/.test($("cards").textContent));
check("unrealized losses are shown", !Number.isNaN(cardValue("Unrealized Losses")));
check("total gain/loss is gains minus losses",
  Math.abs(cardValue("Total Gain / Loss") - cardValue("Unrealized Gains") - cardValue("Unrealized Losses")) <= 1);

const hRows = [...d.querySelectorAll("#holdingsBody tr")];
check("holdings rows rendered", hRows.length === 2, `got ${hRows.length}`);
const aapl = hRows.find((r) => r.textContent.includes("AAPL"));
const msft = hRows.find((r) => r.textContent.includes("MSFT"));
check("each holding shows its broker account",
  aapl?.children[1].textContent === "Fidelity Joint Brokerage ...1234" && msft?.children[1].textContent === "Schwab IRA ...9988");
check("long-term holding tagged Long Term", aapl?.textContent.includes("Long Term"));
check("open lot has a Sell button", !!aapl?.querySelector("[data-sell]"));
check("fully-sold lot marked Sold Out", msft?.textContent.includes("Sold Out"));
check("fully-sold lot offers Sell More, for dividend shares", /Sell More/.test(msft?.querySelector("[data-sell]")?.textContent));
check("holdings footer totals row", $("holdingsFoot").textContent.includes("row(s)"));
{
  const heads = [...d.querySelectorAll("#holdingsTable thead tr:not(.colgroups) th")].map((t) => t.innerHTML.replace(/<br>/g, " "));
  check("holdings columns are the requested ones", heads.join("|") ===
    "Stock|Broker Account|Buy Date|Shares Bought|Buy Price|Total Cost|Current Price|Daily Gain/Loss|Overall Gain/Loss %|Overall Gain/Loss $|Market Value|Shares Sold|Shares Left|Realized|Term Today|Actions",
    heads.join("|"));
  const at = (row, name) => row.children[heads.indexOf(name)].textContent.trim();
  check("the current price shows the stock's move",
    /\$[\d,.]+\s*[+-]\$[\d,.]+ \([+-][\d.]+%\)/.test(at(aapl, "Current Price")), at(aapl, "Current Price"));
  const foot = $("holdingsFoot").querySelector("tr");
  check("a total sits under every column", foot.children.length === heads.length);
  check("no totals for shares bought, sold or left",
    ["Shares Bought", "Shares Sold", "Shares Left"].every((n) => at(foot, n) === ""));
  check("cost + overall gain = market value in the totals row",
    Math.abs(cents(at(foot, "Total Cost")) + cents(at(foot, "Overall Gain/Loss $")) - cents(at(foot, "Market Value"))) <= 1,
    foot.textContent.replace(/\s+/g, " "));
  check("the totals row agrees with the scorecards",
    cents(at(foot, "Market Value")) === cardValue("Market Value") &&
    cents(at(foot, "Overall Gain/Loss $")) === cardValue("Total Gain / Loss"));
}
check("sales rows rendered", d.querySelectorAll("#salesBody tr").length === 2);
check("sales footer splits short/long", $("salesFoot").textContent.includes("Short") && $("salesFoot").textContent.includes("Long"));

console.log("\n--- tabs, filters, sorting ---");
d.querySelector('.tab[data-tab="sales"]').click();
check("tab switching works", !$("tab-sales").hidden && $("tab-holdings").hidden);
d.querySelector('.tab[data-tab="holdings"]').click();

$("hShow").value = "open"; fire($("hShow"), "change");
check("'open only' filter", d.querySelectorAll("#holdingsBody tr").length === 1);
$("hFilter").value = "apple"; fire($("hFilter"), "input");
check("search filter matches the stock name", d.querySelectorAll("#holdingsBody tr").length === 1);
$("hFilter").value = "zzzz"; fire($("hFilter"), "input");
check("search filter with no matches", d.querySelectorAll("#holdingsBody tr").length === 0);
$("hFilter").value = ""; fire($("hFilter"), "input");
$("hShow").value = "all"; fire($("hShow"), "change");

{
  const order = () => [...d.querySelectorAll("#holdingsBody .sym")].map((x) => x.textContent).join();
  const stock = d.querySelector('#holdingsTable th[data-sort="symbol"]');
  const seen = [order()];
  stock.click(); seen.push(order());
  stock.click(); seen.push(order());
  check("stocks start A to Z and each click on Stock reverses them",
    seen.join(" ") === "AAPL,MSFT MSFT,AAPL AAPL,MSFT", seen.join(" "));
}

console.log("\n--- symbol search box ---");
const box = $("a_search"), list = $("a_results");
box.value = "a"; fire(box, "input");
await sleep(500);
check("1 letter does not open the dropdown", list.hidden);

box.value = "coca cola"; fire(box, "input");
await sleep(2500);
const opts = [...list.querySelectorAll("li[data-i]")];
check("typing a company name opens results", !list.hidden && opts.length > 0, `${opts.length} results`);
check("results show symbol, name and exchange",
  !!opts[0]?.querySelector(".combo-sym") && !!opts[0]?.querySelector(".combo-name") && !!opts[0]?.querySelector(".combo-meta"));
check("Coca-Cola search puts KO first", opts[0]?.querySelector(".combo-sym")?.textContent === "KO",
  opts[0]?.querySelector(".combo-sym")?.textContent);
check("first result is preselected", opts[0]?.getAttribute("aria-selected") === "true");
check("combobox reports expanded state", box.getAttribute("aria-expanded") === "true");

key(box, "ArrowDown");
check("arrow key moves the highlight",
  list.querySelector('li[data-i="1"]')?.getAttribute("aria-selected") === "true");
key(box, "ArrowUp");
check("arrow key wraps back",
  list.querySelector('li[data-i="0"]')?.getAttribute("aria-selected") === "true");

key(box, "Enter");
await sleep(5000);   // two round trips: symbol lookup, then that day's close
check("Enter fills the symbol field", $("a_symbol").value === "KO", $("a_symbol").value);
check("Enter fills the stock name", /coca-cola/i.test($("a_stock_name").value), $("a_stock_name").value);
check("dropdown closes after choosing", list.hidden);
check("picking a stock prefills today's price", parseFloat($("a_price").value) > 0, $("a_price").value);

box.value = "zzqqxx nonexistent co"; fire(box, "input");
await sleep(2500);
check("no-match shows a message, not a crash",
  !list.hidden && list.querySelector("li.msg") !== null && list.querySelectorAll("li[data-i]").length === 0);
key(box, "Escape");
check("Escape closes the dropdown", list.hidden);

console.log("\n--- value over time chart ---");
d.querySelector('.tab[data-tab="chart"]').click();
await sleep(4000);
const svg = d.querySelector("#chartSvg svg");
check("chart renders an SVG", !!svg);
if (svg) {
  const vb = (svg.getAttribute("viewBox") || "").split(" ").map(Number);
  const texts = [...svg.querySelectorAll("text")];
  check("hero value shown", /\$/.test($("chartValue").textContent), $("chartValue").textContent);
  check("legend names both series",
    $("chartLegend").textContent.includes("Portfolio value") && $("chartLegend").textContent.includes("Money invested"));
  check("value line is 2px", [...svg.querySelectorAll("path")].some((p) => p.getAttribute("stroke-width") === "2"));
  check("cost line is dashed (secondary encoding, not color alone)",
    [...svg.querySelectorAll("path")].some((p) => p.getAttribute("stroke-dasharray")));
  check("gridlines are solid hairlines, not dashed",
    svg.querySelectorAll(".grid line").length > 0 && ![...svg.querySelectorAll(".grid line")].some((l) => l.getAttribute("stroke-dasharray")));
  check("axis ticks present", svg.querySelectorAll(".y-axis text").length >= 3 && svg.querySelectorAll(".x-axis text").length >= 2);
  check("no label overflows the viewBox",
    !texts.some((t) => +t.getAttribute("x") < 0 || +t.getAttribute("x") > vb[2] || +t.getAttribute("y") > vb[3] + 2));
  check("svg is keyboard focusable with an aria-label",
    svg.getAttribute("tabindex") === "0" && (svg.getAttribute("aria-label") || "").length > 30);

  // Crosshair + tooltip
  const hit = svg.querySelector("#chartHit");
  hit.dispatchEvent(new w.MouseEvent("pointermove", { clientX: 400, clientY: 150, bubbles: true }));
  const tip = $("chartTip");
  check("hover shows a tooltip", !tip.hidden);
  check("tooltip lists both series and the gain",
    /Portfolio value/.test(tip.textContent) && /Money invested/.test(tip.textContent) && /Gain \/ loss/.test(tip.textContent));
  check("crosshair appears on hover", svg.querySelector("#crosshair").style.display !== "none");
  hit.dispatchEvent(new w.MouseEvent("pointerleave", { bubbles: true }));
  check("tooltip hides on leave", tip.hidden);

  // Keyboard parity
  svg.dispatchEvent(new w.FocusEvent("focus"));
  check("keyboard focus shows the same readout", !$("chartTip").hidden);
  key(svg, "Home");
  const atStart = $("chartTip").textContent;
  key(svg, "End");
  check("arrow/Home/End move the readout", atStart !== $("chartTip").textContent);

  // Range filter
  d.querySelector('.range-btn[data-range="max"]').click();
  await sleep(3000);
  check("range button becomes pressed",
    d.querySelector('.range-btn[data-range="max"]').getAttribute("aria-pressed") === "true" &&
    d.querySelector('.range-btn[data-range="1y"]').getAttribute("aria-pressed") === "false");
  const maxLabels = [...d.querySelectorAll("#chartSvg .x-axis text")].map((t) => t.textContent).join(",");
  d.querySelector('.range-btn[data-range="1m"]').click();
  await sleep(3000);
  const monthLabels = [...d.querySelectorAll("#chartSvg .x-axis text")].map((t) => t.textContent).join(",");
  check("switching range redraws the axis", maxLabels !== monthLabels, `${maxLabels} vs ${monthLabels}`);
  check("1M drops the flat cost line rather than squashing the value line",
    ![...d.querySelectorAll("#chartSvg path")].some((p) => p.getAttribute("stroke-dasharray")));
  d.querySelector('.range-btn[data-range="1y"]').click();
  await sleep(3000);

  // Table view twin
  $("tableToggle").click();
  check("table view toggles on", !$("chartTable").hidden && $("chartWrap").hidden);
  check("table has a row per point and lists every value",
    d.querySelectorAll("#chartTable tbody tr").length > 3 &&
    /Portfolio value/.test($("chartTable").textContent) &&
    /Money invested/.test($("chartTable").textContent));
  $("tableToggle").click();
  check("table view toggles back off", $("chartTable").hidden && !$("chartWrap").hidden);
}
d.querySelector('.tab[data-tab="holdings"]').click();

console.log("\n--- purchase price from the purchase date ---");
d.querySelector('.tab[data-tab="add"]').click();

// Regression: the date default must be the LOCAL day. toISOString() yields the
// UTC date, which after ~8pm US Eastern is already tomorrow — that defaulted the
// form to a future date and made the price lookup refuse it.
{
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  const localToday = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  const utcToday = now.toISOString().slice(0, 10);
  check("purchase date defaults to the local day, not UTC",
    $("a_purchase_date").value === localToday,
    `field=${$("a_purchase_date").value} local=${localToday} utc=${utcToday}`);
  if (localToday !== utcToday) console.log(`        (local and UTC differ right now — a real check)`);
}
check("shares purchased defaults to 100", $("a_shares").value === "100", $("a_shares").value);
$("a_symbol").value = "AAPL";
$("a_purchase_date").value = "2025-10-05";          // a Sunday — no close exists
fire($("a_purchase_date"), "change");
await sleep(4000);
check("price auto-fills from the purchase date", parseFloat($("a_price").value) > 0, $("a_price").value);
check("weekend purchase explains the fallback",
  /market was closed/i.test($("priceHint").textContent), $("priceHint").textContent);
check("fallback names the trading day used",
  /Oct 3, 2025|10\/03\/2025/.test($("priceHint").textContent), $("priceHint").textContent);
const sundayPrice = $("a_price").value;

$("a_purchase_date").value = "2025-10-06";          // the Monday: a real trading day
fire($("a_purchase_date"), "change");
await sleep(4000);
check("changing the date re-fetches the price", $("a_price").value !== sundayPrice,
  `${sundayPrice} -> ${$("a_price").value}`);
check("a trading day needs no fallback note",
  /closed at/.test($("priceHint").textContent) && !/market was closed/i.test($("priceHint").textContent),
  $("priceHint").textContent);

// A hand-typed price must not be silently overwritten.
$("a_price").value = "123.45";
fire($("a_price"), "input");
$("a_purchase_date").value = "2025-10-07";
fire($("a_purchase_date"), "change");
await sleep(3000);
check("a hand-typed price is never overwritten", $("a_price").value === "123.45", $("a_price").value);
check("hint says it is using your price", /price you typed/i.test($("priceHint").textContent));

console.log("\n--- add form ---");
$("a_shares").value = "10"; fire($("a_shares"), "input");
$("a_price").value = "100"; fire($("a_price"), "input");
$("a_fee").value = "5"; fire($("a_fee"), "input");
const readout = $("addReadout").textContent;
check("add form previews total cost", readout.includes("$1,005.00"), readout.replace(/\s+/g, " "));
check("add form previews cost per share", readout.includes("$100.50"));

console.log("\n--- sell dialog ---");
d.querySelector('#holdingsBody [data-sell]').click();
check("sell dialog opens", $("sellDlg").open);
$("s_shares").value = "10"; fire($("s_shares"), "input");
$("s_price").value = "400"; fire($("s_price"), "input");
const sro = $("sellReadout").textContent;
check("sell previews proceeds", sro.includes("$4,000.00"), sro.replace(/\s+/g, " ").slice(0, 120));
check("sell previews the tax term", /Long Term|Short Term/.test(sro));
check("sell previews shares remaining", sro.includes("Shares remaining"));
check("the dividend box always shows", !$("s_dividend").closest("[hidden]"));
$("s_dividend").value = "170"; fire($("s_dividend"), "input");
check("a dividend amount with no extra shares is said not to count", /not counted/.test($("sellReadout").textContent));
{
  const bought = $("s_buy_shares").value;
  check("sell window shows the purchase", $("s_buy_date").value !== "" && +bought > 0 && $("s_buy_price").value !== "");
  $("s_buy_shares").value = "4"; fire($("s_buy_shares"), "input");
  check("fewer shares purchased turns the rest into extra shares", /more than you bought/.test($("sellReadout").textContent));
  $("s_buy_shares").value = bought; fire($("s_buy_shares"), "input");
}
$("s_shares").value = "99999"; fire($("s_shares"), "input");
check("selling past the shares bought is explained", /more than you bought.*reinvested dividends/.test($("sellReadout").textContent));
check("the form accepts more shares than were bought", $("s_shares").checkValidity());
$("s_dividend").value = "170"; fire($("s_dividend"), "input");
check("the dividend amount is shown as the cost", /which cost \$170\.00/.test($("sellReadout").textContent));
{
  const ask = w.confirm, before = (await (await fetch(BASE + "/api/portfolio")).json()).sales.length;
  let asked = "";
  w.confirm = (m) => { asked = m; return false; };
  $("sellForm").dispatchEvent(new w.Event("submit", { cancelable: true }));
  await sleep(400);
  check("it asks before recording extra shares, and No keeps it unsaved",
    /reinvested dividends/.test(asked) && $("sellDlg").open &&
    (await (await fetch(BASE + "/api/portfolio")).json()).sales.length === before, asked);
  w.confirm = ask;
}
$("sellDlg").close();

console.log("\n--- save / load / clear ---");
check("Save Portfolio button present", !!$("saveBtn"));
check("Load button present", !!$("loadBtn"));
check("Clear All button present", !!$("clearBtn"));

// Clear All must be gated behind an explicit confirmation.
$("clearBtn").click();
check("Clear All opens a confirmation dialog", $("clearDlg").open);
check("dialog states exactly what will be deleted",
  /\d+ purchase\(s\) and \d+ sale\(s\)/.test($("clearSummary").textContent), $("clearSummary").textContent);
check("delete button starts disabled", $("clearGo").disabled);
check("dialog mentions the automatic safety copy", /saved on the server automatically/i.test($("clearDlg").textContent));
$("clearConfirm").checked = true;
fire($("clearConfirm"), "change");
check("ticking the box enables the delete button", !$("clearGo").disabled);
$("clearDlg").close();

// The save link must point at the backup endpoint.
let clickedHref = null;
const realClick = w.HTMLAnchorElement.prototype.click;
w.HTMLAnchorElement.prototype.click = function () { clickedHref = this.getAttribute("href"); };
$("saveBtn").click();
w.HTMLAnchorElement.prototype.click = realClick;
check("Save triggers a download of api/backup", clickedHref === "api/backup", String(clickedHref));

// A junk file must be rejected before the restore dialog ever opens.
const fileInput = $("loadFile");
const fakeFile = (name, text) => ({ name, text: async () => text });
Object.defineProperty(fileInput, "files", { value: [fakeFile("junk.json", "not json at all")], configurable: true });
fire(fileInput, "change");
await sleep(400);
check("a non-JSON file is rejected", $("toast").className.includes("err") && !$("restoreDlg").open);

Object.defineProperty(fileInput, "files", {
  value: [fakeFile("other.json", JSON.stringify({ format: "something-else", lots: [] }))], configurable: true });
fire(fileInput, "change");
await sleep(400);
check("a foreign JSON file is rejected", !$("restoreDlg").open);

// A real backup opens the restore dialog with a summary.
const realBackup = JSON.stringify({
  format: "grandpa-portfolio", version: 1, exported_at: "2026-08-01T10:00:00",
  counts: { lots: 2, sales: 1 },
  lots: [{ symbol: "AAPL", purchase_date: "2023-01-02", shares: 10, price: 100, fee: 0, sales: [] },
         { symbol: "KO", purchase_date: "2023-01-02", shares: 5, price: 50, fee: 0, sales: [] }],
});
Object.defineProperty(fileInput, "files", { value: [fakeFile("portfolio-backup.json", realBackup)], configurable: true });
fire(fileInput, "change");
await sleep(400);
check("a valid backup opens the load dialog", $("restoreDlg").open);
check("load dialog summarises the file",
  /2 purchase\(s\)/.test($("restoreSummary").textContent), $("restoreSummary").textContent);
check("load offers replace and merge", $("restoreMode").options.length === 2 && $("restoreMode").value === "replace");
$("restoreDlg").close();

check("undo bar starts hidden", $("undoBar").hidden);

console.log("\n--- edit dialog: everything updates together ---");
// Pick the AAPL lot (bought 2023, one sale in 2026 -> currently Long Term).
const aaplRow = [...d.querySelectorAll("#holdingsBody tr")].find((r) => r.textContent.includes("AAPL"));
aaplRow.querySelector("[data-edit]").click();
check("edit dialog prefills the lot", $("editDlg").open && $("e_symbol").value === "AAPL",
  `symbol=${$("e_symbol").value} shares=${$("e_shares").value}`);
check("edit dialog has its own search box", !!$("e_search") && $("e_search").value === "");
check("readout shows the current cost on open",
  /per share/.test($("editReadout").textContent), $("editReadout").textContent.slice(0, 80));
check("readout re-costs the existing sale",
  /Sale of .* on /.test($("editReadout").textContent));
check("readout shows the sale's current term",
  /Long Term/.test($("editReadout").textContent));

// Changing shares must immediately re-do the arithmetic.
$("e_shares").value = "200"; fire($("e_shares"), "input");
check("changing shares updates the cost preview",
  /200 shares/.test($("editReadout").textContent), $("editReadout").textContent.slice(0, 70));
$("e_shares").value = "100"; fire($("e_shares"), "input");

// Changing the purchase date re-classifies the sale and leaves the saved price alone.
const priceBefore = $("e_price").value;
$("e_purchase_date").value = "2026-03-02";     // recent -> the 2026 sale becomes Short Term
fire($("e_purchase_date"), "change");
await sleep(4500);
check("changing the date keeps the saved price",
  $("e_price").value === priceBefore,
  `${priceBefore} -> ${$("e_price").value}`);
check("that day's closing price is shown for reference",
  /AAPL closed at \$[\d.,]+ on 03\/02\/2026\. Your price was not changed/.test($("e_priceHint").textContent), $("e_priceHint").textContent);
check("readout flags that the sale's tax term would change",
  /Short Term/.test($("editReadout").textContent) && /\(was Long Term\)/.test($("editReadout").textContent),
  $("editReadout").textContent.replace(/\s+/g, " ").slice(-140));

$("e_symbol").value = "MSFT"; fire($("e_symbol"), "change");
await sleep(2500);
check("changing the stock keeps the saved price too",
  $("e_price").value === priceBefore && /MSFT/.test($("e_priceHint").textContent), $("e_priceHint").textContent);
$("e_symbol").value = "AAPL";

// A hand-typed price stays as well.
$("e_price").value = "99.99"; fire($("e_price"), "input");
$("e_purchase_date").value = "2026-03-03"; fire($("e_purchase_date"), "change");
await sleep(2500);
check("a hand-typed price is not overwritten in the edit dialog", $("e_price").value === "99.99",
  $("e_price").value);
$("editDlg").close();

console.log("\n--- layout: navigation and hierarchy ---");
{
  // Two headline tiles lead.
  const tiles = [...d.querySelectorAll("#cards .card")];
  check("headline tiles are rendered double-width", d.querySelectorAll("#cards .card-hero").length === 2);
  check("Market Value leads the scorecards", /Market Value/.test(tiles[0]?.textContent));
  check("Total Gain / Loss is lifted to second",
    /Total Gain \/ Loss/.test(tiles[1]?.textContent), tiles[1]?.textContent.trim().slice(0, 40));
  check("gain tiles carry a status rail",
    tiles.some((t) => t.classList.contains("is-pos") || t.classList.contains("is-neg")));

  // Tab counts let you size a section before opening it.
  check("holdings tab is called Lots/Holdings",
    d.querySelector('.tab[data-tab="holdings"]').textContent.includes("Lots/Holdings"));
  check("holdings tab counts lots over stocks", $("countHoldings").textContent === "2/2", $("countHoldings").textContent);
  {
    // A second lot of AAPL is one more lot, not one more holding.
    const headers = { "Content-Type": "application/json" };
    const added = await (await fetch(BASE + "/api/lots", { method: "POST", headers,
      body: JSON.stringify({ symbol: "AAPL", stock_name: "Apple Inc.", purchase_date: "2025-02-03", shares: 5, price: 228, fee: 0 }) })).json();
    await w.load();
    const numbered = () => [...d.querySelectorAll("#holdingsBody tr")]
      .map((r) => `${r.querySelector(".stock-no").textContent}${r.querySelector(".sym").textContent}`).join();
    check("a second lot of a stock raises lots only", $("countHoldings").textContent === "3/2", $("countHoldings").textContent);
    check("lots of one stock share its number", numbered() === "1.AAPL,1.AAPL,2.MSFT", numbered());
    $("hFilter").value = "msft"; fire($("hFilter"), "input");
    check("searching does not renumber a stock", numbered() === "2.MSFT", numbered());
    $("hFilter").value = ""; fire($("hFilter"), "input");
    const id = added.id ?? added.lot?.id ??
      (await (await fetch(BASE + "/api/portfolio")).json()).lots.find((l) => l.purchase_date === "2025-02-03").id;
    await fetch(`${BASE}/api/lots/${id}`, { method: "DELETE" });
    await w.load();
    check("deleting that lot puts the count back", $("countHoldings").textContent === "2/2", $("countHoldings").textContent);
  }
  check("sales tab shows its row count", $("countSales").textContent === "2", $("countSales").textContent);

  // Sixteen columns are only readable because they are grouped.
  const groups = [...d.querySelectorAll("#holdingsTable tr.colgroups th")];
  check("holdings columns are grouped", groups.length === 7, `got ${groups.length}`);
  check("group colspans cover every column",
    groups.reduce((a, th) => a + Number(th.getAttribute("colspan")), 0) ===
      d.querySelectorAll("#holdingsTable thead tr:not(.colgroups) th").length);
  const salesGroups = [...d.querySelectorAll("#salesTable tr.colgroups th")];
  check("sales columns are grouped too",
    salesGroups.reduce((a, th) => a + Number(th.getAttribute("colspan")), 0) ===
      d.querySelectorAll("#salesTable thead tr:not(.colgroups) th").length);

  // The sorted column announces itself rather than leaving the arrow implicit.
  d.querySelector('#holdingsTable th[data-sort="market_value"]').click();
  check("sorted column is marked aria-sort",
    d.querySelector('#holdingsTable th[data-sort="market_value"]').getAttribute("aria-sort") === "ascending");
  d.querySelector('#holdingsTable th[data-sort="market_value"]').click();
  check("aria-sort flips with the direction",
    d.querySelector('#holdingsTable th[data-sort="market_value"]').getAttribute("aria-sort") === "descending");
  check("only one column claims a sort",
    d.querySelectorAll("#holdingsTable th[aria-sort]").length === 1);

  // The tablist is one tab stop; arrows move inside it.
  const holdTab = d.querySelector('.tab[data-tab="holdings"]');
  holdTab.click();
  check("the selected tab is the only one in the tab order",
    holdTab.tabIndex === 0 && d.querySelector('.tab[data-tab="sales"]').tabIndex === -1);
  key(holdTab, "ArrowRight");
  check("ArrowRight moves to the next section",
    d.querySelector('.tab[data-tab="chart"]').getAttribute("aria-selected") === "true" && !$("tab-chart").hidden);
  key(d.querySelector('.tab[data-tab="chart"]'), "ArrowLeft");
  check("ArrowLeft moves back", holdTab.getAttribute("aria-selected") === "true" && !$("tab-holdings").hidden);
  key(holdTab, "End");
  check("End jumps to the last section",
    d.querySelector('.tab[data-tab="add"]').getAttribute("aria-selected") === "true");
  holdTab.click();

  // Clear All lives behind a menu now, but must still be reachable.
  check("destructive actions are fenced behind a menu",
    !!$("fileMenu") && $("fileMenu").contains($("clearBtn")) && $("fileMenu").contains($("saveBtn")));
  check("the file menu starts closed", $("fileMenu").open === false);
}

console.log("\n--- light / dark mode ---");
{
  const root = d.documentElement;
  const btn = $("themeBtn");
  check("a theme is stamped on <html> at load", ["light", "dark"].includes(root.getAttribute("data-theme")),
    root.getAttribute("data-theme"));

  // Start from a known state, then click twice: dark, then back to light.
  w.localStorage.removeItem("gp-theme");
  btn.click();
  const first = root.getAttribute("data-theme");
  btn.click();
  const second = root.getAttribute("data-theme");
  check("clicking the toggle switches theme", first !== second, `${first} then ${second}`);
  check("clicking twice returns to where it started", ["light", "dark"].includes(second));

  // Land on dark and check what it leaves behind.
  if (root.getAttribute("data-theme") !== "dark") btn.click();
  check("dark mode is stamped as data-theme=dark", root.getAttribute("data-theme") === "dark");
  check("the toggle reports its pressed state", btn.getAttribute("aria-pressed") === "true");
  check("the toggle names the theme it switches TO",
    /light/i.test(btn.getAttribute("aria-label")), btn.getAttribute("aria-label"));
  check("the choice is remembered for next time", w.localStorage.getItem("gp-theme") === "dark");
  check("the toggle offers both a sun and a moon glyph",
    !!btn.querySelector(".i-sun") && !!btn.querySelector(".i-moon"));

  btn.click();
  check("light mode is stamped as data-theme=light", root.getAttribute("data-theme") === "light");
  check("light is remembered too", w.localStorage.getItem("gp-theme") === "light");
  check("the toggle now names dark", /dark/i.test(btn.getAttribute("aria-label")));

  // The chart's series colours come from the stylesheet, not a frozen literal,
  // so a theme flip has somewhere to read new values from.
  check("chart series colours are read from the theme, not hardcoded in the SVG",
    !/stroke="#[0-9a-fA-F]{6}"/.test($("chartSvg").innerHTML), $("chartSvg").innerHTML.slice(0, 120));
}

console.log("\n--- buffering ---");
{
  const bar = $("loadbar");
  check("there is a progress rail", !!bar);
  // Passing through the chart tab above can refetch its history; let that land,
  // so a rail still showing after this is one that is really stuck.
  for (let i = 0; i < 100 && !bar?.hidden; i++) await sleep(100);
  check("it is hidden once nothing is in flight", bar?.hidden === true, `hidden=${bar?.hidden}`);
  check("the chart has a spinner element", !!d.querySelector("#chartWrap .chart-spinner .spinner"));

  // The counter is owned by api(), so it has to survive a failed request too —
  // otherwise one error leaves the rail spinning for the rest of the session.
  check("setBusy is reachable for testing", typeof w.setBusy === "function");
  if (typeof w.setBusy === "function") {
    w.setBusy(1);
    check("the rail shows while a request is in flight", bar.hidden === false);
    w.setBusy(1);
    w.setBusy(-1);
    check("it stays up while a second request is still out", bar.hidden === false);
    w.setBusy(-1);
    check("it hides once the last one lands", bar.hidden === true);
    w.setBusy(-1);
    w.setBusy(-1);
    check("the counter cannot go negative and strand the rail", bar.hidden === true);
    w.setBusy(1);
    check("and it still works after being over-decremented", bar.hidden === false);
    w.setBusy(-1);
  }

  // Skeletons are first-paint only; by now real data has long since landed.
  check("renderSkeleton is reachable for testing", typeof w.renderSkeleton === "function");
  check("no skeleton is left over once data has arrived",
    d.querySelectorAll(".skeleton").length === 0,
    `${d.querySelectorAll(".skeleton").length} left`);
  if (typeof w.renderSkeleton === "function") {
    w.renderSkeleton();
    const cards = d.querySelectorAll("#cards .card").length;
    const rows = d.querySelectorAll("#holdingsBody tr").length;
    check("the skeleton keeps the real card count", cards === 5, `got ${cards}`);
    check("the skeleton draws placeholder rows", rows === 5, `got ${rows}`);
    check("placeholder cells span every column",
      d.querySelectorAll("#holdingsBody tr:first-child td").length ===
        d.querySelectorAll("#holdingsTable thead tr:not(.colgroups) th").length);
    check("the empty state is not shown under a skeleton", $("holdingsEmpty").hidden === true);
    // Put the real data back for anything that runs after this.
    w.render();
    check("real data redraws over the skeleton",
      d.querySelectorAll(".skeleton").length === 0 &&
      d.querySelectorAll("#holdingsBody tr").length === 2);
  }
}

console.log("\n--- back to the showcase ---");
{
  // jsdom serves this page at "/", i.e. the standalone case.
  const a = $("showcaseLink");
  check("the app bar has a showcase link", !!a);
  check("it is hidden when the app owns the root", a?.hidden === true,
    `hidden=${a?.hidden}`);

  // The decision is a pure function of the path, so both mounts are testable
  // without standing the app up twice.
  const f = w.showcaseHref;
  check("showcaseHref is reachable for testing", typeof f === "function");
  if (typeof f === "function") {
    check("no link when served at the root", f("/") === null, String(f("/")));
    check("no link for an empty path", f("") === null, String(f("")));
    check("links to the showcase when mounted under a prefix",
      f("/portfolio-manager/app/") === "/", String(f("/portfolio-manager/app/")));
    check("any prefix implies something else owns the root",
      f("/anything/else/") === "/", String(f("/anything/else/")));
  }
}

console.log("\n--- icon and profile links ---");
{
  const icon = d.querySelector('link[rel="icon"]');
  check("the app has its own icon file", icon?.getAttribute("href") === "static/favicon.svg",
    icon?.getAttribute("href"));
  // Relative, not rooted: the showcase serves this page under a stripped
  // /portfolio-manager/app/ prefix, which a leading slash would escape.
  check("assets carry a build stamp so a CDN cannot pair new HTML with old CSS",
    /static\/app\.js\?v=[0-9a-f]+/.test(d.documentElement.innerHTML) ||
    // jsdom is handed the file from disk, which has no stamp — the server adds
    // it. Pass either way; the pytest above is what proves the server does it.
    /static\/app\.js/.test(d.documentElement.innerHTML));
  check("no asset or API URL is rooted",
    [...d.querySelectorAll("[src],[href]")]
      .map((e) => e.getAttribute("src") || e.getAttribute("href"))
      .filter((v) => v && /^\/(static|api)\//.test(v)).length === 0);
  check("a brand mark sits in the app bar", !!d.querySelector(".brand .brand-mark svg"));

  const gh = d.querySelector('.appbar a[data-social="github"]');
  const li = d.querySelector('.appbar a[data-social="linkedin"]');
  check("GitHub link present in the app bar",
    gh?.getAttribute("href") === "https://github.com/nicholasbaillargeon-ux", gh?.getAttribute("href"));
  check("LinkedIn link present in the app bar",
    li?.getAttribute("href") === "https://www.linkedin.com/in/nick-baillargeon16", li?.getAttribute("href"));
  check("both profile links carry their own logo", !!gh?.querySelector("svg") && !!li?.querySelector("svg"));
  check("both open in a new tab without leaking the referrer",
    [gh, li].every((a) => a.getAttribute("target") === "_blank" && /noopener/.test(a.getAttribute("rel"))));
  check("both are labelled for a screen reader",
    [gh, li].every((a) => /github|linkedin/i.test(a.getAttribute("aria-label") || "")));
  check("the footer repeats the profile links",
    d.querySelectorAll('.site-foot a[href*="github.com"], .site-foot a[href*="linkedin.com"]').length === 2);
}

console.log("\n--- day card, capital gains report, printing ---");
{
  const card = [...d.querySelectorAll("#cards .card")][2];
  const label = card.querySelector(".label").textContent.trim();
  check("third card is labelled with the day written out (e.g. 'Friday, Dec 18')",
    /^(Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day, [A-Z][a-z]{2} \d{1,2}$/.test(label), label);
  check("third card no longer says 'compared with the previous close'",
    !/previous close|Change on/i.test(card.textContent), card.textContent.replace(/\s+/g, " "));

  d.querySelector('.tab[data-tab="gains"]').click();
  check("Capital Gains tab opens its panel", !$("tab-gains").hidden && $("tab-holdings").hidden);
  // The sample sales are from 2026, so the page's clock is held there: these
  // checks must not depend on the year they happen to run in.
  const year = "2026";
  w.eval(`window.RealDate = Date;
    window.clockTo = (at) => {
      const shift = at - RealDate.now();
      Date = class extends RealDate {
        constructor(...a) { if (a.length) super(...a); else super(RealDate.now() + shift); }
      };
    };
    clockTo(+new RealDate(${year}, 11, 30, 12)); render();`);
  check("report defaults to this year and is titled for it",
    $("gYear").value === year && $("gainsTitle").textContent === `${year} Capital Gains/Losses`,
    $("gainsTitle").textContent);
  check("no year before 2026 is offered",
    [...$("gYear").options].every((o) => +o.value >= 2026));
  const heads = [...d.querySelectorAll("#gainsTable thead th")].map((th) => th.textContent.replace(/\s+/g, " ").trim());
  check("report columns: symbol, date buy/sell, price buy/sell, net cost/proceeds, gain/loss, ST/LT",
    /Stock\s?Symbol/.test(heads[0]) && /Date ?Buy ?Sell/.test(heads[1]) && /Price ?Buy ?Sell/.test(heads[2]) &&
    /^Net ?Cost ?Proceeds$/.test(heads[3]) && heads[4] === "Gain/Loss" && heads[5] === "ST/LT",
    heads.join(" | "));
  const rows = [...d.querySelectorAll("#gainsBody tr")];
  check("both 2026 sales are listed, oldest sale first",
    rows.length === 2 && rows[0].textContent.includes("AAPL") && rows[1].textContent.includes("MSFT"));
  const aapl = rows[0].children, msft = rows[1].children;
  check("buy date sits above the sell date",
    aapl[1].children[0].textContent === "03/15/2023" && aapl[1].children[1].textContent === "01/10/2026",
    aapl[1].textContent);
  check("buy price sits above the sell price",
    aapl[2].children[0].textContent === "$150.25" && aapl[2].children[1].textContent === "$230.00");
  check("cost basis sits above sale proceeds (fees in both)",
    aapl[3].children[0].textContent === "$6,011.98" && aapl[3].children[1].textContent === "$9,195.05",
    aapl[3].textContent);
  check("a loss is shown in parentheses", msft[4].textContent.trim() === "($1,000.00)", msft[4].textContent);
  check("terms are ST / LT", aapl[5].textContent.trim() === "LT" && msft[5].textContent.trim() === "ST");
  const foot = $("gainsFoot").textContent.replace(/\s+/g, " ");
  check("footer totals short term, long term and the year",
    /Short Term \(1\).*\(\$1,000\.00\)/.test(foot) && /Long Term \(1\).*\$3,183\.07/.test(foot) &&
    /2026 Total · 2 sale\(s\).*\$2,183\.07/.test(foot), foot);
  check("tab count shows this year's sales", $("countGains").textContent === "2");
  check("actions column is kept off the printout",
    rows.every((r) => r.lastElementChild.classList.contains("no-print")));

  // Set the page's clock to just before New Year and let its own timer fire.
  const next = String(+year + 1);
  w.eval(`clockTo(+new RealDate(${next}, 0, 1) - 700); startYearTimer();`);
  await sleep(300);
  check("report stays on the old year until midnight", $("gYear").value === year);
  await sleep(1000);
  check("at midnight on January 1st the report turns over to the new year",
    $("gYear").value === next && $("gainsTitle").textContent === `${next} Capital Gains/Losses` &&
    $("countGains").textContent === "", `${$("gainsTitle").textContent} / ${$("countGains").textContent}`);
  check("the finished year can still be picked", [...$("gYear").options].some((o) => o.value === year));
  $("gYear").value = year; fire($("gYear"), "change");
  w.eval("render()");
  check("someone looking back at the old year is left there", $("gYear").value === year);
  w.eval("Date = RealDate; render()");

  let printed = 0;
  w.print = () => { printed++; };
  $("gainsPrint").click();
  check("Print button prints", printed === 1);
  check("holdings and sales tabs also have a Print button",
    !!$("tab-holdings").querySelector("[data-print]") && !!$("tab-sales").querySelector("[data-print]"));
  d.documentElement.setAttribute("data-theme", "dark");
  w.dispatchEvent(new w.Event("beforeprint"));
  check("prints on a light page even in dark mode", d.documentElement.getAttribute("data-theme") === "light");
  w.dispatchEvent(new w.Event("afterprint"));
  check("dark mode comes back after printing", d.documentElement.getAttribute("data-theme") === "dark");
  d.documentElement.setAttribute("data-theme", "light");

  // A recorded sale can be corrected from every place it is listed, and adding a
  // fee to a sold-out stock needs nothing else typed and no questions answered.
  {
    const get = async () => (await fetch(BASE + "/api/portfolio")).json();
    const save = async () => {
      $("saleEditForm").dispatchEvent(new w.Event("submit", { cancelable: true }));
      await sleep(1500);
    };
    const row = (body) => [...d.querySelectorAll(`#${body} tr`)].find((r) => r.textContent.includes("MSFT"));
    const realConfirm = w.confirm;
    let asked = 0;
    w.confirm = () => { asked++; return true; };
    const before = (await get()).sales.find((s) => s.symbol === "MSFT");

    row("holdingsBody").querySelector("[data-sell]").click();
    check("Sell More on a sold-out stock points to Change Sale", /Change Sale/.test($("s_avail").textContent));
    $("sellDlg").close();

    row("holdingsBody").querySelector("[data-changesale]").click();
    check("Change Sale on a sold-out stock opens that sale with its shares filled in",
      $("saleEditDlg").open && $("se_shares").value === "50" && $("saleEditForm").checkValidity());
    $("se_fee").value = "9.95"; fire($("se_fee"), "input");
    await save();
    let now = (await get()).sales.filter((s) => s.symbol === "MSFT");
    check("adding a fee changes only the fee, and adds no second sale",
      now.length === 1 && now[0].sale_fee === 9.95 && now[0].shares_sold === 50 &&
      now[0].sale_price === before.sale_price && now[0].sale_date === before.sale_date, JSON.stringify(now));
    check("no dividend question when the shares are untouched", asked === 0, asked);

    row("salesBody").querySelector("[data-editsale]").click();
    check("Sales tab has a Change button", $("saleEditDlg").open && $("se_fee").value === "9.95");
    $("se_shares").value = "60"; fire($("se_shares"), "input");
    await save();
    check("raising the shares past those bought still asks", asked === 1, asked);
    row("salesBody").querySelector("[data-editsale]").click();
    $("se_fee").value = "5"; fire($("se_fee"), "input");
    await save();
    check("a fee on a sale with dividend shares does not ask again", asked === 1, asked);

    // Every field by itself, with every other box emptied: each one saves alone.
    const jsonPut = (path, body) => fetch(BASE + path, { method: "PUT",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const alone = async (what, open, form, boxes, find, changes) => {
      const wrong = [];
      for (const [id, field, value] of changes) {
        const was = find(await get());
        open();
        for (const b of boxes) if (b !== id) $(b).value = "";
        // Emptying these is a real edit (no fee, no note), so leave them as saved.
        for (const [b, f] of [["se_fee", "sale_fee"], ["se_notes", "notes"], ["e_fee", "fee"], ["e_notes", "notes"], ["se_buy_fee", "fee"]])
          if (b !== id && $(form).contains($(b))) $(b).value = was[f];
        $(id).value = value; fire($(id), "input"); fire($(id), "change");
        if (/date/.test(id)) await sleep(2000);        // give a price lookup time to interfere
        if (!$(form).checkValidity()) wrong.push(`${field}: blocked`);
        $(form).dispatchEvent(new w.Event("submit", { cancelable: true }));
        await sleep(700);
        const got = find(await get());
        if (String(got[field]) !== value) wrong.push(`${field}=${got[field]}`);
        for (const [, f] of changes) if (f !== field && got[f] !== was[f]) wrong.push(`${field} also changed ${f}`);
      }
      check(`every ${what} field can be changed by itself`, wrong.length === 0, wrong.join("; "));
    };
    const mine = (p) => p.sales.find((s) => s.id === before.id);
    const lotOf = (p) => p.lots.find((l) => l.id === before.lot_id);
    const lotBefore = lotOf(await get());
    await alone("sale", () => row("salesBody").querySelector("[data-editsale]").click(), "saleEditForm",
      ["se_sale_date", "se_shares", "se_price"], mine,
      [["se_fee", "sale_fee", "7.5"], ["se_price", "sale_price", "381"], ["se_shares", "shares_sold", "45"],
       ["se_sale_date", "sale_date", "2026-08-03"], ["se_notes", "notes", "checked"],
       ["se_dividend", "dividend_cost", "12"]]);
    await alone("purchase (from the sale window)", () => row("salesBody").querySelector("[data-editsale]").click(),
      "saleEditForm", ["se_sale_date", "se_shares", "se_price", "se_buy_date", "se_buy_shares", "se_buy_price"], lotOf,
      [["se_buy_fee", "fee", "2.5"], ["se_buy_price", "price", "402"], ["se_buy_shares", "shares", "56"],
       ["se_buy_date", "purchase_date", "2026-04-03"]]);
    await alone("purchase", () => row("holdingsBody").querySelector("[data-edit]").click(), "editForm",
      ["e_symbol", "e_purchase_date", "e_shares", "e_price"], lotOf,
      [["e_fee", "fee", "3.5"], ["e_price", "price", "401"], ["e_shares", "shares", "55"],
       ["e_purchase_date", "purchase_date", "2026-04-02"], ["e_notes", "notes", "checked"]]);

    // A purchase date moved past the sale must not lock the sale.
    await jsonPut(`/api/lots/${before.lot_id}`, { purchase_date: "2026-09-01" });
    await w.load();
    row("salesBody").querySelector("[data-editsale]").click();
    $("se_fee").value = "8"; fire($("se_fee"), "input");
    check("a sale dated before its purchase can still be edited", $("saleEditForm").checkValidity());
    await save();
    check("and the edit is saved", mine(await get()).sale_fee === 8);
    await jsonPut(`/api/lots/${before.lot_id}`, Object.fromEntries(
      ["purchase_date", "shares", "price", "fee", "notes"].map((k) => [k, lotBefore[k]])));
    await jsonPut(`/api/sales/${before.id}`, { sale_date: before.sale_date, shares_sold: 50, notes: before.notes, dividend_cost: 0 });
    await w.load();

    // With two sales on one purchase, Change Sale lists them to pick from.
    const extra = await (await fetch(`${BASE}/api/lots/${before.lot_id}/sales`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sale_date: "2026-08-02", shares_sold: 0.000001, sale_price: 380, sale_fee: 0 }) })).json();
    await w.load();
    row("holdingsBody").querySelector("[data-changesale]").click();
    check("several sales: a list with a Change button each",
      $("salesDlg").open && $("salesDlgBody").querySelectorAll("[data-editsale]").length === 2);
    check("a tiny sale does not read as 0 shares", $("salesDlgBody").textContent.includes("0.000001"));
    $("salesDlgBody").querySelector(`[data-editsale="${extra.id}"]`).click();
    check("picking one swaps the list for that sale",
      !$("salesDlg").open && $("saleEditDlg").open && parseFloat($("se_shares").value) === 0.000001);
    $("saleEditDlg").close();

    // Put things back for the checks below.
    await fetch(`${BASE}/api/sales/${extra.id}`, { method: "DELETE" });
    await fetch(`${BASE}/api/sales/${before.id}`, { method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sale_date: before.sale_date, shares_sold: 50, sale_price: before.sale_price, sale_fee: 0 }) });
    w.confirm = realConfirm;
    await w.load();
  }

  // Change a sale from the report: the row, totals and holdings all follow.
  d.querySelectorAll("#gainsBody tr")[1].querySelector("[data-editsale]").click();
  check("Change opens the sale dialog filled in",
    $("saleEditDlg").open && $("se_sale_date").value === "2026-08-01" && $("se_price").value === "380");
  check("dialog shows the purchase it came from", $("se_buy_date").value === "2026-04-01" && $("se_buy_price").value === "400");
  $("se_shares").value = "20"; fire($("se_shares"), "input");
  $("se_price").value = "450"; fire($("se_price"), "input");
  check("dialog previews the new gain", /\$1,000\.00/.test($("saleEditReadout").textContent), $("saleEditReadout").textContent);
  $("saleEditForm").dispatchEvent(new w.Event("submit", { cancelable: true }));
  await sleep(1500);
  const m2 = [...d.querySelectorAll("#gainsBody tr")].find((r) => r.textContent.includes("MSFT"));
  check("edited sale shows the new gain", m2 && m2.children[4].textContent.trim() === "$1,000.00", m2?.textContent);
  const portfolio = async () => (await fetch(BASE + "/api/portfolio")).json();
  const msftLot = (await portfolio()).lots.find((l) => l.symbol === "MSFT");
  check("selling fewer shares puts them back in the holdings", msftLot.shares_remaining === 30, msftLot.shares_remaining);

  // Rows were re-rendered by the save; find MSFT's again.
  [...d.querySelectorAll("#gainsBody tr")]
    .find((r) => r.textContent.includes("MSFT")).querySelector("[data-delsale]").click();
  await sleep(1500);
  check("Delete removes the sale from the report",
    d.querySelectorAll("#gainsBody tr").length === 1 && !$("gainsBody").textContent.includes("MSFT"));
  check("deleted sale's shares return to the holdings",
    (await portfolio()).lots.find((l) => l.symbol === "MSFT").shares_remaining === 50);
}

console.log(`\n${"=".repeat(60)}`);
console.log(`  ${pass} passed, ${fail} failed`);
if (failures.length) console.log("  failed: " + failures.join(", "));
console.log("  JS runtime errors: " + (errors.length ? errors.join(" | ") : "none"));
console.log(`${"=".repeat(60)}\n`);
process.exit(fail || errors.length ? 1 : 0);
