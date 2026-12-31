import json
import os
import re
import sys
import threading
from functools import partial
from pathlib import Path

try:
    import winsound as _winsound

    def _beep(frequency: int, duration_ms: int) -> None:
        """Play a beep on a fire-and-forget daemon thread (non-blocking)."""
        threading.Thread(
            target=_winsound.Beep, args=(frequency, duration_ms), daemon=True
        ).start()

except ImportError:

    def _beep(frequency: int, duration_ms: int) -> None:  # type: ignore[misc]
        pass


import logging
from datetime import datetime

import pandas as pd
from openpyxl.styles import PatternFill
from PySide6.QtCore import QEventLoop, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QProgressDialog,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from gui import messages
from gui.app_bridge import (
    closed_session_failure,
    packing_payload,
    products_payload,
    session_payload,
    start_failure,
)
from gui.app_pages import PAGE_BROWSER, PAGE_PACKING, AppPages
from gui.command_bar import PAGES, ROLE_COLOUR, ROLE_NAME, CommandBar
from gui.components.connection_banner import ConnectionBanner
from gui.components.sidebar import Sidebar
from gui.packer_bridge import order_label, session_end_payload
from gui.packer_mode_widget import PackerModeWidget
from gui.row_menu import RowMenus
from gui.sessions_page import SessionsPage
from gui.sessions_payload import session_key
from gui.setup_pages import SetupPages, save_barcode
from gui.setup_payload import order_choices, quick_payload
from gui.theme import apply_theme, current_tokens
from gui.work_list import WorkList
from gui.workers import SessionEndWorker, SessionStartWorker
from packing_tool import APP_NAME, __version__
from packing_tool.atomic_file import atomic_path
from packing_tool.profile_manager import (
    NetworkError,
    NotConfiguredError,
    ProfileManager,
)
from packing_tool.progress_publisher import ProgressPublisher
from packing_tool.session_lock_manager import SessionLockManager
from packing_tool.session_manager import SessionManager
from packing_tool.session_registry_manager import SessionRegistryManager
from packing_tool.session_stats import orders_by_worker
from packing_tool.view_prefs import DEFAULT_VIEW, ViewSaver, load_view
from packing_tool.worker_manager import WorkerManager
from shared.components.confirm_dialog import ConfirmDialog
from shared.components.language_segment import switch_language
from shared.components.toast import toast
from shared.fonts import load_bundled_fonts
from shared.guide.help import open_guide
from shared.i18n import N_, _, _n
from shared.icons import icon
from shared.server_connection import (
    ConnectionSettingsDialog,
    prompt_for_recovery_path,
    test_path_reachable,
)
from shared.session_id import derive_session_id
from shared.stats_manager import StatsManager
from shared.theme import (
    theme_notifier,
    themed_tokens,
)
from shared.update_flow import UpdateFlow
from shared.updater import AppIdentity
from shared.web_page import switch_theme, when_painted

logger = logging.getLogger(__name__)

# (icon name, sidebar label, tooltip) per destination, in sidebar order. The
# tooltip names the shortcut, as the mockup's does.
RAIL_ITEMS = (
    ("clipboard-list", N_("Packing"), N_("Packing  Ctrl+1")),
    ("folder-open", N_("Sessions"), N_("Sessions  Ctrl+3")),
)

# How long a finished order stays on screen before Packer Mode resets.
ORDER_CLEAR_MS = 3000
# How often the sidebar re-asks whether the file server answers.
CONNECTION_POLL_MS = 30_000

DEFAULT_CONFIG_PATH = "config.ini"


def _session_seconds(started_at) -> int:
    """Seconds since an ISO session start; 0 when it is missing or unreadable.

    A session restored from disk can carry anything in started_at, and a
    sentence that reports "in 0s" is better than one that raises.
    """
    if not started_at:
        return 0
    try:
        start = datetime.fromisoformat(str(started_at))
    except (TypeError, ValueError):
        return 0
    return max(int((datetime.now(start.tzinfo) - start).total_seconds()), 0)


def list_changes_text(changes: dict) -> str:
    """The toast for a packing list Shopify rewrote after packing started (AUDIT-01-3)."""
    parts = []
    if changes.get("packed_reopened"):
        parts.append(_n(
            "{n} packed order has new items, scan them",
            "{n} packed orders have new items, scan them",
            changes["packed_reopened"],
        ))
    if changes.get("packed_dropped"):
        parts.append(_n(
            "{n} packed order no longer on it", "{n} packed orders no longer on it",
            changes["packed_dropped"],
        ))
    if changes.get("open_dropped"):
        parts.append(_n(
            "{n} started order removed", "{n} started orders removed",
            changes["open_dropped"],
        ))
    if changes.get("quantities_changed"):
        parts.append(_n(
            "{n} started order with new quantities", "{n} started orders with new quantities",
            changes["quantities_changed"],
        ))
    return _(
        "The packing list changed since packing started: {changes}.",
        changes=", ".join(parts),
    )


def _local_stamp(iso) -> str:
    """An ISO timestamp as local "YYYY-MM-DD HH:MM:SS"; empty when missing or unreadable."""
    try:
        return datetime.fromisoformat(str(iso)).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return ""


def _under_pytest() -> bool:
    """Whether the suite is running: it must not start on Worker selection."""
    return "pytest" in sys.modules


_END_CHECK = (
    ("unpacked", N_("Not packed")),
    ("skipped", N_("Skipped orders")),
    ("manual", N_("Confirmed by hand or forced")),
    ("extra", N_("Extra items scanned")),
    ("kept", N_("Extra items kept in the box")),
    ("unknown", N_("Orders with unknown barcodes")),
)
_END_CHECK_SHOWN = 8


def end_check_text(found: dict[str, list[str]]) -> str:
    """One line per thing to look at, or "" when there is nothing."""
    lines = []
    for key, label in _END_CHECK:
        numbers = found.get(key) or []
        if not numbers:
            continue
        shown = ", ".join(order_label(n) for n in numbers[:_END_CHECK_SHOWN])
        if len(numbers) > _END_CHECK_SHOWN:
            shown = _("{orders} and {count} more", orders=shown, count=len(numbers) - _END_CHECK_SHOWN)
        lines.append(f"{_(label)} ({len(numbers)}): {shown}")
    return "\n".join(lines)


def end_check_dialog(parent, body: str) -> ConfirmDialog:
    dialog = ConfirmDialog(
        parent, title=_("Check before ending the session"), body=body, verb=_("End anyway")
    )
    dialog.cancel_button.setText(_("Back to packing"))
    _fit_wrapped_body(dialog)
    return dialog


def _fit_wrapped_body(dialog: ConfirmDialog) -> None:
    """A dialog does not grow for wrapped text by itself, so long lines were cut."""
    dialog.setFixedWidth(640)
    label = dialog.body_label
    label.ensurePolished()
    margins = dialog.body.contentsMargins()
    label.setMinimumHeight(label.heightForWidth(640 - margins.left() - margins.right()))


class MainWindow(QMainWindow):
    """
    The main application window, acting as the central orchestrator.

    This class initializes the UI, manages application state, and connects UI
    events to the backend logic. It handles the overall workflow, including
    session management, data loading, and switching between different views.

    Attributes:
        session_manager (SessionManager): Makes work folders and records packing progress.
        logic (PackerLogic | None): The core business logic for the current session.
        stats_manager (StatisticsManager): Manages persistent application statistics.
        session_widget (QWidget): The main widget for the session view.
        packer_mode_widget (PackerModeWidget): The widget for the packer mode view.
        stacked_widget (QStackedWidget): Manages switching between views.
    """

    # A background heartbeat found another PC holding the lock (its work_dir)
    _heartbeat_lost = Signal(str)
    # Emitted from the connection-check thread; queued to the UI thread.
    _connection_checked = Signal(bool)
    _view_loaded = Signal(str, str)

    def __init__(
        self,
        skip_worker_selection: bool = False,
        config_path: str = DEFAULT_CONFIG_PATH,
    ):
        """Initialize the MainWindow, sets up UI, and loads initial state.

        Args:
            skip_worker_selection: If True, start on the shell with a dummy worker (for tests and render scripts)
            config_path: Path to the configuration file (default: config.ini).
                Use a dev config (e.g. config.dev.ini) to point at a local mock server.
        """
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")

        from shared.theme import restore_window_geometry

        self._geometry_settings = QSettings("PackingTool", "MainWindowGeometry")
        if not restore_window_geometry(self, self._geometry_settings):
            self.resize(1366, 768)

        logger.info("Initializing MainWindow")

        # Detect if running in test mode
        self._is_test_mode = skip_worker_selection or _under_pytest()

        # Initialize ProfileManager. With no server path (first start) or an
        # unreachable one, ask for a path instead of exiting.
        while True:
            try:
                self.profile_manager = ProfileManager(config_path)
                logger.info("ProfileManager initialized successfully")
                logger.info("%s %s", APP_NAME, __version__)
                break
            except (NotConfiguredError, NetworkError) as e:
                logger.exception("Failed to initialize ProfileManager")
                if prompt_for_recovery_path(self, str(e), "PackingTool"):
                    continue
                sys.exit(1)
            except Exception as e:
                logger.exception("Unexpected error initializing ProfileManager")
                QMessageBox.critical(
                    self,
                    _("Error"),
                    _("Failed to initialize application:\n\n{detail}", detail=str(e)),
                )
            sys.exit(1)

        # Initialize SessionLockManager
        self.lock_manager = SessionLockManager(self.profile_manager)
        # Heartbeat I/O and lock release never overlap: a renewal landing after
        # a release would recreate a lock nobody holds (AUDIT-02-8).
        self._lock_io = threading.Lock()
        # Set when the packer chose to leave a list whose state would not save.
        self._unsaved_accepted = False
        self._heartbeat_busy = False
        self._last_start = None
        self._starting = False  # see start_shopify_packing_session()
        self._heartbeat_lost.connect(self._on_heartbeat_lost)
        # ok / checking / down (spec 2026-10-08 section 6.5). Checked on Retry
        # and after a failed session action, never on a timer (owner decision).
        self._connection_state = "ok"
        self._connection_was_down = False
        self._connection_down_since = ""
        self._connection_checked.connect(self._on_connection_checked)
        self._view_loaded.connect(self._on_view_loaded)
        self._view_saver = ViewSaver()
        logger.info("SessionLockManager initialized successfully")

        # Initialize WorkerManager
        base_path = self.profile_manager.base_path
        self.worker_manager = WorkerManager(str(base_path))
        logger.info("WorkerManager initialized successfully")

        # Initialize SessionRegistryManager (per-client index for fast browser loading)
        self.registry_manager = SessionRegistryManager(self.profile_manager)
        logger.info("SessionRegistryManager initialized successfully")

        # Read scan simulator mode from config (enabled in development / no physical scanner)
        self._sim_mode = self.profile_manager.config.getboolean(
            "General", "ScanSimulatorMode", fallback=False
        )
        if self._sim_mode:
            logger.info("Scan Simulator Mode enabled (dev/test environment)")

        # Worker state
        self.current_worker_id = None
        self.current_worker_name = None
        self._reopen_candidate: str | None = None  # the order "already packed" was said about

        # Current client state
        self.current_client_id = None
        self.session_manager = None  # Will be instantiated per client
        self.logic = None  # Will be instantiated per session

        # Shopify session state (new workflow)
        self.current_session_path = None  # Path to current Shopify session
        self.current_packing_list = None  # Name of selected packing list
        self._progress_publisher = None  # ProgressPublisher for the open Shopify session
        self._leaving_packer_mode = False  # see _leave_packer_mode()
        self._entering_packer_mode = False  # see switch_to_packer_mode()
        self.current_work_dir = None  # Work directory for packing results
        self.packing_data = None  # Loaded packing list data

        # Phase 1.4: Unified StatsManager for integration with Shopify Tool statistics
        # Records packing statistics to shared Stats/global_stats.json on file server
        # Used for:
        # 1. Historical analytics and performance tracking across both tools
        # 2. Integration with Shopify Tool (shared statistics file)
        # 3. Warehouse operation audit trail and worker performance metrics
        # 4. Per-client analytics and reporting
        # Note: Called once per session (at completion) by design - records session totals
        self.stats_manager = StatsManager(base_path=str(base_path))

        # Settings for remembering last client
        self.settings = QSettings("PackingTool", "ClientSelection")

        if self._is_test_mode:
            # Test mode - use dummy worker
            self.current_worker_id = "test_worker_001"
            self.current_worker_name = "Test Worker"
            logger.info(f"Test mode: Using dummy worker {self.current_worker_name}")

        self._init_ui()
        # Nothing starts focused: the first button in the Tab order would take
        # the scanner's keys otherwise.
        # No click focus: a click on a bar must not take it from the scanner.
        self.setFocusPolicy(Qt.NoFocus)
        self.setFocus()

        # Load available clients and restore last selected
        self.load_available_clients()

        if not self._is_test_mode:
            # The first thing a packer sees: who is packing (spec 2026-10-09,
            # section 4.4). The shell is built and waits underneath.
            self._open_setup(lambda: self.setup_pages.show_workers(startup=True))

        logger.info("MainWindow initialized successfully")

    def _init_ui(self):
        """Initialize all user interface components and layouts."""
        self.session_widget = QWidget()

        # The rail is full-height beside the pages, so it sits outside the
        # column that holds the client bar, the pages and the status line.
        shell = QHBoxLayout(self.session_widget)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        self.sidebar = Sidebar()
        shell.addWidget(self.sidebar)
        # Alias: the call sites and tests that drive the pages speak this name.
        self.nav_rail = self.sidebar.rail

        pages_side = QWidget()
        main_layout = QVBoxLayout(pages_side)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        shell.addWidget(pages_side, 1)

        # (no inline stylesheet — global QSS + QPalette handle all colors and fonts)

        # Designed for 1366x768 (ADR 0002). The minimum is under that because a
        # maximised window on such a screen loses the taskbar and title bar.
        self.setMinimumSize(1280, 680)

        self.command_bar = CommandBar()
        main_layout.addWidget(self.command_bar)

        # Aliases: ~40 call sites already speak these names.
        self.client_combo = self.command_bar.client_combo
        self.client_combo.currentIndexChanged.connect(self.on_client_changed)
        self.search_input = self.command_bar.filter_input
        self.search_input.textChanged.connect(self._filter_orders)

        self.packer_mode_button = self.command_bar.start_packing_button
        self.packer_mode_button.setEnabled(False)
        self.packer_mode_button.clicked.connect(self.switch_to_packer_mode)

        self.toolbar_end_btn = self.command_bar.end_session_button
        self.toolbar_end_btn.clicked.connect(self.end_session)
        # To pack shows one client's lists only; "" for every client's.
        self._list_filter_client = ""
        self.command_bar.clientPicked.connect(self._on_client_picked)
        self.command_bar.listPicked.connect(self._on_list_picked)

        # Packing, Sessions and Session details are one web
        # document (ADR 0003). AppPages speaks the QTabWidget calls the code
        # below already makes.
        self.session_tabs = AppPages()
        pages = self.session_tabs.bridge
        pages.endSessionRequested.connect(lambda: self.end_session())
        pages.clearFilterRequested.connect(self._clear_filter)
        # (the list's logic, courier): "Show only <courier>" from an order's
        # right-click menu. It belongs to one list, and a search replaces it.
        self._courier_filter = (None, "")
        self.row_menus = RowMenus(
            self.session_tabs.view,
            pages,
            can_open=self._can_open_listed,
            open_order=self._open_listed_order,
            reopen_order=self._reopen_listed_order,
            show_courier=self._show_courier,
        )
        pages.chooseClientRequested.connect(lambda: self.client_combo.showPopup())
        pages.pageRequested.connect(self._show_named_page)
        pages.retryStartRequested.connect(lambda: self._retry_start())
        pages.closeFailureRequested.connect(lambda: self._close_failure())

        # The Sessions pages' controller: the registry refresh, the take-over
        # question and the exports. Lambdas, so a test (or a subclass) that
        # replaces a handler is seen. on_client_changed gives it its client.
        self.sessions = SessionsPage(
            pages,
            self.registry_manager,
            self.lock_manager,
            window=self,
            is_showing=lambda: (
                self._shell_showing()
                and self.session_tabs.currentIndex() == PAGE_BROWSER
            ),
            client_label=lambda: self.client_combo.currentText(),
            toast=lambda message: self._toast(message),
            parent=self,
        )
        self.sessions.startRequested.connect(
            lambda info: self._handle_start_packing_from_browser(info)
        )
        self.sessions.resumeRequested.connect(
            lambda info: self._handle_resume_session_from_browser(info)
        )
        # The Packing page's work list (no list open). Its Start and Continue
        # go down the same two paths as Sessions'.
        self.work_list = WorkList(
            pages,
            self.registry_manager,
            self.lock_manager,
            can_read=lambda: (
                self.logic is None
                and not self._starting
                and self._connection_state != "down"
            ),
            is_showing=lambda: (
                self._shell_showing()
                and self.session_tabs.currentIndex() == PAGE_PACKING
            ),
            worker_id=lambda: self.current_worker_id,
            toast=lambda message: self._toast(message, role="info"),
            parent=self,
        )
        self.work_list.startRequested.connect(
            lambda info: self._handle_start_packing_from_browser(info)
        )
        self.work_list.resumeRequested.connect(
            lambda info: self._handle_resume_session_from_browser(info)
        )
        self.work_list.serverUnreachable.connect(lambda: self.check_connection())
        self.work_list.changed.connect(
            lambda: self.command_bar.set_lists(self.work_list.lists())
        )

        self.sessions.showPackingRequested.connect(
            lambda: self.session_tabs.setCurrentIndex(PAGE_PACKING)
        )

        for icon_name, label, tip in RAIL_ITEMS:
            index = self.nav_rail.add_item(icon(icon_name), _(label))
            self.nav_rail.button(index).setToolTip(_(tip))

        # Two-way, and the back edge is load-bearing: code that jumps pages
        # directly must not leave the rail lit on the page the user left. It
        # cannot loop -- both set_current and NavRail.set_current return
        # before emitting when the index is unchanged.
        self.nav_rail.currentChanged.connect(self.session_tabs.setCurrentIndex)
        self.session_tabs.currentChanged.connect(self.nav_rail.set_current)
        self.session_tabs.currentChanged.connect(
            lambda index: self.command_bar.set_page(PAGES[index])
        )
        self.session_tabs.currentChanged.connect(lambda index: self._on_page_changed(index))

        # The rail's stylesheet follows the theme on its own, but its icons are
        # rasterised at the colour in force when they were built.
        theme_notifier.changed.connect(self._refresh_rail_icons)
        # Lambdas, so a test (or a subclass) that replaces the handler is seen.
        self.sidebar.skuMappingRequested.connect(lambda: self.open_sku_mapping())
        self.sidebar.switchWorkerRequested.connect(lambda: self.switch_worker())
        self.sidebar.themeRequested.connect(lambda name: self._switch_theme(name))
        self.sidebar.languageRequested.connect(lambda code: self._switch_language(code))
        self.sidebar.set_worker(self.current_worker_name or "")
        self.command_bar.sidebarToggled.connect(self._toggle_sidebar)
        self._shell_settings = QSettings("PackingTool", "Shell")
        self._set_sidebar_expanded(
            self._shell_settings.value("sidebar_expanded", True, type=bool)
        )

        # Frame 2e. Inset like the page content it sits above. The margins are
        # on a container, so hiding it leaves no gap above the page.
        self.connection_banner = ConnectionBanner()
        self.connection_banner.retryRequested.connect(self.check_connection)
        self._banner_row = QWidget()
        banner_layout = QVBoxLayout(self._banner_row)
        banner_layout.setContentsMargins(24, 20, 24, 0)
        banner_layout.addWidget(self.connection_banner)
        main_layout.addWidget(self._banner_row)

        main_layout.addWidget(self.session_tabs, 1)

        self.packer_mode_widget = PackerModeWidget(sim_mode=self._sim_mode)
        self.packer_mode_widget.barcode_scanned.connect(self.on_scanner_input)
        self.packer_mode_widget.manual_confirm_requested.connect(
            lambda sku, row: self.on_scanner_input(sku, "manual", row)
        )
        self.packer_mode_widget.exit_packing_mode.connect(self.switch_to_session_view)
        self.packer_mode_widget.skip_order_requested.connect(self._on_skip_order)
        self.packer_mode_widget.cancel_item_requested.connect(self._on_cancel_item)
        self.packer_mode_widget.force_confirm_requested.connect(self._on_force_confirm)
        self.packer_mode_widget.map_sku_requested.connect(self._on_map_sku_from_packer)
        self.packer_mode_widget.extra_confirmed.connect(self._on_extra_confirmed)
        self.packer_mode_widget.reopen_requested.connect(self._on_reopen_order)
        self.packer_mode_widget.open_order_requested.connect(self._on_open_waiting_order)
        self.packer_mode_widget.reopen_order_requested.connect(self._on_reopen_waiting_order)
        self.packer_mode_widget.extra_removed.connect(self._on_extra_removed)
        self.packer_mode_widget.end_session_requested.connect(self.end_session)
        self.packer_mode_widget.view_changed.connect(self._on_view_changed)
        self.packer_mode_widget.close_view_changed.connect(
            lambda near: self._shell_settings.setValue("packer/close_view", near)
        )
        self.packer_mode_widget.set_close_view(
            self._shell_settings.value("packer/close_view", False, type=bool)
        )
        self._apply_view()
        self.packer_mode_widget.map_barcode_requested.connect(
            self._on_map_barcode_from_packer
        )
        self.packer_mode_widget.map_elsewhere_requested.connect(self._open_barcode_page)
        self.packer_mode_widget.barcode_mapping_picked.connect(self._on_barcode_picked)

        # Worker selection and SKU mapping: the setup document, full window
        # (spec 2026-10-09 section 4). Lambdas, so a test that replaces a
        # handler is seen.
        self.setup_pages = SetupPages(self.worker_manager, self.profile_manager)
        self.setup_pages.workerChosen.connect(
            lambda worker_id, name: self._on_worker_chosen(worker_id, name)
        )
        self.setup_pages.quitRequested.connect(lambda: self.close())
        self.setup_pages.backRequested.connect(lambda: self._leave_setup())
        self.setup_pages.mappingSaved.connect(lambda mapping: self._on_mapping_saved(mapping))
        self.setup_pages.quickMapped.connect(
            lambda kind, barcode, sku, mapping: self._on_quick_mapped(kind, barcode, sku, mapping)
        )
        self.setup_pages.strayScanned.connect(lambda text: self._on_stray_scan(text))
        self._setup_return = self.session_widget  # where a setup page goes back to
        self._opening_setup = False
        self._leaving_setup = False
        self._stray_scans: list[str] = []  # see _on_stray_scan()

        # The shell, Packer Mode and the setup pages: one at a time.
        self.stacked_widget = QStackedWidget()
        self.stacked_widget.addWidget(self.session_widget)
        self.stacked_widget.addWidget(self.packer_mode_widget)
        self.stacked_widget.addWidget(self.setup_pages)
        self.setCentralWidget(self.stacked_widget)

        self._init_overflow()
        self.update_flow = UpdateFlow(
            self, self.sidebar.update_button, self._toast,
            AppIdentity("cognitiveghost/packing-tool", "PackerAssistant", "PackerAssistant.exe"),
            __version__,
        )
        self.update_flow.start()
        self.sidebar.retryRequested.connect(self.check_connection)
        self._set_connection_state("ok")
        self._polling = False
        self._connection_timer = QTimer(self)
        self._connection_timer.timeout.connect(self.poll_connection)
        self._connection_timer.start(CONNECTION_POLL_MS)

    def _refresh_rail_icons(self, _theme_name=None):
        """Re-render the rail's glyphs at the new theme's text colour."""
        for index, (icon_name, _label, _tip) in enumerate(RAIL_ITEMS):
            self.nav_rail.button(index).setIcon(icon(icon_name))

    def _toggle_sidebar(self):
        expanded = not self.sidebar.is_expanded()
        self._set_sidebar_expanded(expanded)
        self._shell_settings.setValue("sidebar_expanded", expanded)

    def _set_sidebar_expanded(self, expanded: bool):
        self.sidebar.set_expanded(expanded)
        self.command_bar.set_sidebar_expanded(expanded)

    def _show_named_page(self, name: str):
        """The document asks for a page by the name the bridge uses."""
        index = {
            "packing": PAGE_PACKING,
            "sessions": PAGE_BROWSER,
        }.get(name)
        if index is not None:
            self.session_tabs.setCurrentIndex(index)

    def _on_page_changed(self, index: int):
        if index == PAGE_BROWSER:
            # What Sessions shows should be now, not when it was last looked at.
            self.sessions.page_shown()
        elif index == PAGE_PACKING:
            self.work_list.refresh()

    def _switch_theme(self, name: str):
        """Light or Dark, from the sidebar's segment or its collapsed toggle.

        Through switch_theme, so the Qt chrome turns over with the visible web
        page instead of a frame ahead of it.
        """
        switch_theme(
            name,
            current_name=lambda: current_tokens().name,
            tokens_for=lambda theme: themed_tokens(theme, load_bundled_fonts()),
            set_theme=lambda theme: apply_theme(QApplication.instance(), theme),
        )

    def _switch_language(self, code: str):
        """English or Bulgarian, from the sidebar's segment. The window keeps its
        language until the restart; the segment shows the saved choice."""
        settings = QSettings("PackingTool", "Language")
        switch_language(self, settings, code)
        self.sidebar.language_segment.set_language(str(settings.value("language", "en")))

    def _init_overflow(self):
        """What is left behind the bar's ⋯ once the sidebar footer has the
        worker, SKU mapping and the theme (spec 2026-10-08 section 6.3)."""
        menu = self.command_bar.overflow
        menu.add_item(_("User guide"), self._open_user_guide)
        menu.add_item(_("Server connection…"), self._open_connection_settings)
        menu.add_item(_("Check for updates…"), lambda: self.update_flow.check_now())
        menu.addSeparator()
        exit_item = menu.add_item(_("Exit"), self.close)
        # Shown beside the label, as the mockup draws it. The OS closes the
        # window on Alt+F4 either way.
        exit_item.setShortcut(QKeySequence("Alt+F4"))
        exit_item.setShortcutVisibleInContextMenu(True)

        # Through click(), which is a no-op on the disabled no-session button.
        # Not from a setup page: the session is out of sight there.
        end_shortcut = QShortcut(QKeySequence("Ctrl+E"), self)
        end_shortcut.activated.connect(
            lambda: None if self._setup_showing() else self.toolbar_end_btn.click()
        )
        search_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        search_shortcut.activated.connect(
            lambda: self.command_bar.focus_search() if self._shell_showing() else None
        )

        # Ctrl+2 is Packing's Products tab, so Ctrl+3 stays Sessions.
        for keys, page, tab in (
            ("Ctrl+1", PAGE_PACKING, "orders"),
            ("Ctrl+2", PAGE_PACKING, "products"),
            ("Ctrl+3", PAGE_BROWSER, None),
        ):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(lambda p=page, t=tab: self._go_to_page(p, t))

        help_shortcut = QShortcut(QKeySequence("F1"), self)
        help_shortcut.activated.connect(self._open_user_guide)

    def _open_user_guide(self):
        open_guide(self, str(self.profile_manager.base_path), "packing-tool")

    def _go_to_page(self, page: int, tab: str | None = None):
        """Ctrl+1/2/3. Nothing to go to until a client is chosen, and not
        from Packer Mode: the page behind it would change unseen."""
        in_shell = self.stacked_widget.currentWidget() is self.session_widget
        if self.current_client_id and in_shell:
            self.session_tabs.setCurrentIndex(page)
            if tab:
                self.session_tabs.bridge.show_tab(tab)

    def _filter_orders(self, text: str):
        """The bar's search field: the open list's orders, or, with none open,
        the lists of To pack. The document redraws either."""
        if self.logic is None:
            self.work_list.set_filter(self._list_filter_client, text)
            return
        if text:
            self._courier_filter = (None, "")
            self.session_tabs.bridge.show_tab("orders")
        self.session_tabs.bridge.set_packing(self._packing_payload(text))

    def _packing_payload(self, text: str) -> dict:
        owner, courier = self._courier_filter
        return packing_payload(
            self.logic.orders_data,
            self.logic.session_packing_state,
            text,
            courier if owner is self.logic else "",
        )

    def _show_courier(self, courier: str):
        """The right-click's "Show only <courier>": the search gives way to it."""
        if not self.logic:
            return
        self.search_input.clear()
        self._courier_filter = (self.logic, courier)
        self.session_tabs.bridge.set_packing(self._packing_payload(""))

    def _clear_filter(self):
        self._courier_filter = (None, "")
        self.search_input.clear()
        self._refresh_pages()  # an empty field says nothing changed

    def _can_open_listed(self, number: str) -> bool:
        """Whether an order can be opened or reopened from the list: none
        other is open, and the list is still this PC's to write."""
        logic = self.logic
        return bool(
            logic
            and logic.current_order_number in (None, number)
            and not logic.writing_stopped
            and number in logic.orders_data
        )

    def _open_listed_order(self, number: str):
        """"Open in packing": Packer Mode, and the same path as scanning the number."""
        if not self._can_open_listed(number):
            return
        self.switch_to_packer_mode()
        self._on_open_waiting_order(number)

    def _reopen_listed_order(self, number: str):
        if not self._can_open_listed(number):
            return
        outcome = self._on_reopen_waiting_order(number)
        if outcome is None:  # declined
            return
        # Said here too: the scan page's own line is out of sight.
        done, message = outcome
        if done:
            self._toast(message)
        else:
            messages.notice(self, _("Reopen order"), message)

    def _refuse_switch(self) -> None:
        """One list at a time: the open one has to be ended first."""
        open_id = (
            Path(self.current_session_path).name
            if self.current_session_path
            else _("A session")
        )
        self._toast(
            _("{session} is open. End it before opening another.", session=open_id),
            role="info",
        )

    def _on_client_picked(self, client_id: str) -> None:
        """A row of the bar's client drop-down; "" is All clients."""
        if self.logic is not None:
            if client_id != self.current_client_id:
                self._refuse_switch()  # AUDIT-02-6
            return
        if self.session_tabs.currentIndex() == PAGE_PACKING:
            self._list_filter_client = client_id
            self.command_bar.set_filter_client(client_id)
            self.work_list.set_filter(client_id, self.search_input.text())
        if client_id:
            self.client_combo.setCurrentIndex(self.client_combo.findData(client_id))

    def _on_list_picked(self, key: str) -> None:
        """A row of the bar's list drop-down, which only an open list has."""
        if key and self.logic is not None:
            self._refuse_switch()

    def _shell_showing(self) -> bool:
        return self.stacked_widget.currentWidget() is self.session_widget

    def _push_pages(self):
        """Send the document what Packing shows now.

        With no list open it empties the page and leaves `session` alone:
        whoever closed, failed or is opening the session has said which.
        """
        bridge = self.session_tabs.bridge
        logic = self.logic
        if logic is None:
            bridge.set_packing({})
            bridge.set_products({})
            self.command_bar.set_complete(False)
            self._sync_sessions_context()
            return

        state = logic.session_packing_state
        packing = self._packing_payload(self.search_input.text())
        products = products_payload(getattr(logic, "processed_df", None), state)
        complete = packing["totals"]["complete"]
        bridge.set_session(
            session_payload(
                "open",
                list_name=self.current_packing_list or "",
                session_id=(
                    Path(self.current_session_path).name
                    if self.current_session_path
                    else ""
                ),
                complete=complete,
            )
        )
        bridge.set_packing(packing)
        bridge.set_products(products)
        self.command_bar.set_complete(complete)
        # A complete list still opens: scanning a packed order offers to reopen it.
        self.packer_mode_button.setEnabled(True)
        self._sync_sessions_context()

    def _refresh_pages(self):
        """Push now if the shell is on screen; leaving Packer Mode pushes.

        A push is every order and line; during packing the pages sit under
        Packer Mode where nobody is looking (AUDIT-02-7).
        """
        if self._shell_showing():
            self._push_pages()

    def _toast(self, message: str, role: str = "success"):
        """A toast where it can be seen: a Qt child cannot paint over a web
        view, so the app document draws its own while it is on screen."""
        pages = self.session_tabs
        if pages.view.isVisible():
            pages.bridge.raise_toast(message)
        else:
            toast(self, message, role=role)

    # ========================================================================
    # SETUP PAGES: Worker selection and SKU mapping (spec 2026-10-09)
    # ========================================================================

    def _setup_showing(self) -> bool:
        return self.stacked_widget.currentWidget() is self.setup_pages

    def _open_setup(self, show) -> None:
        """Put a setup page over whatever is showing, and remember what that was.

        `show` is one of SetupPages' show_* methods, bound to its arguments.
        From the shell the app document is told to draw nothing first, and the
        switch waits for that paint (ADR 0003). From Packer Mode the switch is
        immediate and its document is left alone: the packer comes back to the
        same order, and a scan must not fall into a gap (ADR 0004).
        """
        if (
            self._setup_showing()
            or self._opening_setup
            or self._entering_packer_mode
            or self._leaving_packer_mode
        ):
            return
        self._setup_return = self.stacked_widget.currentWidget()
        self._stray_scans = []
        show()

        def enter():
            self._opening_setup = False
            self.stacked_widget.setCurrentWidget(self.setup_pages)
            self.setup_pages.view.setFocus()

        pages = self.session_tabs
        if self._setup_return is self.session_widget and pages.view.isVisible():
            self._opening_setup = True
            pages.bridge.set_covered(True)
            when_painted(pages.bridge, enter)
        else:
            enter()

    def _leave_setup(self, after=None) -> None:
        """Go back to where the setup page was opened from.

        The page is blanked and the switch waits for that paint, 150 ms at
        most: a hidden view keeps its last frame (ADR 0003). `after` runs once
        Packer Mode is back and its scanner has the focus, before any stray
        scan is replayed.
        """
        if not self._setup_showing() or self._leaving_setup:
            return
        self._leaving_setup = True
        target = self._setup_return
        self.setup_pages.blank()

        def switch():
            self._leaving_setup = False
            if target is self.packer_mode_widget:
                self.stacked_widget.setCurrentWidget(target)
                target.set_focus_to_scanner()
                if after is not None:
                    after()
                strays, self._stray_scans = self._stray_scans, []
                # Not onto a list another PC has taken: the panel blocks.
                if not target.taken_over:
                    for text in strays:
                        self.on_scanner_input(text)
                return
            self._show_shell()

        when_painted(self.setup_pages.bridge, switch)

    def _show_shell(self) -> None:
        """Put the shell on top, its pages current and uncovered first."""
        self._push_pages()
        self.session_tabs.bridge.set_covered(False)
        self.stacked_widget.setCurrentWidget(self.session_widget)
        self.setFocus()  # Qt would pass it to the first button in the Tab order
        self.work_list.refresh()  # the rows may be as old as the setup visit

    def switch_worker(self) -> None:
        """The sidebar's Switch worker…"""
        self._open_setup(
            lambda: self.setup_pages.show_workers(
                self.current_worker_id or "", self.current_worker_name or "", startup=False
            )
        )

    def _apply_view(self) -> None:
        """Show the packing screen the way the current worker left it."""
        worker_id = self.current_worker_id
        self.packer_mode_widget.set_view(DEFAULT_VIEW, self.current_worker_name or "")
        if not worker_id:
            return
        base = self.profile_manager.base_path

        def run():
            # Off the UI thread: a dead share must not freeze the window.
            view = load_view(base, worker_id)
            try:
                self._view_loaded.emit(worker_id, view)
            except RuntimeError:
                pass  # the window closed meanwhile

        threading.Thread(target=run, name="load-view", daemon=True).start()

    def _on_view_loaded(self, worker_id: str, view: str) -> None:
        if worker_id == self.current_worker_id:
            self.packer_mode_widget.set_view(view, self.current_worker_name or "")

    def _on_view_changed(self, view: str) -> None:
        if not self.current_worker_id:
            return
        self._view_saver.save(self.profile_manager.base_path, self.current_worker_id, view)

    def _on_worker_chosen(self, worker_id: str, name: str) -> None:
        self.current_worker_id = worker_id
        self.current_worker_name = name
        if self.logic:
            self.logic.set_worker(worker_id, name)
        self.sidebar.set_worker(name)
        self._apply_view()
        logger.info(f"Logged in as: {name} ({worker_id})")
        self._leave_setup()

    # ========================================================================
    # CLIENT MANAGEMENT (NEW)
    # ========================================================================

    def load_available_clients(self):
        """Load available client profiles and populate dropdown."""
        logger.info("Loading available clients")

        self.client_combo.blockSignals(
            True
        )  # Prevent triggering on_client_changed during load
        self.client_combo.clear()

        try:
            clients = self.profile_manager.get_available_clients()

            if not clients:
                logger.warning("No clients found")
                self.client_combo.addItem(_("(No clients available)"), None)
                self.client_combo.setEnabled(False)
                return

            self.client_combo.setEnabled(True)

            names = []
            for client_id in clients:
                config = self.profile_manager.load_client_config(client_id)
                names.append((client_id, str((config or {}).get("client_name") or client_id)))
                if config:
                    display_name = (
                        f"{config.get('client_name', client_id)} ({client_id})"
                    )
                else:
                    display_name = client_id

                self.client_combo.addItem(display_name, client_id)
                row = self.client_combo.count() - 1
                self.client_combo.setItemData(row, names[-1][1], ROLE_NAME)
                ui = (config or {}).get("ui_settings") or {}
                colour = str(ui.get("custom_color") or "")
                if QColor.isValidColorName(colour):
                    self.client_combo.setItemData(row, colour, ROLE_COLOUR)
                logger.debug(f"Added client: {client_id}")

            # The remembered client; failing that the only one; failing that
            # none, and the packer chooses (spec 2026-10-08 section 6.6).
            last_client = self.settings.value("last_client")
            index = self.client_combo.findData(last_client) if last_client else -1
            if index < 0 and len(clients) == 1:
                index = 0
            self.client_combo.setCurrentIndex(index)
            self.client_combo.refit()
            logger.info(f"Client at startup: {self.client_combo.currentData()}")

            logger.info(f"Loaded {len(clients)} clients")
            self.work_list.set_clients(names)
            self.work_list.refresh()

        except Exception as e:
            logger.exception("Error loading clients")
            messages.notice(
                self, _("Error"), _("Failed to load clients:\n\n{detail}", detail=str(e))
            )

        finally:
            self.client_combo.blockSignals(False)
            self._sync_client_state()

        # Trigger selection if there's a valid item
        if self.client_combo.currentData():
            self.on_client_changed(self.client_combo.currentIndex())

    def _sync_client_state(self):
        """Enable or disable what needs a client (spec 2026-10-08 section 6.6)."""
        chosen = bool(self.current_client_id)
        self.sidebar.set_client_chosen(chosen)
        self.command_bar.set_client_chosen(chosen)
        if not chosen:
            # Every page draws "Choose a client"; Packing is the one to be on.
            self.session_tabs.setCurrentIndex(PAGE_PACKING)
        self._sync_shell()

    def _sync_shell(self):
        self.session_tabs.bridge.set_shell(
            client=bool(self.current_client_id),
            # With none, the selector's one item is "(No clients available)",
            # whose data is None. Not isEnabled(): an open session disables it.
            clients=self.client_combo.itemData(0) is not None,
            server_down=self._connection_state == "down",
        )
        self._sync_sessions_context()

    def _sync_sessions_context(self):
        """Tell Sessions which session is open on this PC and whether the
        server answers: both decide what a row's action is (section 5.5)."""
        open_key = ""
        if self.logic is not None and self.current_session_path:
            open_key = session_key({
                "session_id": Path(self.current_session_path).name,
                "packing_list_name": self.current_packing_list or "",
            })
        self.sessions.set_context(open_key, self._connection_state == "down")

    def on_client_changed(self, index: int):
        """
        Handle client selection change.

        Args:
            index: Index of selected item in combo box
        """
        client_id = self.client_combo.currentData()

        if self.logic is not None and client_id != self.current_client_id:
            # A list is open: its stats, registry entry and SKU mappings belong
            # to its client, so the picker holds still until it ends (AUDIT-02-6).
            self.client_combo.blockSignals(True)
            self.client_combo.setCurrentIndex(
                self.client_combo.findData(self.current_client_id)
            )
            self.client_combo.blockSignals(False)
            return

        if not client_id:
            logger.debug("No valid client selected")
            self.current_client_id = None
            self._sync_client_state()
            return

        logger.info(f"Client changed to: {client_id}")

        self.current_client_id = client_id
        self._close_failure()
        # A filtered To pack follows the client: the path names one, not two.
        if self._list_filter_client and self._list_filter_client != client_id:
            self._list_filter_client = client_id
            self.command_bar.set_filter_client(client_id)
            self.work_list.set_filter(client_id, self.search_input.text())

        # Save as last selected client
        self.settings.setValue("last_client", client_id)

        logger.debug(f"Current client set to: {client_id}")

        # Sessions has no picker of its own (Bundle 6): the command bar's is
        # the only one, so it has to push the change.
        self.sessions.load_client(client_id)
        self._sync_client_state()

    def flash_border(self, color: str):
        """Flash the order document's edge with the scan's outcome.

        Args:
            color (str): "green", "red" or "orange". Anything else raises --
                a silently-passed-through value would emit a role no CSS rule
                matches, and would sail past style_lint.
        """
        self.packer_mode_widget.flash_scan(color)

    def check_connection(self):
        """Ask the server once, off the UI thread (a dead share can block for
        the whole timeout). One check at a time."""
        if self._connection_state == "checking":
            return
        self._connection_was_down = self._connection_state == "down"
        self._set_connection_state("checking")
        self._start_connection_check()

    def poll_connection(self):
        """check_connection() without the "Reconnecting…" card: the timer, and
        a failed save, ask while the packer is working."""
        if self._connection_state == "checking" or self._polling:
            return
        self._polling = True
        self._connection_was_down = self._connection_state == "down"
        self._start_connection_check()

    def _start_connection_check(self):
        path = str(self.profile_manager.base_path)
        timeout = self.profile_manager.connection_timeout

        def run():
            reachable = test_path_reachable(path, timeout)
            try:
                self._connection_checked.emit(reachable)
            except RuntimeError:
                pass  # the window closed while the check ran

        threading.Thread(target=run, name="connection-check", daemon=True).start()

    def _on_connection_checked(self, reachable: bool):
        self._polling = False
        if reachable:
            self._set_connection_state("ok")
            if self._connection_was_down:
                self._toast(
                    _(
                        "Server connected again · {path}",
                        path=self.profile_manager.base_path,
                    )
                )
            return
        if not self._connection_was_down:
            # The time we found out; when the server stopped is not knowable.
            self._connection_down_since = datetime.now().astimezone().strftime("%H:%M")
        self._set_connection_state("down")

    def _on_save_failed(self, failed: bool):
        if failed:
            self.poll_connection()

    def _set_connection_state(self, state: str):
        self._connection_state = state
        path = str(self.profile_manager.base_path)
        down = state == "down"
        self.sidebar.set_connection(state, path)
        if down:
            self.connection_banner.set_outage(path, self._connection_down_since)
        # Both: the tests and the render read the banner, the layout reads the row.
        self.connection_banner.setVisible(down)
        self._banner_row.setVisible(down)
        self.command_bar.set_server_reachable(not down)
        self._sync_shell()
        self.work_list.set_server_down(down)

    def _open_connection_settings(self):
        """Open the Server Connection settings dialog."""
        config_fallback = self.profile_manager.config.get(
            "Network", "FileServerPath", fallback=None
        )
        ConnectionSettingsDialog(
            self, "PackingTool", "FULFILLMENT_SERVER_PATH", config_fallback
        ).exec()

    def open_sku_mapping(self) -> None:
        """The sidebar's SKU mapping: the full-window page for the current client."""
        if not self.current_client_id:
            return  # the sidebar's item is disabled until a client is chosen
        client_id = self.current_client_id
        label = self.client_combo.currentText()
        self._open_setup(lambda: self.setup_pages.show_mapping(client_id, label))

    def _on_mapping_saved(self, mapping: dict) -> None:
        """A Save on the mapping page: the open session matches by it at once."""
        if self.logic:
            self.logic.set_sku_map(mapping)

    def _start_heartbeat_timer(self):
        """Start timer to update session lock heartbeat."""
        if hasattr(self, "heartbeat_timer"):
            self.heartbeat_timer.stop()

        self.heartbeat_timer = QTimer(self)
        self.heartbeat_timer.timeout.connect(self._heartbeat_tick)
        self.heartbeat_timer.start(60000)  # 60 seconds
        logger.debug("Heartbeat timer started")

    def _heartbeat_tick(self):
        """The timer's heartbeat, off the UI thread.

        On an unreachable share a renewal can block for many seconds; on the UI
        thread that froze the packing screen with it (AUDIT-02-8).
        """
        if self._heartbeat_busy or not (self.logic and getattr(self, "current_work_dir", None)):
            return
        work_dir = Path(self.current_work_dir)
        self._heartbeat_busy = True

        def run():
            try:
                if self._renew_lock(work_dir):
                    self._heartbeat_lost.emit(str(work_dir))  # queued to the UI thread
            finally:
                self._heartbeat_busy = False

        threading.Thread(target=run, name="heartbeat", daemon=True).start()

    def _on_heartbeat_lost(self, work_dir: str):
        current = getattr(self, "current_work_dir", None)
        if self.logic and current and Path(current) == Path(work_dir):
            self._on_lock_lost(Path(work_dir))

    def _renew_lock(self, work_dir: Path) -> bool:
        """Renew the session lock. True when another PC has taken it (spec B3)."""
        try:
            with self._lock_io:
                if self.lock_manager.update_heartbeat(work_dir):
                    logger.debug("Lock heartbeat updated")
                    return False
                return self.lock_manager.owns_lock(work_dir) is False
        except Exception:
            logger.exception("Failed to update heartbeat")
            return False

    def _on_lock_lost(self, work_dir: Path):
        """Another PC holds this list's lock: stop writing, then leave it.

        In Packer Mode the page says so and blocks (frame 6j), and the session
        is torn down when the packer exits. On any other page: teardown, then
        a message box, as before. A quick map counts as Packer Mode.
        """
        _locked, info = self.lock_manager.is_locked(work_dir)
        holder = (info or {}).get("locked_by") or "Another PC"
        holder_name = (info or {}).get("locked_by") or _("Another PC")
        list_name = getattr(self, "current_packing_list", None) or work_dir.name
        logger.error(f"Session lock lost to {holder}: {work_dir}")
        self.logic.stop_writing()
        if self._progress_publisher is not None:
            self._progress_publisher.stop()
        widget = self.packer_mode_widget
        # A quick map is Packer Mode with a page over it (ADR 0004): the page
        # goes, and the packer lands on the panel.
        in_quick_map = self._setup_showing() and self._setup_return is widget
        # Not while it is leaving: the panel would paint on a page about to be
        # covered, and the packer would land on a dead session with no word.
        if (
            self.stacked_widget.currentWidget() is widget or in_quick_map
        ) and not self._leaving_packer_mode:
            # The lock is gone and stays gone: nothing left to renew, and a
            # second report must not land on the panel.
            if hasattr(self, "heartbeat_timer"):
                self.heartbeat_timer.stop()
            self.packer_mode_widget.show_takeover(holder_name, list_name)
            if in_quick_map:
                self._leave_setup()
            return
        self._teardown_session()
        messages.notice(
            self,
            _("This list is open on another PC"),
            _(
                "{holder} has taken over {list_name}. This PC has stopped packing it "
                "so the two don't overwrite each other's progress. Orders packed here "
                "up to now are saved.",
                holder=holder_name,
                list_name=list_name,
            ),
        )

    def _on_start_step(self, step: int):
        """Frame 3b: the worker says which step it is on.

        The signal is queued from the worker's thread, so it can arrive after
        the start has already ended. Only an opening session takes a step.
        """
        bridge = self.session_tabs.bridge
        session = bridge.session
        if session.get("state") == "opening":
            bridge.set_session(
                session_payload(
                    "opening",
                    list_name=session.get("list", ""),
                    session_id=session.get("id", ""),
                    step=step,
                )
            )

    def _show_start_failure(self, title: str, text: str, list_name: str):
        """Frame 3c: a session that did not open says why, on the Packing page."""
        self.session_tabs.bridge.set_session(
            session_payload("failed", list_name=list_name, title=title, text=text)
        )
        self._push_pages()
        self.session_tabs.setCurrentIndex(PAGE_PACKING)

    def _retry_start(self):
        if self._last_start is not None:
            self._start_or_resume_from_browser(**self._last_start)

    def _close_failure(self):
        if self.session_tabs.bridge.session.get("state") == "failed":
            self.session_tabs.bridge.set_session(session_payload())
            # Another PC may have the list now: the rows should say so.
            self.work_list.refresh()

    def _cleanup_failed_session_start(self):
        """
        Clean up resources after failed session start.
        Extracted to avoid code duplication in exception handlers.
        """
        self._close_progress_publisher()

        # Stop heartbeat timer if running
        if hasattr(self, "heartbeat_timer") and self.heartbeat_timer:
            try:
                self.heartbeat_timer.stop()
                logger.debug("Heartbeat timer stopped in cleanup")
            except Exception as timer_error:
                logger.warning(f"Failed to stop heartbeat timer: {timer_error}")

        # Release lock if acquired
        if hasattr(self, "current_work_dir") and self.current_work_dir:
            try:
                with self._lock_io:
                    released = self.lock_manager.release_lock(Path(self.current_work_dir))
                if released:
                    logger.info(f"Lock released during cleanup: {self.current_work_dir}")
                else:
                    logger.warning(f"Lock not released: .session.lock left in {self.current_work_dir}")
            except Exception as lock_error:
                logger.warning(f"Failed to release lock: {lock_error}")

        # Clear state
        if hasattr(self, "logic") and self.logic:
            self.logic = None

        # Clear instance variables
        if hasattr(self, "current_work_dir"):
            self.current_work_dir = None
        if hasattr(self, "current_session_path"):
            self.current_session_path = None
        if hasattr(self, "current_packing_list"):
            self.current_packing_list = None
        if hasattr(self, "packing_data"):
            self.packing_data = None

        # A failed start may be the server going away: find out, so the
        # sidebar and the banner say so (spec 2026-10-08 section 6.5).
        self.check_connection()

    def closeEvent(self, event: QCloseEvent):
        """
        Handle application close event - ensure clean shutdown.

        This method is called when:
        - User clicks X button
        - User presses Alt+F4
        - Application receives SIGTERM
        - System shutdown initiated

        Critical for multi-PC warehouse deployment:
        - Releases session locks immediately
        - Stops heartbeat timers
        - Saves session state
        - Prevents 2-minute stale lock timeout

        Args:
            event: Qt close event
        """
        if self._starting:
            # The start worker is still running; closing now would leave its
            # thread and the lock behind. The start ends in seconds.
            event.ignore()
            return
        if self._setup_showing() and self.setup_pages.dirty():
            # Unsaved mappings: the page asks, and the window stays
            # (spec 2026-10-09 section 6.6).
            event.ignore()
            self.setup_pages.ask_leave()
            return
        if self.logic and not self._confirm_saved_before_leaving():
            event.ignore()
            return
        if self.logic and self.logic.writing_stopped:
            messages.notice(
                self,
                _("This list is open on another PC"),
                _("Another PC has taken this list over. The last scans here were not saved."),
            )
        logger.info("Application closing, performing cleanup...")

        try:
            from shared.theme import save_window_geometry

            try:
                save_window_geometry(self, self._geometry_settings)
            except Exception as e:
                logger.warning(f"Failed to save window geometry: {e}")

            # 1. Stop heartbeat timer (prevents lock updates during cleanup)
            if hasattr(self, "heartbeat_timer") and self.heartbeat_timer:
                try:
                    self.heartbeat_timer.stop()
                    logger.info("Heartbeat timer stopped")
                except Exception as e:
                    logger.warning(f"Failed to stop heartbeat timer: {e}")

            # 2. The state is saved (or given up) above; stop the writer
            # before the lock goes, so nothing is written after it.
            if hasattr(self, "logic") and self.logic:
                try:
                    self._close_progress_publisher()  # flush the last packed orders to the registry
                except Exception as e:
                    logger.warning(f"Failed to publish packing progress: {e}")
                try:
                    self._close_logic()
                except Exception as e:
                    logger.warning(f"Failed to stop the state writer: {e}")

            # 3. Release lock on current work directory
            if hasattr(self, "current_work_dir") and self.current_work_dir:
                try:
                    with self._lock_io:
                        released = self.lock_manager.release_lock(Path(self.current_work_dir))
                    if released:
                        logger.info(f"Lock released: {self.current_work_dir}")
                    else:
                        logger.warning(f"Lock not released: .session.lock left in {self.current_work_dir}")
                except Exception as e:
                    logger.warning(f"Failed to release lock: {e}")

            # 4. Stop the work list and the Sessions timer; let their workers end
            try:
                self.work_list.shutdown()
            except Exception as e:
                logger.warning(f"Failed to stop the work list: {e}")
            try:
                self.sessions.shutdown()
            except Exception as e:
                logger.warning(f"Failed to stop the Sessions page: {e}")

            logger.info("Application cleanup completed successfully")

        except Exception:
            # Log but don't prevent shutdown
            logger.exception("Error during application cleanup")

        # Always accept the event (allow application to close)
        event.accept()

    def start_shopify_packing_session(
        self,
        packing_list_path: Path,
        work_dir: Path,
        session_path: Path,
        client_id: str,
        packing_list_name: str,
        take_over: dict | None = None,
    ) -> bool:
        """
        Start packing session for Shopify packing list (new or resumed).

        This method handles BOTH:
        - Resuming interrupted sessions (from Session Browser)
        - Starting new sessions (from the Session Browser page)

        Args:
            packing_list_path: Path to packing list JSON file
            work_dir: Path to work directory (packing/{list_name}/)
            session_path: Path to session directory (Sessions/CLIENT_X/2025-XX-XX_X/)
            client_id: Client identifier
            packing_list_name: Name of the packing list
            take_over: The stale lock the packer agreed to take over (frame 7c), or None

        Returns:
            bool: True if session started successfully, False otherwise
        """
        # The start spins the event loop while its worker runs, and nothing
        # modal is up any more: a second start must not get in under it.
        if self._starting:
            return False
        self._starting = True
        try:
            logger.info(f"Starting Shopify packing session: {packing_list_path}")
            logger.info(f"Work directory: {work_dir}")
            logger.info(f"Session path: {session_path}")

            pages = self.session_tabs.bridge
            pages.set_session(
                session_payload(
                    "opening",
                    list_name=packing_list_name,
                    session_id=session_path.name,
                    step=1,
                )
            )
            # The lock is taken on this thread: let the page hear about step 1.
            QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)

            # 1. Validate packing list file exists
            if not packing_list_path.exists():
                raise FileNotFoundError(f"Packing list not found: {packing_list_path}")

            # 2. Store session state
            self.current_session_path = str(session_path)
            self.current_packing_list = packing_list_name
            self.current_work_dir = str(work_dir)

            # 3. Acquire the lock on the work directory
            success, error_msg, taken_from = self._acquire_lock(
                client_id, work_dir, take_over
            )
            if not success:
                raise RuntimeError(error_msg)

            logger.info(f"Lock acquired on {work_dir}")

            # 4. Start heartbeat timer
            self._start_heartbeat_timer()
            logger.info("Heartbeat timer started")

            # 5 & 7. Initialize PackerLogic + load packing list in background thread
            # so the UI stays responsive and the page names the step it is on (frame 3b).
            start_worker = SessionStartWorker(
                client_id=client_id,
                profile_manager=self.profile_manager,
                work_dir=work_dir,
                packing_list_path=packing_list_path,
                parent=self,
            )
            start_worker.step.connect(self._on_start_step)
            start_worker.start()
            # No clicks or keys until the session is open or has failed: the
            # bar, the rail and the client selector are all live under 3b.
            while not start_worker.wait(50):
                QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)

            if start_worker.error is not None:
                raise start_worker.error

            self.logic = start_worker.logic
            order_count = start_worker.order_count
            list_name = start_worker.list_name

            self.logic.set_worker(self.current_worker_id, self.current_worker_name)

            # 6. Connect signals (must happen on main thread after moveToThread)
            self.logic.item_packed.connect(self._on_item_packed)
            self.logic.all_orders_complete.connect(self._on_all_orders_complete)
            self.logic.save_failed.connect(self.packer_mode_widget.set_unsaved)
            self.logic.save_failed.connect(self._on_save_failed)
            self.logic.set_write_guard(
                partial(self.lock_manager.owns_lock, Path(self.current_work_dir))
            )

            logger.info(f"Loaded {order_count} orders from packing list")

            # 8. Set minimal packing data for UI
            self.packing_data = {
                "list_name": list_name,
                "total_orders": order_count,
                "orders": [],  # Don't duplicate data - PackerLogic has it
            }

            # 9. Update session metadata
            if hasattr(self.session_manager, "update_session_metadata"):
                try:
                    self.session_manager.update_session_metadata(
                        self.current_session_path,
                        self.current_packing_list,
                        "in_progress",
                        completed_orders=self.logic.restored_by_list,
                    )
                except Exception as e:
                    logger.warning(f"Could not update session metadata: {e}")
                # Fulfilment must not read an open order as packed. Every open
                # one, so that a removal that failed last time is tried again.
                for order in list(self.logic.session_packing_state.get("in_progress", {})):
                    try:
                        self.session_manager.remove_packed_order(
                            self.current_session_path, self.current_packing_list, order
                        )
                    except Exception as e:
                        logger.warning(f"Could not take {order} out of session_info.json: {e}")

            # 9b. Register session start in registry (enables fast browser loading)
            try:
                _reg_total_items = 0
                if self.logic and self.logic.processed_df is not None:
                    _reg_total_items = int(
                        pd.to_numeric(
                            self.logic.processed_df["Quantity"], errors="coerce"
                        )
                        .fillna(0)
                        .sum()
                    )
                self.registry_manager.register_session_start(
                    client_id=client_id,
                    session_id=session_path.name,
                    packing_list_name=packing_list_name,
                    worker_id=self.current_worker_id,
                    worker_name=self.current_worker_name,
                    pc_name=os.environ.get("COMPUTERNAME", "Unknown"),
                    total_orders=order_count,
                    total_items=_reg_total_items,
                    work_dir=str(work_dir),
                    session_path=str(session_path),
                    completed_orders=len(
                        self.logic.session_packing_state.get("completed_orders", [])
                    ),
                    skipped_orders=len(
                        self.logic.session_packing_state.get("skipped_orders", [])
                    ),
                )
            except Exception as _e:
                logger.warning(f"Registry update (session start) failed: {_e}")

            self._progress_publisher = ProgressPublisher(
                self.session_manager,
                getattr(self, "registry_manager", None),
                client_id,
                str(session_path),
                packing_list_name,
                may_write=partial(self.lock_manager.owns_lock, Path(self.current_work_dir)),
            )

            # 10. A clean Packer Mode document; enable_packing_mode pushes the pages
            self._open_packer_document()

            # 11. Update UI state
            if taken_from:
                self._toast(
                    _(
                        "Took over {session} from {pc}.",
                        session=session_path.name,
                        pc=taken_from,
                    )
                )
            else:
                self._toast(
                    _(
                        "Loaded {count} orders from {packing_list}.",
                        count=order_count,
                        packing_list=packing_list_name,
                    )
                )
            if self.logic.list_changes:
                self._toast(list_changes_text(self.logic.list_changes), role="info")

            # 12. Enable packing UI
            self.enable_packing_mode()

            logger.info("Shopify packing session started successfully")
            return True

        except Exception as e:
            # Every failed start is frame 3c, with its own sentence
            # (gui.app_bridge.start_failure); no message box.
            logger.exception("Session start failed")
            self._cleanup_failed_session_start()
            title, text = start_failure(e, packing_list_name)
            self._show_start_failure(title, text, packing_list_name)
            return False
        finally:
            self._starting = False

    def end_session(self):
        """End the open list: save its report, summary, stats and progress, then tear down.

        Report: current_work_dir/reports/packing_completed.xlsx.
        """
        if not getattr(self, "current_work_dir", None):
            logger.warning("end_session called but no active session found")
            return

        # Before anything else is written: an end with unsaved scans is the
        # packer's decision, not ours.
        if self.logic and not self._confirm_saved_before_leaving():
            return
        if not self.logic:  # taken over by another PC while we waited
            return
        if self.logic.writing_stopped:
            # Another PC owns the list: none of the end-of-session writes are ours.
            self._on_lock_lost(Path(self.current_work_dir))
            return
        if self.logic:
            logic = self.logic
            # The report and the check below must be of the list as it is now.
            logic.refresh_list()
            self._report_list_check(ending=True)
            if self.logic is not logic or logic.writing_stopped:
                return
            body = end_check_text(logic.end_check())
            if body and not self._ask_end(body):
                self.packer_mode_widget.resume_after_complete()
                self.packer_mode_widget.set_focus_to_scanner()
                return
            # Taken over while the box was open: nothing below is ours to write.
            if self.logic is not logic or logic.writing_stopped:
                return

        try:
            report_dir = Path(self.current_work_dir) / "reports"
            report_dir.mkdir(exist_ok=True, parents=True)
            output_path = str(report_dir / "packing_completed.xlsx")
            logger.info(f"Saving session report to: {output_path}")

            # Generate status map from session packing state
            completed_orders_set = set(
                self.logic.session_packing_state.get("completed_orders", [])
            )
            in_progress_orders = self.logic.session_packing_state.get("in_progress", {})

            final_df = self.logic.packing_list_df.copy()

            # Add Status column
            final_df["Status"] = final_df["Order_Number"].apply(
                lambda x: (
                    "Completed"
                    if x in completed_orders_set
                    else ("In Progress" if x in in_progress_orders else "New")
                )
            )

            # Add Completed At column: when each order was packed (AUDIT-01-5)
            packed_at = {
                o["order_number"]: _local_stamp(o.get("completed_at"))
                for o in self.logic.completed_orders_metadata
            }
            final_df["Completed At"] = final_df["Order_Number"].apply(
                lambda x: packed_at.get(x, "") if x in completed_orders_set else ""
            )

            with (
                atomic_path(output_path) as temp_path,
                pd.ExcelWriter(temp_path, engine="openpyxl") as writer,
            ):
                final_df.to_excel(writer, index=False, sheet_name="Sheet1")
                worksheet = writer.sheets["Sheet1"]
                green_fill = PatternFill(
                    start_color="C6EFCE", end_color="C6EFCE", fill_type="solid"
                )
                status_col_idx = final_df.columns.get_loc("Status") + 1

                for row_idx, row in enumerate(
                    worksheet.iter_rows(min_row=2, max_row=worksheet.max_row)
                ):
                    status_cell = worksheet.cell(row=row_idx + 2, column=status_col_idx)
                    if status_cell.value == "Completed":
                        for cell in row:
                            cell.fill = green_fill

            stats_missing = False
            # Generate session summary + record stats in background thread so the
            # UI stays responsive while writing to the (potentially slow) file server.
            if self.logic:
                _summary_path = os.path.join(
                    self.current_work_dir, "session_summary.json"
                )
                _session_type = "shopify"

                # --- Gather all stats data on the main thread (fast, no server I/O) ---
                # Stats get what this run added: a list ended, resumed and ended
                # again must not be counted twice (AUDIT-01-2).
                _start_time = self.logic.run_started_at
                _end_time = datetime.now().astimezone()
                _packed_orders = self.logic.packed_order_numbers()
                # What session_info.json records for this list: the same rule as
                # packing_state.json and the registry (snapshot finding 2.1).
                _list_status = "completed" if self.logic.all_orders_packed() else "incomplete"
                _new_orders = [
                    o for o in _packed_orders if o not in self.logic.stats_recorded_orders
                ]
                _in_progress_orders = len(
                    self.logic.session_packing_state.get("in_progress", {})
                )
                _new_meta = [
                    o for o in self.logic.completed_orders_metadata
                    if o["order_number"] in _new_orders
                ]

                _total_orders, _total_items = 0, 0
                try:
                    if self.logic.processed_df is not None:
                        _total_orders = len(
                            self.logic.processed_df["Order_Number"].unique()
                        )
                        _total_items = int(
                            pd.to_numeric(
                                self.logic.processed_df["Quantity"], errors="coerce"
                            ).sum()
                        )
                except Exception:
                    logger.exception("Error calculating totals")

                _session_id = derive_session_id(
                    getattr(self, "current_session_path", "")
                )
                _pl_path_str = (
                    getattr(self, "current_packing_list", "Unknown") or "Unknown"
                )

                _duration_seconds = int((_end_time - _start_time).total_seconds())
                _shares = orders_by_worker(_new_meta, self.current_worker_id, self.current_worker_name)
                # Orders with no metadata (an old state file) go to whoever ends.
                _loose = [n for n in _new_orders if not any(n in s["numbers"] for s in _shares)]
                if _loose:
                    _shares += orders_by_worker(
                        [{"order_number": n} for n in _loose],
                        self.current_worker_id, self.current_worker_name,
                    )
                if len(_shares) == 1:
                    _shares[0]["seconds"] = _duration_seconds  # one packer: the whole run is theirs
                elif not _shares and not self.logic.stats_recorded_orders:
                    # Nothing packed yet: the run still counts for whoever ends it.
                    _shares = [{
                        "worker_id": self.current_worker_id, "worker_name": self.current_worker_name,
                        "orders": 0, "items": 0, "seconds": _duration_seconds, "numbers": [],
                    }]
                _recorded: set[str] = set()
                _stats_recorded = threading.Event()

                # Capture non-Qt references for the closure
                _logic_ref = self.logic
                _client_id = self.current_client_id
                _worker_id = self.current_worker_id
                _worker_name = self.current_worker_name
                _stats_mgr = self.stats_manager
                _worker_mgr = self.worker_manager
                _sess_mgr = self.session_manager
                _cur_sess_path = getattr(self, "current_session_path", None)
                _cur_pack_list = getattr(self, "current_packing_list", None)
                _registry_mgr = getattr(self, "registry_manager", None)

                # Close the progress publisher first: its last "in_progress"
                # write must land before _do_slow_writes' final status.
                self._close_progress_publisher()
                # Shares whose orders the global stats took, and whose worker's
                # numbers are written too: what a retry skips.
                _taken: set[int] = set()
                _credited: set[int] = set()

                def _write_stats() -> bool:
                    """Write every share not written yet. True when none is left.

                    A worker's numbers are written only after the global stats
                    took those orders.
                    """
                    for index, share in enumerate(_shares):
                        if index not in _taken:
                            try:
                                _stats_mgr.record_packing(
                                    client_id=_client_id,
                                    session_id=_session_id,
                                    worker_id=share["worker_id"],
                                    orders_count=share["orders"],
                                    items_count=share["items"],
                                    metadata={
                                        "duration_seconds": share["seconds"],
                                        "packing_list_name": os.path.basename(_pl_path_str),
                                        "started_at": _start_time.isoformat(),
                                        "completed_at": _end_time.isoformat(),
                                        "total_orders": _total_orders,
                                        "in_progress_orders": _in_progress_orders,
                                        "session_type": _session_type,
                                        "user_name": os.environ.get("USERNAME", "Unknown"),
                                        "worker_name": share["worker_name"],
                                        "pc_name": os.environ.get("COMPUTERNAME", "Unknown"),
                                    },
                                )
                            except Exception:
                                logger.exception("record_packing failed")
                                continue
                            _taken.add(index)
                            _recorded.update(share["numbers"])
                            _stats_recorded.set()
                            logger.info(f"Recorded {share['orders']} orders, {share['items']} items to stats")
                        if index not in _credited:
                            try:
                                if share["worker_id"]:
                                    _worker_mgr.update_worker_stats(
                                        worker_id=share["worker_id"],
                                        sessions=1,
                                        orders=share["orders"],
                                        items=share["items"],
                                        duration_seconds=share["seconds"],
                                        session_id=_session_id,
                                    )
                                    logger.info(f"Updated worker stats for {share['worker_name']}")
                            except Exception:
                                logger.exception("update_worker_stats failed")
                                continue
                            _credited.add(index)
                    return len(_credited) == len(_shares)

                def _do_slow_writes():
                    # 0. Wait for the pending state write. On the worker, not
                    # the UI thread: a slow share must not freeze the window.
                    # It finishes before every write below.
                    try:
                        _logic_ref.wait_saved()
                    except Exception:
                        logger.exception("flush before session end failed")

                    # 1. Save session summary
                    try:
                        _logic_ref.save_session_summary(
                            summary_path=_summary_path,
                            worker_id=_worker_id,
                            worker_name=_worker_name,
                            session_type=_session_type,
                        )
                        logger.info(f"Session summary saved to: {_summary_path}")
                    except Exception as exc:
                        logger.exception("save_session_summary failed")
                        try:
                            from shared.atomic_write import atomic_write_json
                            from shared.metadata_utils import get_current_timestamp

                            _minimal = {
                                "version": "1.3.0",
                                "session_id": _logic_ref.session_id
                                if _logic_ref
                                else "unknown",
                                "session_type": _session_type,
                                "client_id": _client_id,
                                "worker_id": _worker_id,
                                "worker_name": _worker_name,
                                "completed_at": get_current_timestamp(),
                                "error": str(exc),
                            }
                            atomic_write_json(
                                _summary_path, _minimal, indent=2, ensure_ascii=False
                            )
                        except Exception as minimal_exc:
                            logger.debug(
                                f"Failed to write minimal session summary fallback: {minimal_exc}"
                            )

                    # 2 & 3. Record to stats, then worker stats
                    _write_stats()

                    # 4. Update session metadata
                    try:
                        if _cur_sess_path and _cur_pack_list:
                            _sess_mgr.update_session_metadata(
                                _cur_sess_path,
                                _cur_pack_list,
                                _list_status,
                                completed_orders=_packed_orders,
                            )
                            logger.info(f"Updated session metadata to '{_list_status}'")
                    except Exception as exc:
                        logger.warning(f"update_session_metadata failed: {exc}")

                    # 5. Update session registry with completed status + metrics
                    try:
                        if (
                            _registry_mgr
                            and _client_id
                            and _cur_sess_path
                            and _cur_pack_list
                        ):
                            with open(_summary_path, "r", encoding="utf-8") as _f_reg:
                                _reg_summary = json.load(_f_reg)
                            _session_id_reg = Path(_cur_sess_path).name
                            _registry_mgr.register_session_complete(
                                _client_id,
                                _session_id_reg,
                                _cur_pack_list,
                                _reg_summary,
                            )
                            logger.info("Registry updated with session completion")
                    except Exception as exc:
                        logger.warning(
                            f"Registry update (session complete) failed: {exc}"
                        )

                # Show progress dialog while writes happen in background
                _end_progress = QProgressDialog(_("Saving session…"), None, 0, 0, self)
                _end_progress.setWindowTitle(_("Please Wait"))
                _end_progress.setWindowModality(Qt.WindowModal)
                _end_progress.setCancelButton(None)
                _end_progress.setMinimumDuration(0)
                _end_progress.setValue(0)
                _end_progress.show()
                QApplication.processEvents()

                _end_worker = SessionEndWorker(_do_slow_writes, self)
                _end_worker.start()
                while not _end_worker.wait(50):
                    QApplication.processEvents()
                _end_progress.close()

                if _end_worker.error:
                    logger.error(
                        f"Session end writes had an error: {_end_worker.error}"
                    )
                # The list cannot be ended twice, so this is the last chance.
                def _still_ours() -> bool:
                    return self.logic is _logic_ref and not _logic_ref.writing_stopped

                def _keep_recorded():
                    # On disk before any question: a crash or a takeover while
                    # it is open must not count these orders again.
                    if _stats_recorded.is_set() and _still_ours():
                        _logic_ref.stats_recorded_orders = list(
                            dict.fromkeys(_logic_ref.stats_recorded_orders + [n for n in _packed_orders if n in _recorded])
                        )
                        _logic_ref.schedule_save()  # _teardown_session waits for it

                _keep_recorded()
                stats_missing = len(_credited) != len(_shares)
                _lock_dir = Path(self.current_work_dir) if stats_missing else None
                while stats_missing and self._ask_stats_retry():
                    owner = self.lock_manager.owns_lock(_lock_dir) if _still_ours() else False
                    if owner is False:  # the new owner's End records them
                        break
                    if owner:
                        stats_missing = not self._write_off_ui_thread(_write_stats)
                        _keep_recorded()

            # A path has no spaces to wrap at, and was cut off in the toast.
            shown_path = re.sub(r"([\\/])", "\\1\u200b", str(output_path))
            ended = _("Session ended. Report saved to {path}", path=shown_path)
            if stats_missing:
                ended += " " + _("Statistics were not saved.")
            self._toast(ended)

        except Exception as e:
            # Neutral title: this can fire after the report was already saved.
            messages.notice(
                self,
                _("Session end failed"),
                _("Could not finish ending the session:\n\n{detail}", detail=str(e)),
            )
            logger.exception("Error during end_session")
            self.check_connection()

        self._teardown_session()

    def _write_off_ui_thread(self, write) -> bool:
        """Run `write` on a worker behind "Saving session…". True when it said so."""
        done = []
        worker = SessionEndWorker(lambda: done.append(write()), self)
        worker.start()
        if not worker.wait(300):
            progress = QProgressDialog(_("Saving session…"), None, 0, 0, self)
            progress.setWindowTitle(_("Please Wait"))
            progress.setWindowModality(Qt.WindowModal)
            progress.setCancelButton(None)
            progress.setMinimumDuration(0)
            progress.setValue(0)
            progress.show()
            while not worker.wait(50):
                QApplication.processEvents()
            progress.close()
        return bool(done and done[0])

    def _ask_stats_retry(self) -> bool:
        """The statistics would not save at End session: try again, or end without."""
        choice = messages.ask(
            self,
            title=_("Statistics not saved"),
            body=_(
                "This session's statistics could not be saved. Close any program that "
                "has a statistics file open, check the server connection, then try again."
            ),
            choices=[
                messages.Choice("skip", _("End without statistics"), "danger", left=True),
                messages.Choice("retry", _("Try again"), "primary"),
            ],
            default="retry",
            escape="retry",
        )
        return choice != "skip"

    def _wait_for_state_write(self, logic) -> bool:
        """Wait for the pending state write off the UI thread. True: all on disk."""
        return self._write_off_ui_thread(logic.wait_saved)

    def _ask_unsaved(self) -> str:
        """The packer's choice when the state will not save: retry, leave or stay."""
        return messages.ask(
            self,
            title=_("Progress not saved"),
            body=_("The last scans are not on the server yet. If you leave now, they are lost."),
            choices=[
                messages.Choice("leave", _("Leave without saving"), "danger", left=True),
                messages.Choice("stay", _("Stay here")),
                messages.Choice("retry", _("Try again"), "primary"),
            ],
            default="retry",
            escape="stay",
        )

    def _ask_end(self, body: str) -> bool:
        """The end-of-session check. Back to packing is the default, so a scan
        into the box ends nothing."""
        return bool(end_check_dialog(self, body).exec())

    def _confirm_saved_before_leaving(self) -> bool:
        """Save the open list before leaving it. False: the packer stays."""
        logic = self.logic
        while True:
            logic.schedule_save()
            if self._wait_for_state_write(logic):
                return True
            choice = self._ask_unsaved()
            if self.logic is not logic:  # torn down while the box was open
                return True
            if choice == "stay":
                return False
            if choice == "leave":
                logic.discard_unsaved()
                self._unsaved_accepted = True
                return True

    def _close_logic(self):
        """Stop the state writer while this PC still holds the lock."""
        accepted, self._unsaved_accepted = self._unsaved_accepted, False
        logic = self.logic
        if not logic:
            return
        if not self._wait_for_state_write(logic):
            if not accepted:
                messages.notice(
                    self,
                    _("Progress not saved"),
                    _(
                        "The last scans could not be saved to the server. "
                        "The session is ended, but the saved file may be missing them."
                    ),
                )
            logic.discard_unsaved()
            self._wait_for_state_write(logic)  # a write may still be in flight
        if self.logic is logic:
            logic.end_session_cleanup()
            self.logic = None

    def _teardown_session(self):
        """Stop the heartbeat, release the lock, drop the logic and return the UI to the session view.

        The tail of end_session(), and the whole of leaving a session whose lock was lost.
        """
        self._close_progress_publisher()  # idempotent: end_session() already closed it
        self._close_logic()

        # CRITICAL: Stop heartbeat timer and release lock
        if hasattr(self, "heartbeat_timer"):
            self.heartbeat_timer.stop()
            logger.debug("Heartbeat timer stopped")

        if hasattr(self, "current_work_dir") and self.current_work_dir:
            try:
                with self._lock_io:
                    released = self.lock_manager.release_lock(Path(self.current_work_dir))
                if released:
                    logger.info("Lock released")
                else:
                    logger.warning(f"Lock not released: .session.lock left in {self.current_work_dir}")
                    self._toast(
                        _(
                            "This list's lock could not be removed from {folder}. "
                            "Other PCs may still see it as open.",
                            folder=Path(self.current_work_dir).name,
                        ),
                        role="info",
                    )
            except Exception:
                logger.exception("Failed to release lock")

        # Clear Shopify session variables
        if hasattr(self, "current_work_dir"):
            self.current_work_dir = None
        if hasattr(self, "current_session_path"):
            self.current_session_path = None
        if hasattr(self, "current_packing_list"):
            self.current_packing_list = None
        if hasattr(self, "packing_data"):
            self.packing_data = None

        self.packer_mode_button.setEnabled(False)

        self._show_session(None)

        # Pushed even under Packer Mode: nothing of an ended session stays in
        # the document.
        self.session_tabs.bridge.set_session(session_payload())
        self._push_pages()

        if self.packer_mode_widget:
            self.packer_mode_widget.reset_for_new_session()

        self.work_list.refresh()

        # Return user to session view (avoids leaving a blank packer mode screen)
        if hasattr(self, "stacked_widget") and hasattr(self, "session_widget"):
            if self._setup_showing():
                # A setup page stays open, unsaved mappings and all (spec
                # 2026-10-09 section 4.4); it leaves for the shell when closed.
                self._setup_return = self.session_widget
            else:
                self._leave_packer_mode()

        logger.info("Session ended and all variables cleared")

    def _open_packer_document(self):
        """Give Packer Mode a clean document for the session just loaded.

        Runs at session start, so a session always opens clean however the
        last one ended. A resumed list opens on its real count.
        """
        state = self.logic.session_packing_state
        self.packer_mode_widget.reset_for_new_session()
        self.packer_mode_widget.set_path(
            self.client_combo.currentData(ROLE_NAME) or self.client_combo.currentText(),
            self.current_packing_list or "",
        )
        self.packer_mode_widget.update_session_progress(
            len(state.get("completed_orders", [])), len(self.logic.orders_data)
        )
        self.packer_mode_widget.set_item_counts(self.logic.session_item_counts)
        self.packer_mode_widget.set_collisions(self.logic.order_collisions())
        self.packer_mode_widget.set_waiting_source(self.logic.waiting_overview)
        self.packer_mode_widget.set_queue_source(self.logic.queue_overview)

    def switch_to_packer_mode(self):
        """Enter Packer Mode once the app document has painted itself empty.

        A hidden QWebEngineView keeps its last frame and shows it when it
        comes back. So the frame it keeps is the covered one, never orders
        that may be gone by then (ADR 0003): the document is told to draw
        nothing, and this waits for that paint, 150 ms at most.
        """
        if self._entering_packer_mode:
            return
        pages = self.session_tabs
        logic = self.logic
        # Now, not after the paint: by then a list exported again may have
        # finished the session, and its panel would be wiped.
        self.packer_mode_widget.resume_after_complete()

        def enter():
            self._entering_packer_mode = False
            if self.logic is not logic:  # taken over while the page painted
                self._show_shell()
                return
            self.stacked_widget.setCurrentWidget(self.packer_mode_widget)
            self.packer_mode_widget.resume_scanner()
            self.packer_mode_widget.set_focus_to_scanner()

        if pages.view.isVisible():
            self._entering_packer_mode = True
            pages.bridge.set_covered(True)
            when_painted(pages.bridge, enter)
        else:
            enter()

    def switch_to_session_view(self):
        """Switches the view back to the main session widget (tabbed interface)."""
        if self.packer_mode_widget.taken_over:
            # Another PC holds the list (frame 6j): there is no session left
            # here to come back to.
            self._teardown_session()
            return
        if self.logic:
            self.logic.clear_current_order()
        self.packer_mode_widget.clear_screen()
        self._leave_packer_mode()

    def _leave_packer_mode(self):
        """Leave Packer Mode once its page has painted what it was last sent.

        A hidden QWebEngineView keeps its last painted frame and shows it when
        it comes back, until a new one is ready. So the frame it keeps must be
        the cleared one: callers clear the page first, and this waits for the
        page's report (150 ms at most). The scanner is paused meanwhile, so a
        scan cannot open an order on a page about to be covered;
        switch_to_packer_mode gives it back.
        """
        widget = self.packer_mode_widget

        def switch():
            self._leaving_packer_mode = False
            self._show_shell()

        if self.stacked_widget.currentWidget() is widget and widget.isVisible():
            self._leaving_packer_mode = True
            widget.pause_scanner()
            when_painted(widget.bridge, switch)
        else:
            switch()

    def _restore_extras(self):
        """An order left with extras comes back with them: they still hold it open."""
        if not self.logic.current_extra_items:
            return
        self.packer_mode_widget.show_extras_panel(self.logic.current_extra_items)
        if all(s["packed"] >= s["required"] for s in self.logic.current_order_state):
            self.packer_mode_widget.show_notification(
                _("Review the extra items before this order can close"), "status_warning"
            )

    def on_scanner_input(
        self, text: str, confirmation_method: str = "scanned", row: int | None = None
    ):
        """
        Handles input from the barcode scanner in Packer Mode.

        This is the central callback for all barcode scans. It determines if
        the scan is for an order or a product SKU and routes the logic accordingly.

        Args:
            text (str): The decoded text from the barcode scanner.
            confirmation_method: "manual" for a hand confirm ("+1 by hand" or F4).
            row: The line a hand confirm was pressed on.
        """
        if self.logic.current_order_number is None:
            self.packer_mode_widget.end_hold()
        self.packer_mode_widget.update_raw_scan_display(text)
        self.packer_mode_widget.show_notification("", "transparent")

        if self.logic.current_order_number is None:
            # Before the lookup: a list exported again is what gets packed.
            if self.logic.refresh_list().status in ("withdrawn", "invalid"):
                self._report_list_check()
                return
            items, status = self.logic.start_order_packing(text)
            if status == "ORDER_LOADED":
                order_number_from_scan = self.logic.current_order_number
                order_metadata = self.logic.orders_data.get(
                    order_number_from_scan, {}
                ).get("metadata", {})
                self.packer_mode_widget.display_order(
                    items,
                    self.logic.current_order_state,
                    metadata=order_metadata,
                    sku_map=self.logic.sku_map,
                )
                count = len(items)
                self.packer_mode_widget.show_notification(
                    _n(
                        "Order {label} · {n} item",
                        "Order {label} · {n} items",
                        count,
                        label=order_label(order_number_from_scan),
                    ),
                    "status_info",
                )
                self._restore_extras()
                completed = len(
                    self.logic.session_packing_state.get("completed_orders", [])
                )
                self.packer_mode_widget.update_session_progress(
                    completed, len(self.logic.orders_data)
                )
                self._refresh_pages()
                _beep(1000, 120)
            elif status == "ORDER_ALREADY_COMPLETED":
                self._reopen_candidate = self.logic.matched_order(text)
                self.packer_mode_widget.show_notification(
                    _("Order {scan} is already packed", scan=text), "status_warning",
                    action="reopen" if self._reopen_candidate else "",
                )
                self.flash_border("orange")
            elif status == "ORDER_AMBIGUOUS":
                self.packer_mode_widget.show_notification(
                    _(
                        "{orders} scan as the same number. Neither can be opened.",
                        orders=", ".join(self.logic.colliding_orders(text)),
                    ),
                    "status_danger",
                )
                self.flash_border("red")
                _beep(400, 350)
            elif status == "SAVE_PENDING":
                self.packer_mode_widget.show_notification(
                    _("Progress is not saved yet. Waiting for the server."),
                    "status_warning",
                )
                self.flash_border("orange")
                _beep(700, 200)
            else:
                self.packer_mode_widget.show_notification(
                    _("No order matches {scan}", scan=text), "status_danger"
                )
                self.flash_border("red")
                _beep(400, 350)
        else:
            result, status = self.logic.process_sku_scan(text, confirmation_method, row)
            if status == "ORDER_BARCODE" and (
                self.logic.matched_order(text) == self.logic.current_order_number
            ):
                number = self.logic.current_order_number
                if self.logic.close_packed_order():
                    self._handle_order_completion(number)
                    self.logic.clear_current_order()
                    self._report_list_check()
                    return
                self.packer_mode_widget.show_notification(
                    _("Order {order} is already open", order=self.logic.current_order_number),
                    "status_info",
                )
            elif status == "ORDER_BARCODE":
                self.packer_mode_widget.log_scan(text, _("other order"))
                self.packer_mode_widget.show_notification(
                    _(
                        "{scan} is an order. Finish or skip {order} first.",
                        scan=text,
                        order=self.logic.current_order_number,
                    ),
                    "status_warning",
                )
                self.flash_border("orange")
                _beep(700, 200)
            elif status == "SKU_OK":
                self.packer_mode_widget.update_item_row(
                    result["row"], result["packed"], result["is_complete"]
                )
                row = self.packer_mode_widget.row_at(result["row"])
                by_hand = confirmation_method == "manual"
                fields = {
                    "product": row.get("product") or row.get("sku", ""),
                    "packed": result["packed"],
                    "required": row.get("required", 0),
                }
                self.packer_mode_widget.show_notification(
                    _("{product} — {packed} of {required}, by hand", **fields)
                    if by_hand
                    else _("{product} — {packed} of {required}", **fields),
                    "status_success",
                    action="undo" if by_hand else "",
                    item=True,
                    code=row.get("sku", ""),
                )
                self.flash_border("green")
                _beep(1200, 80)
            elif status == "SKU_NOT_FOUND":
                self.packer_mode_widget.log_scan(
                    text,
                    _("not in order") if self.logic.on_the_list(text) else _("unknown"),
                )
                self.packer_mode_widget.show_notification(
                    _("{scan} is not in this order", scan=text)
                    if self.logic.on_the_list(text)
                    else _("Unknown SKU {scan} — scan again or map it", scan=text),
                    "status_danger",
                )
                self.packer_mode_widget.show_unknown_scans(self.logic.unknown_scans)
                self.flash_border("red")
                _beep(400, 350)
            elif status == "SKU_AMBIGUOUS":
                self.packer_mode_widget.log_scan(text, _("fits two lines"))
                self.packer_mode_widget.show_notification(
                    _(
                        "{scan} fits {skus}. Press “+1 by hand” on the right line.",
                        scan=text,
                        skus=", ".join(self.logic.matching_skus(text)),
                    ),
                    "status_danger",
                )
                self.flash_border("red")
                _beep(400, 350)
            elif status == "SKU_EXTRA":
                self.packer_mode_widget.log_scan(text, _("extra"))
                self.packer_mode_widget.show_notification(
                    _("Extra item scanned — keep it or remove it"), "status_warning"
                )
                self.flash_border("orange")
                _beep(700, 200)
                self.packer_mode_widget.show_extras_panel(
                    self.logic.current_extra_items
                )
            elif status == "ORDER_COMPLETE_WITH_EXTRAS":
                self.packer_mode_widget.update_item_row(
                    result["row"], result["packed"], result["is_complete"]
                )
                self.packer_mode_widget.show_notification(
                    _("Review the extra items before this order can close"),
                    "status_warning",
                )
                self.flash_border("orange")
                self.packer_mode_widget.show_extras_panel(
                    self.logic.current_extra_items
                )
            elif status == "ORDER_COMPLETE":
                current_order_num = self.logic.current_order_number
                self.packer_mode_widget.update_item_row(
                    result["row"], result["packed"], result["is_complete"]
                )
                self._handle_order_completion(current_order_num)
                self.logic.clear_current_order()
        self._report_list_check()

    def _report_list_check(self, ending: bool = False):
        """Tell the packer what a new export of the open list changed.

        ending: the list is being ended, so no session-complete panel is due.
        """
        logic = self.logic
        if not logic:
            return
        check, logic.list_check = logic.list_check, None
        widget = self.packer_mode_widget
        if check is not None and check.status == "unverified":
            widget.add_to_notification(_("The packing list could not be checked for changes."))
            check = None
        if check is None:
            # An order opened now may hold units an earlier export took off it.
            self._tell_of_a_new_list(self._take_out_lines(logic))
            return
        if check.status in ("withdrawn", "invalid"):
            text = (
                _("This packing list was withdrawn in Fulfilment. Do not ship from it.")
                if check.status == "withdrawn"
                else _("The new packing list cannot be read. Export it again in Fulfilment.")
            )
            # The last scan counted: show it, or the packer scans it again.
            for row in logic.current_order_state if logic.current_order_number else []:
                widget.update_item_row(row["row"], row["packed"], row["packed"] >= row["required"])
            widget.show_notification(text, "status_danger")
            self.flash_border("red")
            _beep(400, 350)
            self._acknowledge_list_change(
                text,
                _("The packing list was withdrawn")
                if check.status == "withdrawn"
                else _("The packing list cannot be read"),
            )
            return

        reopened = list(logic.reopened_by_list)
        if reopened:
            for number in reopened:
                widget.remove_order_from_history(number)
            if not self._take_out_of_session_info(logic, reopened):
                logger.warning(f"Reopened orders still read as packed: {reopened}")
            if self.logic is not logic:
                return
        state = logic.session_packing_state
        widget.update_session_progress(len(state["completed_orders"]), len(logic.orders_data))
        widget.set_item_counts(logic.session_item_counts)
        widget.set_collisions(logic.order_collisions())
        widget.refresh_queue()
        self.packing_data = {**(self.packing_data or {}), "total_orders": len(logic.orders_data)}

        lines = []
        number = logic.current_order_number
        if check.order_changed:
            widget.display_order(
                logic.orders_data[number]["items"],
                logic.current_order_state,
                metadata=logic.orders_data[number].get("metadata", {}),
                sku_map=logic.sku_map,
            )
            widget.show_unknown_scans(logic.unknown_scans)
            self._restore_extras()
            lines.append(_("Order {order} has changed. Check every item.", order=order_label(number)))
        elif check.order_dropped:
            widget.clear_screen()
            lines.append(_("The open order is no longer on the list. Do not ship it."))
        elif check.order_closed:
            widget.clear_screen()
            lines.append(_("The open order is already packed."))
        lines += self._take_out_lines(logic)
        if logic.dropped_by_list:
            orders = ", ".join(str(order_label(n)) for n in logic.dropped_by_list)
            lines.append(_("Packed orders taken off the list: {orders}. Do not ship them.", orders=orders))
        if check.packed_changed:
            orders = ", ".join(str(order_label(n)) for n in check.packed_changed)
            lines.append(_("Packed orders that changed: {orders}. Check each parcel.", orders=orders))
        if reopened:
            orders = ", ".join(str(order_label(n)) for n in reopened)
            lines.append(_("Packed orders with new items: {orders}. Scan each one again.", orders=orders))
        self._publish_progress()
        self._refresh_pages()
        self._tell_of_a_new_list(lines)
        # The export may have left nothing to pack.
        if not ending and self.logic is logic and logic.current_order_number is None:
            logic._check_all_complete()

    def _take_out_lines(self, logic) -> list[str]:
        lines = []
        for number, units in logic.take_out_to_tell().items():
            items = ", ".join(f"{sku} × {n}" for sku, n in units.items())
            if number == logic.current_order_number:
                lines.append(_("Take out of the box: {items}.", items=items))
            else:
                lines.append(_(
                    "Order {order} is off the list. Take out of its box: {items}.",
                    order=order_label(number), items=items,
                ))
        return lines

    def _tell_of_a_new_list(self, lines: list[str]):
        if not lines:
            return
        self.packer_mode_widget.show_notification(
            _("The packing list was exported again."), "status_warning"
        )
        self.flash_border("orange")
        _beep(700, 200)
        self._acknowledge_list_change("\n\n".join(lines))

    def _acknowledge_list_change(self, body: str, title: str = ""):
        """A box only a click closes: a scanner's Enter must not dismiss it."""
        logic = self.logic
        while True:
            dialog = ConfirmDialog(
                self, title=title or _("The packing list was exported again"), body=body,
                verb=_("Checked"),
            )
            dialog.cancel_button.hide()
            dialog.verb_button.setFocusPolicy(Qt.NoFocus)
            _fit_wrapped_body(dialog)
            if dialog.exec() or self.logic is not logic:
                break
        self.packer_mode_widget.set_focus_to_scanner()

    def _take_out_of_session_info(self, logic, numbers: list) -> bool:
        """Make these orders read as unpacked in session_info.json. False if that failed."""
        session_path, list_name = self.current_session_path, self.current_packing_list
        work_dir = Path(self.current_work_dir)
        # A publish still in flight would put an order back after we take it out.
        publisher, self._progress_publisher = self._progress_publisher, None
        failed: list[Exception] = []

        def remove():
            try:
                if publisher is not None:
                    publisher.close()
                if self.lock_manager.owns_lock(work_dir) is not True:
                    raise OSError("This PC cannot confirm that it still holds the list")
                for number in numbers:
                    self.session_manager.remove_packed_order(session_path, list_name, number)
            except Exception as error:
                logger.exception(f"Could not take orders {numbers} out of session_info.json")
                failed.append(error)

        worker = SessionEndWorker(remove, self)
        worker.start()
        while not worker.wait(50):
            QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
        if self.logic is not logic or logic.writing_stopped:  # taken over while we waited
            return False
        self._progress_publisher = ProgressPublisher(
            self.session_manager, getattr(self, "registry_manager", None),
            self.current_client_id, str(session_path), list_name,
            may_write=partial(self.lock_manager.owns_lock, work_dir),
        )
        return not failed

    # REMOVED: _process_shopify_packing_data() method (dead code)
    # This method was never called. Functionality replaced by PackerLogic.load_packing_list_json()
    # which is used in start_shopify_packing_session()

    def _on_item_packed(
        self, order_number: str, packed_count: int, required_count: int
    ):
        """
        Slot to handle real-time progress updates from the logic layer.

        This method is connected to the `item_packed` signal from PackerLogic.
        It refreshes the pages to reflect the updated progress.

        Args:
            order_number (str): The order number that was updated.
            packed_count (int): The new total of items packed for the order.
            required_count (int): The total items required for the order.
        """
        self._refresh_pages()
        logger.debug(f"Order {order_number} progress: {packed_count}/{required_count}")

    def _handle_order_completion(self, order_number: str):
        """Shared teardown for every order-complete path (scan, force confirm, extra resolve)."""
        self.packer_mode_widget.add_order_to_history(order_number)
        self.packer_mode_widget.show_notification(
            _("Order {order} packed. Scan the next order.", order=order_label(order_number)),
            "status_success",
        )
        self.flash_border("green")
        _beep(1200, 80)
        QTimer.singleShot(180, lambda: _beep(1200, 80))
        self._refresh_pages()
        if self.logic:
            completed = len(
                self.logic.session_packing_state.get("completed_orders", [])
            )
            self.packer_mode_widget.update_session_progress(
                completed, len(self.logic.orders_data)
            )
        self.packer_mode_widget.clear_screen_later(ORDER_CLEAR_MS)
        self._publish_progress()

    def _on_open_waiting_order(self, order: str):
        """Open on the waiting screen: the same path as scanning the number."""
        if self.logic and not self.logic.current_order_number:
            self.on_scanner_input(order)

    def _on_reopen_waiting_order(self, order: str):
        """Reopen under "Last packed". The band's Reopen keeps its own order."""
        previous, self._reopen_candidate = self._reopen_candidate, order
        outcome = self._on_reopen_order()
        if self._reopen_candidate == order:  # declined or failed
            self._reopen_candidate = previous
        return outcome

    def _on_reopen_order(self):
        """The Reopen button beside "already packed"."""
        logic, number = self.logic, self._reopen_candidate
        if not logic or not number or logic.current_order_number or logic.writing_stopped:
            return
        label = order_label(number)
        if not ConfirmDialog.ask(
            self,
            title=_("Reopen order {order}?", order=label),
            body=_("It is removed from the packed orders and starts again from zero."),
            verb=_("Reopen order"),
        ) or self.logic is not logic:
            self.packer_mode_widget.set_focus_to_scanner()
            return

        removed = self._take_out_of_session_info(logic, [number])
        if self.logic is not logic or logic.writing_stopped:  # taken over while we waited
            return
        if not removed or not logic.reopen_order(number):
            message = _("Order {order} was not reopened. The server did not answer.", order=label)
            self.packer_mode_widget.show_notification(message, "status_danger")
            outcome = (False, message)
        else:
            self._reopen_candidate = None
            self.packer_mode_widget.remove_order_from_history(number)
            self.packer_mode_widget.update_session_progress(
                len(logic.session_packing_state["completed_orders"]), len(logic.orders_data)
            )
            self._refresh_pages()
            self._publish_progress()
            message = _("Order {order} reopened. Scan it to pack it again.", order=label)
            self.packer_mode_widget.show_notification(message, "status_info")
            outcome = (True, message)
        self.packer_mode_widget.set_focus_to_scanner()
        return outcome

    def _publish_progress(self):
        """Hand the session's packed and skipped orders to the publisher."""
        if self._progress_publisher is None or not self.logic:
            return
        state = self.logic.session_packing_state
        self._progress_publisher.publish(
            self.logic.packed_order_numbers(),
            len(state.get("skipped_orders", [])),
            len(state.get("completed_orders", [])),  # off-list orders are out of the count
        )

    def _close_progress_publisher(self):
        if self._progress_publisher is not None:
            self._progress_publisher.close()
            self._progress_publisher = None

    def _on_skip_order(self, code: str, text: str = ""):
        """Skip the currently active order with its reason (preserves packing progress for later)."""
        if not self.logic or not self.logic.current_order_number:
            return
        skipped = self.logic.current_order_number
        try:
            self.logic.skip_order(code, text)
        except ValueError:
            self.packer_mode_widget.show_notification(
                _("Pick a reason to skip this order."), "status_error"
            )
            return
        self._publish_progress()
        self.packer_mode_widget.add_order_to_history(skipped, "[SKIPPED]")
        self.packer_mode_widget.clear_screen()
        logger.info(f"Order {skipped} skipped")

    def _on_cancel_item(self, row: int):
        """Handle -1 (undo last scan) for a specific item row."""
        if not self.logic:
            return
        result, status = self.logic.cancel_item_scan(row)
        if status == "ITEM_DECREMENTED":
            self.packer_mode_widget.update_item_row(row, result["packed"], False)
            # Replace the scan's message: it now states a count that is gone.
            self.packer_mode_widget.show_notification(
                _("Took one back: {sku}", sku=self.packer_mode_widget.row_at(row).get("sku", "")),
                "status_info",
            )
            self.flash_border("orange")
        elif status == "KEPT_TAKEN_OUT":
            self.packer_mode_widget.show_notification(
                _("Extra unit taken back out: {sku}",
                  sku=self.packer_mode_widget.row_at(row).get("sku", "")),
                "status_info",
            )
            self.flash_border("orange")
        elif status == "ITEM_ALREADY_ZERO":
            self.packer_mode_widget.show_notification(
                _("Nothing packed on that line yet"), "status_warning"
            )
        self.packer_mode_widget.set_focus_to_scanner()

    def _on_force_confirm(self, row: int):
        """Handle Force Confirm for a specific item row."""
        if not self.logic:
            return
        result, status = self.logic.force_confirm_item(row)
        if status == "FORCE_CONFIRMED":
            self.packer_mode_widget.update_item_row(row, result["packed"], True)
            if result.get("order_complete"):
                self.flash_border("green")
                order_num = self.logic.current_order_number
                self._handle_order_completion(order_num)
                self.logic.clear_current_order()
            elif self.logic.current_extra_items:
                # All items packed but extra items need resolution before completing
                self.flash_border("orange")
                self.packer_mode_widget.show_notification(
                    _("Review the extra items before this order can close"),
                    "status_warning",
                )
                self.packer_mode_widget.show_extras_panel(
                    self.logic.current_extra_items
                )
            else:
                self.flash_border("green")
        self._report_list_check()
        self.packer_mode_widget.set_focus_to_scanner()

    def _on_map_sku_from_packer(self, sku: str):
        """Map SKU on an item row: the SKU is known, the packer scans the barcode.

        A quick map (ADR 0004): the SKU mapping page, for this one add.
        """
        if not self.current_client_id:
            self.packer_mode_widget.set_focus_to_scanner()
            return
        client_id = self.current_client_id
        label = self.client_combo.currentText()
        quick = quick_payload("sku", sku=sku)
        self._open_setup(lambda: self.setup_pages.show_mapping(client_id, label, quick))

    def _on_map_barcode_from_packer(self, barcode: str):
        """Map barcode… on a No match row: the barcode is known, the SKU is one
        of this order's lines (owner decision, spec 2026-10-09 section 2).

        Asked in a small window over the order; the mapping page only when no
        unpacked line is left to offer, or through its "Another SKU…"."""
        if not (self.logic and order_choices(self.logic.current_order_state)
                and self.current_client_id):
            self.packer_mode_widget.set_focus_to_scanner()
            return
        if not self.packer_mode_widget.ask_barcode(barcode, self.client_combo.currentText()):
            self._open_barcode_page(barcode)

    def _on_barcode_picked(self, barcode: str, sku: str, replacing: str):
        """Save from the Map barcode window."""
        widget = self.packer_mode_widget
        if not (self.current_client_id and self.logic):
            return
        mapping, problem, clash = save_barcode(
            self.profile_manager, self.current_client_id, barcode, sku, replacing=replacing
        )
        if problem:
            widget.show_barcode_problem(problem, replacing=clash)
            return
        self.logic.set_sku_map(mapping)
        widget.close_barcode_dialog()
        self._mapped("barcode", barcode, sku)

    def _open_barcode_page(self, barcode: str):
        """Today's quick map page, with the barcode filled in."""
        choices = order_choices(self.logic.current_order_state) if self.logic else []
        if not (choices and self.current_client_id):
            self.packer_mode_widget.set_focus_to_scanner()
            return
        client_id = self.current_client_id
        label = self.client_combo.currentText()
        quick = quick_payload("barcode", barcode=barcode, choices=choices)
        self._open_setup(lambda: self.setup_pages.show_mapping(client_id, label, quick))

    def _on_quick_mapped(self, kind: str, barcode: str, sku: str, mapping: dict):
        """A quick map was saved: back to Packer Mode, and say so there.

        For a barcode the scan that had no match is replayed, which packs the
        item in the same gesture: the scan already happened, and making the
        packer scan again to use a mapping they just made is a step with no
        purpose.
        """
        if self.logic:
            self.logic.set_sku_map(mapping)
            logger.info(f"Quick-mapped barcode '{barcode}' → SKU '{sku}'")

        self._leave_setup(lambda: self._mapped(kind, barcode, sku))

    def _mapped(self, kind: str, barcode: str, sku: str):
        """Say a quick map was saved and, for a barcode, act on its scan."""
        self.packer_mode_widget.show_notification(
            _("Mapped: {barcode} → {sku}", barcode=barcode, sku=sku), "status_success"
        )
        if kind == "barcode" and self.logic:
            # It matches an item now, so its "No match" row goes with the mapping.
            self.logic.unknown_scans = [
                scan for scan in self.logic.unknown_scans if scan != barcode
            ]
            self.packer_mode_widget.show_unknown_scans(self.logic.unknown_scans)
            self.on_scanner_input(barcode)

    def _on_stray_scan(self, text: str):
        """A complete scan that reached no field of a setup page (ADR 0004).

        Held while a page opened from Packer Mode is up and replayed by
        _leave_setup once the scanner has the focus. One reported just after
        the return is acted on at once. Anywhere else there is nothing to
        scan into, and it is dropped.
        """
        from_packer = self._setup_return is self.packer_mode_widget
        if self._setup_showing():
            if from_packer:
                self._stray_scans.append(text)
        elif self.stacked_widget.currentWidget() is self.packer_mode_widget and self.logic:
            self.on_scanner_input(text)

    def _on_extra_confirmed(self, norm_sku: str):
        """Handle 'Keep' for an extra item — user acknowledges it is intentional."""
        if not self.logic:
            return
        _result, status = self.logic.confirm_keep_extra(norm_sku)
        self.packer_mode_widget.show_extras_panel(self.logic.current_extra_items)
        if status == "ORDER_NOW_COMPLETE":
            order_num = self.logic.current_order_number
            self._handle_order_completion(order_num)
            self.logic.clear_current_order()
        elif status == "EXTRA_CLEARED":
            self.packer_mode_widget.show_notification(
                _("Extra unit kept in the box — continue scanning"), "status_success"
            )
        self._report_list_check()
        self.packer_mode_widget.set_focus_to_scanner()

    def _on_extra_removed(self, norm_sku: str):
        """Handle 'Remove' for an extra item — user acknowledges it was a mistake."""
        if not self.logic:
            return
        _result, status = self.logic.remove_extra_item(norm_sku)
        self.packer_mode_widget.show_extras_panel(self.logic.current_extra_items)
        if status == "ORDER_NOW_COMPLETE":
            order_num = self.logic.current_order_number
            self._handle_order_completion(order_num)
            self.logic.clear_current_order()
        elif status == "EXTRA_CLEARED":
            self.packer_mode_widget.show_notification(
                _("Extra cleared — continue scanning"), "status_success"
            )
        self._report_list_check()
        self.packer_mode_widget.set_focus_to_scanner()

    def _on_all_orders_complete(self):
        """Handle the all_orders_complete signal — defer dialog to next event loop tick.

        Deferring prevents an AttributeError that occurs when the signal is emitted
        synchronously inside process_sku_scan(), because showing a QMessageBox here
        (and the user clicking Yes → end_session() → self.logic = None) would corrupt
        the caller's stack frame that still holds references to self.logic.
        """
        QTimer.singleShot(0, self._show_session_complete)

    def _show_session_complete(self):
        """Show the session's terminal state in the document (Bundle 5 spec S2).

        This replaces the "End session now?" QMessageBox. The decision the
        modal asked is now P8's two buttons, so the packer answers it on the
        screen that announced the session was over instead of through a dialog
        over it.
        """
        if not self.logic:
            return
        state = self.logic.session_packing_state
        self.packer_mode_widget.show_session_complete(
            session_end_payload(
                packed=len(state.get("completed_orders", [])),
                total=len(self.logic.orders_data),
                items=sum(
                    order.get("items_count", 0)
                    for order in (self.logic.completed_orders_metadata or [])
                ),
                seconds=_session_seconds(self.logic.started_at),
            )
        )

    # REMOVED: open_restore_session_dialog() method (dead code)
    # This method was never called. Functionality replaced by Session Browser's
    # Active/Completed tabs which provide a better UX for session restoration

    def enable_packing_mode(self):
        """
        Enable packing UI after session data is loaded.

        This method:
        - Disables session start buttons
        - Enables packing operation buttons
        - Shows the session in the command bar
        - Prepares UI for packing operations
        """
        logger.info("Enabling packing mode UI")

        self._push_pages()
        session_id = (
            Path(self.current_session_path).name
            if self.current_session_path
            else (self.current_packing_list or "")
        )
        self._show_session(session_id or None, self.current_packing_list or "")

        logger.info("Packing mode UI enabled successfully")

    def _show_session(self, session_id, packing_list=""):
        """The open list in the bar, with its session's id."""
        self.command_bar.set_lists(self.work_list.lists())
        self.command_bar.set_session(session_id, packing_list)
        # With a list open, clearing the field reaches its orders, not To pack.
        self.work_list.set_filter(self._list_filter_client, self.search_input.text())

    def open_session_browser(self):
        """Show the Sessions page.

        The one place that navigation happens: the command bar's Open session
        and the document's own button both come here.
        """
        logger.info("Showing the Sessions page")
        self.session_tabs.setCurrentIndex(PAGE_BROWSER)

    def _start_or_resume_from_browser(
        self,
        client_id,
        packing_list_name,
        session_path,
        packing_list_path,
        work_dir=None,
        take_over=None,
    ):
        """
        Shared logic for Sessions' "Resume session" and "Start packing".

        If work_dir is None, one is created via SessionManager.get_packing_work_dir()
        (the "start packing" case); otherwise the existing work_dir is reused (resume).
        take_over is the stale lock the packer agreed to take over, or None.
        """
        if self._starting:
            return
        if self._connection_state == "down":
            self._toast(
                _("Server unreachable. Sessions cannot be opened until it answers."),
                role="info",
            )
            return

        # One list at a time: an open list is self.logic (AUDIT-02-2). The row's
        # action is disabled while one is open, so this is for a start that
        # still arrives.
        if self.logic is not None:
            logger.warning(
                "Attempted to start/resume packing while a session is already active"
            )
            self._refuse_switch()
            return

        self._last_start = {
            "client_id": client_id,
            "packing_list_name": packing_list_name,
            "session_path": session_path,
            "packing_list_path": packing_list_path,
            "work_dir": work_dir,
            "take_over": take_over,
        }

        # The work happens on the Packing page: that is where the opening
        # steps (3b), a failure (3c) and the open list are drawn.
        self.session_tabs.setCurrentIndex(PAGE_PACKING)

        # Set current client if different
        if self.current_client_id != client_id:
            for i in range(self.client_combo.count()):
                if self.client_combo.itemData(i) == client_id:
                    self.client_combo.setCurrentIndex(i)
                    break

        # Create SessionManager for this client if not exists
        if not self.session_manager or self.session_manager.client_id != client_id:
            self.session_manager = SessionManager(client_id=client_id)

        # Both are checked before anything is made in the session's folder. A
        # list Fulfilment withdrew is gone from a session that is still there;
        # anything else (a share that does not answer) fails below as before.
        if (
            work_dir is None
            and Path(session_path).is_dir()
            and not Path(packing_list_path).exists()
        ):
            self._show_start_failure(
                *start_failure(FileNotFoundError(), packing_list_name), packing_list_name
            )
            self.check_connection()
            return
        closed = self.session_manager.closed_status(session_path)
        if closed:
            self._show_start_failure(
                *closed_session_failure(closed, Path(session_path).name), packing_list_name
            )
            return

        made_work_dir = False
        if work_dir is None:
            made_work_dir = not (Path(session_path) / "packing" / packing_list_name).exists()
            try:
                work_dir = self.session_manager.get_packing_work_dir(
                    session_path=str(session_path), packing_list_name=packing_list_name
                )
            except OSError as e:
                # The usual way a packer first meets an outage: the work
                # folder cannot be made on a share that has gone away.
                logger.exception("Could not create the packing work directory")
                self._show_start_failure(
                    _("Session could not be opened"),
                    _(
                        "The work folder for {list_name} could not be made: {detail}.",
                        list_name=packing_list_name,
                        detail=str(e),
                    ),
                    packing_list_name,
                )
                self.check_connection()
                return
            logger.info(f"Work directory created: {work_dir}")

        # The switch to Packing and to the client may have begun a read.
        self.work_list.stop()

        # The start's own toast says what loaded; a failure is frame 3c.
        started = self.start_shopify_packing_session(
            packing_list_path=packing_list_path,
            work_dir=work_dir,
            session_path=session_path,
            client_id=client_id,
            packing_list_name=packing_list_name,
            take_over=take_over,
        )
        if not started and made_work_dir:
            self.session_manager.discard_empty_work_dir(Path(work_dir))

    def _handle_resume_session_from_browser(self, session_info: dict):
        """
        Handle resume request from Session Browser.

        Args:
            session_info: Dict with session_path, client_id, packing_list_name, work_dir, session_id, take_over
        """
        logger.info(
            f"Resuming session from browser: {session_info.get('session_id', 'Unknown')}"
        )

        session_path = Path(session_info["session_path"])
        client_id = session_info["client_id"]
        packing_list_name = session_info["packing_list_name"]
        work_dir = Path(session_info["work_dir"])
        packing_list_path = session_path / "packing_lists" / f"{packing_list_name}.json"

        self._start_or_resume_from_browser(
            client_id,
            packing_list_name,
            session_path,
            packing_list_path,
            work_dir=work_dir,
            take_over=session_info.get("take_over"),
        )

    def _handle_start_packing_from_browser(self, packing_info: dict):
        """
        Handle start packing request from Session Browser Available tab.

        Args:
            packing_info: Dict with session_path, client_id, packing_list_name, list_file
        """
        logger.info(
            f"Starting packing session from browser: {packing_info.get('packing_list_name', 'Unknown')}"
        )

        session_path = Path(packing_info["session_path"])
        client_id = packing_info["client_id"]
        packing_list_name = packing_info["packing_list_name"]
        packing_list_path = Path(packing_info["list_file"])

        self._start_or_resume_from_browser(
            client_id,
            packing_list_name,
            session_path,
            packing_list_path,
        )

    def _acquire_lock(self, client_id: str, work_dir: Path, take_over: dict | None = None):
        """
        Take the session lock; take over a stale one only when the packer agreed to.

        take_over is the stale lock frame 7c asked about. It is released only
        if it is still that lock and still stale (AUDIT-02-1): while the
        question was open its PC may have come back, or another PC taken it.

        Returns:
            (True, None, None) when the lock was free.
            (True, None, "<PC>") when it was taken over from that PC.
            (False, sentence, None) when it was refused; the sentence is frame 3c's.
        """

        def acquire():
            return self.lock_manager.acquire_lock(
                client_id,
                work_dir,
                worker_id=self.current_worker_id,
                worker_name=self.current_worker_name,
            )

        def stale(lock) -> bool:
            return bool(lock) and self.lock_manager.is_lock_stale(lock)

        success, error_msg, lock = acquire()
        taken_from = None
        if not success and take_over is not None and stale(lock):
            if self.lock_manager.force_release_lock(work_dir, expected=take_over):
                taken_from = take_over.get("locked_by") or "another PC"
            success, error_msg, lock = acquire()
        if success:
            return True, None, taken_from
        if stale(lock):
            # Nobody was asked about this lock: the list was behind, this is a
            # Retry of 3c, or the lock changed while the question was open.
            pc = lock.get("locked_by") or _("Another PC")
            return (
                False,
                _(
                    "{pc} stopped responding while this list was open there. "
                    "Close this message and open the list again to take it over.",
                    pc=pc,
                ),
                None,
            )
        return False, error_msg, None
