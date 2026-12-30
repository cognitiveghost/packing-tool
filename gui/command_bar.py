"""The 48px bar above Packer Assistant's pages.

Left, the path: what you are looking at ("All clients", a client, or a client
and its open list). Middle, one search that filters in place. Right, the
session's actions and "...". The pieces are shared/components/bar.py, the same
ones Fulfilment's bar is made of.

Design: handover/packer-look-2026-12-30.md numbers 3 and 4.

It holds widgets and no application state: MainWindow connects them and says
which page and list it is showing, whether a client is chosen and whether the
server answers. `client_combo` stays a QComboBox, so the rest of the app reads
and sets the client as it always did.
"""

from typing import NamedTuple

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QKeySequence, QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shared.components.bar import (
    BAR_HEIGHT,
    ITEM_HEIGHT,
    PathButton,
    Popup,
    SearchField,
    draw_dot,
    flat_button,
    mark_keyboard_focus,
    paint_path,
    path_font,
    path_width,
    role_font,
)
from shared.components.overflow import OverflowMenu
from shared.i18n import N_, _, _n
from shared.icons import icon
from shared.theme import (
    current_tokens,
    font_css,
    on_theme_changed,
    set_button_role,
)

PAGES = ("packing", "browser")
# A client's short name and its colour, on a combo item beside its id.
ROLE_NAME = Qt.UserRole + 1
ROLE_COLOUR = Qt.UserRole + 2
_CLIENT_WIDTH, _LIST_WIDTH = 220, 250
_SEARCH_MIN = 170
_ROW_HEIGHT = 32
_END_TIP = N_("End the current packing session")
_START_TIP = N_("Start packing · opens Packer Mode")


def bar_css(tokens, selector: str = "CommandBar") -> str:
    """The bar's ground and its bottom border, for this bar and Packer Mode's.

    Type-scoped: a bare rule would repaint every child button.
    """
    return (
        f"{selector} {{ background-color: {tokens.surface_sunken};"
        f" border-bottom: 1px solid {tokens.border_subtle}; }}"
    )


class PickRow(NamedTuple):
    """One line of a path drop-down."""

    key: str
    name: str
    right: str = ""
    colour: str = ""
    ticked: bool = False


class _PickDelegate(QStyledItemDelegate):
    """A tick on the current one, the client's dot, the name, a note at the right."""

    def sizeHint(self, option, index) -> QSize:
        return QSize(100, _ROW_HEIGHT)

    def paint(self, painter, option, index):
        theme = current_tokens()
        row = PickRow(*index.data(Qt.UserRole))
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if option.state & (QStyle.State_Selected | QStyle.State_MouseOver):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(theme.hover))
            painter.drawRoundedRect(rect, 6, 6)
        if row.ticked:
            icon("check", color=theme.text_secondary).paint(
                painter, QRect(rect.left() + 8, rect.center().y() - 7, 16, 16)
            )
        x = rect.left() + 32
        if row.colour:
            draw_dot(painter, row.colour, x, rect.center().y() + 1)
            x += 18
        small = role_font(option.font, "caption")
        right = rect.right() - 10
        width = QFontMetrics(small).horizontalAdvance(row.right) if row.right else 0
        if width:
            painter.setFont(small)
            painter.setPen(QColor(theme.text_secondary))
            painter.drawText(
                QRect(right - width - 2, rect.top(), width + 2, rect.height()),
                Qt.AlignVCenter | Qt.AlignRight,
                row.right,
            )
        room = max(right - width - 12 - x, 0)
        painter.setFont(option.font)
        painter.setPen(QColor(theme.text))
        painter.drawText(
            QRect(x, rect.top(), room, rect.height()),
            Qt.AlignVCenter | Qt.AlignLeft,
            QFontMetrics(option.font).elidedText(row.name, Qt.ElideRight, room),
        )
        painter.restore()


class PickPopup(Popup):
    """The drop-down under a path part: rows to pick one of, filtered if asked."""

    picked = Signal(str)
    WIDTH = 320
    _MAX_ROWS = 12

    def __init__(self, parent=None, *, filter_text: str = "") -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText(filter_text)
        self.filter_edit.setAccessibleName(filter_text)
        self.filter_edit.setVisible(bool(filter_text))
        layout.addWidget(self.filter_edit)
        self.list = QListWidget(self)
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setItemDelegate(_PickDelegate(self.list))
        self.list.itemClicked.connect(self._choose)
        layout.addWidget(self.list)
        self.filter_edit.textChanged.connect(self._filter)
        for widget in (self.filter_edit, self.list):
            widget.installEventFilter(self)

    def extra_css(self, theme) -> str:
        return (
            f"PickPopup QLineEdit {{ background-color: {theme.surface};"
            f" border: 1px solid {theme.border_subtle}; border-radius: 8px; padding: 6px; }}"
            f"PickPopup QLineEdit:focus {{ border: 1px solid {theme.focus_ring}; }}"
        )

    def open_rows(self, anchor: QWidget, rows: list[PickRow]) -> None:
        self.filter_edit.clear()
        self.list.clear()
        for row in rows:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, list(row))
            item.setData(Qt.AccessibleTextRole, f"{row.name} {row.right}".strip())
            self.list.addItem(item)
            if row.ticked:
                self.list.setCurrentItem(item)
        if self.list.currentRow() < 0 and rows:
            self.list.setCurrentRow(0)
        self.list.setFixedHeight(min(max(len(rows), 1), self._MAX_ROWS) * _ROW_HEIGHT + 2)
        self.adjustSize()
        self.open_under(anchor, QSize(self.WIDTH, self.sizeHint().height()))
        (self.filter_edit if not self.filter_edit.isHidden() else self.list).setFocus()

    def rows(self) -> list[PickRow]:
        return [PickRow(*self.list.item(i).data(Qt.UserRole)) for i in range(self.list.count())]

    def _filter(self, text: str) -> None:
        wanted = text.strip().casefold()
        first = None
        for i in range(self.list.count()):
            item = self.list.item(i)
            hidden = bool(wanted) and wanted not in PickRow(*item.data(Qt.UserRole)).name.casefold()
            item.setHidden(hidden)
            if first is None and not hidden:
                first = item
        current = self.list.currentItem()
        if current is None or current.isHidden():
            self.list.setCurrentItem(first)

    def _step(self, delta: int) -> None:
        row = self.list.currentRow() + delta
        while 0 <= row < self.list.count():
            if not self.list.item(row).isHidden():
                self.list.setCurrentRow(row)
                return
            row += delta

    def _choose(self, item) -> None:
        if item is None or item.isHidden():
            return
        key = PickRow(*item.data(Qt.UserRole)).key
        self.close()
        self.picked.emit(key)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._choose(self.list.currentItem())
                return True
            if key == Qt.Key_Escape:
                self.close()
                return True
            if obj is self.filter_edit and key in (Qt.Key_Down, Qt.Key_Up):
                self._step(1 if key == Qt.Key_Down else -1)
                return True
        return super().eventFilter(obj, event)


class _ClientCombo(QComboBox):
    """The client part of the path.

    It opens a list of its own, and nothing else changes it from the bar: a
    wheel notch or an arrow key on a closed QComboBox would switch client.
    """

    def __init__(self, bar) -> None:
        super().__init__(bar)
        self.bar = bar
        self.all_clients = False  # the page covers every client
        self.setAttribute(Qt.WA_Hover)
        self.setFixedHeight(ITEM_HEIGHT)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.currentIndexChanged.connect(lambda _i: self.refit())

    def shown_text(self) -> str:
        if self.all_clients:
            return _("All clients")
        if self.currentIndex() < 0:
            return self.placeholderText()
        return self.currentData(ROLE_NAME) or self.currentText()

    def _colour(self) -> str | None:
        return None if self.all_clients else self.currentData(ROLE_COLOUR)

    def refit(self) -> None:
        width = path_width(self.shown_text(), path_font(self.font()), bool(self._colour()))
        self.setFixedWidth(min(width, _CLIENT_WIDTH))
        self.setToolTip(self.shown_text())
        self.update()

    def focusInEvent(self, event) -> None:
        mark_keyboard_focus(self, event)
        super().focusInEvent(event)

    def paintEvent(self, _event) -> None:
        paint_path(self, text=self.shown_text(), font=path_font(self.font()), dot=self._colour())

    def showPopup(self) -> None:
        self.bar.open_clients()

    def wheelEvent(self, event) -> None:
        event.ignore()  # a client switch is never a scroll gesture

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.showPopup()
        else:
            event.ignore()


class _SearchField(SearchField):
    """Filters in place. Enter does nothing more: a scanner sends it."""

    def __init__(self, parent=None) -> None:
        keys = QKeySequence("Ctrl+K").toString(QKeySequence.NativeText)
        super().__init__(_("Find a list"), keys, parent)
        self.setClearButtonEnabled(True)
        self.setMinimumWidth(_SEARCH_MIN)
        # The hint sits where the clear button comes up.
        self.textChanged.connect(lambda text: self._show_hint(not text))

    def _show_hint(self, shown: bool) -> None:
        self.hint.setVisible(shown)
        self._place_hint()

    def _place_hint(self) -> None:
        super()._place_hint()
        if self.hint.isHidden():
            self.setTextMargins(0, 0, 0, 0)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.clear()
            self.clearFocus()
            return
        super().keyPressEvent(event)


class CommandBar(QWidget):
    sidebarToggled = Signal()
    clientPicked = Signal(str)  # a client's id; "" for All clients
    listPicked = Signal(str)  # a work row's key

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        # A plain QWidget subclass ignores a background rule without this.
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(BAR_HEIGHT)

        self._page = "packing"
        self._list_name = ""
        self._session_id = ""
        self._client_chosen = False
        self._reachable = True
        self._complete = False
        self._sidebar_expanded = True
        self._filter_client = ""  # To pack shows this client's lists only
        self._lists: dict[str, list[dict]] = {}  # work rows by client id
        self._lists_known = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(4)

        self.sidebar_button = flat_button("panel-left-close", _("Collapse sidebar"), self)
        self.sidebar_button.clicked.connect(self.sidebarToggled.emit)
        layout.addWidget(self.sidebar_button)

        self.client_combo = _ClientCombo(self)
        self.client_combo.setPlaceholderText(_("Choose a client"))
        layout.addWidget(self.client_combo)

        self.path_separator = QLabel("/", self)
        layout.addWidget(self.path_separator)
        self.list_button = PathButton(self, max_width=_LIST_WIDTH)
        self.list_button.clicked.connect(self.open_lists)
        layout.addWidget(self.list_button)

        layout.addSpacing(8)
        self.filter_input = _SearchField(self)
        # 100 against the spacer's 1: the field takes the room up to its
        # maximum before the spacer gets any.
        layout.addWidget(self.filter_input, 100)
        layout.addStretch(1)

        self.end_session_button = QPushButton(_("End session"), self)
        self.start_packing_button = QPushButton(_("Start packing"), self)
        self.start_packing_button.setToolTip(_(_START_TIP))
        for button, role in (
            (self.end_session_button, "ghost"),
            (self.start_packing_button, "primary"),
        ):
            set_button_role(button, role)
            button.setFixedHeight(ITEM_HEIGHT)
            layout.addWidget(button)

        self.overflow = OverflowMenu(self)
        self.overflow_button = flat_button("ellipsis", _("More"), self)
        self.overflow_button.setPopupMode(QToolButton.InstantPopup)
        self.overflow_button.setMenu(self.overflow)
        layout.addWidget(self.overflow_button)

        self.client_popup = PickPopup(self, filter_text=_("Find a client"))
        self.client_popup.picked.connect(self.clientPicked.emit)
        self.list_popup = PickPopup(self)
        self.list_popup.picked.connect(self.listPicked.emit)

        on_theme_changed(self, self._apply_theme)
        self._refresh()

    # --- the drop-downs -----------------------------------------------------

    def _on_to_pack(self) -> bool:
        return self._page == "packing" and not self._list_name

    def _list_count(self, client_id: str) -> str:
        if not self._lists_known:
            return ""
        count = len(self._lists.get(client_id, ()))
        return _n("{n} list", "{n} lists", count) if count else _("none")

    def client_rows(self) -> list[PickRow]:
        combo = self.client_combo
        rows = []
        if self._on_to_pack():
            total = sum(len(lists) for lists in self._lists.values())
            rows.append(PickRow(
                "", _("All clients"),
                _n("{n} list", "{n} lists", total) if self._lists_known else "",
                ticked=not self._filter_client,
            ))
        current = self._filter_client if self._on_to_pack() else combo.currentData()
        for index in range(combo.count()):
            client_id = combo.itemData(index)
            if not client_id:
                continue
            rows.append(PickRow(
                client_id,
                combo.itemData(index, ROLE_NAME) or combo.itemText(index),
                self._list_count(client_id),
                combo.itemData(index, ROLE_COLOUR) or "",
                client_id == current,
            ))
        return rows

    def list_rows(self) -> list[PickRow]:
        """The open client's lists, the open one first and ticked."""
        client_id = self.client_combo.currentData() or ""
        rows = [PickRow("", self._list_name, ticked=True)]
        for row in self._lists.get(client_id, ()):
            # The read behind these is from before the open list was started.
            if row["key"] == f"{client_id}|{self._session_id}|{self._list_name}":
                continue
            rows.append(PickRow(row["key"], row["list"], row["count"]))
        return rows

    def open_clients(self) -> None:
        if self.client_combo.isEnabled():
            self.client_popup.open_rows(self.client_combo, self.client_rows())

    def open_lists(self) -> None:
        self.list_popup.open_rows(self.list_button, self.list_rows())

    def set_lists(self, lists: dict[str, list[dict]] | None) -> None:
        """Work rows by client id, for the counts and the list drop-down; None
        while they are still being read."""
        self._lists_known = lists is not None
        self._lists = dict(lists or {})

    # --- what MainWindow says ------------------------------------------------

    def _apply_theme(self, tokens) -> None:
        self.setStyleSheet(
            bar_css(tokens)
            + f" QLabel {{ background: transparent; color: {tokens.text_disabled}; }}"
            f" QPushButton {{ {font_css('body', bold=True)} padding-top: 0;"
            " padding-bottom: 0; }"
        )
        self._paint_sidebar_button()

    def _paint_sidebar_button(self) -> None:
        expanded = self._sidebar_expanded
        self.sidebar_button.setIcon(
            icon("panel-left-close" if expanded else "panel-left-open")
        )
        self.sidebar_button.setToolTip(
            _("Collapse sidebar") if expanded else _("Expand sidebar")
        )

    def set_complete(self, complete: bool) -> None:
        """Every order is packed: ending the session is the next step, and the
        only filled button."""
        if complete == self._complete:
            return
        self._complete = complete
        set_button_role(self.end_session_button, "primary" if complete else "ghost")
        set_button_role(self.start_packing_button, "secondary" if complete else "primary")
        self.start_packing_button.setToolTip(
            _("Every order is packed. Open packing to reopen one.") if complete else _(_START_TIP)
        )

    def set_page(self, name: str) -> None:
        if name not in PAGES:
            raise KeyError(f"Unknown page {name!r}; expected one of {PAGES}")
        self._page = name
        self._refresh()

    def set_session(self, session_id: str | None, list_name: str = "") -> None:
        """The open list, or None. The list's name is the path; its session's
        id is in the tooltip."""
        was_open = bool(self._list_name)
        self._session_id = session_id or ""
        self._list_name = (list_name or session_id) if session_id else ""
        if was_open != bool(self._list_name):
            # "Find a list" text is not an order filter, nor the other way.
            self.filter_input.clear()
        self._refresh()

    def set_filter_client(self, client_id: str) -> None:
        self._filter_client = client_id or ""
        self._refresh()

    def set_client_chosen(self, chosen: bool) -> None:
        self._client_chosen = chosen
        self._refresh()

    def set_server_reachable(self, reachable: bool) -> None:
        self._reachable = reachable
        self._refresh()

    def set_sidebar_expanded(self, expanded: bool) -> None:
        self._sidebar_expanded = expanded
        self._paint_sidebar_button()

    def focus_search(self) -> None:
        if not self.filter_input.isHidden() and self.filter_input.isEnabled():
            self.filter_input.setFocus(Qt.ShortcutFocusReason)
            self.filter_input.selectAll()

    def _refresh(self) -> None:
        packing = self._page == "packing"
        is_open = bool(self._list_name)

        self.client_combo.all_clients = self._on_to_pack() and not self._filter_client
        self.client_combo.refit()

        self.path_separator.setHidden(not is_open)
        self.list_button.setHidden(not is_open)
        self.list_button.setText(self._list_name)
        self.list_button.setToolTip(
            _("{list_name} · session {session}", list_name=self._list_name, session=self._session_id)
        )

        placeholder = _("Filter orders") if is_open else _("Find a list")
        self.filter_input.setPlaceholderText(placeholder)
        self.filter_input.setAccessibleName(placeholder)
        self.filter_input.setHidden(not packing)

        for button in (self.start_packing_button, self.end_session_button):
            button.setHidden(not (packing and is_open))
        self.end_session_button.setEnabled(is_open and self._reachable)
        self.end_session_button.setToolTip(
            f"{_(_END_TIP)}  Ctrl+E" if self._reachable
            else _("End session · server unreachable")
        )
