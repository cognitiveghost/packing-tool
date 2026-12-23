"""The packing screen's views, key bar and each worker's saved choice."""

import json

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from test_packer_scanner_focus import ITEMS, STATE, _showing

from packing_tool.view_prefs import load_view, save_view

VIEW_FILE = ("Workers", "views", "worker_001.json")


def test_a_saved_view_comes_back(tmp_path):
    save_view(tmp_path, "worker_001", "tiles")
    assert load_view(tmp_path, "worker_001") == "tiles"
    assert json.loads(tmp_path.joinpath(*VIEW_FILE).read_text(encoding="utf-8")) == {"view": "tiles"}


def test_a_missing_broken_or_unknown_view_is_the_table(tmp_path):
    assert load_view(tmp_path, "worker_001") == "table"
    path = tmp_path.joinpath(*VIEW_FILE)
    path.parent.mkdir(parents=True)
    for text in ("{", "[]", '{"view": "spiral"}'):
        path.write_text(text, encoding="utf-8")
        assert load_view(tmp_path, "worker_001") == "table"


def test_a_view_that_cannot_be_written_is_only_logged(tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("", encoding="utf-8")
    save_view(blocked, "worker_001", "tiles")  # must not raise


def test_each_worker_gets_their_own_view_and_picking_one_saves_it(main_window, qtbot):
    base = main_window.profile_manager.base_path
    save_view(base, "worker_007", "bench")
    main_window._on_worker_chosen("worker_007", "Maria")
    qtbot.waitUntil(
        lambda: main_window.packer_mode_widget.bridge.view == {"name": "bench", "worker": "Maria"},
        timeout=5000,
    )

    main_window.packer_mode_widget.bridge.setView("count")
    qtbot.waitUntil(lambda: load_view(base, "worker_007") == "count", timeout=5000)

    main_window._on_worker_chosen("worker_008", "Petya")
    assert main_window.packer_mode_widget.bridge.view["name"] == "table"


def _open(qtbot):
    widget = _showing(qtbot)
    widget.display_order(ITEMS, STATE)
    undone, confirmed = [], []
    widget.cancel_item_requested.connect(undone.append)
    widget.manual_confirm_requested.connect(lambda sku, _row: confirmed.append(sku))
    return widget, undone, confirmed


def _key(widget, key):
    QTest.keyClick(widget.window(), key)


def test_f2_undoes_the_newest_unit_first(qtbot):
    widget, undone, _confirmed = _open(qtbot)
    _key(widget, Qt.Key.Key_F2)
    assert undone == []  # nothing packed since the order was opened

    widget.update_item_row(0, 4, False)
    assert widget.bridge.footer["undo"]
    _key(widget, Qt.Key.Key_F2)
    assert undone == [0]

    widget.update_item_row(0, 3, False)  # the undo lands
    _key(widget, Qt.Key.Key_F2)
    assert undone == [0]
    assert not widget.bridge.footer["undo"]


def test_f4_confirms_the_selected_line_only(qtbot):
    widget, _undone, confirmed = _open(qtbot)
    _key(widget, Qt.Key.Key_F4)
    assert confirmed == []

    widget.bridge.selectRow(0)
    assert widget.bridge.items[0]["selected"]
    assert widget.bridge.footer["confirm"]
    _key(widget, Qt.Key.Key_F4)
    assert confirmed == ["SPF-50"]


def test_the_keys_are_dead_while_the_scanner_is_off(qtbot):
    widget, undone, confirmed = _open(qtbot)
    widget.update_item_row(0, 4, False)
    widget.bridge.selectRow(0)
    widget.pause_scanner()
    _key(widget, Qt.Key.Key_F2)
    _key(widget, Qt.Key.Key_F4)
    assert undone == [] and confirmed == []
    assert not any(widget.bridge.footer.values())


def test_a_new_order_forgets_the_selection_and_the_undo_history(qtbot):
    widget, _undone, _confirmed = _open(qtbot)
    widget.update_item_row(0, 4, False)
    widget.bridge.selectRow(0)
    widget.display_order(ITEMS, STATE)
    assert not widget.bridge.items[0]["selected"]
    assert not widget.bridge.footer["undo"]


def test_f2_after_an_extra_takes_the_extra_back_not_a_packed_unit(qtbot):
    widget, undone, _confirmed = _open(qtbot)
    removed = []
    widget.extra_removed.connect(removed.append)
    widget.update_item_row(0, 4, False)
    widget.show_extras_panel({"TON-150": 1})

    _key(widget, Qt.Key.Key_F2)
    assert removed == ["TON-150"] and undone == []

    widget.show_extras_panel({})  # the removal lands
    _key(widget, Qt.Key.Key_F2)
    assert undone == [0]
