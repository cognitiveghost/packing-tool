"""The app document's bridge and payloads (ADR 0003).

One web document draws the shell's pages: Packing, Statistics, Sessions and
Session details. The payload functions below are pure -- no Qt, no I/O -- and
decide what Packing and Statistics say; gui/sessions_payload.py does the same
for the two Sessions pages. gui/web/app.js renders them. The page keeps a
little view state of its own: the order rows the packer toggled, the SKU
table's sort, the selected session and the orders opened in details.

Spec: docs/superpowers/specs/2026-10-08-ui-refresh-phase3-packing-statistics-design.md
Phase 4: docs/superpowers/specs/2026-10-08-ui-refresh-phase4-sessions-design.md
"""

from pathlib import Path
from typing import Any

from PySide6.QtCore import Property, Signal, Slot
from PySide6.QtWebEngineWidgets import QWebEngineView

from gui.packer_bridge import _int, order_label
from gui.theme import current_tokens
from packing_tool.exceptions import PackingListInvalidError, PackingStateUnreadableError
from packing_tool.session_stats import courier_totals, session_totals, sku_summary
from shared.i18n import N_, _, _n
from shared.web_page import PageBridge, mount_page

PAGE = Path(__file__).resolve().parent / "web" / "app.html"
CHANNEL_NAME = "app"

# Frame 3b: the steps the code runs (spec section 5), not the mockup's.
STEPS = (
    N_("Taking the packing list"),
    N_("Reading saved progress"),
    N_("Reading the packing list"),
)

_GROUPS = (
    ("in_progress", N_("In progress")),
    ("not_started", N_("Not started")),
    ("packed", N_("Packed")),
)
_LIST_FAILED = N_("Packing list could not be loaded")
_OPEN_FAILED = N_("Session could not be opened")

# A packing list's keys and columns, in words a packer can read.
_FIELD_NAMES = {
    "order_number": N_("order number"),
    "items": N_("items"),
    "courier": N_("courier"),
    "sku": N_("SKU"),
    "quantity": N_("quantity"),
    "product_name": N_("product name"),
}


def _readable(names: list) -> str:
    words = []
    for name in names:
        key = str(name).lower()
        words.append(_(_FIELD_NAMES[key]) if key in _FIELD_NAMES else str(name).replace("_", " "))
    return ", ".join(words)


def _item_state(packed: int, required: int) -> str:
    if packed >= required:
        return "complete"
    return "partial" if packed > 0 else "pending"


def packing_payload(
    orders_data: dict[Any, dict], state: dict[str, Any], query: str = ""
) -> dict[str, Any]:
    """The Packing page: totals, and the orders that match `query`, grouped.

    Totals always count the whole list. An order matches when its number, or
    an item's SKU or product name, contains the query; a leading # and case
    are ignored. With a query every listed order is open and the matching
    items are hits; without one only in-progress orders are open.
    """
    state = state or {}
    completed = set(state.get("completed_orders") or [])
    skipped = set(state.get("skipped_orders") or [])
    in_progress = state.get("in_progress") or {}
    typed = str(query or "").strip()
    needle = typed.lstrip("#").strip().lower()
    if not needle:
        typed = ""

    groups: dict[str, list] = {key: [] for key, _label in _GROUPS}
    counts = {key: 0 for key, _label in _GROUPS}
    units = packed_units = skipped_count = hits = 0

    for number, order in (orders_data or {}).items():
        lines = (order or {}).get("items") or []
        entries = in_progress.get(number)
        by_row = {
            _int(entry.get("row"), -1): entry
            for entry in (entries if isinstance(entries, list) else [])
            if isinstance(entry, dict)
        }
        done = number in completed
        is_skipped = number in skipped and not done
        if done:
            key = "packed"
        elif number in in_progress and not is_skipped:
            key = "in_progress"
        else:
            key = "not_started"

        items = []
        order_units = order_packed = 0
        for index, line in enumerate(lines):
            sku = str(line.get("SKU", ""))
            product = str(line.get("Product_Name", ""))
            required = max(_int(line.get("Quantity")), 0)
            packed = required if done else _int((by_row.get(index) or {}).get("packed"), 0)
            order_units += required
            order_packed += packed
            items.append(
                {
                    "sku": sku,
                    "product": product,
                    "packed": packed,
                    "required": required,
                    "state": _item_state(packed, required),
                    "hit": bool(needle)
                    and (needle in sku.lower() or needle in product.lower()),
                }
            )

        counts[key] += 1
        units += order_units
        packed_units += order_packed
        skipped_count += is_skipped

        text = str(number)
        if needle and needle not in text.lstrip("#").lower() and not any(
            item["hit"] for item in items
        ):
            continue
        hits += 1
        names = ", ".join(item["product"] for item in items)
        if names:
            summary = _n("{n} item · {names}", "{n} items · {names}", len(items), names=names)
        else:
            summary = _n("{n} item", "{n} items", len(items))
        groups[key].append(
            {
                "number": text,
                "label": order_label(text),
                "summary": summary,
                "packed": order_packed,
                "units": order_units,
                "status": key,
                "courier": str(lines[0].get("Courier", "")) if lines else "",
                "skipped": is_skipped,
                "open": bool(needle) or key == "in_progress",
                "items": items,
            }
        )

    total = len(orders_data or {})
    done_count = counts["packed"]

    def note(key: str) -> str:
        listed = sum(1 for order in groups[key] if order["skipped"])
        return _("{n} skipped", n=listed) if listed else ""

    return {
        "totals": {
            "orders": total,
            "done": done_count,
            "units": units,
            "packed": packed_units,
            "skipped": skipped_count,
            "in_progress": counts["in_progress"],
            # int(), as session_stats.session_totals does: the two pages agree.
            "pct": int(done_count / total * 100) if total else 0,
            "complete": total > 0 and done_count == total,
        },
        "query": typed,
        "hits": hits,
        "groups": [
            {
                "key": key,
                "label": _(label),
                "count": len(groups[key]),
                "note": note(key),
                "orders": groups[key],
            }
            for key, label in _GROUPS
            if groups[key]
        ],
    }


def statistics_payload(df, state: dict[str, Any]) -> dict[str, Any]:
    """The Statistics page, from packing_tool.session_stats."""
    state = state or {}
    completed = state.get("completed_orders") or []
    skipped = set(state.get("skipped_orders") or [])
    totals = session_totals(df, completed)
    skus = [
        {
            "sku": str(row["sku"]),
            "product": str(row["product"]),
            "total": row["required"],
            "packed": row["packed"],
            "left": max(row["required"] - row["packed"], 0),
            "state": row["state"],
        }
        for row in sku_summary(df, state)
    ]
    return {
        "orders": totals["orders"],
        "completed": totals["completed"],
        "items": totals["items"],
        "unique_skus": totals["unique_skus"],
        "pct": totals["progress_pct"],
        "in_progress": sum(
            1
            for number in (state.get("in_progress") or {})
            if number not in skipped and number not in completed
        ),
        "packed": sum(row["packed"] for row in skus),
        "fully_packed": sum(1 for row in skus if row["state"] == "packed"),
        "couriers": [
            {"name": str(row["courier"]), "done": row["done"], "total": row["orders"]}
            for row in courier_totals(df, completed)
        ],
        "skus": skus,
    }


def session_payload(
    state: str = "none",
    *,
    list_name: str = "",
    session_id: str = "",
    step: int = 0,
    title: str = "",
    text: str = "",
    orders: int = 0,
    couriers=(),
    complete: bool = False,
) -> dict[str, Any]:
    """What the document knows about the session: none, opening, failed or open."""
    names = [str(name) for name in couriers]
    meta = _n("{n} order", "{n} orders", orders)
    if names:
        meta += " · " + ", ".join(names[:3])
        if len(names) > 3:
            meta += f" +{len(names) - 3}"
    return {
        "state": state,
        "list": str(list_name),
        "id": str(session_id),
        "step": int(step),
        "stepName": _(STEPS[step - 1]) if 1 <= step <= len(STEPS) else "",
        "title": str(title),
        "text": str(text),
        "meta": meta if state == "open" else "",
        "complete": bool(complete),
    }


def closed_session_failure(status: str, session_id: str) -> tuple[str, str]:
    """Frame 3c for a session Fulfilment Tool marked Abandoned or Archived."""
    if status == "abandoned":
        text = _(
            "{session} is marked Abandoned in Fulfilment Tool, so it cannot be packed. "
            "To pack it, set it to Active there.",
            session=session_id,
        )
    else:
        text = _(
            "{session} is marked Archived in Fulfilment Tool, so it cannot be packed. "
            "To pack it, set it to Active there.",
            session=session_id,
        )
    return _("Session is closed"), text


def start_failure(error: Exception, list_name: str) -> tuple[str, str]:
    """Frame 3c's title and sentence for a session start that failed."""
    if isinstance(error, PackingStateUnreadableError):
        return (
            _("Saved progress could not be read"),
            _(
                "The saved progress for {list_name} could not be read, so the list was "
                "not opened. Nothing was changed. Check the connection to the server and "
                "open it again.",
                list_name=list_name,
            ),
        )
    if isinstance(error, PackingListInvalidError):
        missing = _readable(error.missing)
        found = _readable(error.found) or _("nothing")
        if error.kind == "column":
            text = _(
                "{list_name} has no {missing} column. Columns in the list: {found}. "
                "Create the list again in Fulfilment Tool.",
                list_name=list_name, missing=missing, found=found,
            )
            return _(_LIST_FAILED), text
        text = _(
            "{list_name} has an order with no {missing}. That order has: {found}. "
            "Create the list again in Fulfilment Tool.",
            list_name=list_name, missing=missing, found=found,
        )
        return _(_LIST_FAILED), text
    if isinstance(error, FileNotFoundError):
        text = _(
            "{list_name} is no longer in the session's folder. Refresh Sessions and pick it again.",
            list_name=list_name,
        )
        return _(_LIST_FAILED), text
    if isinstance(error, OSError):
        text = _(
            "{list_name} could not be read. Check the connection to the server and open it again.",
            list_name=list_name,
        )
        return _(_LIST_FAILED), text
    # json.JSONDecodeError is a ValueError. The detail is in the log: it is
    # English and full of key names, no help to a packer.
    if isinstance(error, ValueError | KeyError | TypeError):
        text = _(
            "{list_name} could not be read. The file is missing or damaged. "
            "Create the list again in Fulfilment Tool.",
            list_name=list_name,
        )
        return _(_LIST_FAILED), text
    return _(_OPEN_FAILED), str(error)


class AppBridge(PageBridge):
    """The app document's one channel object.

    The theme, the toast, the revision and the painted report come from
    PageBridge. State Python owns crosses as a notify property, so a page that
    connects late reads the current value; what the page reports crosses as a
    slot. Every notify property raises the revision on its own.
    """

    pageChanged = Signal()
    coveredChanged = Signal()
    shellChanged = Signal()
    sessionChanged = Signal()
    packingChanged = Signal()
    statisticsChanged = Signal()
    sessionsChanged = Signal()
    detailsChanged = Signal()
    confirmChanged = Signal()
    workChanged = Signal()
    # Python-facing. The page reports through the slots below and never
    # connects to these.
    startPackingRequested = Signal()
    endSessionRequested = Signal()
    retryStartRequested = Signal()
    closeFailureRequested = Signal()
    clearFilterRequested = Signal()
    chooseClientRequested = Signal()
    pageRequested = Signal(str)
    sessionsFilterChanged = Signal(str, str, str, str)  # tab, query, from, to
    sessionsFilterCleared = Signal()
    refreshSessionsRequested = Signal()
    autoRefreshChanged = Signal(bool)
    sessionActionRequested = Signal(str)  # a session's key
    sessionDetailsRequested = Signal(str)
    exportSessionsRequested = Signal(str)  # "csv" or "xlsx"
    closeDetailsRequested = Signal()
    detailsFilterChanged = Signal(str)
    retryDetailsRequested = Signal()
    exportDetailsRequested = Signal()
    reopenListRequested = Signal()
    takeOverAnswered = Signal(bool)
    workActionRequested = Signal(str)  # a work list row's key
    refreshWorkRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._page = "packing"
        self._covered = False
        self._shell: dict = {"client": False, "clients": True, "serverDown": False}
        self._session: dict = session_payload()
        self._packing: dict = {}
        self._statistics: dict = {}
        self._sessions: dict = {}
        self._details: dict = {}
        self._confirm: dict = {}
        self._work: dict = {}

    # --- out: Python -> JS -------------------------------------------------

    def _get_page(self) -> str:
        return self._page

    page = Property(str, _get_page, notify=pageChanged)

    def _get_covered(self) -> bool:
        return self._covered

    covered = Property(bool, _get_covered, notify=coveredChanged)

    def _get_shell(self) -> dict:
        return self._shell

    shell = Property("QVariantMap", _get_shell, notify=shellChanged)

    def _get_session(self) -> dict:
        return self._session

    session = Property("QVariantMap", _get_session, notify=sessionChanged)

    def _get_packing(self) -> dict:
        return self._packing

    packing = Property("QVariantMap", _get_packing, notify=packingChanged)

    def _get_statistics(self) -> dict:
        return self._statistics

    statistics = Property("QVariantMap", _get_statistics, notify=statisticsChanged)

    def _get_sessions(self) -> dict:
        return self._sessions

    sessions = Property("QVariantMap", _get_sessions, notify=sessionsChanged)

    def _get_details(self) -> dict:
        return self._details

    details = Property("QVariantMap", _get_details, notify=detailsChanged)

    def _get_confirm(self) -> dict:
        return self._confirm

    confirm = Property("QVariantMap", _get_confirm, notify=confirmChanged)

    def _get_work(self) -> dict:
        return self._work

    work = Property("QVariantMap", _get_work, notify=workChanged)

    # --- in: JS -> Python --------------------------------------------------

    @Slot(str)
    def workAction(self, key) -> None:
        self.workActionRequested.emit(str(key))

    @Slot()
    def refreshWork(self) -> None:
        self.refreshWorkRequested.emit()

    @Slot()
    def startPacking(self) -> None:
        self.startPackingRequested.emit()

    @Slot()
    def endSession(self) -> None:
        self.endSessionRequested.emit()

    @Slot()
    def retryStart(self) -> None:
        self.retryStartRequested.emit()

    @Slot()
    def closeFailure(self) -> None:
        self.closeFailureRequested.emit()

    @Slot()
    def clearFilter(self) -> None:
        self.clearFilterRequested.emit()

    @Slot()
    def chooseClient(self) -> None:
        self.chooseClientRequested.emit()

    @Slot(str)
    def showPage(self, name) -> None:
        self.pageRequested.emit(str(name))

    @Slot(str, str, str, str)
    def setSessionsFilter(self, tab, query, date_from, date_to) -> None:
        self.sessionsFilterChanged.emit(str(tab), str(query), str(date_from), str(date_to))

    @Slot()
    def clearSessionsFilter(self) -> None:
        self.sessionsFilterCleared.emit()

    @Slot()
    def refreshSessions(self) -> None:
        self.refreshSessionsRequested.emit()

    @Slot(bool)
    def setAutoRefresh(self, enabled) -> None:
        self.autoRefreshChanged.emit(bool(enabled))

    @Slot(str)
    def sessionAction(self, key) -> None:
        self.sessionActionRequested.emit(str(key))

    @Slot(str)
    def sessionDetails(self, key) -> None:
        self.sessionDetailsRequested.emit(str(key))

    @Slot(str)
    def exportSessions(self, fmt) -> None:
        self.exportSessionsRequested.emit(str(fmt))

    @Slot()
    def closeDetails(self) -> None:
        self.closeDetailsRequested.emit()

    @Slot(str)
    def setDetailsFilter(self, text) -> None:
        self.detailsFilterChanged.emit(str(text))

    @Slot()
    def retryDetails(self) -> None:
        self.retryDetailsRequested.emit()

    @Slot()
    def reopenList(self) -> None:
        self.reopenListRequested.emit()

    @Slot()
    def exportDetails(self) -> None:
        self.exportDetailsRequested.emit()

    @Slot(bool)
    def answerTakeOver(self, yes) -> None:
        self.takeOverAnswered.emit(bool(yes))

    # --- Python-facing API -------------------------------------------------
    # A setter that changes nothing emits nothing, so an idle push does not
    # raise the revision.

    def set_page(self, name: str) -> None:
        if name != self._page:
            self._page = str(name)
            self.pageChanged.emit()

    def set_covered(self, covered: bool) -> None:
        if bool(covered) != self._covered:
            self._covered = bool(covered)
            self.coveredChanged.emit()

    def set_shell(self, *, client: bool, clients: bool, server_down: bool) -> None:
        shell = {
            "client": bool(client),
            "clients": bool(clients),
            "serverDown": bool(server_down),
        }
        if shell != self._shell:
            self._shell = shell
            self.shellChanged.emit()

    def set_session(self, payload: dict) -> None:
        payload = dict(payload or session_payload())
        if payload != self._session:
            self._session = payload
            self.sessionChanged.emit()

    def set_packing(self, payload: dict) -> None:
        payload = dict(payload or {})
        if payload != self._packing:
            self._packing = payload
            self.packingChanged.emit()

    def set_statistics(self, payload: dict) -> None:
        payload = dict(payload or {})
        if payload != self._statistics:
            self._statistics = payload
            self.statisticsChanged.emit()

    def set_sessions(self, payload: dict) -> None:
        payload = dict(payload or {})
        if payload != self._sessions:
            self._sessions = payload
            self.sessionsChanged.emit()

    def set_work(self, payload: dict) -> None:
        payload = dict(payload or {})
        if payload != self._work:
            self._work = payload
            self.workChanged.emit()

    def set_details(self, payload: dict) -> None:
        payload = dict(payload or {})
        if payload != self._details:
            self._details = payload
            self.detailsChanged.emit()

    def set_confirm(self, payload: dict) -> None:
        payload = dict(payload or {})
        if payload != self._confirm:
            self._confirm = payload
            self.confirmChanged.emit()


def mount_app_page(view: QWebEngineView) -> AppBridge:
    """Load the app document into `view` and return the bridge it talks to.

    The view keeps its focus policy: the page is buttons, and a packer may
    reach them from the keyboard (spec section 9). Packer Mode's view is the
    one that refuses it.
    """
    bridge = AppBridge(view)
    mount_page(view, bridge, PAGE, CHANNEL_NAME, tokens=current_tokens)
    return bridge
