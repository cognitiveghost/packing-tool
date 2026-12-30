"""The right-click menus on the app document's rows.

The page only says which row was clicked. The rows' words and what may be done
come from the payloads the bridge last sent, and every act goes through the
path the row's own button takes, which checks again.

A native QMenu, so it is the same menu as the bar's.

Design: handover/packer-look-2026-12-30.md number 5.
"""

import time

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtWidgets import QLabel, QMenu, QWidgetAction

from shared.components.overflow import round_menu
from shared.i18n import _
from shared.theme import current_tokens, font_css

MENU_WIDTH = 260
# An Enter this soon after a typed character ends a scan, not a choice.
SCAN_GAP_S = 0.3


class RowMenu(QMenu):
    """A menu a barcode scan cannot choose from: a scanner types and presses
    Enter, and an open menu would take that Enter for the highlighted row."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._typed_at = float("-inf")

    def keyPressEvent(self, event):
        key = event.key()
        if event.modifiers() & Qt.ControlModifier:
            # The hint beside a row works while the menu is open.
            typed = QKeySequence(event.keyCombination())
            for action in self.actions():
                if not action.shortcut().isEmpty() and action.shortcut() == typed:
                    action.trigger()
                    self.close()
                    return
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            if time.monotonic() - self._typed_at < SCAN_GAP_S:
                self.close()
                return
        elif event.text().isprintable() and event.text() and key != Qt.Key_Space:
            self._typed_at = time.monotonic()
            return  # not to QMenu, which jumps to rows by letter
        super().keyPressEvent(event)


def copy_text(text: str) -> None:
    QGuiApplication.clipboard().setText(text)


class RowMenus:
    def __init__(self, view, bridge, *, can_open, open_order, reopen_order, show_courier) -> None:
        """`can_open(number)` is false while the order cannot be opened or
        reopened from here (another is open, or the list is not ours)."""
        self._view = view
        self._bridge = bridge
        self._can_open = can_open
        self._open_order = open_order
        self._reopen_order = reopen_order
        self._show_courier = show_courier
        bridge.rowMenuRequested.connect(self._popup)
        bridge.copyRequested.connect(copy_text)

    def _popup(self, kind: str, key: str, x: int, y: int) -> None:
        menu = self.build(kind, key)
        if menu is None:
            return
        zoom = self._view.zoomFactor()
        menu.popup(self._view.mapToGlobal(QPoint(round(x * zoom), round(y * zoom))))

    def build(self, kind: str, key: str) -> QMenu | None:
        """The menu for one row; None when the row is gone."""
        make = {"order": self._order, "work": self._work, "session": self._session}.get(kind)
        return make(key) if make else None

    def _menu(self, heading: str) -> QMenu:
        menu = round_menu(RowMenu(self._view))
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.setMinimumWidth(MENU_WIDTH)
        label = QLabel(menu)
        label.setTextFormat(Qt.PlainText)  # a list's name is data
        label.setText(heading)
        label.setStyleSheet(
            f"{font_css('caption')} font-weight: bold; background: transparent;"
            f" color: {current_tokens().text_secondary}; padding: 4px 10px;"
        )
        action = QWidgetAction(menu)
        action.setDefaultWidget(label)
        action.setEnabled(False)  # the keyboard skips it
        menu.addAction(action)
        return menu

    @staticmethod
    def _item(menu: QMenu, text: str, slot, *, enabled: bool = True, keys: str = ""):
        action = menu.addAction(text.replace("&", "&&"))
        action.setEnabled(enabled)
        action.triggered.connect(lambda _checked=False: slot())
        if keys:
            action.setShortcut(QKeySequence(keys))
            action.setShortcutVisibleInContextMenu(True)
        return action

    def _order(self, number: str) -> QMenu | None:
        order = next(
            (
                order
                for group in self._bridge.packing.get("groups", [])
                for order in group["orders"]
                if order["number"] == number
            ),
            None,
        )
        if order is None:
            return None
        menu = self._menu(order["label"])
        allowed = self._can_open(number)
        if order["status"] == "packed":
            self._item(menu, _("Reopen order"), lambda: self._reopen_order(number), enabled=allowed)
        else:
            self._item(menu, _("Open in packing"), lambda: self._open_order(number), enabled=allowed)
        courier = order["courier"]
        if courier:
            self._item(
                menu, _("Show only {courier}", courier=courier), lambda: self._show_courier(courier)
            )
        menu.addSeparator()
        self._item(menu, _("Copy order number"), lambda: copy_text(number), keys="Ctrl+C")
        return menu

    def _work(self, key: str) -> QMenu | None:
        row = next(
            (
                row
                for group in self._bridge.work.get("groups", [])
                for row in group["rows"]
                if row["key"] == key
            ),
            None,
        )
        if row is None:
            return None
        menu = self._menu(row["list"])
        if row["action"]:
            self._item(
                menu, row["action"], lambda: self._bridge.workAction(key), enabled=row["enabled"]
            )
            menu.addSeparator()
        self._item(menu, _("Copy list name"), lambda: copy_text(row["list"]))
        return menu

    def _session(self, key: str) -> QMenu | None:
        row = next(
            (row for row in self._bridge.sessions.get("rows", []) if row["key"] == key), None
        )
        if row is None:
            return None
        # "View details" is some rows' own action: not twice.
        details = row["canDetails"] and row["action"] != "details"
        if not row["actionLabel"] and not details:
            return None
        menu = self._menu(row["list"])
        if row["actionLabel"]:
            self._item(
                menu, row["actionLabel"], lambda: self._bridge.sessionAction(key),
                enabled=row["enabled"],
            )
        if details:
            self._item(menu, _("View details"), lambda: self._bridge.sessionDetails(key))
        return menu
