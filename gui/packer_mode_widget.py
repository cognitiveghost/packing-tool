import logging
import os
import time
from typing import Any

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics, QKeySequence, QPainter, QShortcut
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from gui.command_bar import bar_css
from gui.packer_bridge import (
    banner_payload,
    flash_role,
    force_question,
    item_rows,
    order_label,
    queue_payload,
    summary_lines,
    unknown_rows,
    waiting_payload,
)
from gui.theme import current_tokens
from packing_tool.packer_logic import normalize_sku
from packing_tool.skip_reasons import MAX_TEXT, OTHER, clean_reason, reason_options
from packing_tool.view_prefs import DEFAULT_VIEW, VIEWS
from shared.components.bar import BAR_HEIGHT, ITEM_HEIGHT
from shared.i18n import N_, _
from shared.icons import icon
from shared.theme import font_css, on_theme_changed, set_button_role

logger = logging.getLogger(__name__)

SCANNER_WIDTH = 280
SIM_INPUT_WIDTH = 160
# After a press of a hand confirm, the next one waits: a double click or a
# second press on a line that moved under the pointer must not pack a unit.
HAND_LOCK_MS = 1000
# The close-up view, beside view_prefs.VIEWS: saved on the PC, not per worker.
CLOSE_VIEW = "near"
# The close-up view's "Last scans": what fits under the order's facts.
SCAN_LOG_LENGTH = 8
# What the bar's View button says; the menu under it is the page's own.
VIEW_LABELS = {
    CLOSE_VIEW: N_("Close-up"),
    "table": N_("Table"),
    "bench": N_("Bench to box"),
    "tiles": N_("Tiles"),
    "count": N_("Big count"),
}


class _PathLabel(QLabel):
    """A part of the packing bar's path: plain text, elided when it must be."""

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        metrics = QFontMetrics(self.font())
        painter.drawText(
            self.rect(), int(Qt.AlignVCenter | Qt.AlignLeft),
            metrics.elidedText(self.text(), Qt.ElideRight, self.width()),
        )

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(0)
        return hint


class _ScannerField(QLineEdit):
    """The scanner's field, with its ready dot inside at the right end."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.dot = QLabel(self)
        self.dot.setObjectName("packerScannerDot")
        self.dot.setFixedSize(10, 10)
        self.dot.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setTextMargins(0, 0, 20, 0)
        self.glass = self.addAction(icon("scan-barcode"), QLineEdit.LeadingPosition)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.dot.move(self.width() - 20, (self.height() - 10) // 2)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange:
            self.setPlaceholderText(
                _("Order number or SKU") if self.isEnabled() else _("Scanner disabled")
            )
            self.dot.setToolTip(_("Ready to scan") if self.isEnabled() else _("Scanner disabled"))


class OtherReasonDialog(QInputDialog):
    """The free text for an "Other" skip reason. Only the OK button accepts it.

    The real scanner is a keyboard wedge: a stray scan here types a barcode and
    presses Enter, which would accept a plain QInputDialog and skip the order
    with the barcode as its reason (ADR 0004).
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(_("Other reason"))
        self.setLabelText(_("What happened?"))
        self.setInputMode(QInputDialog.InputMode.TextInput)  # builds the line edit
        self.findChild(QLineEdit).setMaxLength(MAX_TEXT)
        # Qt's own button texts stay English: no Qt translator is installed.
        self.setCancelButtonText(_("Cancel"))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            return
        super().keyPressEvent(event)


def ask_other_reason(parent) -> tuple[str, bool]:
    dialog = OtherReasonDialog(parent)
    ok = dialog.exec() == QInputDialog.DialogCode.Accepted
    return dialog.textValue(), ok


class PackerModeWidget(QWidget):
    """
    The user interface for the main "Packer Mode" screen.

    This widget displays the items for the currently active order, provides
    visual feedback on scanning actions, and captures input from a barcode
    scanner. It is designed to be a dedicated, focused view for the packing
    process.

    Attributes:
        barcode_scanned (Signal): Emitted when a barcode is scanned.
        exit_packing_mode (Signal): Emitted when the user clicks the exit button.
        skip_order_requested (Signal[str, str]): Emitted with (code, text) once a skip
            reason is picked and confirmed. Nothing is emitted for a click alone.
        cancel_item_requested (Signal[int]): Emitted with row index on -1 button press.
        force_confirm_requested (Signal[int]): Emitted with row index on Force Confirm.
        map_sku_requested (Signal[str]): Emitted with original SKU on Map SKU press.
        extra_confirmed (Signal[str]): Emitted with normalized_sku on Keep extra.
        extra_removed (Signal[str]): Emitted with normalized_sku on Remove extra.
        end_session_requested (Signal): Emitted when the session-complete panel's
            End session button is pressed.
        map_barcode_requested (Signal[str]): Emitted with the raw barcode of an
            unmatched scan the packer chose to map.
        document_view (QWebEngineView): The order document (bridge: PackerBridge).
        packer_bar (QWidget): The 48px bar above the document.
        scanner_input (QLineEdit): Visible line edit that captures barcode scanner input.
    """

    barcode_scanned = Signal(str)
    exit_packing_mode = Signal()
    skip_order_requested = Signal(str, str)  # (reason code, text)
    cancel_item_requested = Signal(int)  # row index
    force_confirm_requested = Signal(int)  # row index
    map_sku_requested = Signal(str)  # original SKU string
    extra_confirmed = Signal(str)  # normalized_sku
    extra_removed = Signal(str)  # normalized_sku
    end_session_requested = Signal()  # P8's primary action
    reopen_requested = Signal()  # beside "already packed"
    map_barcode_requested = Signal(str)  # raw barcode from an unmatched scan
    map_elsewhere_requested = Signal(str)  # barcode: "Another SKU…" in its dialog
    barcode_mapping_picked = Signal(str, str, str)  # barcode, SKU, SKU to replace
    manual_confirm_requested = Signal(str, int)  # (SKU, row) confirmed by hand, not scanned
    view_changed = Signal(str)  # the packer picked a distance view
    close_view_changed = Signal(bool)  # the packer picked, or left, Close-up
    open_order_requested = Signal(str)  # Open on the waiting screen
    reopen_order_requested = Signal(str)  # Reopen on the waiting screen

    def __init__(self, parent: QWidget = None, sim_mode: bool = False):
        """
        Initializes the PackerModeWidget and its UI components.

        Args:
            parent (QWidget, optional): The parent widget. Defaults to None.
            sim_mode (bool): When True, show a visible scan simulator panel for
                development/testing without a physical barcode scanner. Defaults to False.
        """
        super().__init__(parent)
        self._sim_mode = sim_mode

        self._feedback_text = _("Scan an order barcode")
        self._feedback_role = "info"
        self._feedback_action = ""
        self._raw_scan = ""
        self._feedback_code = ""  # shown in place of the raw scan, when set
        self._feedback_item = False
        self._view = DEFAULT_VIEW  # the worker's distance view
        self._near = False  # Close-up, over it
        self._worker = ""
        self._menu_open = False
        self._queue_source = None
        self._scans: list[dict] = []
        self._opened_at = 0.0
        self._selected = -1
        # What the logic counts towards closing the order: row -> required. A
        # line without a SKU or with no quantity is drawn but is not in it.
        self._tracked: dict[int, int] = {}
        # The row whose next hand confirm closes the order, once pressed; -1.
        self._armed = -1
        self._hand_lock = QTimer(self)
        self._hand_lock.setSingleShot(True)
        self._hand_lock.setInterval(HAND_LOCK_MS)
        self._hand_lock.timeout.connect(lambda: self._push_rows())
        # Runs after Open on the waiting screen: the order's own buttons appear
        # where Open was, so the second click of a double click is dropped.
        self._open_lock = QTimer(self)
        self._open_lock.setSingleShot(True)
        self._open_lock.setInterval(HAND_LOCK_MS)
        # What F2 takes back, newest last: a row for a packed unit, a SKU for an extra.
        self._packed_units: list[int | str] = []
        self._extra_counts: dict[str, int] = {}
        self._items = []
        self._rows = []
        self._unknown = []
        self._sku_map = {}
        self._orders_done = 0
        self._orders_total = 0
        self._item_counts = None
        self._waiting_source = None
        self._history = []
        self._unsaved = False
        # Why the scanner is off, when it is: see _sync_scanner().
        self._order_open = False
        self._session_over = False
        self._taken_over = False
        self._paused = False
        self._held = False  # a finished order is still on screen
        self._question: dict = {}
        # The Skip order reason dialog, open while non-empty (see _on_skip_clicked).
        self._skip: dict = {}
        # The Map barcode dialog, open while non-empty (see ask_barcode).
        self._mapping: dict = {}
        self._order_number = ""
        # The reset that follows a finished order. Here, not in MainWindow:
        # showing an order and clearing the screen are what it races with.
        self._clear_timer = QTimer(self)
        self._clear_timer.setSingleShot(True)
        self._clear_timer.timeout.connect(self.clear_screen)

        from gui.packer_bridge import mount_packer_page

        self.document_view = QWebEngineView(self)
        self.bridge = mount_packer_page(self.document_view)
        self._push_feedback()
        self.bridge.confirmRequested.connect(self._on_manual_confirm)
        self.bridge.undoRequested.connect(self._on_cancel_item)
        self.bridge.forceRequested.connect(self._on_force_confirm)
        self.bridge.mapRequested.connect(self._on_map_sku_requested)
        self.bridge.keepExtraRequested.connect(self._on_extra_confirmed)
        self.bridge.removeExtraRequested.connect(self._on_extra_removed)
        self.bridge.mapBarcodeRequested.connect(self._on_map_barcode)
        self.bridge.barcodeSaveRequested.connect(self._on_barcode_save)
        self.bridge.barcodeElsewhereRequested.connect(self._on_barcode_elsewhere)
        self.bridge.barcodeCancelled.connect(self._on_barcode_cancelled)
        self.bridge.endSessionRequested.connect(self.end_session_requested.emit)
        self.bridge.reopenRequested.connect(self.reopen_requested.emit)
        self.bridge.openOrderRequested.connect(self._on_open_order)
        self.bridge.reopenOrderRequested.connect(self._on_reopen_packed)
        self.bridge.exitPackingRequested.connect(self.exit_packing_mode.emit)
        self.bridge.questionAnswered.connect(self._on_question_answered)
        self.bridge.skipAnswered.connect(self._on_skip_answered)
        self.bridge.skipCancelled.connect(self._on_skip_cancelled)
        self.bridge.viewRequested.connect(self._on_view_requested)
        self.bridge.selectRequested.connect(self._on_select_row)
        self.bridge.undoLastRequested.connect(self._on_undo_last)
        self.bridge.confirmSelectedRequested.connect(self._on_confirm_selected)
        self.bridge.skipRequested.connect(self._on_skip_clicked)
        self.bridge.menuToggled.connect(self._on_menu_toggled)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ─── THE BAR (design numbers 3 and 4): the path, the scanner field in
        # the middle, then the orders count, View and Exit ────────────────────
        self.packer_bar = QWidget()
        self.packer_bar.setObjectName("PackerBar")
        # A plain QWidget subclass ignores a background rule without this.
        self.packer_bar.setAttribute(Qt.WA_StyledBackground, True)
        self.packer_bar.setFixedHeight(BAR_HEIGHT)
        bar = QHBoxLayout(self.packer_bar)
        bar.setContentsMargins(12, 0, 12, 0)
        bar.setSpacing(8)

        # Two sides of equal width keep the field in the middle of the window.
        sides = []
        for _side in range(2):
            side = QWidget(self.packer_bar)
            side.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            row = QHBoxLayout(side)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            sides.append((side, row))
        (left, path), (right, actions) = sides
        bar.addWidget(left, 1)

        self.client_label = _PathLabel(left)
        self.client_label.setObjectName("packerClient")
        self.path_separator = QLabel("/", left)
        self.list_label = _PathLabel(left)
        self.list_label.setObjectName("packerList")
        for label in (self.client_label, self.path_separator, self.list_label):
            path.addWidget(label)
        if self._sim_mode or os.environ.get("PACKER_DEV_SIM"):
            path.addWidget(self._build_sim_group())
        path.addStretch(1)
        self.set_path("", "")

        # The one widget on this screen that takes keys.
        self.scanner_input = _ScannerField()
        self.scanner_input.setObjectName("packerScanner")
        self.scanner_input.setFixedSize(SCANNER_WIDTH, ITEM_HEIGHT)
        self.scanner_input.setPlaceholderText(_("Order number or SKU"))
        self.scanner_input.returnPressed.connect(self._on_scan)
        bar.addWidget(self.scanner_input)

        bar.addWidget(right, 1)
        actions.addStretch(1)
        self.orders_label = QLabel(right)
        self.orders_label.setObjectName("packerOrders")
        actions.addWidget(self.orders_label)
        actions.addSpacing(8)

        # It asks the page to open its own menu: the scanner keeps the keyboard.
        self.view_button = QPushButton(right)
        self.view_button.setLayoutDirection(Qt.RightToLeft)  # the chevron after
        self.view_button.clicked.connect(lambda: self.bridge.toggleViewMenu.emit())
        self.exit_button = QPushButton(_("Exit packing"), right)
        self.exit_button.clicked.connect(self.exit_packing_mode.emit)
        for button in (self.view_button, self.exit_button):
            button.setFocusPolicy(Qt.NoFocus)
            button.setFixedHeight(ITEM_HEIGHT)
            set_button_role(button, "ghost")
            actions.addWidget(button)
        self.view_button.setText(_(VIEW_LABELS[DEFAULT_VIEW]))

        # The web view never has focus (ADR 0001), so Esc must reach us here.
        self._skip_escape = QShortcut(
            QKeySequence(Qt.Key.Key_Escape), self, context=Qt.ShortcutContext.WindowShortcut
        )
        self._skip_escape.setAutoRepeat(False)
        self._skip_escape.activated.connect(self._on_escape)
        self._skip_escape.setEnabled(False)

        # The key bar's keys. A scanner types characters, never F keys.
        for key, slot in (
            (Qt.Key.Key_F2, self._on_undo_last),
            (Qt.Key.Key_F4, self._on_confirm_selected),
        ):
            shortcut = QShortcut(
                QKeySequence(key), self, context=Qt.ShortcutContext.WindowShortcut
            )
            shortcut.setAutoRepeat(False)  # a held key must not pack or empty a line
            shortcut.activated.connect(slot)

        root.addWidget(self.packer_bar)
        root.addWidget(self.document_view, 1)

        on_theme_changed(self, self._restyle)
        self._sync_scanner()

    def _build_sim_group(self) -> QWidget:
        """The dev scan simulator, inline in the bar (artboard P3-1920).

        A plain QWidget, not a QGroupBox: the artboard's `.sim-group` is one
        44px row with the "DEV" label beside the input, not a fieldset with a
        title above it -- a QGroupBox title reserves space above its layout
        that a 44px-tall box inside a 60px bar does not have, which squeezed
        the input and button down to an unreadable few px.

        Opt-in only: the ScanSimulatorMode config setting (wired through
        main.py) or PACKER_DEV_SIM=1 for a one-off.
        """
        group = QWidget()
        group.setObjectName("SimGroup")
        group.setAttribute(Qt.WA_StyledBackground, True)
        group.setFixedHeight(ITEM_HEIGHT)
        layout = QHBoxLayout(group)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.setSpacing(4)
        label = QLabel(_("DEV"))
        label.setObjectName("SimGroupLabel")
        self.sim_input = QLineEdit()
        self.sim_input.setFixedWidth(SIM_INPUT_WIDTH)
        self.sim_input.setPlaceholderText(_("Order number or SKU"))
        self.sim_input.returnPressed.connect(self._on_sim_scan)
        button = QPushButton(_("Simulate scan"))
        button.setFocusPolicy(Qt.NoFocus)
        button.clicked.connect(self._on_sim_scan)
        layout.addWidget(label)
        layout.addWidget(self.sim_input)
        layout.addWidget(button)
        return group

    def _restyle(self, _tokens=None) -> None:
        """The bar's sheet, for the current theme and the scanner's state.

        gui.theme's tokens, not the argument on_theme_changed passes: only
        those carry the bundled font family.
        """
        tokens = current_tokens()
        off = not self.scanner_input.isEnabled()
        dot = tokens.text_disabled if off else tokens.status_success_dot
        self.scanner_input.glass.setIcon(icon("scan-barcode", color=tokens.text_secondary))
        self.view_button.setIcon(icon("chevron-down"))
        self.setStyleSheet(
            bar_css(tokens, "QWidget#PackerBar")
            + f" QWidget#PackerBar QWidget {{ background-color: transparent; }}"
            f" QWidget#PackerBar QPushButton {{ {font_css('body', bold=True)}"
            " padding-top: 0; padding-bottom: 0; }"
            f" QLabel#packerClient {{ {font_css('body', bold=True)} color: {tokens.text}; }}"
            f" QLabel#packerList {{ {font_css('body')} color: {tokens.text}; }}"
            f" QLabel#packerOrders {{ {font_css('body')} color: {tokens.text_secondary}; }}"
            f" QWidget#PackerBar QLineEdit#packerScanner {{ {font_css('body')}"
            f" font-family: {tokens.font_family_mono}; background-color: {tokens.surface};"
            f" border: 2px solid {tokens.border_subtle}; border-radius: 8px;"
            " min-height: 0; padding: 0 4px; }"
            f" QWidget#PackerBar QLineEdit#packerScanner:enabled"
            f" {{ border: 2px solid {tokens.selection_border}; }}"
            f" QWidget#PackerBar QLabel#packerScannerDot {{ background-color: {dot};"
            " border-radius: 5px; }"
            f" QWidget#SimGroup {{ border: 1px dashed {tokens.status_warning};"
            f" border-radius: {tokens.radius}px; }}"
            f" QLabel#SimGroupLabel {{ color: {tokens.status_warning};"
            f" {font_css('caption', bold=True)} }}"
        )

    def _sync_scanner(self) -> None:
        """The one place that decides whether the scanner is on.

        Off when the session is over, another PC took the list, a question is
        open, or the widget is paused (a finished order held on screen, or the
        window about to leave Packer Mode), or a skip reason or a barcode's
        product is being asked.
        """
        off = (
            self._session_over
            or self._taken_over
            or bool(self._question)
            or bool(self._skip)
            or bool(self._mapping)
            or self._paused
        )
        self.scanner_input.setEnabled(not off)
        # The page's dialogs cover the view menu; the button follows them.
        self.view_button.setEnabled(not (
            self._session_over or self._taken_over or self._question
            or self._skip or self._mapping
        ))
        self._sync_escape()
        self._push_rows()  # the lines' buttons follow the scanner too
        self._restyle()
        if not off:
            self.set_focus_to_scanner()

    def _sync_escape(self) -> None:
        """Esc opens the reason dialog, closes it again, and closes a menu or
        the Map barcode dialog."""
        open_order = self._order_open and not self._held
        self._skip_escape.setEnabled(
            bool(self._skip)
            or bool(self._mapping)
            or self._menu_open
            or (open_order and self.scanner_input.isEnabled())
        )

    def _on_menu_toggled(self, is_open: bool) -> None:
        self._menu_open = is_open
        self._sync_escape()
        self.set_focus_to_scanner()

    def _close_menus(self) -> None:
        """The screen is about to change under an open menu."""
        if self._menu_open:
            # Set here too: a reloaded page has no menu to report closed.
            self._menu_open = False
            self.bridge.closeMenus.emit()
            self._sync_escape()

    @property
    def taken_over(self) -> bool:
        """Another PC holds this list's lock (see show_takeover)."""
        return self._taken_over

    def pause_scanner(self) -> None:
        self._close_menus()
        self._paused = True
        self._sync_scanner()

    def resume_scanner(self) -> None:
        self._paused = False
        self._sync_scanner()

    def showEvent(self, event):
        """Re-assert the scanner's claim on the keyboard every time we appear."""
        super().showEvent(event)
        from gui.packer_bridge import deny_focus

        deny_focus(self.document_view)
        self.set_focus_to_scanner()

    # ─── Scanner input handlers ───────────────────────────────────────────────

    def _on_scan(self):
        """
        Private slot to handle the returnPressed signal from the scanner input.
        It emits the public barcode_scanned signal with the input text.
        """
        text = self.scanner_input.text()
        self.scanner_input.clear()
        self.barcode_scanned.emit(text)

    def _on_sim_scan(self):
        """
        Private slot for the scan simulator panel (dev mode only).

        Reads text from the visible simulator input field and emits
        the same ``barcode_scanned`` signal as a physical scanner would,
        so all normal packing logic handles it unchanged.
        """
        text = self.sim_input.text().strip()
        if text and self.scanner_input.isEnabled():
            self.sim_input.clear()
            self.barcode_scanned.emit(text)

    # ─── Action button slots ──────────────────────────────────────────────────

    def _on_manual_confirm(self, row: int):
        """Confirm one item by hand. Packs like a scan, but is recorded as manual (AUDIT-02-9).

        The unit that would close the order takes a second press: a closed
        order cannot be undone, only reopened and packed again from zero.
        """
        if (
            self._keys_live()
            and not self._hand_lock.isActive()
            and self.row_at(row).get("confirm")
        ):
            self._hand_lock.start()
            left = sum(
                max(required - self._rows[index]["packed"], 0)
                for index, required in self._tracked.items()
            )
            # With an extra item waiting, the order stays open for review.
            if left == 1 and not self._extra_counts and self._armed != row:
                self._armed = row
                self._push_rows()
            else:
                self._armed = -1
                self.manual_confirm_requested.emit(self._rows[row]["sku"], row)
                self._push_rows()
        self.set_focus_to_scanner()

    def _on_cancel_item(self, row: int):
        """Undo the last scan for one item.

        No confirmation: undoing a scan is undone by scanning again, and a
        confirm is for acts Undo cannot reach (shared.components.ConfirmDialog).
        """
        self.cancel_item_requested.emit(row)
        self.set_focus_to_scanner()

    def _on_force_confirm(self, row: int):
        """Open the Force confirm question for one item (frame 6f).

        The page draws it. The scanner is off until it is answered, so a scan
        cannot answer it by accident.
        """
        if not 0 <= row < len(self._rows) or not self._rows[row]["force"]:
            return
        self._question = force_question(self._rows[row])
        self.bridge.set_question(self._question)
        self._sync_scanner()

    def _on_question_answered(self, confirmed: bool):
        """Cancel or Force confirm. Forcing is not undoable."""
        question, self._question = self._question, {}
        self.bridge.set_question({})
        self._sync_scanner()
        if confirmed and question:
            self.force_confirm_requested.emit(question["row"])

    def _on_escape(self):
        if self._menu_open:
            self._close_menus()
        elif self._mapping:
            self._on_barcode_cancelled()
        elif self._skip:
            self._on_skip_cancelled()
        else:
            self._on_skip_clicked()

    # ─── Views, selection and the key bar ─────────────────────────────────────

    def set_view(self, view: str, worker: str):
        """This worker's distance view. It shows unless the PC is in Close-up."""
        self._view = view if view in VIEWS else DEFAULT_VIEW
        self._worker = worker
        self._push_view()

    def set_close_view(self, near: bool):
        """Draw orders close up: this PC's own choice, over any worker's."""
        self._near = bool(near)
        self._push_view()

    def set_path(self, client: str, list_name: str) -> None:
        """What the bar says is being packed."""
        for label, text in ((self.client_label, client), (self.list_label, list_name)):
            label.setText(text)
            label.setToolTip(text)
        self.path_separator.setVisible(bool(list_name))
        self.client_label.setMaximumWidth(220)

    def _push_view(self):
        name = CLOSE_VIEW if self._near else self._view
        self.view_button.setText(_(VIEW_LABELS[name]))
        self.bridge.set_view(name, self._worker)
        self._push_queue()

    def _on_view_requested(self, view: str):
        if view == CLOSE_VIEW:
            if not self._near:
                self.set_close_view(True)
                self.close_view_changed.emit(True)
        elif view in VIEWS and (self._near or view != self._view):
            if self._near:
                self._near = False
                self.close_view_changed.emit(False)
            self.set_view(view, self._worker)
            self.view_changed.emit(view)
        self.set_focus_to_scanner()

    # ─── The close-up view's side columns ─────────────────────────────────────

    def set_queue_source(self, source):
        """Where the order list comes from: a () -> PackerLogic.queue_overview()."""
        self._queue_source = source
        self._push_queue()

    def refresh_queue(self):
        """The list changed under us."""
        self._push_queue()

    def _push_queue(self):
        """Only Close-up lists the orders: the other views never read them."""
        if not self._near or self._queue_source is None:
            self.bridge.set_queue({})
            return
        current = self._order_number if self._order_open else ""
        self.bridge.set_queue(queue_payload(self._queue_source(), current))

    def _push_order_info(self):
        if not self._order_open or self._session_over:
            self.bridge.set_order_info({})
            return
        self.bridge.set_order_info(
            {"seconds": int(time.monotonic() - self._opened_at), "scans": list(self._scans)}
        )

    def log_scan(self, code: str, result: str, ok: bool = False):
        """One line of the open order's "Last scans". Kept in memory only."""
        if not self._order_open:
            return
        self._scans.insert(
            0, {"time": time.strftime("%H:%M:%S"), "code": str(code), "result": result, "ok": ok}
        )
        del self._scans[SCAN_LOG_LENGTH:]
        self._push_order_info()

    def _on_select_row(self, row: int):
        """A click on a line: its actions appear in the key bar."""
        self._selected = row if 0 <= row < len(self._rows) else -1
        if self._selected != self._armed:
            self._armed = -1
        self._push_rows()
        self.set_focus_to_scanner()

    def _keys_live(self) -> bool:
        return self._order_open and not self._held and self.scanner_input.isEnabled()

    def _on_undo_last(self):
        """F2: take the last unit back out, whichever line it went to. When the
        last scan was an extra, that is the one to take back."""
        if not (self._keys_live() and self._packed_units):
            return
        last = self._packed_units[-1]
        if isinstance(last, str):
            self._on_extra_removed(last)
        else:
            self._on_cancel_item(last)

    def _on_confirm_selected(self):
        """F4: one unit of the selected line, by hand."""
        if (
            self._keys_live()
            and 0 <= self._selected < len(self._rows)
            and self._rows[self._selected]["confirm"]
        ):
            self._on_manual_confirm(self._selected)

    def _forget_units(self, entry: int | str, count: int):
        """Drop `count` of one entry from the undo history, newest first."""
        for _unit in range(count):
            if entry not in self._packed_units:
                return
            del self._packed_units[len(self._packed_units) - 1 - self._packed_units[::-1].index(entry)]

    def _push_footer(self):
        live = self._keys_live()
        row = self.row_at(self._selected)
        self.bridge.set_footer(
            {
                "undo": live and bool(self._packed_units),
                "confirm": live and bool(row.get("confirm")) and not self._hand_lock.isActive(),
                "skip": live,
            }
        )

    def _drop_dialogs(self):
        """Close the skip reason and Map barcode dialogs, doing nothing."""
        self._skip = {}
        self.bridge.set_skip({})
        self._mapping = {}
        self.bridge.set_mapping({})

    # ─── The Map barcode dialog ───────────────────────────────────────────────

    def ask_barcode(self, barcode: str, client: str) -> bool:
        """Ask which unpacked line of this order an unmatched barcode is.

        The order stays on screen behind it and the scanner is off until it is
        answered. False, with nothing opened, when no line is left to pick.
        """
        if not self._order_open or self._held or self._taken_over:
            return False
        lines: dict[str, dict] = {}
        for row in self._rows:
            if row["packed"] >= row["required"]:
                continue
            line = lines.setdefault(
                normalize_sku(row["sku"]),
                {"sku": row["sku"], "product": row["product"], "packed": 0, "required": 0},
            )
            line["packed"] += row["packed"]
            line["required"] += row["required"]
        if not lines:
            return False
        self._close_menus()
        self._mapping = {
            "barcode": barcode,
            "order": order_label(self._order_number),
            "client": client,
            "lines": list(lines.values()),
            "problem": "",
            "replacing": "",
        }
        self.bridge.set_mapping(self._mapping)
        self._sync_scanner()
        return True

    def show_barcode_problem(self, text: str, *, replacing: str = ""):
        """The save was refused or failed: say why in the dialog, which stays.

        `replacing` is the SKU the barcode already maps to: it turns the save
        button into Replace, and pressing that means this SKU may be dropped.
        """
        if not self._mapping:
            return
        self._mapping = {**self._mapping, "problem": text, "replacing": replacing}
        self.bridge.set_mapping(self._mapping)

    def close_barcode_dialog(self):
        """Take the Map barcode dialog down and give the scanner back."""
        if not self._mapping:
            return
        self._drop_dialogs()
        self._sync_scanner()

    def _on_barcode_save(self, sku: str, replacing: str):
        # `replacing` comes from the button that was pressed, not from here:
        # a second press made before the page showed the clash agrees to nothing.
        if any(line["sku"] == sku for line in self._mapping.get("lines", [])):
            self.barcode_mapping_picked.emit(
                self._mapping["barcode"], sku, replacing
            )

    def _on_barcode_elsewhere(self):
        barcode = self._mapping.get("barcode")
        if barcode is None:
            return
        self.close_barcode_dialog()
        self.map_elsewhere_requested.emit(barcode)

    def _on_barcode_cancelled(self):
        self.close_barcode_dialog()

    def _on_skip_clicked(self):
        """Open the skip reason dialog in the page. Nothing is skipped yet."""
        if not self._order_open or self._held:
            return
        self._close_menus()
        self._skip = {"order": order_label(self._order_number), "reasons": reason_options()}
        self.bridge.set_skip(self._skip)
        self._sync_scanner()

    def _on_skip_answered(self, code: str, text: str):
        """Skip with the picked reason. The scanner stays off while we ask for "Other" text."""
        if not self._skip:
            return
        if code == OTHER and not text.strip():
            # The page has no text field for "Other": ask here. The dialog is
            # still open, so a takeover or session end can drop it meanwhile.
            text, ok = ask_other_reason(self)
            if not ok or not self._skip:
                return
        try:
            cleaned = clean_reason(code, text)
        except ValueError:
            return  # blank or unknown: the dialog stays open
        self._drop_dialogs()
        self._sync_scanner()
        self.skip_order_requested.emit(cleaned["code"], cleaned["text"])

    def _on_skip_cancelled(self):
        if not self._skip:
            return
        self._drop_dialogs()
        self._sync_scanner()

    def _on_map_sku_requested(self, sku: str):
        """Emit map_sku_requested with the original SKU string."""
        self.map_sku_requested.emit(sku)
        # MainWindow may have put the SKU mapping page over us (ADR 0004).
        if self.isVisible():
            self.set_focus_to_scanner()

    def _on_extra_confirmed(self, norm_sku: str):
        """Emit extra_confirmed for the given normalized SKU."""
        if self._open_lock.isActive():
            return
        self.extra_confirmed.emit(norm_sku)
        self.set_focus_to_scanner()

    def _on_extra_removed(self, norm_sku: str):
        """Emit extra_removed for the given normalized SKU."""
        if self._open_lock.isActive():
            return
        self.extra_removed.emit(norm_sku)
        self.set_focus_to_scanner()

    def _can_leave_waiting(self) -> bool:
        """A click on the waiting screen counts only while a scan would."""
        # The close-up list shows while a finished order is held: a click there
        # ends the hold, as a scan does.
        if self._held and self.scanner_input.isEnabled():
            self.end_hold()
        return not self._order_open and self.scanner_input.isEnabled()

    def _on_open_order(self, order: str):
        if self._can_leave_waiting():
            self.open_order_requested.emit(order)
            # A double click must not reach a hand confirm on the new order.
            if self._order_open:
                self._open_lock.start()
                self._hand_lock.start()
                self._push_rows()
        self.set_focus_to_scanner()

    def _on_reopen_packed(self, order: str):
        if self._can_leave_waiting():
            self.reopen_order_requested.emit(order)
        self.set_focus_to_scanner()

    def set_waiting_source(self, source):
        """Where the waiting screen's data comes from: a () -> overview."""
        self._waiting_source = source
        self._push_waiting()

    def _push_waiting(self):
        """Read the session only when no order is on screen."""
        if self._order_open or self._waiting_source is None:
            self.bridge.set_waiting({})
        else:
            self.bridge.set_waiting(waiting_payload(self._waiting_source()))

    def _on_map_barcode(self, barcode: str):
        """Forward an unmatched scan's barcode; MainWindow owns the page."""
        self.map_barcode_requested.emit(barcode)
        if self.isVisible():
            self.set_focus_to_scanner()

    # ─── Public display methods ───────────────────────────────────────────────

    def display_order(
        self,
        items: list[dict[str, Any]],
        order_state: list[dict[str, Any]],
        metadata: dict[str, Any] | None = None,
        sku_map: dict[str, str] | None = None,
    ):
        """Show one order in the document.

        Args:
            items: The order's product dicts, as PackerLogic returns them.
            order_state: PackerLogic.current_order_state for this order.
            metadata: Order-level metadata for the banner.
            sku_map: Normalised barcode -> SKU, for the Map SKU action.
        """
        self._close_menus()
        was_open = self._order_number if self._order_open else None
        self._clear_timer.stop()
        self._paused = False
        self._held = False
        # A question is about a row of the order it was asked on.
        self._question = {}
        self.bridge.set_question({})
        self._drop_dialogs()
        self._order_open = True
        self._selected = -1
        self._packed_units = []
        self._extra_counts = {}
        self._armed = -1
        self._hand_lock.stop()
        self._items = list(items)
        self._unknown = []
        self._sku_map = dict(sku_map or {})
        self._tracked = {
            s["row"]: int(s["required"])
            for s in order_state or []
            if 0 <= s.get("row", -1) < len(self._items) and int(s.get("required") or 0) > 0
        }
        self._rows = item_rows(self._items, order_state, self._sku_map)
        order_number = (
            items[0].get("Order_Number", items[0].get("order_number", ""))
            if items
            else ""
        )
        self._order_number = order_number
        # The same order drawn again (a new export changed it) keeps its clock.
        if order_number != was_open:
            self._scans = []
            self._opened_at = time.monotonic()
        self._push_waiting()
        self._push_order_info()
        self._push_queue()
        self.bridge.set_banner(banner_payload(order_number, metadata))
        self._push_rows()
        self._sync_scanner()

    def update_item_row(self, row: int, packed_count: int, is_complete: bool):
        """Update one item's packed count after a scan or a manual action.

        Args:
            row: The item's index, as PackerLogic reports it.
            packed_count: The item's new packed count.
            is_complete: Whether this item is now fully packed. Kept in the
                signature because every existing call site passes it; the row's
                state is derived from packed against required, so the two can
                never disagree.
        """
        if not 0 <= row < len(self._rows):
            logger.warning("Cannot update row %s: no such item in this order", row)
            return
        target = self._rows[row]
        change = packed_count - target["packed"]
        # The band's Undo takes back the newest unit, which this may change.
        if self._feedback_action == "undo":
            self._feedback_action = ""
            self._push_feedback()
        if change > 0:
            self._packed_units += [row] * change
        self._forget_units(row, -change)
        self._armed = -1
        target["packed"] = packed_count
        if change:
            self.log_scan(target["sku"], f"{packed_count} / {target['required']}", ok=True)
        self._rows = item_rows(
            self._items,
            [
                {"row": r["row"], "packed": r["packed"], "required": r["required"]}
                for r in self._rows
            ],
            self._sku_map,
        )
        self._rows[row]["just_changed"] = True
        self._push_rows()

    def row_at(self, row: int) -> dict[str, Any]:
        """One item row's payload, for a caller writing a message about it."""
        return dict(self._rows[row]) if 0 <= row < len(self._rows) else {}

    def _push_rows(self):
        """Send the item rows plus the unmatched scans, and the numbers.

        The unknown rows ride in the same `items` property so the list stays
        one list in one scroll container. The progress numbers are built from
        the item rows alone -- an unmatched scan is not a line to pack.
        """
        hand_on = self._keys_live() and not self._hand_lock.isActive()
        for index, item_row in enumerate(self._rows):
            item_row["selected"] = index == self._selected
            item_row["confirm"] = index in self._tracked and item_row["packed"] < item_row["required"]
            item_row["hand_on"] = hand_on
            item_row["hand_last"] = index == self._armed
        self.bridge.set_items(self._rows + unknown_rows(self._unknown))
        self._push_progress()
        self._push_footer()

    def _push_progress(self):
        """The bar's orders count; the session's items are in its tooltip."""
        numbers = summary_lines(self._rows)
        if self._item_counts is not None:
            numbers["items_packed"], numbers["items_total"] = self._item_counts()
        self.orders_label.setText(
            _("{done} of {total} orders", done=self._orders_done, total=self._orders_total)
        )
        self.orders_label.setToolTip(
            _("{packed} of {items} items",
              packed=numbers["items_packed"], items=numbers["items_total"])
        )

    def set_item_counts(self, source):
        """Where the session's item numbers come from: a () -> (packed, total)."""
        self._item_counts = source
        self._push_progress()

    def show_notification(
        self, text: str, role: str, action: str = "", item: bool = False, code: str = ""
    ):
        """Show the scan outcome in the document's feedback band.

        Args:
            text: The message. Empty clears the band.
            role: A shared.theme status role -- "status_success",
                "status_warning", "status_danger", "status_info" -- or
                "transparent" to clear. Both spellings are accepted because
                main_window has called it both ways since before the band
                existed.
        """
        if self._armed >= 0:  # something else happened: ask again
            self._armed = -1
            self._push_rows()
        self._feedback_text = text
        self._feedback_item = item
        self._feedback_code = code
        self._feedback_action = action if text else ""
        self._feedback_role = (
            "" if role == "transparent" or not text else role.removeprefix("status_")
        )
        self._push_feedback()

    def add_to_notification(self, text: str):
        """Add a warning to the band, keeping what it says and offers."""
        said = self._feedback_text
        role = self._feedback_role
        self.show_notification(
            f"{said} {text}" if said else text,
            f"status_{role}" if role in ("warning", "danger") else "status_warning",
            action=self._feedback_action,
            item=self._feedback_item,
            code=self._feedback_code,
        )

    def clear_screen_later(self, ms: int):
        """Hold the finished order on screen, then reset.

        The scanner stays on: the next scan ends the hold (end_hold), and so
        does showing another order or clearing the screen.
        """
        self._held = True
        self._sync_scanner()
        self._clear_timer.start(ms)

    def end_hold(self):
        """A scan arrived while a finished order was held: reset first."""
        if self._held:
            self.clear_screen()

    def clear_screen(self):
        """Reset the document to waiting for the next order.

        The session's history and order counts stay: they belong to the
        session, not to the order that just ended.

        A finished session outranks a per-order reset, so this refuses
        while the session-complete panel is up: the last order schedules
        this call 3s out, and it would otherwise wipe the panel that is
        the only way to end the session from this screen.
        """
        self._clear_timer.stop()
        self._drop_dialogs()
        if self._session_over:
            return
        self._items = []
        self._rows = []
        self._unknown = []
        self._sku_map = {}
        self._order_open = False
        self._order_number = ""
        self._selected = -1
        self._armed = -1
        self._hand_lock.stop()
        self._packed_units = []
        self._extra_counts = {}
        self._paused = False
        held, self._held = self._held, False
        self._question = {}
        self.bridge.set_question({})
        self.bridge.set_banner(banner_payload("", None))
        self.bridge.set_extras([])
        # The scanner is on during a hold: the reset must not eat half a scan.
        if not held:
            self.scanner_input.clear()
        self._raw_scan = ""
        self.show_notification(_("Scan an order barcode"), "status_info")
        self._push_rows()
        self._sync_scanner()
        self._push_waiting()
        self._scans = []
        self._push_order_info()
        self._push_queue()

    def show_session_complete(self, payload: dict[str, str]):
        """Show the session's terminal state in place of the order document.

        Args:
            payload: gui.packer_bridge.session_end_payload()'s title and body.
        """
        self._session_over = True
        self._drop_dialogs()
        self.bridge.set_session_end(payload)
        self._push_order_info()
        self._push_queue()
        self._sync_scanner()

    def resume_after_complete(self):
        """Take the session-complete panel down so an order can be reopened."""
        if not self._session_over:
            return
        self._session_over = False
        self.bridge.set_session_end({})
        self.clear_screen()

    def reset_for_new_session(self):
        """Take the session-complete panel down and clear the whole document.

        clear_screen() resets the *order*; this also resets what belongs to
        the *session* -- its history and order counts -- because the widget
        outlives every session the app runs.
        """
        self._session_over = False
        self.bridge.set_session_end({})
        self._taken_over = False
        self.bridge.set_takeover({})
        self._history = []
        self.bridge.set_history([])
        self._orders_done = 0
        self._orders_total = 0
        self._item_counts = None
        self._waiting_source = None
        self._queue_source = None
        self._unsaved = False
        self.bridge.set_unsaved(False)
        self.bridge.set_collisions("")
        self.clear_screen()  # pushes progress through _push_rows()

    def show_takeover(self, holder: str, list_name: str):
        """Another PC took this list's lock: block the screen (frame 6j).

        Nothing on the page works after this but Exit packing. Only
        reset_for_new_session() takes it down.
        """
        self._taken_over = True
        self._question = {}
        self.bridge.set_question({})
        self._drop_dialogs()
        self.bridge.set_takeover({"holder": str(holder), "list": str(list_name)})
        self._sync_scanner()

    def show_unknown_scans(self, scans: list[str]):
        """Show this order's unmatched scans as rows under the item rows.

        Args:
            scans: PackerLogic.unknown_scans -- the raw text of every scan
                in this order that matched no item and no mapping.
        """
        self._unknown = list(scans or [])
        self._push_rows()

    def flash_scan(self, color: str):
        """Flash the document's edge with a scan's outcome.

        Args:
            color: "green", "red" or "orange", as main_window has named the
                cue since it was a border on the table frame. Anything else
                raises rather than emitting a role no CSS rule matches.
        """
        self.bridge.flash(flash_role(color))

    def set_focus_to_scanner(self):
        """
        Sets the keyboard focus to the scanner input field.
        This is crucial for ensuring the barcode scanner's output is captured.

        Only while this screen shows: Qt lets a field on a hidden page hold
        the keyboard, and a scan would then pack an order nobody can see.
        """
        if self.isVisible():
            self.scanner_input.setFocus()

    def update_raw_scan_display(self, text: str):
        """Show the raw text of the last scan beside the outcome."""
        self._raw_scan = text
        self._push_feedback()

    def set_collisions(self, groups: list):
        """Name the orders that cannot be scanned, for as long as the list is open."""
        text = ""
        if groups:
            text = _(
                "{orders} scan as the same number and cannot be opened. "
                "Fix the order numbers in Fulfilment Tool.",
                orders="; ".join(", ".join(group) for group in groups),
            )
        self.bridge.set_collisions(text)

    def set_unsaved(self, unsaved: bool):
        """Show, or clear, that the packing state is not reaching disk.

        A banner above the band (frame 6i), not part of it: scanning
        continues and the band keeps reporting each scan.
        """
        self._unsaved = bool(unsaved)
        self.bridge.set_unsaved(self._unsaved)

    def _push_feedback(self):
        self.bridge.set_feedback(
            self._feedback_text, self._feedback_role,
            self._feedback_code or self._raw_scan,
            self._feedback_action, self._feedback_item,
        )

    def add_order_to_history(self, order_number: str, status: str = ""):
        """Add an order to the top of the session's history.

        One entry per order: a skipped order that is later packed moves to
        the top as complete (AUDIT-02-10).

        Args:
            order_number: The order that was just packed or skipped.
            status: "[SKIPPED]" for a skipped order; empty for a completed one.
        """
        self._history = [h for h in self._history if h["order"] != str(order_number)]
        self._history.insert(
            0,
            {
                "order": str(order_number),
                "status": "skipped" if status == "[SKIPPED]" else "complete",
            },
        )
        self.bridge.set_history(self._history)

    def remove_order_from_history(self, order_number: str):
        """A reopened order is no longer packed."""
        self._history = [h for h in self._history if h["order"] != str(order_number)]
        self.bridge.set_history(self._history)

    # [B] Feature B ────────────────────────────────────────────────────────────

    def update_session_progress(self, completed: int, total: int):
        """Update the session's order counts in the side column.

        Args:
            completed: Orders finished in this session.
            total: Orders in the session.
        """
        self._orders_done = completed
        self._orders_total = total
        self._push_progress()
        if not self._order_open:  # reopened from this screen
            self._push_waiting()
        self._push_queue()

    def _sku_label(self, norm_sku: str) -> str:
        """The SKU as the packing list writes it: "01-FACE-1005", not "01face1005"."""
        for item in self._items:
            sku = str(item.get("SKU", ""))
            if normalize_sku(sku) == norm_sku:
                return sku
        return norm_sku

    # [J] Feature J ────────────────────────────────────────────────────────────

    def show_extras_panel(self, extras: dict[str, int]):
        """Show the items scanned into this order that it does not contain.

        Args:
            extras: PackerLogic.current_extra_items -- normalised SKU to count.
        """
        extras = dict(extras or {})
        for sku in {*extras, *self._extra_counts}:
            change = extras.get(sku, 0) - self._extra_counts.get(sku, 0)
            if change > 0:
                self._packed_units += [sku] * change
            else:
                self._forget_units(sku, -change)
        self._extra_counts = extras
        self.bridge.set_extras(
            [
                {"sku": sku, "label": self._sku_label(sku), "count": count}
                for sku, count in extras.items()
            ]
        )
        self._push_footer()
