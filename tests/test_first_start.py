"""A PC with no server path: no config.ini, nothing saved, no env variable.

The app has to let the user choose one (the shared recovery dialog) instead of
showing an error box that points at a settings screen they cannot reach.
"""
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QPushButton

from gui import main_window
from gui.main_window import MainWindow
from packing_tool.profile_manager import NotConfiguredError, ProfileManager
from shared import i18n


@pytest.fixture
def fresh_pc(tmp_path, monkeypatch):
    """Returns a config path that does not exist, with nothing saved."""
    monkeypatch.delenv("FULFILLMENT_SERVER_PATH", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # the default cache folder
    saved = QSettings("PackingTool", "Connection")
    saved.clear()
    yield str(tmp_path / "config.ini")
    saved.clear()


def _answer_dialog(monkeypatch, *answers):
    """Each time the dialog opens, type the next answer and press Retry;
    None presses Exit. Returns what each dialog said."""
    shown = []
    remaining = list(answers)

    def _exec(dialog):
        shown.append(dialog.findChildren(QLabel)[0].text())
        assert remaining, "the dialog opened more often than expected"
        answer = remaining.pop(0)
        buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
        if answer is None:
            buttons[i18n._("Exit")].click()
        else:
            dialog.findChild(QLineEdit).setText(answer)
            buttons[i18n._("Retry")].click()
        return dialog.result()

    monkeypatch.setattr(QDialog, "exec", _exec)
    return shown


@pytest.fixture
def no_error_box(monkeypatch):
    monkeypatch.setattr(
        main_window.QMessageBox,
        "critical",
        lambda *a, **k: pytest.fail(f"error box instead of the path dialog: {a[2]}"),
    )


def _close(window):
    window.sessions.shutdown()
    window.deleteLater()


def test_no_path_anywhere_is_its_own_error_and_never_the_live_server(fresh_pc):
    with pytest.raises(NotConfiguredError, match="No server path is set"):
        ProfileManager(config_path=fresh_pc)


def test_first_start_asks_for_the_path_and_carries_on(qapp, fresh_pc, tmp_path, monkeypatch, no_error_box):
    server = tmp_path / "server"
    server.mkdir()
    shown = _answer_dialog(monkeypatch, str(server))

    window = MainWindow(skip_worker_selection=True, config_path=fresh_pc)
    try:
        assert window.profile_manager.base_path == server
        assert len(shown) == 1
        assert QSettings("PackingTool", "Connection").value("server_path") == str(server)
    finally:
        _close(window)


def test_an_empty_or_unusable_path_asks_again(qapp, fresh_pc, tmp_path, monkeypatch, no_error_box):
    server = tmp_path / "server"
    server.mkdir()
    (tmp_path / "a-file").write_text("", encoding="utf-8")
    unusable = str(tmp_path / "a-file" / "share")  # cannot exist: its parent is a file
    shown = _answer_dialog(monkeypatch, "  ", unusable, str(server))

    window = MainWindow(skip_worker_selection=True, config_path=fresh_pc)
    try:
        assert window.profile_manager.base_path == server
    finally:
        _close(window)
    assert "No server path is set" in shown[1]
    assert unusable in shown[2]


def test_cancelling_closes_the_app_and_saves_nothing(qapp, fresh_pc, monkeypatch, no_error_box):
    _answer_dialog(monkeypatch, None)

    with pytest.raises(SystemExit):
        MainWindow(skip_worker_selection=True, config_path=fresh_pc)

    assert QSettings("PackingTool", "Connection").value("server_path") is None


def test_the_first_start_message_is_bulgarian_on_a_bulgarian_pc(qapp, fresh_pc, monkeypatch, no_error_box):
    from main import APP_ROOT

    i18n.set_language("bg", i18n.catalogue_files(APP_ROOT, "bg"))
    shown = _answer_dialog(monkeypatch, None)

    with pytest.raises(SystemExit):
        MainWindow(skip_worker_selection=True, config_path=fresh_pc)

    assert "Не е зададен път до сървъра" in shown[0]
