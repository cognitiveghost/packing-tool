"""A scanner field nobody can see never takes the keyboard.

It used to keep the focus behind the Packing page after a list was opened, so
a scan there opened and packed an order off screen, until Alt+Tab moved the
focus away and scans went nowhere.
"""
from PySide6.QtWidgets import QApplication


def test_opening_a_list_leaves_the_scanner_alone_until_packer_mode(
    main_window, session_factory, qtbot
):
    window = main_window
    window.show()
    window.activateWindow()
    qtbot.waitExposed(window)
    session_dir, _work_dir, list_path = session_factory(
        client_id="TESTCL",
        orders=[("#10429", "DHL", [{"sku": "A-1", "quantity": 2, "product_name": "W"}])],
    )

    window._handle_start_packing_from_browser(
        {
            "session_path": str(session_dir),
            "client_id": "TESTCL",
            "packing_list_name": "DHL_Orders",
            "list_file": str(list_path),
        }
    )

    field = window.packer_mode_widget.scanner_input
    assert window.logic is not None
    assert QApplication.focusWidget() is not field

    window.switch_to_packer_mode()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is field)
