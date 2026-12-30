// Packer Mode's order document. The page renders what the bridge sends and
// decides nothing: item state and row actions are decided in
// gui/packer_bridge.py. Every string from the bridge goes in through
// textContent. Spec:
// docs/superpowers/specs/2026-10-08-ui-refresh-phase2-packer-mode-design.md
"use strict";

const els = {};
const state = {
  bridge: null, skipOrder: "", skipCode: "", pressedAt: 0,
  tab: "left", menu: null, openedAt: 0, queueRows: new Map(), current: "",
};

function onTheme() {
  els.themeVars.textContent = state.bridge.themeCss;
}

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(label, action, kind) {
  const btn = el("button", "btn compact " + kind, label);
  btn.type = "button";
  btn.dataset.action = action;
  return btn;
}

function renderFeedback() {
  const fb = state.bridge.feedback || {};
  const text = fb.text || "";
  // A confirmed unit reads "name — 2 of 3": the name may be cut, the count not.
  const cut = fb.item ? text.lastIndexOf(" — ") : -1;
  if (cut < 0) els.feedbackText.textContent = text;
  else els.feedbackText.replaceChildren(
    el("span", "feedback__name", text.slice(0, cut)),
    el("span", "feedback__tail", text.slice(cut)));
  els.feedbackRaw.textContent = fb.raw || "";
  els.feedbackRawBox.hidden = !fb.raw;
  // One button in the band: take back a hand confirm, or reopen a packed order.
  const undo = fb.action === "undo";
  els.feedbackReopen.hidden = !undo && fb.action !== "reopen";
  els.feedbackReopen.textContent = undo ? t("Undo") : t("Reopen order");
  els.feedbackReopen.dataset.action = undo ? "undoLast" : "reopen";
  els.feedback.className = "feedback" + (fb.role ? " feedback--" + fb.role : "");
  renderCount();
}

function flash(role) {
  // Remove, force a reflow, re-add: an animation already running would
  // otherwise ignore the new scan.
  delete els.docMain.dataset.flash;
  void els.docMain.offsetWidth;
  els.docMain.dataset.flash = role;
}

function orderLabel(order) {
  // Same rule as packer_bridge.order_label, including the empty case.
  const text = String(order == null ? "" : order);
  if (!text) return t("No order");
  return text.startsWith("#") ? text : "#" + text;
}

// The order's own lines: unmatched scans ride in the same property.
function lines() {
  return (state.bridge.items || []).filter(function (r) { return r.state !== "unknown"; });
}

// A line a click selects, in whichever view draws it.
function pick(node, r) {
  node.dataset.action = "select";
  node.dataset.row = r.row;
  if (r.selected) node.classList.add("picked");
  return node;
}

// The line's own confirm, for what cannot be scanned. Nothing on a full line.
function handButtons(r) {
  const rest = r.required - r.packed;
  if (rest <= 0 || !r.confirm) return null;
  const box = el("span", "hand");
  function add(label, action, cls) {
    const btn = el("button", "btn secondary " + cls, label);
    btn.type = "button";
    btn.dataset.action = action;
    btn.dataset.row = r.row;
    btn.disabled = !r.hand_on;
    box.appendChild(btn);
  }
  if (r.hand_last) add(t("Press again to finish"), "hand", "hand-one hand-last");
  else add(t("+1 by hand"), "hand", "hand-one");
  if (r.force && rest > 1) add(t("All {count}…", { count: rest }), "force", "hand-all");
  return box;
}

function withHand(node, r) {
  const box = handButtons(r);
  if (box) node.appendChild(box);
  return node;
}

function itemRow(r) {
  const row = el(
    "div",
    "sku-row sku-row--" + r.state + (r.just_changed ? " sku-row--just-changed" : "")
  );
  row.appendChild(el("span", "sku-row__sku", r.sku));
  row.appendChild(el("span", "sku-row__product", r.product));
  const qty = el("span", "sku-row__qty");
  qty.appendChild(el("span", "sku-row__num", String(r.packed)));
  qty.appendChild(el("span", "sku-row__of", "/ " + r.required));
  row.appendChild(qty);
  if (r.state === "complete") row.appendChild(el("span", "sku-row__done", t("done")));
  return pick(withHand(row, r), r);
}

function unknownRow(r) {
  const row = el("div", "sku-row sku-row--unknown");
  row.appendChild(el("span", "badge danger", t("No match")));
  row.appendChild(el("span", "sku-row__code", r.sku));
  row.appendChild(el("span", "sku-row__why", t("Not a SKU or barcode this client knows")));
  const btn = button(t("Map barcode…"), "mapBarcode", "secondary");
  btn.dataset.sku = r.sku;
  row.appendChild(btn);
  return row;
}

// Stray scans happen: one line, the latest, until the packer asks for the rest.
function renderUnmatched(rows) {
  if (rows.length < 2) state.allUnknown = false;
  const shown = state.allUnknown ? rows.slice().reverse() : rows.slice(-1);
  shown.forEach(function (r) { els.unmatched.appendChild(unknownRow(r)); });
  if (rows.length < 2) return;
  const label = state.allUnknown ? t("Show last only") : t("Show all ({count})", {count: rows.length});
  els.unmatched.firstChild.appendChild(button(label, "toggleUnknown", "ghost"));
}

function benchCard(r, qty, cls) {
  const card = el("div", "bench-card" + cls);
  card.appendChild(el("span", "bench-card__qty", String(qty)));
  const names = el("span", "bench-card__names");
  names.appendChild(el("span", "bench-card__sku", r.sku));
  names.appendChild(el("span", "bench-card__product", r.product));
  card.appendChild(names);
  return pick(card, r);
}

function renderBench(rows) {
  let left = 0;
  let packed = 0;
  els.benchCards.textContent = "";
  els.boxCards.textContent = "";
  // What the last scan moved is at the top of the box.
  const boxed = rows.filter(function (r) { return r.packed > 0; });
  boxed.sort(function (a, b) { return Number(b.just_changed) - Number(a.just_changed); });
  rows.forEach(function (r) {
    packed += r.packed;
    const rest = Math.max(r.required - r.packed, 0);
    left += rest;
    // A finished line keeps its place: the cards under it must not slide up
    // to where the pointer is.
    els.benchCards.appendChild(rest
      ? withHand(benchCard(r, rest, ""), r)
      : el("div", "bench-gap", r.sku + " · " + t("done")));
  });
  boxed.forEach(function (r) {
    els.boxCards.appendChild(benchCard(r, r.packed, r.just_changed ? " bench-card--new" : ""));
  });
  els.benchLeft.textContent = String(left);
  els.boxCount.textContent = String(packed);
}

// Above this many units a line is a number: the tiles stop being countable.
const MAX_TILES = 12;

function renderTiles(rows) {
  els.tiles.textContent = "";
  rows.forEach(function (r) {
    const line = el("div", "tile-line" + (r.just_changed ? " tile-line--new" : ""));
    const rest = r.required - r.packed;
    const name = el("span", "tile-line__name");
    name.appendChild(el("span", "tile-line__product", r.product || r.sku));
    name.appendChild(el(
      "span",
      "tile-line__left" + (rest > 0 ? "" : " tile-line__left--done"),
      rest > 0 ? t("{count} left", { count: rest }) : t("done")
    ));
    line.appendChild(name);
    const tiles = el("span", "tile-line__tiles");
    if (r.required > MAX_TILES) {
      tiles.appendChild(el("span", "tile-count", r.packed + " / " + r.required));
      tiles.appendChild(el("span", "tile-line__sku", r.sku));
    } else {
      for (let i = 0; i < r.required; i++) {
        tiles.appendChild(el("span", "tile" + (i < r.packed ? " tile--in" : ""), r.sku));
      }
    }
    line.appendChild(tiles);
    line.appendChild(handButtons(r) || el("span", "hand"));
    els.tiles.appendChild(pick(line, r));
  });
}

// The big number is the line the last scan or hand confirm touched; a clicked
// line when nothing has moved yet.
function renderCount() {
  const rows = lines();
  const fb = state.bridge.feedback || {};
  const shown = rows.find(function (r) { return r.just_changed; })
    || rows.find(function (r) { return r.selected; });
  els.countNum.textContent = shown
    ? t("{packed} of {required}", { packed: shown.packed, required: shown.required })
    : "";
  els.countSku.textContent = shown ? shown.sku : "";
  els.countProduct.textContent = shown ? shown.product : t("Scan an item");
  // Green only while the last thing that happened was a good item scan.
  els.countMain.classList.toggle("count-main--ok", Boolean(shown && fb.item));
  els.countLines.textContent = "";
  rows.forEach(function (r) {
    const cell = el("div", "count-line count-line--" + r.state);
    cell.appendChild(el("span", "count-line__sku", r.sku));
    cell.appendChild(el("span", "count-line__product", r.product));
    cell.appendChild(el("span", "count-line__qty", r.packed + "/" + r.required));
    els.countLines.appendChild(pick(withHand(cell, r), r));
  });
}

// The selected line's own acts, at the end of the key bar.
function renderPicked() {
  const r = lines().find(function (line) { return line.selected; });
  els.picked.textContent = "";
  if (!r) return;
  els.picked.appendChild(el("span", "pm-picked__sku", r.sku));
  function act(label, action, enabled, title) {
    const btn = button(label, action, "secondary");
    btn.dataset.row = r.row;
    btn.dataset.sku = r.sku;
    btn.disabled = !enabled;
    btn.title = title;
    els.picked.appendChild(btn);
  }
  if (r.force_slot) act(t("Force confirm"), "force", r.force, t("Confirm all remaining units"));
  act(t("Undo"), "undo", r.undo, t("Take one back"));
  if (r.map) act(t("Map SKU"), "map", true, "");
}

function waitRow(entry, label, action) {
  const row = el("div", "wait-row");
  const names = el("span", "wait-row__names");
  names.appendChild(el("span", "wait-row__order", entry.label));
  names.appendChild(el("span", "wait-row__note", entry.note));
  row.appendChild(names);
  const btn = el("button", "btn secondary", label);
  btn.type = "button";
  btn.dataset.action = action;
  btn.dataset.order = entry.order;
  row.appendChild(btn);
  return row;
}

// The screen between orders. Empty parts are not drawn.
function renderWaiting() {
  const w = state.bridge.waiting || {};
  const back = w.back || [];
  const last = w.last || {};
  els.waitLeftTitle.textContent = w.leftTitle || "";
  els.waitCouriers.replaceChildren(...(w.couriers || []).map(function (c) {
    const row = el("div", "wait-row");
    row.appendChild(el("span", "wait-row__courier", c.courier));
    row.appendChild(el("span", "wait-row__count", String(c.left)));
    return row;
  }));
  els.waitBackBox.hidden = back.length === 0;
  els.waitBack.replaceChildren(...back.map(function (entry) {
    return waitRow(entry, t("Open order"), "openOrder");
  }));
  els.waitLast.hidden = !last.order;
  els.waitLastRow.replaceChildren(
    ...(last.order ? [waitRow(last, t("Reopen order"), "reopenPacked")] : []));
  syncList();
  renderNear();
}

// The card says "No order open" until it has a row of any kind.
function syncList() {
  const empty =
    lines().length === 0 &&
    els.unmatched.children.length === 0 &&
    els.extras.hidden;
  const w = state.bridge.waiting || {};
  const waiting = empty && Boolean(w.leftTitle || (w.last || {}).order);
  els.waiting.hidden = !waiting;
  els.listEmpty.hidden = !empty || waiting;
  els.listScroll.hidden = lines().length === 0;
  els.attention.hidden = els.extras.hidden && els.unmatched.children.length === 0;
  // The big count gives up room to what needs an answer.
  els.docMain.classList.toggle("has-attention", !els.attention.hidden);
}

function renderItems() {
  const rows = state.bridge.items || [];
  els.skuList.textContent = "";
  els.unmatched.textContent = "";
  lines().forEach(function (r) { els.skuList.appendChild(itemRow(r)); });
  renderUnmatched(rows.filter(function (r) { return r.state === "unknown"; }));
  renderBench(lines());
  renderTiles(lines());
  renderCount();
  renderPicked();
  syncList();
  followChange();
  renderNear();
}

// Bring the line a scan moved into sight, in the view being shown. Only when
// a count moved: a click redraws too, and must not jump back.
function followChange() {
  const r = lines().find(function (line) { return line.just_changed; });
  const mark = r ? r.row + ":" + r.packed : "";
  if (mark === state.followed) return;
  state.followed = mark;
  // Not after a press on the page: the line was under the pointer, and a
  // scroll would put another one there.
  if (Date.now() - state.pressedAt < 1000) return;
  const found = els.listScroll.querySelectorAll(".sku-row--just-changed, .bench-card--new, .tile-line--new");
  const node = Array.from(found).find(function (n) { return n.offsetParent; });
  if (node) node.scrollIntoView({ block: "nearest" });
}

function renderExtras() {
  const rows = state.bridge.extras || [];
  els.extrasRows.textContent = "";
  els.extras.hidden = rows.length === 0;
  rows.forEach(function (r) {
    // sku is normalised and names the extra to Python; label is what is read.
    const row = el("div", "extras-row");
    row.appendChild(el("span", "sku-row__sku", r.label));
    row.appendChild(el("span", "sku-row__qty", t("× {count}", {count: r.count})));
    row.appendChild(el("span", "badge warning", t("Extra")));
    const actions = el("span", "row-actions");
    ["keep", "remove"].forEach(function (action) {
      const btn = button(action === "keep" ? t("Keep") : t("Remove"), action, "secondary");
      btn.dataset.sku = r.sku;
      actions.appendChild(btn);
    });
    row.appendChild(actions);
    els.extrasRows.appendChild(row);
  });
  syncList();
}

function renderView() {
  const v = state.bridge.view || {};
  const name = v.name || "table";
  els.root.dataset.view = name;
  els.viewMenuWorker.textContent = v.worker
    ? t("Seen from a distance, saved for {name}", { name: v.worker })
    : t("Seen from a distance");
  let label = "";
  els.viewMenu.querySelectorAll("[data-view]").forEach(function (btn) {
    const on = btn.dataset.view === name;
    btn.setAttribute("aria-checked", String(on));
    if (on) label = btn.textContent;
  });
  els.root.querySelectorAll(".pm-view-name").forEach(function (node) { node.textContent = label; });
  renderNear();
  els.keyUndoText.textContent = name === "bench" ? t("Take last one out") : t("Undo last");
}

function renderFooter() {
  const f = state.bridge.footer || {};
  els.keyUndo.disabled = !f.undo;
  els.keyConfirm.disabled = !f.confirm;
  els.keySkip.disabled = !f.skip;
}

function renderBanner() {
  // The order number itself is in the Qt bar above the page.
  const b = state.bridge.banner || {};
  const chips = b.chips || [];
  els.bannerChips.textContent = "";
  chips.forEach(function (c) {
    els.bannerChips.appendChild(el("span", "pm-chip", c));
  });
  els.bannerNotesText.textContent = b.notes || "";
  els.bannerNotes.hidden = !b.notes;
  els.bannerRepeat.hidden = !b.repeat;
  els.banner.hidden = chips.length === 0 && !b.notes && !b.repeat;
  renderNear();
}

function renderProgress() {
  const p = state.bridge.progress || {};
  els.progressNumbers.textContent = t("{done} of {total} orders", {
    done: p.orders_done || 0, total: p.orders_total || 0,
  });
  els.progressNumbers.title = t("{packed} of {items} items", {
    packed: p.items_packed || 0, items: p.items_total || 0,
  });
  els.nearOrders.textContent = els.progressNumbers.textContent;
  els.nearOrders.title = els.progressNumbers.title;
}

function renderHistory() {
  const rows = state.bridge.history || [];
  els.historyRows.textContent = "";
  if (rows.length === 0) {
    const empty = el("div", "history-row");
    empty.appendChild(el("span", "history-row__order side-empty", t("No orders yet")));
    els.historyRows.appendChild(empty);
    return;
  }
  rows.forEach(function (r) {
    const skipped = r.status === "skipped";
    const row = el("div", "history-row");
    row.appendChild(el("span", "history-row__order", orderLabel(r.order)));
    row.appendChild(
      el(
        "span",
        "history-row__status" + (skipped ? " history-row__status--skipped" : ""),
        skipped ? t("skipped") : t("packed")
      )
    );
    els.historyRows.appendChild(row);
  });
}

function renderSessionEnd() {
  const s = state.bridge.sessionEnd || {};
  // One class decides the whole swap; CSS hides the regions the panel
  // replaces, so there is no per-region bookkeeping to get out of step.
  els.docMain.classList.toggle("doc-state", Boolean(s.title));
  els.stateTitle.textContent = s.title || "";
  els.stateBody.textContent = s.body || "";
}

function renderUnsaved() {
  els.unsaved.hidden = !state.bridge.unsaved;
}

function renderCollisions() {
  const text = state.bridge.collisions || "";
  els.collisions.hidden = !text;
  els.collisionsText.textContent = text;
}

function renderQuestion() {
  const q = state.bridge.question || {};
  const open = q.sku !== undefined;
  els.question.hidden = !open;
  els.questionSku.textContent = open ? q.sku : "";
  els.questionRemaining.textContent = open ? String(q.remaining) : "";
  els.questionRest.textContent = open
    ? t("of {required} × {product} as packed without scanning. This cannot be undone.", {
      required: q.required, product: q.product,
    })
    : "";
}

// The Skip order dialog. A new order resets the pick; a closed dialog forgets
// its order, so reopening the same one starts empty. The page never sends text.
function renderSkipYes() {
  els.skipYes.disabled = !state.skipCode;
}

function pickSkipReason(code) {
  state.skipCode = code;
  Array.from(els.skipReasons.children).forEach(function (card) {
    card.setAttribute("aria-checked", String(card.dataset.code === code));
  });
  renderSkipYes();
}

function renderSkip() {
  const s = state.bridge.skip || {};
  els.skip.hidden = !s.order;
  if (!s.order) {
    state.skipOrder = "";
    return;
  }
  if (s.order !== state.skipOrder) {
    state.skipOrder = s.order;
    state.skipCode = "";
    els.skipTitle.textContent = t("Skip order {order}?", { order: s.order });
    els.skipReasons.replaceChildren(...(s.reasons || []).map(function (r) {
      const card = el("button", "radio-card");
      card.type = "button";
      card.setAttribute("role", "radio");
      card.setAttribute("aria-checked", "false");
      card.dataset.action = "skipReason";
      card.dataset.code = r.code;
      card.append(el("span", "radio-mark"), el("span", "radio-card-title", r.label));
      return card;
    }));
    const first = els.skipReasons.firstElementChild;
    if (first) first.focus();
  }
  renderSkipYes();
}

/* --- the Map barcode window ---------------------------------------------- */

function renderMapping() {
  const m = state.bridge.mapping || {};
  els.map.hidden = !m.barcode;
  if (!m.barcode) {
    state.mapFor = "";
    return;
  }
  // A new question starts with nothing picked; a refused save keeps the pick.
  const fresh = state.mapFor !== m.barcode;
  if (fresh) {
    state.mapFor = m.barcode;
    state.mapSku = "";
    state.mapReplacing = "";
    els.mapCode.textContent = m.barcode;
    els.mapHead.textContent = t("Not packed yet in order {order}", { order: m.order });
    els.mapSaved.textContent = t("Saved for {client} on every PC.", { client: m.client });
    els.mapLines.replaceChildren(...m.lines.map(function (line) {
      const card = el("button", "radio-card map-line");
      card.type = "button";
      card.dataset.action = "mapPick";
      card.dataset.sku = line.sku;
      card.setAttribute("role", "radio");
      card.setAttribute("aria-checked", "false");
      card.append(el("span", "radio-mark"), el("span", "map-line__sku", line.sku),
        el("span", "map-line__product", line.product),
        el("span", "map-line__qty",
          t("{packed} of {required}", { packed: line.packed, required: line.required })));
      return card;
    }));
    els.mapLines.scrollTop = 0;
  }
  if ((m.replacing || "") !== state.mapReplacing) state.mapAskedAt = Date.now();
  state.mapReplacing = m.replacing || "";
  els.mapProblem.textContent = m.problem || "";
  els.mapProblem.hidden = !m.problem;
  renderMapSave();
  countMapMore();
}

function renderMapSave() {
  const sku = state.mapSku;
  els.mapSave.disabled = !sku;
  els.mapSave.textContent = !sku ? t("Save")
    : state.mapReplacing ? t("Replace with {sku}", { sku: sku })
    : t("Save as {sku}", { sku: sku });
}

function pickMapLine(sku) {
  state.mapSku = sku;
  Array.from(els.mapLines.children).forEach(function (card) {
    card.setAttribute("aria-checked", String(card.dataset.sku === sku));
  });
  renderMapSave();
}

// How many lines are still out of sight under the list's lower edge.
function countMapMore() {
  if (els.map.hidden) return;
  const edge = els.mapLines.getBoundingClientRect().bottom;
  const below = Array.from(els.mapLines.children).filter(function (card) {
    const at = card.getBoundingClientRect();
    return at.top + at.height / 2 > edge;
  }).length;
  els.mapMore.textContent = below
    ? tn("{n} more line below.", "{n} more lines below.", below)
    : "";
}

function renderTakeover() {
  const t = state.bridge.takeover || {};
  els.takeover.hidden = !t.holder;
  els.takeoverHolder.textContent = t.holder || "";
  els.takeoverList.textContent = t.list || "";
}

/* --- the close-up view's side columns ----------------------------------- */

const TABS = ["left", "skipped", "packed"];

// One string with its number, so a language can agree the word with it.
function tabLabel(tab, count) {
  if (tab === "left") return t("Left {count}", { count: count });
  if (tab === "skipped") return t("Skipped {count}", { count: count });
  return t("Packed {count}", { count: count });
}

function tabButton(tab, count, cls) {
  const btn = el("button", cls, tabLabel(tab, count));
  btn.type = "button";
  btn.dataset.action = "tab";
  btn.dataset.tab = tab;
  btn.setAttribute("role", cls === "nq-tab" ? "tab" : "menuitemradio");
  btn.setAttribute(cls === "nq-tab" ? "aria-selected" : "aria-checked", String(tab === state.tab));
  return btn;
}

// Lists hold hundreds of orders: a row is kept, and only a changed one redrawn.
function queueRow(entry, current) {
  let row = state.queueRows.get(entry.order);
  if (!row) {
    row = el("button", "nq-row");
    row.type = "button";
    row.dataset.order = entry.order;
    row.append(el("span", "nq-order"), el("span", "nq-units"), el("span", "nq-courier"));
    state.queueRows.set(entry.order, row);
  }
  const mark = [entry.label, entry.units, entry.courier, entry.state, entry.order === current].join("|");
  if (row.dataset.mark !== mark) {
    row.dataset.mark = mark;
    // A packed order is reopened, any other opened; Python refuses both while
    // an order is open.
    row.dataset.action = entry.state === "packed" ? "reopenPacked" : "openOrder";
    row.classList.toggle("nq-row--current", entry.order === current);
    row.children[0].textContent = entry.label;
    row.children[1].textContent = String(entry.units);
    row.children[2].textContent = entry.courier;
  }
  return row;
}

function renderQueue() {
  const q = state.bridge.queue || {};
  const rows = q.rows || [];
  // No list (a new session, another view): the next one starts on "Left".
  if (!q.rows) {
    state.tab = "left";
    state.queueRows.clear();
  }
  const counts = { left: 0, skipped: 0, packed: 0 };
  rows.forEach(function (r) { counts[r.state] += 1; });
  els.queueTabs.replaceChildren(...TABS.map(function (tab) { return tabButton(tab, counts[tab], "nq-tab"); }));
  els.tabMenu.replaceChildren(...TABS.map(function (tab) { return tabButton(tab, counts[tab], "pm-menu-item"); }));
  els.queuePickLabel.textContent = tabLabel(state.tab, counts[state.tab]);
  // "Left" is everything still to pack, the skipped ones excluded.
  const wanted = rows.filter(function (r) { return r.state === state.tab; })
    .map(function (r) { return queueRow(r, q.current); });
  const have = els.queueRows.children;
  if (wanted.length !== have.length || wanted.some(function (n, i) { return n !== have[i]; })) {
    els.queueRows.replaceChildren(...wanted);
  }
  const current = els.queueRows.querySelector(".nq-row--current");
  if (current && q.current !== state.current) current.scrollIntoView({ block: "nearest" });
  state.current = q.current;
  renderNear();
}

function clock(seconds) {
  const s = Math.max(Math.floor(seconds), 0);
  const two = function (n) { return String(n).padStart(2, "0"); };
  const hours = Math.floor(s / 3600);
  const minutes = Math.floor(s / 60) % 60;
  return hours ? hours + ":" + two(minutes) + ":" + two(s % 60) : minutes + ":" + two(s % 60);
}

function tick() {
  const open = Boolean((state.bridge.orderInfo || {}).scans);
  els.nearTime.textContent = open ? clock((Date.now() - state.openedAt) / 1000) : "";
}

function renderOrderInfo() {
  const info = state.bridge.orderInfo || {};
  state.openedAt = Date.now() - (info.seconds || 0) * 1000;
  els.nearScans.replaceChildren(...(info.scans || []).map(function (scan) {
    const row = el("div", "ns-scan" + (scan.ok ? "" : " ns-scan--bad"));
    row.append(el("span", "ns-scan__time", scan.time), el("span", "ns-scan__code", scan.code),
      el("strong", "ns-scan__result", scan.result));
    return row;
  }));
  els.nearScansBox.hidden = (info.scans || []).length === 0;
  tick();
  renderNear();
}

// The close-up view's right column and note: the open order's facts, or the
// last one packed. Also what tells the queue which columns to show.
function renderNear() {
  const near = els.root.dataset.view === "near";
  const open = Boolean((state.bridge.orderInfo || {}).scans);
  const b = state.bridge.banner || {};
  els.nearNote.hidden = !(near && open && b.notes);
  els.nearNoteText.textContent = b.notes || "";
  els.nearHead.hidden = !(near && open && lines().length);
  els.nearOrder.hidden = !open;
  if (open) {
    els.nearNumber.textContent = orderLabel(b.order);
    els.nearRepeat.hidden = !b.repeat;
    let packed = 0;
    let required = 0;
    lines().forEach(function (r) { packed += r.packed; required += r.required; });
    els.nearUnits.textContent = t("{packed} of {required}", { packed: packed, required: required });
    els.nearBar.style.width = (required ? Math.min(packed / required, 1) * 100 : 0) + "%";
    els.nearFields.replaceChildren(...(b.fields || []).map(function (f) {
      const row = el("div", "ns-row");
      row.append(el("span", "", f.label), el("strong", "", f.value));
      return row;
    }));
  }
  const last = (state.bridge.waiting || {}).last || {};
  els.nearLast.hidden = open || !last.order;
  if (!els.nearLast.hidden) {
    const time = (state.bridge.queue || {}).lastTime;
    els.nearLastNumber.textContent = last.label;
    els.nearLastNote.textContent = time ? last.note + ", " + time : last.note;
    els.nearLastReopen.dataset.order = last.order;
  }
}

/* --- the two menus ------------------------------------------------------- */

function closeMenu() {
  if (!state.menu) return;
  state.menu.hidden = true;
  state.menu = null;
  els.root.querySelectorAll("[aria-haspopup]").forEach(function (b) {
    b.setAttribute("aria-expanded", "false");
  });
  state.bridge.setMenuOpen(false);
}

function toggleMenu(menu, btn) {
  const open = state.menu === menu;
  closeMenu();
  if (open) return;
  menu.hidden = false;
  state.menu = menu;
  btn.setAttribute("aria-expanded", "true");
  // Under its button, its right edge kept inside the page.
  const root = els.root.getBoundingClientRect();
  const at = btn.getBoundingClientRect();
  menu.style.top = (at.bottom - root.top + 4) + "px";
  menu.style.left = Math.max(
    Math.min(at.left - root.left, root.width - menu.offsetWidth - 8), 8) + "px";
  state.bridge.setMenuOpen(true);
}

// One entry per action a button can ask for.
const ACTIONS = {
  select: function (btn, bridge) { bridge.selectRow(Number(btn.dataset.row)); },
  view: function (btn, bridge) { closeMenu(); bridge.setView(btn.dataset.view); },
  viewMenu: function (btn) { toggleMenu(els.viewMenu, btn); },
  tabMenu: function (btn) { toggleMenu(els.tabMenu, btn); },
  tab: function (btn) {
    closeMenu();
    state.tab = btn.dataset.tab;
    els.queueRows.scrollTop = 0;
    renderQueue();
  },
  undoLast: function (btn, bridge) { bridge.undoLast(); },
  confirmSelected: function (btn, bridge) { bridge.confirmSelected(); },
  skipOrder: function (btn, bridge) { bridge.skipOrder(); },
  hand: function (btn, bridge) { bridge.confirmItem(Number(btn.dataset.row)); },
  undo: function (btn, bridge) { bridge.undoItem(Number(btn.dataset.row)); },
  force: function (btn, bridge) { bridge.forceItem(Number(btn.dataset.row)); },
  map: function (btn, bridge) { bridge.mapSku(btn.dataset.sku); },
  mapBarcode: function (btn, bridge) { bridge.mapBarcode(btn.dataset.sku); },
  toggleUnknown: function () {
    state.allUnknown = !state.allUnknown;
    renderItems();
  },
  keep: function (btn, bridge) { bridge.keepExtra(btn.dataset.sku); },
  remove: function (btn, bridge) { bridge.removeExtra(btn.dataset.sku); },
  reopen: function (btn, bridge) { bridge.reopenOrder(); },
  openOrder: function (btn, bridge) { bridge.openWaiting(btn.dataset.order); },
  reopenPacked: function (btn, bridge) { bridge.reopenPacked(btn.dataset.order); },
  endSession: function (btn, bridge) { bridge.endSession(); },
  exitPacking: function (btn, bridge) { bridge.exitPacking(); },
  answerYes: function (btn, bridge) { bridge.answerQuestion(true); },
  answerNo: function (btn, bridge) { bridge.answerQuestion(false); },
  skipReason: function (btn) { pickSkipReason(btn.dataset.code); },
  skipYes: function (btn, bridge) {
    if (state.skipCode) bridge.answerSkip(state.skipCode, "");
  },
  skipCancel: function (btn, bridge) { bridge.cancelSkip(); },
  mapPick: function (btn) { pickMapLine(btn.dataset.sku); },
  mapSave: function (btn, bridge) {
    // The second half of a double-click must not answer a question just asked.
    if (state.mapReplacing && Date.now() - state.mapAskedAt < 500) return;
    if (state.mapSku) bridge.saveBarcode(state.mapSku, state.mapReplacing);
  },
  mapOther: function (btn, bridge) { bridge.otherSku(); },
  mapCancel: function (btn, bridge) { bridge.cancelBarcode(); },
};

function onActionClick(event) {
  // A press anywhere else closes a menu.
  if (state.menu && !event.target.closest(".pm-menu, [aria-haspopup]")) closeMenu();
  const btn = event.target.closest("[data-action]");
  if (!btn || btn.disabled) return;
  const run = ACTIONS[btn.dataset.action];
  if (btn.dataset.action === "hand") state.pressedAt = Date.now();
  if (run) run(btn, state.bridge);
}

const IDS = {
  themeVars: "theme-vars", root: "pm", docMain: "doc-main",
  feedback: "feedback", feedbackText: "feedback-text",
  feedbackRaw: "feedback-raw", feedbackRawBox: "feedback-raw-box",
  feedbackReopen: "feedback-reopen",
  banner: "banner", bannerChips: "banner-chips", bannerNotes: "banner-notes",
  bannerNotesText: "banner-notes-text", bannerRepeat: "banner-repeat",
  waiting: "waiting", waitLeftTitle: "wait-left-title", waitCouriers: "wait-couriers",
  waitBackBox: "wait-back-box", waitBack: "wait-back",
  waitLast: "wait-last", waitLastRow: "wait-last-row",
  listEmpty: "list-empty", listScroll: "list-scroll", attention: "attention",
  benchCards: "bench-cards", boxCards: "box-cards", benchLeft: "bench-left", boxCount: "box-count",
  tiles: "tiles", countMain: "count-main", countNum: "count-num", countSku: "count-sku",
  countProduct: "count-product", countLines: "count-lines",
  picked: "picked", viewMenu: "view-menu", viewMenuWorker: "view-menu-worker", tabMenu: "tab-menu",
  queueTabs: "queue-tabs", queueRows: "queue-rows", queuePickLabel: "queue-pick-label",
  nearNote: "near-note", nearNoteText: "near-note-text",
  nearHead: "near-head", nearOrders: "near-orders", nearOrder: "near-order",
  nearNumber: "near-number", nearRepeat: "near-repeat", nearUnits: "near-units",
  nearBar: "near-bar", nearFields: "near-fields", nearTime: "near-time",
  nearScans: "near-scans", nearScansBox: "near-scans-box", nearLast: "near-last",
  nearLastNumber: "near-last-number", nearLastNote: "near-last-note",
  nearLastReopen: "near-last-reopen",
  keyUndo: "key-undo", keyUndoText: "key-undo-text", keyConfirm: "key-confirm", keySkip: "key-skip",
  skuList: "sku-list", extras: "extras", extrasRows: "extras-rows",
  unmatched: "unmatched-rows",
  progressNumbers: "progress-numbers", historyRows: "history-rows",
  stateTitle: "state-title", stateBody: "state-body", unsaved: "unsaved",
  collisions: "collisions", collisionsText: "collisions-text",
  question: "question", questionSku: "question-sku",
  questionRemaining: "question-remaining", questionRest: "question-rest",
  skip: "skip", skipTitle: "skip-title", skipReasons: "skip-reasons", skipYes: "skip-yes",
  map: "map", mapCode: "map-code", mapHead: "map-head", mapLines: "map-lines",
  mapMore: "map-more", mapSaved: "map-saved", mapProblem: "map-problem", mapSave: "map-save",
  takeover: "takeover", takeoverHolder: "takeover-holder", takeoverList: "takeover-list",
};

new QWebChannel(qt.webChannelTransport, function (channel) {
  const bridge = channel.objects.packer;
  applyStrings(bridge);
  state.bridge = bridge;
  // The test harness drives the page through this handle; nothing in the
  // page reads it.
  window.packerBridge = bridge;
  Object.keys(IDS).forEach(function (key) {
    els[key] = document.getElementById(IDS[key]);
  });

  const renders = [
    [bridge.feedbackChanged, renderFeedback],
    [bridge.itemsChanged, renderItems],
    [bridge.extrasChanged, renderExtras],
    [bridge.bannerChanged, renderBanner],
    [bridge.progressChanged, renderProgress],
    [bridge.historyChanged, renderHistory],
    [bridge.viewChanged, renderView],
    [bridge.footerChanged, renderFooter],
    [bridge.sessionEndChanged, renderSessionEnd],
    [bridge.unsavedChanged, renderUnsaved],
    [bridge.collisionsChanged, renderCollisions],
    [bridge.questionChanged, renderQuestion],
    [bridge.skipChanged, renderSkip],
    [bridge.takeoverChanged, renderTakeover],
    [bridge.mappingChanged, renderMapping],
    [bridge.waitingChanged, renderWaiting],
    [bridge.queueChanged, renderQueue],
    [bridge.orderInfoChanged, renderOrderInfo],
  ];

  onTheme();
  bridge.themeCssChanged.connect(onTheme);
  bridge.scanFlashed.connect(flash);
  renders.forEach(function (pair) {
    pair[0].connect(pair[1]);
    pair[1]();
  });
  bridge.closeMenus.connect(closeMenu);
  // A scan is work again: a menu left open would hide its outcome.
  bridge.scanFlashed.connect(closeMenu);
  setInterval(tick, 1000);
  // The flash frame's animation ends on a child; the event bubbles here.
  els.docMain.addEventListener("animationend", function () {
    delete els.docMain.dataset.flash;
  });
  // One listener at the root: the row buttons, the panel's buttons and the
  // two taking-over panels are all under it.
  els.root.addEventListener("click", onActionClick);
  // Escape closes the Skip and Map barcode dialogs only while they are open.
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") return;
    if (!els.skip.hidden) state.bridge.cancelSkip();
    if (!els.map.hidden) state.bridge.cancelBarcode();
  });
  els.mapLines.addEventListener("scroll", countMapMore);
  window.addEventListener("resize", countMapMore);

  // After the first renders, so the first report is of a drawn page.
  reportPaints(bridge);
  document.documentElement.dataset.bridge = "ready";
});
