// Packer Mode's order document. The page renders what the bridge sends and
// decides nothing: item state and row actions are decided in
// gui/packer_bridge.py. Every string from the bridge goes in through
// textContent. Spec:
// docs/superpowers/specs/2026-10-08-ui-refresh-phase2-packer-mode-design.md
"use strict";

const els = {};
const state = { bridge: null, skipOrder: "", skipCode: "", pressedAt: 0 };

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
  els.viewer.textContent = v.worker ? t("{name}'s view", { name: v.worker }) : "";
  Array.from(els.views.children).forEach(function (btn) {
    btn.setAttribute("aria-checked", String(btn.dataset.view === name));
  });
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
}

function renderProgress() {
  const p = state.bridge.progress || {};
  els.progressNumbers.textContent = t("{done} of {total} orders", {
    done: p.orders_done || 0, total: p.orders_total || 0,
  });
  els.progressNumbers.title = t("{packed} of {items} items", {
    packed: p.items_packed || 0, items: p.items_total || 0,
  });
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

function renderTakeover() {
  const t = state.bridge.takeover || {};
  els.takeover.hidden = !t.holder;
  els.takeoverHolder.textContent = t.holder || "";
  els.takeoverList.textContent = t.list || "";
}

// One entry per action a button can ask for.
const ACTIONS = {
  select: function (btn, bridge) { bridge.selectRow(Number(btn.dataset.row)); },
  view: function (btn, bridge) { bridge.setView(btn.dataset.view); },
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
};

function onActionClick(event) {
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
  viewer: "viewer", views: "views", picked: "picked",
  keyUndo: "key-undo", keyUndoText: "key-undo-text", keyConfirm: "key-confirm", keySkip: "key-skip",
  skuList: "sku-list", extras: "extras", extrasRows: "extras-rows",
  unmatched: "unmatched-rows",
  progressNumbers: "progress-numbers", historyRows: "history-rows",
  stateTitle: "state-title", stateBody: "state-body", unsaved: "unsaved",
  collisions: "collisions", collisionsText: "collisions-text",
  question: "question", questionSku: "question-sku",
  questionRemaining: "question-remaining", questionRest: "question-rest",
  skip: "skip", skipTitle: "skip-title", skipReasons: "skip-reasons", skipYes: "skip-yes",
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
    [bridge.waitingChanged, renderWaiting],
  ];

  onTheme();
  bridge.themeCssChanged.connect(onTheme);
  bridge.scanFlashed.connect(flash);
  renders.forEach(function (pair) {
    pair[0].connect(pair[1]);
    pair[1]();
  });
  // The flash frame's animation ends on a child; the event bubbles here.
  els.docMain.addEventListener("animationend", function () {
    delete els.docMain.dataset.flash;
  });
  // One listener at the root: the row buttons, the panel's buttons and the
  // two taking-over panels are all under it.
  els.root.addEventListener("click", onActionClick);
  // Escape closes the Skip dialog only while it is open.
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !els.skip.hidden) state.bridge.cancelSkip();
  });

  // After the first renders, so the first report is of a drawn page.
  reportPaints(bridge);
  document.documentElement.dataset.bridge = "ready";
});
