"""The bridge: the one object Packer Mode's order document talks to (ADR 0001).

Modelled on shopify-fulfillment-tool's gui/results_bridge.py. Every message is
its own named member, never a generic send(kind, data). State Python owns
crosses as a notify Property, so a page that connects late reads the current
value with no handshake; what JS reports crosses as a Slot. Channel members are
camelCase because JS calls them.

The payload functions below are pure -- no Qt, no I/O -- so the numbers and the
action rules are testable without a browser. They are the only place that
decides an item's state; packer.js renders what they say.

Spec: docs/superpowers/specs/2026-09-18-phase10-bundle4-web-seam-design.md
UI refresh phase 2: docs/superpowers/specs/2026-10-08-ui-refresh-phase2-packer-mode-design.md
"""

from pathlib import Path
from typing import Any

from PySide6.QtCore import Property, Qt, Signal, Slot
from PySide6.QtWebEngineWidgets import QWebEngineView

from gui.theme import current_tokens
from packing_tool.packer_logic import normalize_sku
from packing_tool.skip_reasons import reason_label
from shared.i18n import _, _n
from shared.web_page import PageBridge, mount_page

# Force confirm is for quantities nobody wants to scan one at a time. Below
# this it is a foot-gun with no upside, and today's UI already hides it.
FORCE_CONFIRM_MIN_QTY = 5


def _int(value: Any, default: int = 1) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _no_quantity(value: Any) -> bool:
    """A quantity that reads as a number below one; unreadable is not."""
    try:
        return int(float(value)) <= 0
    except (TypeError, ValueError):
        return False


def item_rows(
    items: list[dict[str, Any]],
    order_state: list[dict[str, Any]],
    sku_map: dict[str, str],
) -> list[dict[str, Any]]:
    """One row per order item, with its state and the actions it offers."""
    state_by_row = {_int(s.get("row"), -1): s for s in order_state or []}
    # A state entry with no usable row is dropped rather than mis-attributed to
    # row 0, which would credit another item's scans to the first line.
    state_by_row.pop(-1, None)
    mapped = {normalize_sku(v) for v in (sku_map or {}).values()}

    rows = []
    for index, item in enumerate(items):
        entry = state_by_row.get(index) or {}
        sku = str(item.get("SKU", ""))
        # PackerLogic decides completion from the state's own `required`, so
        # the document reads it first or it disagrees with the logic on a
        # resumed session. A restored entry can carry 0 for "not recorded"
        # (packer_logic.py:440), which falls through to the packing list.
        required = max(_int(entry.get("required"), 0) or _int(item.get("Quantity")), 1)
        # A line listed with no quantity has nothing to pack.
        if entry and _int(entry.get("required")) <= 0 and _no_quantity(item.get("Quantity")):
            required = 0
        packed = _int(entry.get("packed"), 0)
        if packed >= required:
            state = "complete"
        elif packed > 0:
            state = "partial"
        else:
            state = "pending"
        rows.append(
            {
                "row": index,
                "product": str(item.get("Product_Name", "")),
                "sku": sku,
                "required": required,
                "packed": packed,
                "state": state,
                "just_changed": False,
                "confirm": packed < required,
                "undo": packed > 0,
                "force": required > FORCE_CONFIRM_MIN_QTY and packed < required,
                "map": normalize_sku(sku) not in mapped,
                # Whether Force confirm has a slot on this row at all. `force`
                # says whether it can be pressed now.
                "force_slot": required > FORCE_CONFIRM_MIN_QTY,
                "mapBarcode": False,
            }
        )
    return rows


def unknown_rows(scans: list[str]) -> list[dict[str, Any]]:
    """One row per unmatched barcode, the last scanned one last.

    PackerLogic.unknown_scans appends every scan in this order that matched no
    item and no mapping. The same wrong barcode scanned three times is one
    thing to map, not three. The rows carry item_rows()' shape so the page
    renders both lists with one function -- they ride in the same `items`
    property, and the only action an unmatched scan offers is mapping it.
    """
    seen: list[str] = []
    for scan in scans or []:
        text = str(scan).strip()
        if not text:
            continue
        if text in seen:
            seen.remove(text)
        seen.append(text)
    return [
        {
            "row": -1,
            "product": _("Unknown SKU"),
            "sku": text,
            "required": 0,
            "packed": 0,
            "state": "unknown",
            "just_changed": False,
            "force_slot": False,
            "confirm": False,
            "undo": False,
            "force": False,
            "map": False,
            "mapBarcode": True,
        }
        for text in seen
    ]


def _clean(value: Any) -> str:
    """A metadata value as display text; pandas 'nan' and blanks become ''."""
    text = str(value).strip() if value is not None else ""
    return "" if text.lower() == "nan" else text


def banner_payload(
    order_number: str, metadata: dict[str, Any] | None
) -> dict[str, Any]:
    """The metadata banner: the order number, its chips and its notes."""
    metadata = metadata or {}
    chips = [
        _clean(metadata.get("order_type")),
        _clean(metadata.get("shipping_provider")),
        _clean(metadata.get("destination_country")),
    ]
    box = _clean(metadata.get("order_min_box"))
    if box:
        chips.append(_("Box {box}", box=box))
    tags = [
        _clean(tag)
        for tag in list(metadata.get("tags") or []) + list(metadata.get("internal_tags") or [])
    ]
    tags = [tag for tag in tags if tag]
    chips.extend(tags)
    # The close-up view shows the same facts, each under its own label.
    fields = [
        (_("Courier"), _clean(metadata.get("shipping_provider"))),
        (_("Country"), _clean(metadata.get("destination_country"))),
        (_("Box"), box),
        (_("Type"), _clean(metadata.get("order_type"))),
        (_("Tags"), ", ".join(tags)),
    ]
    # Same rule as shopify-fulfillment-tool's Repeat mark: a repeat note, but
    # not a "Cannot fulfill: ..." blocker that merely mentions the word.
    system_note = _clean(metadata.get("system_note"))
    repeat = "Repeat" in system_note and not system_note.startswith("Cannot fulfill")
    # A note that is only the repeat mark is carried by the chip instead.
    fallback = "" if system_note == "Repeat" else system_note
    return {
        "order": str(order_number),
        "chips": [c for c in chips if c],
        "fields": [{"label": label, "value": value} for label, value in fields if value],
        "repeat": repeat,
        "notes": _clean(metadata.get("notes")) or fallback,
    }


def order_label(order_number: str | None) -> str:
    """The order number as it is shown, with exactly one leading marker.

    Order numbers arrive carrying their own '#' from Shopify, but not from
    every client, so the marker is added only when it is missing rather than
    assumed either way.
    """
    if not order_number:
        return _("No order")
    text = str(order_number)
    return text if text.startswith("#") else f"#{text}"


def summary_lines(rows: list[dict[str, Any]]) -> dict[str, int]:
    """Unique-SKU and item totals over item_rows()' output."""
    required: dict[str, int] = {}
    packed: dict[str, int] = {}
    for row in rows:
        sku = row["sku"]
        required[sku] = required.get(sku, 0) + row["required"]
        packed[sku] = packed.get(sku, 0) + row["packed"]
    return {
        "items_packed": sum(packed.values()),
        "items_total": sum(required.values()),
        "skus_packed": sum(1 for s in required if packed.get(s, 0) >= required[s]),
        "skus_total": len(required),
    }


def _duration(seconds: int) -> str:
    """A session's length in the largest two units that are not zero."""
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return _("{hours}h {minutes}m", hours=hours, minutes=minutes)
    if minutes:
        return _("{minutes}m", minutes=minutes)
    return _("{seconds}s", seconds=secs)


def session_end_payload(
    packed: int, total: int, skipped: int, items: int, seconds: int
) -> dict[str, str]:
    """The state panel's title and sentence when the session is over (P8).

    The skipped clause appears only when something was skipped, and the
    duration only when the session's start time is known -- a sentence that
    reports "0 skipped, in 0s" tells the packer about nothing that happened.
    Each shape is a whole sentence, so a translation can order its clauses.
    """
    fields = {
        "packed": packed,
        "total": total,
        "skipped": skipped,
        "duration": _duration(seconds) if seconds else "",
    }
    if skipped and seconds:
        body = _n(
            "{packed} of {total} orders packed, {skipped} skipped, {n} item, in {duration}.",
            "{packed} of {total} orders packed, {skipped} skipped, {n} items, in {duration}.",
            items,
            **fields,
        )
    elif skipped:
        body = _n(
            "{packed} of {total} orders packed, {skipped} skipped, {n} item.",
            "{packed} of {total} orders packed, {skipped} skipped, {n} items.",
            items,
            **fields,
        )
    elif seconds:
        body = _n(
            "{packed} of {total} orders packed, {n} item, in {duration}.",
            "{packed} of {total} orders packed, {n} items, in {duration}.",
            items,
            **fields,
        )
    else:
        body = _n(
            "{packed} of {total} orders packed, {n} item.",
            "{packed} of {total} orders packed, {n} items.",
            items,
            **fields,
        )
    return {"title": _("Session complete"), "body": body}


def waiting_payload(overview: dict[str, Any]) -> dict[str, Any]:
    """PackerLogic.waiting_overview() in the words the waiting screen shows."""
    left = overview["left"]
    if left:
        title = _n("Left to pack: {n} order", "Left to pack: {n} orders", left)
    else:
        title = _("Only skipped orders are left") if overview["back"] else ""
    last = overview["last"]
    if last:
        last = {
            "order": str(last["order"]),
            "label": order_label(last["order"]),
            "note": _n("{courier}, {n} item", "{courier}, {n} items",
                       last["items"], courier=last["courier"]),
        }
    return {
        "leftTitle": title,
        "couriers": overview["couriers"],
        "back": [
            {
                "order": str(entry["order"]),
                "label": order_label(entry["order"]),
                "note": _("Started") if entry["started"] else reason_label(entry["reason"]),
            }
            for entry in overview["back"]
        ],
        "last": last or {},
    }


def queue_payload(overview: dict[str, Any], current: str) -> dict[str, Any]:
    """PackerLogic.queue_overview() as the close-up view lists it."""
    seconds = int(overview.get("last_seconds") or 0)
    return {
        "current": str(current),
        "lastTime": _clock(seconds) if seconds else "",
        "rows": [
            {
                "order": row["order"],
                "label": order_label(row["order"]),
                "courier": _clean(row["courier"]),
                "units": row["units"],
                "state": row["state"],
            }
            for row in overview["rows"]
        ],
    }


def _clock(seconds: int) -> str:
    """Seconds as 1:42; over an hour as 1:02:03."""
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


# main_window.flash_border() has always been called with a colour word. The
# document speaks in status roles, so the translation lives here rather than in
# a dict on MainWindow. An unknown word raises: a silently-passed-through value
# would emit a role no CSS rule matches.
def force_question(row: dict[str, Any]) -> dict[str, Any]:
    """What the Force confirm question says about one of item_rows()' rows."""
    return {
        "row": row["row"],
        "sku": row["sku"],
        "product": row["product"],
        "remaining": row["required"] - row["packed"],
        "required": row["required"],
    }


_FLASH_ROLES = {"green": "success", "orange": "warning", "red": "danger"}


def flash_role(color: str) -> str:
    """The status role for one of flash_border()'s colour words."""
    return _FLASH_ROLES[color]


WEB_DIR = Path(__file__).resolve().parent / "web"
PAGE = WEB_DIR / "packer.html"
CHANNEL_NAME = "packer"


class PackerBridge(PageBridge):
    """The order document's one channel object.

    The theme, the revision and the painted report come from PageBridge
    (shared/web_page.py). Every notify property declared here raises the
    revision on its own.
    """

    bannerChanged = Signal()
    feedbackChanged = Signal()
    itemsChanged = Signal()
    extrasChanged = Signal()
    viewChanged = Signal()
    footerChanged = Signal()
    historyChanged = Signal()
    progressChanged = Signal()
    sessionEndChanged = Signal()
    unsavedChanged = Signal()
    collisionsChanged = Signal()
    questionChanged = Signal()
    skipChanged = Signal()
    takeoverChanged = Signal()
    mappingChanged = Signal()
    waitingChanged = Signal()
    queueChanged = Signal()
    orderInfoChanged = Signal()
    # JS-facing: the scan cue (S4). The page draws it; Qt has no element left
    # on this screen to flash.
    scanFlashed = Signal(str)
    # Python-facing. JS reports through the slots below and never connects to
    # these, so nothing it sends can echo back into the page.
    confirmRequested = Signal(int)
    undoRequested = Signal(int)
    forceRequested = Signal(int)
    mapRequested = Signal(str)
    viewRequested = Signal(str)
    selectRequested = Signal(int)
    undoLastRequested = Signal()
    confirmSelectedRequested = Signal()
    skipRequested = Signal()
    keepExtraRequested = Signal(str)
    reopenRequested = Signal()
    removeExtraRequested = Signal(str)
    endSessionRequested = Signal()
    exitPackingRequested = Signal()
    mapBarcodeRequested = Signal(str)
    questionAnswered = Signal(bool)
    skipAnswered = Signal(str, str)
    skipCancelled = Signal()
    menuToggled = Signal(bool)
    closeMenus = Signal()  # JS-facing: Esc, pressed where the page cannot hear it
    openOrderRequested = Signal(str)
    barcodeSaveRequested = Signal(str, str)  # picked SKU, SKU to replace
    barcodeElsewhereRequested = Signal()
    barcodeCancelled = Signal()
    reopenOrderRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._banner: dict = {}
        self._feedback: dict = {"text": "", "role": "", "raw": ""}
        self._items: list = []
        self._extras: list = []
        self._view: dict = {"name": "table", "worker": ""}
        self._footer: dict = {}
        self._history: list = []
        self._progress: dict = {}
        self._session_end: dict = {}
        self._unsaved = False
        self._collisions = ""
        self._question: dict = {}
        self._skip: dict = {}
        self._mapping: dict = {}
        self._takeover: dict = {}
        self._waiting: dict = {}
        self._queue: dict = {}
        self._order_info: dict = {}

    # --- out: Python -> JS -------------------------------------------------

    def _get_banner(self) -> dict:
        return self._banner

    banner = Property("QVariantMap", _get_banner, notify=bannerChanged)

    def _get_feedback(self) -> dict:
        return self._feedback

    feedback = Property("QVariantMap", _get_feedback, notify=feedbackChanged)

    def _get_items(self) -> list:
        return self._items

    items = Property("QVariantList", _get_items, notify=itemsChanged)

    def _get_extras(self) -> list:
        return self._extras

    extras = Property("QVariantList", _get_extras, notify=extrasChanged)

    def _get_view(self) -> dict:
        return self._view

    # How the order is drawn: {"name": one of view_prefs.VIEWS, "worker"}.
    view = Property("QVariantMap", _get_view, notify=viewChanged)

    def _get_footer(self) -> dict:
        return self._footer

    # Which of the key bar's acts can be taken now: {"undo", "confirm", "skip"}.
    footer = Property("QVariantMap", _get_footer, notify=footerChanged)

    def _get_history(self) -> list:
        return self._history

    history = Property("QVariantList", _get_history, notify=historyChanged)

    def _get_progress(self) -> dict:
        return self._progress

    progress = Property("QVariantMap", _get_progress, notify=progressChanged)

    def _get_session_end(self) -> dict:
        return self._session_end

    # The eighth property, and the one Bundle 4 declined to add on spec: a
    # finished session is a state the document cannot infer from an empty
    # items list, because waiting for the next order looks exactly the same.
    sessionEnd = Property("QVariantMap", _get_session_end, notify=sessionEndChanged)

    def _get_unsaved(self) -> bool:
        return self._unsaved

    # State writes are failing (frame 6i).
    unsaved = Property(bool, _get_unsaved, notify=unsavedChanged)

    def _get_collisions(self) -> str:
        return self._collisions

    # Orders that scan as one number: a sentence, "" for none.
    collisions = Property(str, _get_collisions, notify=collisionsChanged)

    def _get_question(self) -> dict:
        return self._question

    # The open Force confirm question, force_question()'s payload; {} for none.
    question = Property("QVariantMap", _get_question, notify=questionChanged)

    def _get_skip(self) -> dict:
        return self._skip

    # The open Skip order dialog: {"order", "reasons": [{"code", "label"}]};
    # {} when closed.
    skip = Property("QVariantMap", _get_skip, notify=skipChanged)

    def _get_mapping(self) -> dict:
        return self._mapping

    # The open Map barcode dialog: {"barcode", "order", "client", "lines":
    # [{"sku", "product", "packed", "required"}], "problem", "replacing"}; {} when
    # closed.
    mapping = Property("QVariantMap", _get_mapping, notify=mappingChanged)

    def _get_takeover(self) -> dict:
        return self._takeover

    # Another PC holds the list: {"holder", "list"}; {} when this PC does.
    takeover = Property("QVariantMap", _get_takeover, notify=takeoverChanged)

    def _get_waiting(self) -> dict:
        return self._waiting

    # The screen between orders, waiting_payload()'s; {} while an order is open.
    waiting = Property("QVariantMap", _get_waiting, notify=waitingChanged)

    def _get_queue(self) -> dict:
        return self._queue

    # The close-up view's order list, queue_payload()'s; {} in the other views.
    queue = Property("QVariantMap", _get_queue, notify=queueChanged)

    def _get_order_info(self) -> dict:
        return self._order_info

    # The close-up view's right column: {"seconds", "scans": [{time, code,
    # result, ok}]} for the open order; {} between orders.
    orderInfo = Property("QVariantMap", _get_order_info, notify=orderInfoChanged)

    # --- in: JS -> Python --------------------------------------------------

    @Slot(int)
    def confirmItem(self, row) -> None:
        self.confirmRequested.emit(int(row))

    @Slot(int)
    def undoItem(self, row) -> None:
        self.undoRequested.emit(int(row))

    @Slot(int)
    def forceItem(self, row) -> None:
        self.forceRequested.emit(int(row))

    @Slot(str)
    def mapSku(self, sku) -> None:
        self.mapRequested.emit(str(sku))

    @Slot(str)
    def setView(self, name) -> None:
        self.viewRequested.emit(str(name))

    @Slot(bool)
    def setMenuOpen(self, is_open) -> None:
        self.menuToggled.emit(bool(is_open))

    @Slot(int)
    def selectRow(self, row) -> None:
        self.selectRequested.emit(int(row))

    @Slot()
    def undoLast(self) -> None:
        self.undoLastRequested.emit()

    @Slot()
    def confirmSelected(self) -> None:
        self.confirmSelectedRequested.emit()

    @Slot()
    def skipOrder(self) -> None:
        self.skipRequested.emit()

    @Slot()
    def reopenOrder(self) -> None:
        self.reopenRequested.emit()

    @Slot(str)
    def keepExtra(self, sku) -> None:
        self.keepExtraRequested.emit(str(sku))

    @Slot(str)
    def removeExtra(self, sku) -> None:
        self.removeExtraRequested.emit(str(sku))

    @Slot(str)
    def mapBarcode(self, barcode) -> None:
        self.mapBarcodeRequested.emit(str(barcode))

    @Slot()
    def endSession(self) -> None:
        self.endSessionRequested.emit()

    @Slot()
    def exitPacking(self) -> None:
        self.exitPackingRequested.emit()

    @Slot(bool)
    def answerQuestion(self, confirmed) -> None:
        self.questionAnswered.emit(bool(confirmed))

    @Slot(str, str)
    def answerSkip(self, code, text) -> None:
        self.skipAnswered.emit(str(code), str(text))

    @Slot()
    def cancelSkip(self) -> None:
        self.skipCancelled.emit()

    @Slot(str, str)
    def saveBarcode(self, sku, replacing) -> None:
        self.barcodeSaveRequested.emit(str(sku), str(replacing))

    @Slot()
    def otherSku(self) -> None:
        self.barcodeElsewhereRequested.emit()

    @Slot()
    def cancelBarcode(self) -> None:
        self.barcodeCancelled.emit()

    @Slot(str)
    def openWaiting(self, order) -> None:
        self.openOrderRequested.emit(str(order))

    @Slot(str)
    def reopenPacked(self, order) -> None:
        self.reopenOrderRequested.emit(str(order))

    # --- Python-facing API -------------------------------------------------

    def set_banner(self, payload: dict) -> None:
        self._banner = dict(payload or {})
        self.bannerChanged.emit()

    def set_feedback(
        self, text: str, role: str, raw: str, action: str = "", item: bool = False
    ) -> None:
        # `item`: the message is one unit confirmed, which the big count view
        # also shows by turning green.
        self._feedback = {
            "text": str(text), "role": str(role), "raw": str(raw),
            "action": str(action), "item": bool(item),
        }
        self.feedbackChanged.emit()

    def set_items(self, rows: list) -> None:
        self._items = list(rows or [])
        self.itemsChanged.emit()

    def set_extras(self, rows: list) -> None:
        self._extras = list(rows or [])
        self.extrasChanged.emit()

    def set_view(self, name: str, worker: str) -> None:
        self._view = {"name": str(name), "worker": str(worker)}
        self.viewChanged.emit()

    def set_footer(self, payload: dict) -> None:
        self._footer = dict(payload or {})
        self.footerChanged.emit()

    def set_history(self, rows: list) -> None:
        self._history = list(rows or [])
        self.historyChanged.emit()

    def set_progress(self, payload: dict) -> None:
        self._progress = dict(payload or {})
        self.progressChanged.emit()

    def flash(self, role: str) -> None:
        self.scanFlashed.emit(str(role))

    def set_session_end(self, payload: dict) -> None:
        self._session_end = dict(payload or {})
        self.sessionEndChanged.emit()

    def set_unsaved(self, unsaved: bool) -> None:
        self._unsaved = bool(unsaved)
        self.unsavedChanged.emit()

    def set_collisions(self, text: str) -> None:
        self._collisions = str(text)
        self.collisionsChanged.emit()

    def set_question(self, payload: dict) -> None:
        self._question = dict(payload or {})
        self.questionChanged.emit()

    def set_skip(self, payload: dict) -> None:
        self._skip = dict(payload or {})
        self.skipChanged.emit()

    def set_mapping(self, payload: dict) -> None:
        self._mapping = dict(payload or {})
        self.mappingChanged.emit()

    def set_waiting(self, payload: dict) -> None:
        self._waiting = dict(payload or {})
        self.waitingChanged.emit()

    def set_queue(self, payload: dict) -> None:
        payload = dict(payload or {})
        if payload == self._queue:
            return
        self._queue = payload
        self.queueChanged.emit()

    def set_order_info(self, payload: dict) -> None:
        self._order_info = dict(payload or {})
        self.orderInfoChanged.emit()

    def set_takeover(self, payload: dict) -> None:
        self._takeover = dict(payload or {})
        self.takeoverChanged.emit()


def deny_focus(view: QWebEngineView) -> None:
    """Take the keyboard away from the view and from its focus proxy.

    The scanner invariant (ADR 0001): a QWebEngineView holding keyboard focus
    swallows every scan silently. The policy has to go on the proxy too -- that
    is the child widget a click actually lands on -- and the proxy is created
    lazily with the page, so callers re-assert this on show rather than trusting
    one call at construction.
    """
    view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    proxy = view.focusProxy()
    if proxy is not None:
        proxy.setFocusPolicy(Qt.FocusPolicy.NoFocus)


def mount_packer_page(view: QWebEngineView) -> PackerBridge:
    """Load the order document into `view` and return the bridge it talks to.

    shared.web_page.mount_page writes the theme into the page before it loads,
    keeps it current, and loads the page again if its render process dies. The
    bridge is parented to `view` and dies with it.

    The view never takes keyboard focus (ADR 0001's scanner invariant); see
    deny_focus(). The focus proxy is created lazily with each loaded document,
    a reloaded one included, so it is denied again every time a load finishes.
    """
    bridge = PackerBridge(view)
    deny_focus(view)
    mount_page(view, bridge, PAGE, CHANNEL_NAME, tokens=current_tokens)
    view.page().loadFinished.connect(lambda _ok: deny_focus(view))
    return bridge
