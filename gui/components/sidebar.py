"""The shell's left column: header, destinations, footer.

UI refresh phase 1, spec docs/superpowers/specs/2026-10-08-ui-refresh-phase1-shell-design.md
section 6.2, following docs/design/ui-refresh/mockups/Packer App.html frames
2a-2e. The same shape as shopify-fulfillment-tool's gui/components/sidebar.py,
at floor sizes and with this app's footer: SKU mapping, the worker, the theme
and the connection.

It holds widgets and no application state. MainWindow tells it the worker,
the theme, the connection state and whether a client is chosen.
"""

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gui.command_bar import BAR_HEIGHT
from gui.setup_payload import initials
from shared import i18n
from shared.components.language_segment import LanguageSegment
from shared.i18n import N_, _
from shared.icons import icon
from shared.navrail import RAIL_WIDTH, NavRail
from shared.theme import current_tokens, font_css, on_theme_changed

SIDEBAR_WIDTH = 232
ITEM_HEIGHT = 44
# The foot's lines are shorter than the destinations (design number 6).
FOOT_HEIGHT = 36
# state -> (label, the status role whose colours it wears)
_CONNECTION = {
    "ok": (N_("Server connected"), "success"),
    "checking": (N_("Reconnecting…"), "warning"),
    "down": (N_("Server unreachable"), "danger"),
}
# 232 - footer margins 16 - card padding 20 - dot 10 - gap 8 = 178, less a few
# px so the ellipsis never touches the card's edge.
_PATH_WIDTH = 172
# 232 - footer margins 16 - line margins 12 - avatar 28 - two gaps of 10: what
# the worker's name and the Switch button share.
_NAME_AND_SWITCH = 156


class FloorNavRail(NavRail):
    """NavRail's sidebar mode at floor density.

    shared/ cannot be edited from this repo, and its sidebar items are 32px
    tall with a 16px icon. Both overrides are of private methods, so
    tests/test_sidebar.py pins the 44px height: a sync that renames either
    fails there instead of quietly shrinking the items. Listed under
    "For shared/" in the phase 1 spec, section 8.
    """

    def _shape(self, button: QToolButton) -> None:
        super()._shape(button)
        button.setFixedHeight(ITEM_HEIGHT)
        button.setIconSize(QSize(20, 20))

    def _apply_theme(self, _name: str | None = None) -> None:
        super()._apply_theme(_name)
        # With no client chosen every destination is disabled, and the mockup
        # (frame 2a) draws none of them as current.
        tokens = current_tokens()
        self.setStyleSheet(
            self.styleSheet()
            + "NavRail QToolButton:checked:disabled { background-color: transparent;"
            f" border: 1px solid transparent; color: {tokens.text_disabled};"
            " font-weight: normal; }"
        )


class Sidebar(QWidget):
    """Header, destinations, footer. Collapses to a 56px rail."""

    skuMappingRequested = Signal()
    switchWorkerRequested = Signal()
    themeRequested = Signal(str)
    languageRequested = Signal(str)
    retryRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        # A QWidget subclass paints no QSS background without this.
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._expanded = True
        self._state = "ok"
        self._theme_name = current_tokens().name

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Header: the mark and the app's name. The collapse button is the
        # command bar's first control, as the mockup draws it.
        self.header = QFrame(self)
        self.header.setObjectName("SidebarHeader")
        # The bar's height, so the two rules under them are one line.
        self.header.setFixedHeight(BAR_HEIGHT)
        self._header_row = QHBoxLayout(self.header)
        self._header_row.setSpacing(10)
        self.mark = QLabel(self.header)
        self.mark.setObjectName("SidebarMark")
        self.mark.setFixedSize(32, 32)
        self.mark.setAlignment(Qt.AlignCenter)
        self.title = QLabel("Packer Assistant", self.header)
        self.title.setMinimumWidth(0)
        self._header_row.addWidget(self.mark)
        self._header_row.addWidget(self.title, 1)
        layout.addWidget(self.header)

        self.rail = FloorNavRail(self, expanded_width=SIDEBAR_WIDTH)
        self.rail.layout().setSpacing(4)
        layout.addWidget(self.rail, 1)

        self.footer = QFrame(self)
        self.footer.setObjectName("SidebarFooter")
        footer = QVBoxLayout(self.footer)
        footer.setContentsMargins(8, 8, 8, 8)
        footer.setSpacing(6)

        # Hidden until UpdateFlow has a newer release to offer.
        self.update_button = QToolButton(self.footer)
        self.update_button.setObjectName("UpdateButton")
        self.update_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.update_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.update_button.hide()
        footer.addWidget(self.update_button)

        self.sku_button = QToolButton(self.footer)
        self.sku_button.setObjectName("FooterItem")
        self.sku_button.setText(_("SKU mapping"))
        self.sku_button.setToolTip(_("SKU mapping…"))
        self.sku_button.setAutoRaise(True)
        self.sku_button.setIconSize(QSize(20, 20))
        self.sku_button.clicked.connect(self.skuMappingRequested.emit)
        footer.addWidget(self.sku_button)

        # Worker, expanded: one line of avatar, name and Switch.
        self.worker_card = QFrame(self.footer)
        self.worker_card.setObjectName("WorkerCard")
        self.worker_card.setFixedHeight(FOOT_HEIGHT)
        self.worker_card.setToolTip(_("Signed-in worker"))
        card = QHBoxLayout(self.worker_card)
        card.setContentsMargins(8, 0, 4, 0)
        card.setSpacing(10)
        self.worker_avatar = QLabel(self.worker_card)
        self.worker_avatar.setObjectName("WorkerAvatar")
        self.worker_avatar.setFixedSize(28, 28)
        self.worker_avatar.setAlignment(Qt.AlignCenter)
        self.worker_name = QLabel(self.worker_card)
        self.worker_name.setObjectName("WorkerName")
        self.worker_name.setMinimumWidth(0)
        self.worker_link = QPushButton(_("Switch"), self.worker_card)
        self.worker_link.setObjectName("WorkerLink")
        self.worker_link.setFlat(True)
        # Tab only: a scanner's Enter must never land on it by itself.
        self.worker_link.setFocusPolicy(Qt.TabFocus)
        self.worker_link.setFixedHeight(FOOT_HEIGHT - 8)
        self.worker_link.setCursor(Qt.PointingHandCursor)
        self.worker_link.setToolTip(_("Switch worker…"))
        self.worker_link.clicked.connect(self.switchWorkerRequested.emit)
        card.addWidget(self.worker_avatar)
        card.addWidget(self.worker_name, 1)
        card.addWidget(self.worker_link)
        footer.addWidget(self.worker_card)

        # Worker, collapsed: the avatar is the button.
        self.worker_rail_button = QToolButton(self.footer)
        self.worker_rail_button.setObjectName("WorkerRailButton")
        # A 44px target; the sheet's 6px margin draws the 32px avatar in it.
        self.worker_rail_button.setFixedSize(ITEM_HEIGHT, ITEM_HEIGHT)
        self.worker_rail_button.clicked.connect(self.switchWorkerRequested.emit)
        footer.addWidget(self.worker_rail_button, 0, Qt.AlignHCenter)

        # One line: the theme's icon, then EN and BG. Collapsed, the icon alone.
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.theme_toggle = QToolButton(self.footer)
        self.theme_toggle.setObjectName("FooterItem")
        self.theme_toggle.setAutoRaise(True)
        self.theme_toggle.setIconSize(QSize(20, 20))
        self.theme_toggle.setFixedSize(RAIL_WIDTH - 16, FOOT_HEIGHT)
        self.theme_toggle.clicked.connect(
            lambda: self.themeRequested.emit(
                "light" if self._theme_name == "dark" else "dark"
            )
        )
        row.addWidget(self.theme_toggle)
        row.addStretch(1)
        self.language_segment = LanguageSegment(self.footer, height=FOOT_HEIGHT)
        self.language_segment.setFixedWidth(96)
        self.language_segment.set_language(i18n.language())
        self.language_segment.languageRequested.connect(self.languageRequested.emit)
        row.addWidget(self.language_segment)
        footer.addLayout(row)

        # Connection, expanded: dot, state, path, Retry.
        self.connection_box = QFrame(self.footer)
        self.connection_box.setObjectName("ConnectionBox")
        self.connection_box.setMinimumHeight(FOOT_HEIGHT)
        box = QHBoxLayout(self.connection_box)
        box.setContentsMargins(10, 8, 10, 8)
        box.setAlignment(Qt.AlignTop)
        box.setSpacing(8)
        self.connection_dot = QLabel(self.connection_box)
        self.connection_dot.setFixedSize(10, 10)
        dot_column = QVBoxLayout()
        dot_column.setContentsMargins(0, 4, 0, 0)
        dot_column.addWidget(self.connection_dot)
        dot_column.addStretch()
        box.addLayout(dot_column)
        text = QVBoxLayout()
        text.setSpacing(2)
        self.connection_label = QLabel(self.connection_box)
        self.path_label = QLabel(self.connection_box)
        self.path_label.setFixedWidth(_PATH_WIDTH)
        self.retry_button = QPushButton(_("Retry"), self.connection_box)
        self.retry_button.setObjectName("RetryButton")
        self.retry_button.setFixedHeight(ITEM_HEIGHT)
        self.retry_button.clicked.connect(self.retryRequested.emit)
        self.retry_button.hide()
        text.addWidget(self.connection_label)
        text.addWidget(self.path_label)
        text.addSpacing(4)
        text.addWidget(self.retry_button)
        box.addLayout(text, 1)
        footer.addWidget(self.connection_box)

        # Connection, collapsed: a server glyph with the same dot.
        self.connection_icon = QToolButton(self.footer)
        self.connection_icon.setObjectName("ConnectionIcon")
        self.connection_icon.setIconSize(QSize(20, 20))
        self.connection_icon.setFixedSize(RAIL_WIDTH - 16, ITEM_HEIGHT)
        self.connection_icon.clicked.connect(self._retry_if_down)
        self.connection_icon_dot = QLabel(self.connection_icon)
        self.connection_icon_dot.setFixedSize(10, 10)
        self.connection_icon_dot.move(24, 26)
        self.connection_icon_dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        footer.addWidget(self.connection_icon)

        layout.addWidget(self.footer)

        self._server_path = ""
        self._worker = ""
        on_theme_changed(self, self._apply_theme)
        self.set_expanded(True)

    # -- construction helpers -------------------------------------------------

    def _retry_if_down(self) -> None:
        if self._state == "down":
            self.retryRequested.emit()

    # -- public API -------------------------------------------------------------

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        self.setFixedWidth(SIDEBAR_WIDTH if expanded else RAIL_WIDTH)
        self.rail.set_expanded(expanded)
        if expanded:
            self._header_row.setContentsMargins(14, 0, 14, 0)
        else:
            # (56 - 32) / 2: the mark centred in the rail.
            self._header_row.setContentsMargins(12, 0, 12, 0)
        for widget in (self.title, self.worker_card, self.language_segment,
                       self.connection_box):
            widget.setVisible(expanded)
        for widget in (self.worker_rail_button, self.connection_icon):
            widget.setVisible(not expanded)
        for button in (self.sku_button, self.update_button):
            button.setToolButtonStyle(
                Qt.ToolButtonTextBesideIcon if expanded else Qt.ToolButtonIconOnly
            )
            button.setFixedSize(
                (SIDEBAR_WIDTH if expanded else RAIL_WIDTH) - 16, FOOT_HEIGHT
            )
        self._apply_theme(current_tokens())

    def is_expanded(self) -> bool:
        return self._expanded

    def set_worker(self, name: str) -> None:
        self._worker = name or ""
        letters = initials(self._worker)
        self.worker_avatar.setText(letters)
        self.worker_rail_button.setText(letters)
        self.worker_name.ensurePolished()
        self.worker_link.ensurePolished()
        metrics = QFontMetrics(self.worker_name.font())
        room = _NAME_AND_SWITCH - self.worker_link.sizeHint().width()
        self.worker_name.setText(
            metrics.elidedText(self._worker, Qt.ElideRight, room)
        )
        self.worker_name.setToolTip(self._worker)
        self.worker_rail_button.setToolTip(
            _("{worker} · Switch worker…", worker=self._worker)
        )

    def set_theme_name(self, name: str) -> None:
        self._theme_name = name
        self.theme_toggle.setToolTip(
            _("Switch to Light") if name == "dark" else _("Switch to Dark")
        )
        self.theme_toggle.setIcon(icon("sun" if name == "dark" else "moon"))

    def set_connection(self, state: str, server_path: str) -> None:
        label, _role = _CONNECTION[state]  # KeyError on an unknown state
        self._state = state
        self._server_path = server_path
        metrics = QFontMetrics(self.path_label.font())
        self.path_label.setText(
            metrics.elidedText(server_path, Qt.ElideMiddle, _PATH_WIDTH)
        )
        self.path_label.setToolTip(server_path)
        # Connected, the line is enough: the path is in its tooltip.
        self.path_label.setVisible(state != "ok")
        status_tip = _("{status} · {path}", status=_(label), path=server_path)
        self.connection_box.setToolTip(status_tip)
        self.connection_icon.setToolTip(status_tip)
        self.retry_button.setVisible(state == "down")
        self._style_connection(current_tokens())
        # Elided, not clipped: the full state is in the card's tooltip.
        self.connection_label.ensurePolished()
        label_metrics = QFontMetrics(self.connection_label.font())
        self.connection_label.setText(
            label_metrics.elidedText(_(label), Qt.ElideRight, _PATH_WIDTH)
        )

    def set_client_chosen(self, chosen: bool) -> None:
        for index in range(len(self.rail._buttons)):
            self.rail.button(index).setEnabled(chosen)
        self.sku_button.setEnabled(chosen)

    # -- internals --------------------------------------------------------------

    def _apply_theme(self, t) -> None:
        """Re-run on every theme change: this widget's own sheet outranks the
        app's, and a QIcon is a snapshot (ADR 0003)."""
        pad = 9 if self._expanded else 0
        self.setStyleSheet(
            f"Sidebar {{ background-color: {t.surface_sunken};"
            f" border-right: 1px solid {t.border_subtle}; }}"
            # The app sheet's `QWidget` rule would paint these on `surface`.
            f"#SidebarHeader, #SidebarFooter {{ background-color: {t.surface_sunken}; }}"
            f"#SidebarHeader {{ border-bottom: 1px solid {t.border_subtle}; }}"
            f"#SidebarFooter {{ border-top: 1px solid {t.border_subtle}; }}"
            # Id-on-id: `#SidebarHeader QLabel` below would otherwise win and clear it.
            f"#SidebarHeader #SidebarMark {{ background-color: {t.accent_fill};"
            f" border-radius: 8px; }}"
            f"#SidebarHeader QLabel {{ background: transparent; color: {t.text};"
            f" {font_css('body', bold=True)} }}"
            f"#FooterItem {{ background-color: transparent;"
            f" border: 1px solid transparent; border-radius: 8px;"
            f" padding-left: {pad}px; color: {t.text_secondary}; {font_css('body')} }}"
            f"#FooterItem:hover {{ background-color: {t.hover}; }}"
            f"#FooterItem:disabled {{ color: {t.text_disabled}; }}"
            f"#WorkerCard {{ background: transparent; border: none; }}"
            f"#WorkerCard QLabel {{ background: transparent; }}"
            f"#WorkerAvatar {{ background-color: {t.surface};"
            f" border: 1px solid {t.border_strong}; border-radius: 14px;"
            f" color: {t.text}; {font_css('caption', bold=True)} }}"
            f"#WorkerName {{ color: {t.text}; {font_css('body', bold=True)} }}"
            f"#WorkerLink {{ background: transparent; border: 1px solid transparent;"
            f" border-radius: 6px; padding: 0 8px; min-height: 0;"
            f" color: {t.text_secondary}; {font_css('body')} }}"
            f"#WorkerLink:hover {{ background-color: {t.hover}; color: {t.text}; }}"
            f"#WorkerLink:focus {{ border: 1px solid {t.focus_ring}; }}"
            f"#WorkerRailButton {{ background-color: {t.surface};"
            f" border: 1px solid {t.border_strong}; border-radius: 16px;"
            f" margin: 6px; color: {t.text}; {font_css('caption', bold=True)} }}"
            f"#LanguageSegment {{ background: transparent; border: none; }}"
            f"#LanguageSegment QToolButton {{ background-color: transparent;"
            f" border: 1px solid transparent; border-radius: 6px;"
            f" color: {t.text_secondary}; {font_css('caption')} }}"
            f"#LanguageSegment QToolButton:checked {{ color: {t.text};"
            f" font-weight: bold; }}"
            f"#LanguageSegment QToolButton:hover {{ background-color: {t.hover}; }}"
            f"#LanguageSegment QToolButton:focus {{ border: 1px solid {t.focus_ring}; }}"
            f"#UpdateButton {{ background-color: {t.accent_fill}; color: {t.on_accent};"
            f" border: none; border-radius: 6px; padding: 4px 8px;"
            f" {font_css('caption', bold=True)} }}"
            f"#UpdateButton:hover {{ background-color: {t.accent_fill_hover}; }}"
            f"#UpdateButton:disabled {{ background-color: {t.accent_fill_active};"
            f" color: {t.on_accent}; }}"
        )
        self.mark.setPixmap(icon("scan-barcode", color=t.on_accent).pixmap(18, 18))
        self.update_button.setIcon(icon("download", color=t.on_accent))
        self.sku_button.setIcon(icon("tag"))
        self.connection_icon.setIcon(icon("server"))
        self.set_theme_name(t.name)
        self._style_connection(t)

    def _style_connection(self, t) -> None:
        _label, role = _CONNECTION[self._state]
        # No status_warning_dot token: the mockup's amber is under the 3:1
        # floor on this plane (spec section 7, departure 3).
        dot = getattr(t, f"status_{role}_dot", None) or getattr(t, f"status_{role}")
        colour = getattr(t, f"status_{role}")
        fill = "transparent" if self._state == "ok" else getattr(t, f"status_{role}_bg")
        edge = t.status_danger_border if self._state == "down" else "transparent"
        for d in (self.connection_dot, self.connection_icon_dot):
            d.setStyleSheet(f"background-color: {dot}; border-radius: 5px;")
        self.connection_box.setStyleSheet(
            f"#ConnectionBox {{ background-color: {fill}; border: 1px solid {edge};"
            f" border-radius: 8px; }}"
            f"#ConnectionBox QLabel {{ background: transparent; }}"
        )
        self.connection_icon.setStyleSheet(
            f"#ConnectionIcon {{ background-color: {fill}; border: none;"
            f" border-radius: 8px; }}"
        )
        self.connection_label.setStyleSheet(
            f"color: {colour}; {font_css('caption', bold=True)}"
        )
        self.path_label.setStyleSheet(
            f"color: {t.text_secondary}; font-family: {t.font_family_mono};"
            f" {font_css('caption')}"
        )
        self.retry_button.setStyleSheet(
            f"#RetryButton {{ background-color: {t.surface}; color: {t.text};"
            f" border: 1px solid {t.status_danger_border}; border-radius: 8px;"
            f" padding: 0 12px; {font_css('body', bold=True)} }}"
        )
