"""The app's own messages (design 2026-12-30 number 8)."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from gui import messages


def _dialog(qtbot, body="Text."):
    dialog = messages.MessageDialog(
        None,
        title="Progress not saved",
        body=body,
        choices=[
            messages.Choice("stay", "Stay here"),
            messages.Choice("leave", "Leave without saving", "danger", left=True),
            messages.Choice("retry", "Try again", "primary"),
        ],
        default="retry",
        escape="stay",
    )
    qtbot.addWidget(dialog)
    return dialog


def test_each_button_answers_with_its_key(qtbot):
    for key in ("leave", "stay", "retry"):
        dialog = _dialog(qtbot)
        dialog.choice_buttons[key].click()
        assert dialog.choice == key and dialog.result() == QDialog.Accepted


def test_what_gives_something_up_stands_first_and_apart(qtbot):
    dialog = _dialog(qtbot)
    widgets = [dialog.foot.itemAt(i).widget() for i in range(dialog.foot.count())]
    buttons = dialog.choice_buttons
    assert widgets[0] is buttons["leave"]
    assert widgets[-2:] == [buttons["stay"], buttons["retry"]]


def test_enter_presses_the_default_and_never_what_gives_up(qtbot):
    dialog = _dialog(qtbot)
    dialog.show()
    assert not dialog.choice_buttons["leave"].autoDefault()
    qtbot.keyClick(dialog, Qt.Key_Return)
    assert dialog.choice == "retry"


def test_esc_presses_the_escape_choice(qtbot):
    dialog = _dialog(qtbot)
    dialog.show()
    qtbot.keyClick(dialog, Qt.Key_Escape)
    assert dialog.choice == "stay"


def test_a_long_path_can_wrap_and_is_shown_as_text(qtbot):
    dialog = _dialog(qtbot, "<b>e.g. C:\\a_very_long_folder\\report-2026.xlsx")
    assert dialog.body_label.textFormat() == Qt.PlainText
    text = dialog.body_label.text()
    assert "_\u200b" in text and "-\u200b" in text and "e.g. " in text


def test_notice_has_one_close_button_and_ask_returns_the_key(monkeypatch):
    seen = []

    def _exec(dialog):
        seen.append(list(dialog.choice_buttons))
        dialog.choice_buttons["close"].click()
        return dialog.result()

    monkeypatch.setattr(messages.MessageDialog, "exec", _exec)
    assert messages.notice(None, "Export Failed", "No room.") is None
    assert seen == [["close"]]


def test_long_button_words_widen_the_window_instead_of_being_cut(qtbot):
    dialog = messages.MessageDialog(
        None, title="T", body="B",
        choices=[messages.Choice(key, "Излез без запазване " * 2) for key in ("a", "b", "c")],
        default="a", escape="a",
    )
    qtbot.addWidget(dialog)
    dialog.show()
    for button in dialog.choice_buttons.values():
        assert button.width() >= button.sizeHint().width()
    assert dialog.width() > messages.WIDTH
