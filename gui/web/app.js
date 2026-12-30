// The app document: Packing, Sessions and Session details (ADR
// 0003). The page renders what the bridge sends. What Packing says is decided in gui/app_bridge.py, what the Sessions pages say in
// gui/sessions_payload.py; the page keeps only which order rows were toggled,
// how the SKU table is sorted, which session is selected and which orders are
// open in details. Every string from the bridge goes in through textContent.
// Specs: docs/superpowers/specs/2026-10-08-ui-refresh-phase3-packing-statistics-design.md
// and 2026-10-08-ui-refresh-phase4-sessions-design.md
"use strict";

const els = {};
const view = {
  bridge: null,
  sessionId: null,
  query: null,
  ptab: "orders",        // Packing's tab: orders or products
  toggled: Object.create(null),  // order numbers are data: no inherited keys
  sort: { key: "left", dir: -1 },
  toastTimer: 0,
  sel: null,             // the selected session's key
  tab: null,
  exportOpen: false,
  datesOpen: false,
  detailsKey: "",
  dMore: false,                // Session details: "More numbers" is open
  dTab: "all",                 // Session details: "all" or "check"
  dOpen: Object.create(null),  // order numbers open in Session details
  confirmReturn: null,         // what had the focus when the question opened
};

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function show(node, on) {
  node.hidden = !on;
}

// A rebuild drops the focus with the nodes it replaces: give it back to the
// node that has the same dataset key, if the rebuild kept one.
function rebuild(container, fragment, selector, key) {
  const held = container.contains(document.activeElement)
    ? document.activeElement.dataset[key] : undefined;
  container.replaceChildren(fragment);
  if (held === undefined) return;
  const again = Array.from(container.querySelectorAll(selector))
    .find(function (node) { return node.dataset[key] === held; });
  if (again) again.focus();
}

// Locale grouping and decimals for on-screen numbers (exports never use this).
function num(n) {
  return Number(n).toLocaleString(document.documentElement.lang);
}

// A sentence with the query in the middle: the query is a node, so the
// translation can put it anywhere in the sentence.
function slotted(node, text, slot) {
  const parts = text.split("{query}");
  node.replaceChildren(parts[0], slot, parts.slice(1).join("{query}"));
}

// The page's own state belongs to one open list: another one drops it.
function syncSession() {
  const session = view.bridge.session || {};
  const id = session.id ? session.id + "\n" + session.list : "";
  if (id === view.sessionId) return;
  view.sessionId = id;
  view.ptab = "orders";
  view.toggled = Object.create(null);
  view.sort = { key: "left", dir: -1 };
}

// --- which block shows, the header, 3b and 3c --------------------------------

function renderFrame() {
  syncSession();
  const bridge = view.bridge;
  const shell = bridge.shell || {};
  const session = bridge.session || {};
  const state = session.state || "none";
  const page = bridge.page;
  const packing = page === "packing";
  const client = !!shell.client;
  const on = function (condition) { return !bridge.covered && condition; };
  // The sidebar is Qt, so a change of page is no click here: close the menus.
  if (page !== "sessions" && (view.datesOpen || view.exportOpen)) {
    view.datesOpen = view.exportOpen = false;
    renderPane();
  }

  // The work list is every client's, so it needs none chosen.
  const list = packing && state === "none" && (client || !!shell.clients);
  show(els.work, on(list));
  show(els.wSessions, client);
  show(els.noClient, on(!client && !list));
  show(els.chooseClient, !!shell.clients);
  els.noClientTitle.textContent = packing ? t("Choose a client to begin") : t("Choose a client");
  els.noClientText.textContent = packing
    ? t("Sessions, packing lists and SKU mapping all belong to one client.")
    : t("Pick a client in the bar above to see its sessions.");
  show(els.head, on(client && packing && state !== "none"));
  show(els.opening, on(client && packing && state === "opening"));
  show(els.failed, on(client && packing && state === "failed"));
  show(els.packing, on(client && state === "open" && packing));
  show(els.sessions, on(client && page === "sessions"));
  show(els.details, on(client && page === "details"));
  if (bridge.covered) show(els.toast, false);
  renderConfirm();

  const open = state === "open";
  els.headTitle.textContent = session.list || "";
  els.headTitle.title = els.headTitle.textContent;
  show(els.headLine, open);
  show(els.headTabs, open);
  renderTabs();

  const step = session.step || 0;
  els.stepCount.textContent = t("Working · step {step} of 3", {step: step});
  els.stepName.textContent = session.stepName || "";
  els.stepList.textContent = session.list || "";
  els.stepId.textContent = session.id || "";
  els.stepBars.forEach(function (bar, index) {
    bar.classList.toggle("done", index < step);
  });

  els.failedTitle.textContent = session.title || "";
  els.failedText.textContent = session.text || "";
}

function renderTabs() {
  const products = view.ptab === "products";
  els.tabOrders.setAttribute("aria-checked", String(!products));
  els.tabProducts.setAttribute("aria-checked", String(products));
  show(els.ordersTab, !products);
  show(els.productsTab, products);
}

function showTab(tab) {
  syncSession();
  view.ptab = tab;
  renderTabs();
}

// The header's line under the list's name.
function renderHead(totals) {
  const orders = totals.orders || 0;
  const left = orders - (totals.done || 0);
  els.headLeft.textContent = totals.complete
    ? t("All orders packed")
    : tn("{n} order left", "{n} orders left", left, {n: num(left)});
  els.headOf.textContent = totals.complete ? "" : t("of {total}", {total: num(orders)});
  els.headItems.textContent = t("{packed} of {total} items packed",
    {packed: num(totals.packed || 0), total: num(totals.units || 0)});
  show(els.headSkippedDot, !!totals.skipped);
  show(els.headSkipped, !!totals.skipped);
  els.headSkipped.textContent = t("{n} skipped", {n: num(totals.skipped || 0)});
  els.tabOrdersCount.textContent = num(orders);
}

// --- the work list (no list open) ---------------------------------------------

function workRow(row) {
  const node = el("div", "app-w-row");
  node.dataset.work = row.key;
  // Long names and Bulgarian sentences wrap: nothing here is cut short.
  // A zero-width space lets a long file-like name break after an underscore.
  node.append(el("span", "app-strong", row.client),
    el("span", "", row.list.replace(/_/g, "_\u200b")),
    el("span", "", row.count), el("span", "app-secondary", row.when));
  const cell = el("span", "app-w-action");
  if (row.action) {
    const button = el("button", "btn " + (row.primary ? "primary" : "secondary"), row.action);
    button.type = "button";
    button.dataset.action = "workAction";
    button.dataset.key = row.key;
    button.disabled = !row.enabled;
    cell.appendChild(button);
  }
  node.appendChild(cell);
  return node;
}

function renderWork() {
  const work = view.bridge.work || {};
  show(els.wLoading, !!work.loading);
  show(els.wEmpty, !!work.empty);
  show(els.wNoMatch, !!work.noMatch);
  els.wFailed.replaceChildren.apply(els.wFailed, (work.failed || []).map(function (line) {
    return el("div", "banner danger", line);
  }));
  const built = document.createDocumentFragment();
  (work.groups || []).forEach(function (group) {
    const card = el("section", "card app-w-group");
    card.appendChild(el("h2", "app-w-label", group.label));
    group.rows.forEach(function (row) { card.appendChild(workRow(row)); });
    built.appendChild(card);
  });
  rebuild(els.wGroups, built, "button", "key");
  els.wOlder.textContent = work.older || "";
  show(els.wOlder, !!work.older);
}

// --- Packing ------------------------------------------------------------------

// Badge text is translated where it is drawn: t() reads the catalogue that
// arrives with the bridge, so it cannot run when this file loads.
function orderBadge(status) {
  if (status === "packed") return badge("badge success", t("Packed"));
  if (status === "in_progress") return badge("badge info", t("In progress"));
  return badge("badge neutral", t("Not started"));
}

function itemBadge(state) {
  if (state === "complete") return badge("badge success", t("Complete"));
  if (state === "partial") return badge("badge info", t("Partial"));
  return badge("badge neutral", t("Pending"));
}
const SVG_NS = "http://www.w3.org/2000/svg";
const CHEVRON_DOWN = "m6 9 6 6 6-6";
const CHEVRON_RIGHT = "m9 18 6-6-6-6";

function glyph(d) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "glyph");
  svg.setAttribute("viewBox", "0 0 24 24");
  const path = document.createElementNS(SVG_NS, "path");
  path.setAttribute("d", d);
  svg.appendChild(path);
  return svg;
}

function badge(cls, text) {
  return el("span", cls, text);
}

// Text that an ellipsis may cut keeps its whole self in the tooltip.
function cut(cls, text) {
  const node = el("span", "app-cut " + cls, text);
  node.title = text;
  return node;
}

function isOpen(order) {
  return order.number in view.toggled ? view.toggled[order.number] : !!order.open;
}

function orderRow(order) {
  const open = isOpen(order);
  const row = el("button", "tbl-row app-order");
  row.type = "button";
  row.dataset.order = order.number;
  row.setAttribute("aria-expanded", String(open));

  const first = el("span", "app-order-no");
  first.appendChild(glyph(open ? CHEVRON_DOWN : CHEVRON_RIGHT));
  first.appendChild(el("span", "app-order-label", order.label));
  if (order.skipped) first.appendChild(el("span", "badge warning", t("Skipped")));
  row.appendChild(first);

  row.appendChild(cut("app-order-summary", order.summary));
  row.appendChild(el("span", "app-qty", order.packed + " / " + order.units));
  const status = el("span", "app-status");
  status.appendChild(orderBadge(order.status));
  row.appendChild(status);
  row.appendChild(el("span", "app-order-courier", order.courier));
  return row;
}

function itemRow(item) {
  const row = el("div", "tbl-row app-item" + (item.hit ? " hit" : ""));
  row.appendChild(cut("app-item-sku", item.sku));
  row.appendChild(cut("", item.product));
  row.appendChild(el("span", "app-qty", item.packed + " / " + item.required));
  const status = el("span", "app-status");
  status.appendChild(itemBadge(item.state));
  row.appendChild(status);
  row.appendChild(el("span"));
  return row;
}

function renderPacking() {
  syncSession();
  const packing = view.bridge.packing || {};
  const totals = packing.totals || {};
  const query = packing.query || "";
  // What the packer opened by hand belongs to one filter text.
  if (query !== view.query) {
    view.query = query;
    view.toggled = Object.create(null);
  }
  const orders = totals.orders || 0;
  const done = totals.done || 0;
  renderHead(totals);
  renderTabs();

  show(els.complete, !!totals.complete);
  els.completeText.textContent = t("{done} of {total} orders packed.", {done: num(done), total: num(orders)});

  const hits = packing.hits || 0;
  const courier = packing.courier || "";
  const counts = {hits: num(hits), total: num(orders)};
  show(els.filterLine, !!courier || (!!query && hits > 0));
  els.filterQuery.textContent = courier || query;
  slotted(els.filterText, courier
    ? t("{hits} of {total} orders go with {query}", counts)
    : t("{hits} of {total} orders contain {query}", counts), els.filterQuery);
  show(els.noMatch, !!query && hits === 0);
  els.noMatchQuery.textContent = query;
  slotted(els.noMatchText, t("Nothing in this packing list contains “{query}”."), els.noMatchQuery);
  show(els.rows, !(query && hits === 0));

  // ponytail: the whole index is rebuilt on every push. Fine at a few hundred
  // orders; patch rows in place if a list ever reaches thousands.
  const rows = document.createDocumentFragment();
  (packing.groups || []).forEach(function (group) {
    const head = el("div", "tbl-group");
    head.appendChild(el("span", "tbl-group-label", group.label));
    head.appendChild(el("span", "tbl-group-count", group.count));
    head.appendChild(el("span", "tbl-group-note", group.note));
    rows.appendChild(head);
    group.orders.forEach(function (order) {
      rows.appendChild(orderRow(order));
      if (isOpen(order)) order.items.forEach(function (item) { rows.appendChild(itemRow(item)); });
    });
  });
  rebuild(els.rows, rows, ".app-order", "order");
}

function toggleOrder(number) {
  const current = (view.bridge.packing.groups || [])
    .flatMap(function (group) { return group.orders; })
    .find(function (order) { return order.number === number; });
  if (!current) return;
  view.toggled[number] = !isOpen(current);
  renderPacking();
  // The redraw replaced the row: Enter or Space again must reach the new one.
  const row = Array.from(els.rows.querySelectorAll(".app-order"))
    .find(function (node) { return node.dataset.order === number; });
  if (row) row.focus();
}

// --- Packing: the Products tab ------------------------------------------------

// Column: its label and the direction a first click sorts it.
const SORT = { sku: 1, product: 1, total: -1, packed: -1, left: -1, state: 1 };
const STATE_ORDER = { pending: 0, partial: 1, packed: 2 };

function sortLabel(key) {
  return {
    sku: t("SKU"), product: t("Product"), total: t("Total qty"),
    packed: t("Packed qty"), left: t("Left"), state: t("Status"),
  }[key];
}

function skuBadge(state) {
  if (state === "packed") return badge("badge success", t("Packed"));
  if (state === "partial") return badge("badge info", t("Partial"));
  return badge("badge neutral", t("Pending"));
}

function sortedSkus(skus) {
  const key = view.sort.key;
  const dir = view.sort.dir;
  const value = function (row) { return key === "state" ? STATE_ORDER[row.state] : row[key]; };
  return skus.slice().sort(function (a, b) {
    const va = value(a);
    const vb = value(b);
    const order = typeof va === "string" ? va.localeCompare(vb) : va - vb;
    return order * dir || a.sku.localeCompare(b.sku);
  });
}

function percent(done, total) {
  return (total ? Math.round(done / total * 100) : 0) + "%";
}

function courierBlock(courier) {
  const left = courier.total - courier.done;
  const block = el("div", "app-courier");
  const line = el("div", "app-courier-line");
  line.appendChild(el("span", "app-courier-name", courier.name));
  line.appendChild(el("span", "app-courier-done", t("{done} done", {done: courier.done})));
  line.appendChild(el("span", "app-courier-of", t("of {total}", {total: courier.total})));
  block.appendChild(line);
  const track = el("div", "track tall");
  const fill = el("div", "track-fill");
  fill.style.width = percent(courier.done, courier.total);
  track.appendChild(fill);
  block.appendChild(track);
  block.appendChild(el("span", "app-courier-left",
    left ? tn("{n} order left", "{n} orders left", left) : t("All packed")));
  return block;
}

function skuRow(sku) {
  const row = el("div", "tbl-row app-sku");
  row.appendChild(el("span", "app-sku-code", sku.sku));
  row.appendChild(cut("", sku.product));
  row.appendChild(el("span", "app-num", sku.total));
  row.appendChild(el("span", "app-num", sku.packed));
  row.appendChild(el("span", "app-num app-left" + (sku.left ? "" : " zero"), sku.left));
  const status = el("span");
  status.appendChild(skuBadge(sku.state));
  row.appendChild(status);
  return row;
}

// An empty list says so in one line rather than going blank.
function emptyLine(text) {
  return el("div", "app-empty-line", text);
}

function renderProducts() {
  syncSession();
  const products = view.bridge.products || {};
  const couriers = products.couriers || [];
  const skus = products.skus || [];
  els.tabProductsCount.textContent = num(skus.length);
  renderTabs();

  els.couriers.replaceChildren.apply(els.couriers,
    couriers.length ? couriers.map(courierBlock) : [emptyLine(t("No couriers yet"))]);

  const key = view.sort.key;
  const dir = view.sort.dir;
  const by = sortLabel(key);
  // "most first" only fits the number columns (those a first click sorts downwards).
  const sorted = dir === -1 && SORT[key] === -1
    ? tn("{n} SKU · sorted by {by}, most first", "{n} SKUs · sorted by {by}, most first",
      skus.length, {by: by})
    : tn("{n} SKU · sorted by {by}", "{n} SKUs · sorted by {by}", skus.length, {by: by});
  els.skuMeta.textContent = sorted + " · " +
    t("{n} fully packed", {n: num(products.fully_packed || 0)});
  els.sortHeads.forEach(function (head) {
    const on = head.dataset.col === key;
    if (on) head.setAttribute("aria-sort", dir === 1 ? "ascending" : "descending");
    else head.removeAttribute("aria-sort");
    const button = head.firstElementChild;
    button.textContent = sortLabel(head.dataset.col) + (on ? (dir === 1 ? " ↑" : " ↓") : "");
  });
  els.skuRows.replaceChildren.apply(els.skuRows,
    skus.length ? sortedSkus(skus).map(skuRow) : [emptyLine(t("No SKUs yet"))]);
}

function sortBy(key) {
  view.sort = { key: key, dir: view.sort.key === key ? -view.sort.dir : SORT[key] };
  renderProducts();
}

// --- Sessions -----------------------------------------------------------------

// An input shows what Python last said, unless the packer is typing in it.
function setInput(input, value) {
  if (document.activeElement !== input && input.value !== value) input.value = value;
}

// The status chip: the word on its tone, and a dot that is solid when a
// person set the status and hollow when the system inferred it.
function chip(row) {
  const node = el("span", "badge " + (row.tone || "neutral"));
  node.appendChild(el("span", "dot" + (row.manual ? " solid" : "")));
  node.appendChild(document.createTextNode(row.label || ""));
  return node;
}

function fillClass(row) {
  return row.status === "completed" ? "app-bar-fill success" : "app-bar-fill";
}

function sessionRows() {
  return (view.bridge.sessions || {}).rows || [];
}

function selectedRow() {
  return sessionRows().find(function (row) { return row.key === view.sel; }) || null;
}

function sessionRow(row) {
  const node = el("button", "tbl-row app-srow");
  node.type = "button";
  node.dataset.session = row.key;
  node.title = row.actionLabel ? t("Double-click: {action}", {action: row.actionLabel}) : "";
  const status = el("span");
  status.appendChild(chip(row));
  node.appendChild(status);
  const list = el("span", "app-s-packing");
  list.title = row.list;
  list.appendChild(el("span", "app-cut app-s-name", row.list));
  list.appendChild(el("span", "mono app-s-id", row.id));
  node.appendChild(list);
  const orders = el("span", "app-s-orders");
  const bar = el("span", "app-bar");
  const fill = el("span", fillClass(row));
  fill.style.width = (row.pct || 0) + "%";
  bar.appendChild(fill);
  orders.appendChild(bar);
  orders.appendChild(el("span", "mono", row.orders));
  node.appendChild(orders);
  node.appendChild(cut("app-s-wide app-s-touched", row.touched));
  return node;
}

// The pane, the selection mark and the Export menu: the page's own state,
// redrawn without rebuilding the rows (a double-click needs its row to stay).
function renderPane() {
  const row = selectedRow();
  els.sMain.classList.toggle("pane-open", !!row);
  show(els.sPane, !!row);
  show(els.sExportMenu, view.exportOpen);
  els.sExport.setAttribute("aria-expanded", String(view.exportOpen));
  show(els.sDatesMenu, view.datesOpen);
  els.sDates.setAttribute("aria-expanded", String(view.datesOpen));
  Array.from(els.sRows.children).forEach(function (node) {
    node.setAttribute("aria-pressed", String(node.dataset.session === view.sel));
  });
  if (!row) return;

  els.pChip.replaceChildren(chip(row));
  els.pList.textContent = row.list;
  els.pList.title = row.list;
  els.pWhy.textContent = row.setBy + " · " + row.why;
  els.pOrders.textContent = row.orders;
  els.pFill.className = fillClass(row);
  els.pFill.style.width = (row.pct || 0) + "%";
  els.pOrdersNote.textContent = row.ordersNote;
  els.pFacts.replaceChildren.apply(els.pFacts, (row.facts || []).map(function (fact) {
    const line = el("div", "app-p-fact");
    line.appendChild(el("span", "app-p-label", fact.label));
    const value = el("span", "app-p-value", fact.value);
    value.title = fact.value;
    line.appendChild(value);
    return line;
  }));
  show(els.pNote, !!row.note);
  els.pNote.classList.toggle("warn", !!row.warn);
  els.pNoteText.textContent = row.note || "";
  show(els.pAction, !!row.actionLabel);
  els.pAction.textContent = row.actionLabel || "";
  els.pAction.disabled = !row.enabled;
  show(els.pDetails, !!row.canDetails);
}

function renderSessions() {
  const s = view.bridge.sessions || {};
  const loading = s.mode === "loading";
  const rows = s.rows || [];
  const focused = document.activeElement && document.activeElement.dataset
    ? document.activeElement.dataset : {};
  const focusedTab = focused.tab;
  const focusedSession = focused.session;

  if (s.tab !== view.tab) {
    view.tab = s.tab;
    view.sel = null;
  }
  if (!rows.some(function (row) { return row.key === view.sel; })) view.sel = null;

  els.sTabs.replaceChildren.apply(els.sTabs, (s.tabs || []).map(function (tab) {
    const button = el("button", "segment");
    button.type = "button";
    button.dataset.tab = tab.key;
    button.setAttribute("role", "radio");
    button.setAttribute("aria-checked", String(tab.key === s.tab));
    button.appendChild(document.createTextNode(tab.label));
    button.appendChild(el("span", "segment-count", loading ? "–" : tab.count));
    return button;
  }));
  setInput(els.sQuery, s.query || "");
  setInput(els.sFrom, s.dateFrom || "");
  setInput(els.sTo, s.dateTo || "");
  show(els.sQueryClear, !!s.query);
  els.sDatesLabel.textContent = s.datesLabel || "";
  els.sDatesDefault.setAttribute("aria-checked", String(!!s.defaultDates));
  els.sDatesAll.setAttribute("aria-checked", String(!s.dateFrom && !s.dateTo));
  els.sRefresh.disabled = !!s.refreshing;
  const when = s.refreshing ? t("Refreshing…") : s.stamp ? t("Last refreshed") + " " + s.stamp : "";
  els.sRefresh.title = t("Refresh  F5") + (when ? "\n" + when : "");
  els.sExport.disabled = !(s.shown > 0);
  if (els.sExport.disabled) view.exportOpen = false;
  els.sExportTitle.textContent = s.exportTitle || "";

  const failure = s.failure || {};
  show(els.sFailed, !!s.failed);
  els.sFailedPath.textContent = failure.path || "";
  els.sFailedAt.textContent = failure.at || "";
  els.sFailedCause.textContent = failure.cause || "";
  els.sFailedFrom.textContent = failure.from || "";
  show(els.sFailedFromLine, !!failure.from);

  show(els.sLoading, loading);
  show(els.sSkeleton, loading);
  // With the server away an empty list is not a fact about the client.
  show(els.sEmpty, s.mode === "empty" && !s.failed);
  show(els.sNoMatch, !!s.noMatch);
  els.sNoMatchText.textContent = s.noMatchText || "";
  els.sCount.textContent = s.count || "";

  // ponytail: every row is rebuilt on every push. Fine at a few hundred
  // sessions; patch rows in place if a client ever lists thousands.
  const built = document.createDocumentFragment();
  rows.forEach(function (row) { built.appendChild(sessionRow(row)); });
  els.sRows.replaceChildren(built);
  renderPane();

  // The redraw replaced what had the focus: give it back.
  const again = focusedTab
    ? Array.from(els.sTabs.children).find(function (n) { return n.dataset.tab === focusedTab; })
    : focusedSession
      ? Array.from(els.sRows.children).find(function (n) { return n.dataset.session === focusedSession; })
      : null;
  if (again) again.focus();
}

function sendFilter(change) {
  const s = view.bridge.sessions || {};
  // "default" is Last 30 days: Python works the two dates out, so they move
  // with the day. A date field sends what it holds.
  const next = Object.assign({
    tab: s.tab || "all",
    query: els.sQuery.value,
    dateFrom: s.defaultDates ? "default" : s.dateFrom || "",
    dateTo: s.defaultDates ? "default" : s.dateTo || "",
  }, change || {});
  view.bridge.setSessionsFilter(next.tab, next.query, next.dateFrom, next.dateTo);
}

// 7c. Drawn over whichever page is showing; never under Packer Mode.
function renderConfirm() {
  const confirm = view.bridge.confirm || {};
  const open = !view.bridge.covered && !!confirm.key;
  const was = !els.confirm.hidden;
  show(els.confirm, open);
  els.confirmId.textContent = confirm.id || "";
  els.confirmBody.textContent = confirm.body || "";
  els.confirmCarry.textContent = confirm.carry || "";
  if (open && !was) {
    view.confirmReturn = document.activeElement;
    els.confirmCancel.focus();
  } else if (!open && was) {
    // Back to what the question interrupted, if the page still has it.
    const back = view.confirmReturn;
    if (back && back.isConnected) back.focus();
  }
}

function closeDates() {
  view.datesOpen = false;
  renderPane();
}

function pickDates(from, to) {
  closeDates();
  els.sDates.focus();
  sendFilter({ dateFrom: from, dateTo: to });
}

function onDoubleClick(event) {
  const line = event.target.closest("[data-work]");
  if (line) {
    // A double-click on the button itself has already clicked it.
    const button = line.querySelector("button");
    if (button && !button.disabled && !event.target.closest("button")) {
      view.bridge.workAction(line.dataset.work);
    }
    return;
  }
  const node = event.target.closest("[data-session]");
  if (!node) return;
  const row = sessionRows().find(function (r) { return r.key === node.dataset.session; });
  if (row && row.enabled && row.action) view.bridge.sessionAction(row.key);
}

// A right-click on a row asks Python for its menu (gui/row_menu.py). Anywhere
// else the view keeps its own menu for selected text and text fields.
function onContextMenu(event) {
  const node = event.target.closest(".app-order[data-order], [data-work], [data-session]");
  if (!node) return;
  event.preventDefault();
  let x = event.clientX;
  let y = event.clientY;
  if (!x && !y) {  // the Menu key has no pointer
    const box = node.getBoundingClientRect();
    x = box.left + 24;
    y = box.bottom;
  }
  const data = node.dataset;
  const kind = data.order !== undefined ? "order" : data.work !== undefined ? "work" : "session";
  view.bridge.rowMenu(kind, data.order ?? data.work ?? data.session, Math.round(x), Math.round(y));
}

// These reach the page only while it has the focus, which a click gives it.
function onKey(event) {
  const bridge = view.bridge;
  const page = bridge.page;
  if (event.key === "Escape") {
    if (view.datesOpen) { closeDates(); els.sDates.focus(); }
    else if (view.exportOpen) { view.exportOpen = false; renderPane(); els.sExport.focus(); }
    else if ((bridge.confirm || {}).key) bridge.answerTakeOver(false);
    else if (page === "sessions" && view.sel) { view.sel = null; renderPane(); }
    else return;
    event.preventDefault();
  } else if (event.code === "KeyC" && event.ctrlKey && page === "packing"
      && document.activeElement.dataset.order !== undefined && !String(window.getSelection())) {
    // The code, not the letter: a Bulgarian layout types another one.
    event.preventDefault();
    bridge.copyText(document.activeElement.dataset.order);
  } else if (event.key === "F5" && !els.work.hidden) {
    event.preventDefault();
    bridge.refreshWork();
  } else if (event.key === "F5" && page === "sessions") {
    event.preventDefault();
    bridge.refreshSessions();
  } else if (event.key === "ArrowLeft" && event.altKey && page === "details") {
    event.preventDefault();
    bridge.closeDetails();
  }
}

// --- Session details ------------------------------------------------------------

const INFO_GLYPH = "M2 12a10 10 0 1 0 20 0 10 10 0 1 0-20 0M12 16v-4M12 8h.01";

function tilesGroup(title, tiles) {
  const group = el("div", "app-d-group n" + tiles.length);
  group.appendChild(el("span", "app-d-group-title", title));
  const grid = el("div", "app-d-tiles");
  tiles.forEach(function (tile) {
    const node = el("div", "app-d-tile");
    node.appendChild(el("span", "app-d-tile-value", tile.value));
    const label = el("span", "app-d-tile-label", tile.label);
    label.title = tile.label;
    node.appendChild(label);
    grid.appendChild(node);
  });
  group.appendChild(grid);
  return group;
}

function noTiming() {
  const node = el("div", "app-d-notiming");
  node.appendChild(glyph(INFO_GLYPH));
  const text = el("div", "app-d-notiming-text");
  text.appendChild(el("span", "app-strong", t("Timing metrics are not available for this session.")));
  text.appendChild(el("span", "app-d-notiming-note",
    t("Its files hold no scan times, so durations and rates cannot be worked out. Counts and flags are complete.")));
  node.appendChild(text);
  return node;
}

function flagBadges(flags) {
  const holder = el("span", "app-flags");
  (flags || []).forEach(function (flag) {
    // The last flag may be a skip's free-text reason: it shrinks to an ellipsis.
    const badge = el("span", "badge app-flag " + flag.tone);
    badge.appendChild(cut("app-flag-text", flag.label));
    holder.appendChild(badge);
  });
  return holder;
}

function detailOrderRow(order) {
  // A skipped order has nothing to open: it is a row, not a button.
  const opens = order.items.length > 0;
  const open = opens && !!view.dOpen[order.number];
  const row = el(opens ? "button" : "div", "tbl-row app-dorder");
  if (opens) {
    row.type = "button";
    row.dataset.dorder = order.number;
    row.setAttribute("aria-expanded", String(open));
  }
  const first = el("span", "app-order-no");
  first.appendChild(opens ? glyph(open ? CHEVRON_DOWN : CHEVRON_RIGHT) : el("span", "app-d-nochev"));
  first.appendChild(el("span", "app-order-label", order.label));
  row.appendChild(first);
  row.appendChild(el("span", "mono", order.duration));
  row.appendChild(el("span", "", order.count));
  row.appendChild(el("span", "mono", order.started));
  row.appendChild(el("span", "mono", order.completed));
  const flags = flagBadges(order.flags);
  // A skip's reason is free text: it stays on one line and is cut.
  if (order.kind === "skipped") flags.classList.add("one-line");
  row.appendChild(flags);
  return row;
}

function detailItemRow(item) {
  const row = el("div", "tbl-row app-ditem");
  const first = el("span", "app-ditem-first");
  if (item.sku) first.appendChild(el("span", "mono app-ditem-sku", item.sku));
  first.appendChild(cut("app-ditem-name", item.name));
  row.appendChild(first);
  if (item.sku || item.offset) row.appendChild(el("span", "mono", item.offset));
  else first.classList.add("app-ditem-wide");
  row.appendChild(el("span", "mono", item.count));
  row.appendChild(el("span", "mono", item.time));
  row.appendChild(el("span"));
  row.appendChild(flagBadges(item.flags));
  return row;
}

// The orders the list shows: what the number filter left, within the tab.
function listedOrders() {
  const orders = (view.bridge.details || {}).orders || [];
  return view.dTab === "check" ? orders.filter(function (order) { return order.check; }) : orders;
}

function renderDetailRows() {
  const d = view.bridge.details || {};
  // A refresh can take away the last order to check.
  if (!d.checks) view.dTab = "all";
  const check = view.dTab === "check";
  const listed = listedOrders();
  els.dTabs.forEach(function (tab) {
    tab.setAttribute("aria-checked", String(tab.dataset.dtab === view.dTab));
  });
  els.dTabAll.textContent = d.total || 0;
  els.dTabCheck.textContent = d.checks || 0;
  els.dTabCheckButton.disabled = !d.checks;
  els.dShowing.textContent = (check ? d.showingCheck : d.showing) || "";
  const built = document.createDocumentFragment();
  listed.forEach(function (order) {
    built.appendChild(detailOrderRow(order));
    if (view.dOpen[order.number]) {
      order.items.forEach(function (item) { built.appendChild(detailItemRow(item)); });
    }
  });
  rebuild(els.dRows, built, "[data-dorder]", "dorder");
  const none = !!d.needle && !listed.length;
  show(els.dNoMatch, none);
  els.dNoMatchQuery.textContent = d.needle || "";
  slotted(els.dNoMatchText, check && !d.noMatch
    ? t("No order to check has “{query}” in its number.")
    : t("No order number in this session contains “{query}”."), els.dNoMatchQuery);
  show(els.dNone, d.state === "ready" && !d.total);
}

function toggleDetailOrder(number) {
  view.dOpen[number] = !view.dOpen[number];
  renderDetailRows();
  // The redraw replaced the row: Enter or Space again must reach the new one.
  const row = Array.from(els.dRows.querySelectorAll("[data-dorder]"))
    .find(function (node) { return node.dataset.dorder === number; });
  if (row) row.focus();
}

function renderDetails() {
  const d = view.bridge.details || {};
  const key = d.key || "";
  if (key !== view.detailsKey) {
    // Back from details: the session it showed is the selected row.
    if (!key && view.detailsKey) {
      view.sel = view.detailsKey;
      renderPane();
    }
    view.detailsKey = key;
    view.dOpen = Object.create(null);
    view.dMore = false;
    view.dTab = "all";
    els.details.scrollTop = 0;
  }
  if (!key) return;

  const ready = d.state === "ready";
  els.dId.textContent = d.id || "";
  els.dChip.replaceChildren(chip(d));
  els.dWhy.textContent = d.setBy + " · " + d.why;
  show(els.dReopen, !!d.canReopen);
  els.dExport.disabled = !d.canExport;
  els.dExport.title = ready && !d.canExport ? t("No order data to export") : "";

  const error = d.error || {};
  show(els.dError, d.state === "error");
  els.dErrorPath.textContent = error.path || "";
  els.dErrorCause.textContent = error.cause || "";
  show(els.dLive, !!d.active && d.state !== "error");
  els.dLivePc.textContent = d.pc || "";
  els.dLiveStamp.textContent = d.stamp || "";

  els.dFacts.replaceChildren.apply(els.dFacts, (d.facts || []).map(function (fact) {
    const cell = el("div", "app-d-fact");
    cell.appendChild(el("span", "app-d-fact-label", fact.label));
    const value = el("span", "app-d-fact-value", fact.value);
    value.title = fact.value;
    cell.appendChild(value);
    return cell;
  }));

  const summary = d.summary || {};
  const counts = ready ? summary.counts || [] : [];
  show(els.dSummary, d.state !== "error");
  els.dCounts.replaceChildren.apply(els.dCounts, counts.map(function (text, index) {
    return el("span", index ? "" : "app-strong", text);
  }));
  show(els.dCounts, counts.length > 0);
  els.dMeta.textContent = summary.meta || "";
  show(els.dMore, ready);
  els.dMore.textContent = view.dMore ? t("Fewer numbers") : t("More numbers");
  els.dMore.setAttribute("aria-expanded", String(view.dMore));
  // With unreadable files the facts are all there is, and the banner points at them.
  show(els.dFacts, d.state === "error" || (ready && view.dMore));
  show(els.dCards, view.dMore);
  show(els.dMetrics, view.dMore);
  show(els.dLoading, d.state === "loading");
  show(els.dReady, ready);
  if (!ready) return;

  els.dCards.replaceChildren.apply(els.dCards, (d.cards || []).map(function (card) {
    const cell = el("div", "strip-cell");
    const line = el("span", "strip-line");
    line.appendChild(el("span", "strip-value", card.value));
    line.appendChild(el("span", "strip-of", card.of));
    cell.appendChild(line);
    cell.appendChild(el("span", "", card.label));
    cell.appendChild(el("span", "strip-note", card.note));
    return cell;
  }));

  els.dMetricsNote.textContent = d.metricsNote || "";
  const groups = d.timing
    ? (d.groups || []).map(function (group) { return tilesGroup(group.title, group.tiles); })
    : [noTiming()];
  groups.push(tilesGroup(t("Scan quality"), d.scan || []));
  els.dGroups.replaceChildren.apply(els.dGroups, groups);

  setInput(els.dQuery, d.query || "");
  show(els.dQueryClear, !!d.query);
  renderDetailRows();
}

// --- toast --------------------------------------------------------------------

function hideToast() {
  clearTimeout(view.toastTimer);
  show(els.toast, false);
}

function toast(message) {
  els.toastText.textContent = message;
  show(els.toast, true);
  clearTimeout(view.toastTimer);
  view.toastTimer = setTimeout(hideToast, 4000);
}

// --- clicks -------------------------------------------------------------------

const ACTIONS = {
  chooseClient: function (bridge) { bridge.chooseClient(); },
  workAction: function (bridge, node) { bridge.workAction(node.dataset.key); },
  refreshWork: function (bridge) { bridge.refreshWork(); },
  goSessions: function (bridge) { bridge.showPage("sessions"); },
  endSession: function (bridge) { bridge.endSession(); },
  retryStart: function (bridge) { bridge.retryStart(); },
  closeFailure: function (bridge) { bridge.closeFailure(); },
  clearFilter: function (bridge) { bridge.clearFilter(); },
  refreshSessions: function (bridge) { bridge.refreshSessions(); },
  clearSessionsFilter: function (bridge) { bridge.clearSessionsFilter(); },
  clearQuery: function () { els.sQuery.value = ""; sendFilter(); els.sQuery.focus(); },
  toggleExport: function () { view.exportOpen = !view.exportOpen; renderPane(); },
  toggleDates: function () { view.datesOpen = !view.datesOpen; renderPane(); },
  datesDefault: function () { pickDates("default", "default"); },
  datesAll: function () { pickDates("", ""); },
  toggleNumbers: function () { view.dMore = !view.dMore; renderDetails(); },
  exportCsv: function (bridge) { view.exportOpen = false; renderPane(); bridge.exportSessions("csv"); },
  exportXlsx: function (bridge) { view.exportOpen = false; renderPane(); bridge.exportSessions("xlsx"); },
  closeDetails: function (bridge) { bridge.closeDetails(); },
  retryDetails: function (bridge) { bridge.retryDetails(); },
  reopenList: function (bridge) { bridge.reopenList(); },
  exportDetails: function (bridge) { bridge.exportDetails(); },
  clearDetailsFilter: function (bridge) { els.dQuery.value = ""; bridge.setDetailsFilter(""); },
  clearDetailsAll: function (bridge) {
    view.dTab = "all";
    els.dQuery.value = "";
    bridge.setDetailsFilter("");
    renderDetailRows();
  },
  expandAll: function () {
    listedOrders().forEach(function (order) {
      if (order.items.length) view.dOpen[order.number] = true;
    });
    renderDetailRows();
  },
  collapseAll: function () { view.dOpen = Object.create(null); renderDetailRows(); },
  closePane: function () { view.sel = null; renderPane(); },
  paneAction: function (bridge) { if (view.sel) bridge.sessionAction(view.sel); },
  paneDetails: function (bridge) { if (view.sel) bridge.sessionDetails(view.sel); },
  cancelTakeOver: function (bridge) { bridge.answerTakeOver(false); },
  confirmTakeOver: function (bridge) { bridge.answerTakeOver(true); },
};

function onClick(event) {
  // A click anywhere but a menu's own button and panel closes it.
  if (view.exportOpen && !event.target.closest("#s-export-anchor")) {
    view.exportOpen = false;
    renderPane();
  }
  if (view.datesOpen && !event.target.closest("#s-dates-anchor")) closeDates();
  const action = event.target.closest("[data-action]");
  if (action) {
    if (!action.disabled) ACTIONS[action.dataset.action](view.bridge, action);
    return;
  }
  const order = event.target.closest("[data-order]");
  if (order) {
    toggleOrder(order.dataset.order);
    return;
  }
  const ptab = event.target.closest("[data-ptab]");
  if (ptab) {
    showTab(ptab.dataset.ptab);
    return;
  }
  const sort = event.target.closest("[data-sort]");
  if (sort) {
    sortBy(sort.dataset.sort);
    return;
  }
  const opened = event.target.closest("[data-dorder]");
  if (opened) {
    toggleDetailOrder(opened.dataset.dorder);
    return;
  }
  const dtab = event.target.closest("[data-dtab]");
  if (dtab) {
    view.dTab = dtab.dataset.dtab;
    renderDetailRows();
    return;
  }
  const tab = event.target.closest("[data-tab]");
  if (tab) {
    sendFilter({ tab: tab.dataset.tab });
    return;
  }
  const session = event.target.closest("[data-session]");
  if (session) {
    view.sel = session.dataset.session;
    renderPane();
  }
}

const IDS = {
  root: "app", themeVars: "theme-vars",
  noClient: "no-client", noClientTitle: "no-client-title", noClientText: "no-client-text",
  chooseClient: "choose-client",
  work: "work", wFailed: "w-failed", wLoading: "w-loading", wEmpty: "w-empty", wNoMatch: "w-no-match",
  wSessions: "w-sessions", wGroups: "w-groups", wOlder: "w-older",
  head: "head", headTitle: "head-title", headLine: "head-line", headLeft: "head-left",
  headOf: "head-of", headItems: "head-items", headSkippedDot: "head-skipped-dot",
  headSkipped: "head-skipped", headTabs: "head-tabs",
  tabOrders: "tab-orders", tabOrdersCount: "tab-orders-count",
  tabProducts: "tab-products", tabProductsCount: "tab-products-count",
  opening: "opening", stepCount: "step-count", stepName: "step-name",
  stepList: "step-list", stepId: "step-id",
  failed: "failed", failedTitle: "failed-title", failedText: "failed-text",
  packing: "packing", ordersTab: "orders-tab", productsTab: "products-tab",
  complete: "complete", completeText: "complete-text",
  filterLine: "filter-line", filterText: "filter-text", filterQuery: "filter-query",
  noMatch: "no-match", noMatchText: "no-match-text", noMatchQuery: "no-match-query", rows: "rows",
  couriers: "couriers", skuMeta: "sku-meta", skuRows: "sku-rows",
  sessions: "sessions", details: "details",
  sFailed: "s-failed", sFailedPath: "s-failed-path", sFailedAt: "s-failed-at",
  sFailedCause: "s-failed-cause", sFailedFromLine: "s-failed-from-line",
  sFailedFrom: "s-failed-from",
  sTabs: "s-tabs", sQuery: "s-query", sQueryClear: "s-query-clear", sFrom: "s-from",
  sTo: "s-to", sRefresh: "s-refresh", sDates: "s-dates", sDatesLabel: "s-dates-label",
  sDatesMenu: "s-dates-menu", sDatesDefault: "s-dates-default", sDatesAll: "s-dates-all",
  sExport: "s-export", sExportMenu: "s-export-menu", sExportTitle: "s-export-title",
  sMain: "s-main", sLoading: "s-loading", sSkeleton: "s-skeleton", sRows: "s-rows",
  sNoMatch: "s-no-match", sNoMatchText: "s-no-match-text", sEmpty: "s-empty",
  sCount: "s-count", sPane: "s-pane",
  pChip: "p-chip", pList: "p-list", pWhy: "p-why", pOrders: "p-orders",
  pFill: "p-fill", pOrdersNote: "p-orders-note", pFacts: "p-facts", pNote: "p-note",
  pNoteText: "p-note-text", pAction: "p-action", pDetails: "p-details",
  dId: "d-id", dChip: "d-chip", dWhy: "d-why", dExport: "d-export", dReopen: "d-reopen",
  dError: "d-error", dErrorPath: "d-error-path", dErrorCause: "d-error-cause",
  dLive: "d-live", dLivePc: "d-live-pc", dLiveStamp: "d-live-stamp",
  dSummary: "d-summary", dCounts: "d-counts", dMeta: "d-meta", dMore: "d-more",
  dMetrics: "d-metrics", dTabAll: "d-tab-all", dTabCheck: "d-tab-check",
  dTabCheckButton: "d-tab-check-button",
  dFacts: "d-facts", dLoading: "d-loading", dReady: "d-ready", dCards: "d-cards",
  dMetricsNote: "d-metrics-note", dGroups: "d-groups", dQuery: "d-query",
  dQueryClear: "d-query-clear", dShowing: "d-showing", dRows: "d-rows",
  dNoMatch: "d-no-match", dNoMatchText: "d-no-match-text", dNoMatchQuery: "d-no-match-query", dNone: "d-none",
  confirm: "confirm", confirmId: "confirm-id", confirmBody: "confirm-body",
  confirmCarry: "confirm-carry", confirmCancel: "confirm-cancel",
  toast: "toast", toastText: "toast-text", toastClose: "toast-close",
};

new QWebChannel(qt.webChannelTransport, function (channel) {
  const bridge = channel.objects.app;
  applyStrings(bridge);
  view.bridge = bridge;
  // The test harness drives the page through this handle; nothing in the
  // page reads it.
  window.appBridge = bridge;
  Object.keys(IDS).forEach(function (key) {
    els[key] = document.getElementById(IDS[key]);
  });
  els.stepBars = Array.from(document.querySelectorAll(".app-step-bar"));
  els.sortHeads = Array.from(document.querySelectorAll("[role=columnheader]"));
  els.dTabs = Array.from(document.querySelectorAll("[data-dtab]"));
  // 7e's skeleton: twelve still rows, built once.
  for (let index = 0; index < 12; index += 1) {
    const row = el("div", "tbl-row app-skel");
    for (let cell = 0; cell < 4; cell += 1) {
      const holder = el("span", cell === 3 ? "app-s-wide" : "");
      holder.appendChild(el("span", "app-skel-bar"));
      row.appendChild(holder);
    }
    els.sSkeleton.appendChild(row);
  }

  const onTheme = function () { els.themeVars.textContent = bridge.themeCss; };
  onTheme();
  bridge.themeCssChanged.connect(onTheme);
  bridge.toastRaised.connect(toast);
  els.toastClose.addEventListener("click", hideToast);

  [bridge.pageChanged, bridge.coveredChanged, bridge.shellChanged, bridge.sessionChanged]
    .forEach(function (signal) { signal.connect(renderFrame); });
  renderFrame();
  bridge.workChanged.connect(renderWork);
  renderWork();
  bridge.packingChanged.connect(renderPacking);
  renderPacking();
  bridge.productsChanged.connect(renderProducts);
  renderProducts();
  bridge.tabRequested.connect(showTab);
  bridge.sessionsChanged.connect(renderSessions);
  renderSessions();
  bridge.confirmChanged.connect(renderConfirm);
  bridge.detailsChanged.connect(renderDetails);
  renderDetails();
  els.dQuery.addEventListener("input", function () { bridge.setDetailsFilter(els.dQuery.value); });
  els.sQuery.addEventListener("input", function () { sendFilter(); });
  const dated = function () { sendFilter({ dateFrom: els.sFrom.value, dateTo: els.sTo.value }); };
  els.sFrom.addEventListener("change", dated);
  els.sTo.addEventListener("change", dated);
  els.root.addEventListener("dblclick", onDoubleClick);
  els.root.addEventListener("contextmenu", onContextMenu);
  document.addEventListener("keydown", onKey);
  els.root.addEventListener("click", onClick);

  // After the first render, so the first report is of a drawn page.
  reportPaints(bridge);
  document.documentElement.dataset.bridge = "ready";
});
