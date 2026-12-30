"""Messages in the app's own small window, in place of Windows message boxes.

Every button says what it does. Esc and the title bar's close press `escape`,
which is never the choice that loses something.

Design: handover/packer-look-2026-12-30.md number 8.
"""

import re
from typing import NamedTuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton

from shared.components.dialog import DialogFrame
from shared.i18n import _
from shared.theme import font_css, set_button_role

WIDTH = 460


class Choice(NamedTuple):
    key: str
    label: str
    role: str = "secondary"
    left: bool = False  # apart from the others: the one that gives something up


class MessageDialog(DialogFrame):
    def __init__(
        self, parent, *, title: str, body: str, choices: list[Choice], default: str, escape: str
    ) -> None:
        super().__init__(parent, title=title, width=WIDTH)
        self.choice = escape
        self._escape = escape

        # A path or a file name has no spaces to wrap at, and would be cut off.
        body = re.sub(r"\S{30,}", lambda word: re.sub(r"([\\/_.-])", "\\1\u200b", word[0]), body)
        self.body_label = QLabel(body, self)
        self.body_label.setTextFormat(Qt.PlainText)  # error text is data
        self.body_label.setWordWrap(True)
        self.body_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body_label.setStyleSheet(font_css("body"))
        self.body.addWidget(self.body_label)

        # Placed by hand, so the order is the same on every platform: what
        # gives something up on the left, the rest at the right.
        self.buttons.hide()
        self.choice_buttons: dict[str, QPushButton] = {}
        for index, choice in enumerate(sorted(choices, key=lambda c: not c.left)):
            button = QPushButton(choice.label, self)
            set_button_role(button, choice.role)
            # Enter presses the default, or what the packer tabbed to.
            button.setAutoDefault(not choice.left)
            button.clicked.connect(lambda _checked=False, key=choice.key: self._choose(key))
            if choice.left:
                self.foot.insertWidget(index, button)
            else:
                self.foot.addWidget(button)
            self.choice_buttons[choice.key] = button
        self.choice_buttons[default].setDefault(True)
        self.choice_buttons[default].setFocus()

        # Wider when the buttons' words need it: Bulgarian ones were cut.
        for button in self.choice_buttons.values():
            button.ensurePolished()
            button.setMinimumWidth(button.sizeHint().width())
        width = max(WIDTH, self.foot.minimumSize().width())
        self.setFixedWidth(width)
        # A dialog does not grow for wrapped text by itself.
        self.body_label.ensurePolished()
        self.body_label.setMinimumHeight(self.body_label.heightForWidth(width - 40))

    def _choose(self, key: str) -> None:
        self.choice = key
        self.accept()

    def reject(self) -> None:
        self.choice = self._escape
        super().reject()


def ask(
    parent, *, title: str, body: str, choices: list[Choice], default: str, escape: str
) -> str:
    """Show the message and return the key of the button pressed."""
    dialog = MessageDialog(
        parent, title=title, body=body, choices=choices, default=default, escape=escape
    )
    dialog.exec()
    key = dialog.choice
    dialog.deleteLater()
    return key


def notice(parent, title: str, body: str) -> None:
    """Something to read, with nothing to decide."""
    ask(
        parent, title=title, body=body,
        choices=[Choice("close", _("Close"), "primary")], default="close", escape="close",
    )
