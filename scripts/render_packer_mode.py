"""Offscreen renders of Packer Mode, mockup frames 6a-6j, in both themes.

    .venv/bin/python scripts/render_packer_mode.py [output dir] [--size WIDTHxHEIGHT]

Writes <frame>-<theme>.png at the size given (1366x768 by default), by default
into docs/design/ui-refresh/renders/final/<size>/. It drives a
PackerModeWidget alone through its public methods: no MainWindow, no server,
and its own QSettings, so it touches neither the file server nor this PC's
saved theme.

The scan flash pulses and clears in the app. Here it is held lit, so the
frames that show a scan show its colour.

Offscreen Qt uses a fallback font for the Qt bar: glyph widths differ a
little from Windows.
"""

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from render_args import parse_args

from shared import i18n

# The mockup's order, with SPF-50 at 8 units so one row offers Force confirm.
LINES = [
    ("LIP-RED", "Lip balm, red", 2),
    ("CRM-50ML", "Day cream 50 ml", 3),
    ("CLN-200", "Gel cleanser 200 ml", 1),
    ("SPF-50", "Sunscreen SPF 50", 8),
    ("SER-30ML", "Vitamin C serum 30 ml", 1),
]
ITEMS = [
    {"SKU": sku, "Product_Name": name, "Quantity": qty, "Order_Number": "10407"}
    for sku, name, qty in LINES
]
METADATA = {
    "shipping_provider": "DPD",
    "tags": ["Gift wrap"],
    "notes": "Add a sample sachet — customer asked by phone",
    "system_note": "Repeat",
}
HOLD_FLASH = (
    "var s = document.createElement('style');"
    "s.textContent = '.doc-main[data-flash] .pm-flash"
    "{animation: none; border-color: var(--flash);}';"
    "document.head.appendChild(s);"
)
CLEAR_FLASH = "delete document.getElementById('doc-main').dataset.flash;"


def packed_state(packed):
    return [
        {"row": row, "packed": count, "required": LINES[row][2]}
        for row, count in enumerate(packed)
    ]


def main(argv: list[str]) -> int:
    out, width, height, lang = parse_args(argv)
    out.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as raw:
        # Before any QSettings is made: keep this PC's saved theme. Both
        # formats, as tests/conftest.py does.
        for fmt in (QSettings.NativeFormat, QSettings.IniFormat):
            QSettings.setPath(fmt, QSettings.UserScope, str(Path(raw) / "settings"))

        app = QApplication.instance() or QApplication(sys.argv[:1])
        from gui.packer_bridge import session_end_payload
        from gui.packer_mode_widget import PackerModeWidget
        from gui.theme import apply_theme, load_saved_theme

        load_saved_theme(app)
        i18n.set_language(lang, i18n.catalogue_files(ROOT, lang))
        widget = PackerModeWidget()
        widget.resize(width, height)
        widget.show()
        bridge = widget.bridge

        def settle() -> None:
            deadline = time.monotonic() + 20
            while bridge.painted_revision < bridge.revision:
                if time.monotonic() > deadline:
                    raise RuntimeError("the page never painted; is QtWebEngine working?")
                app.processEvents()
                time.sleep(0.01)
            for _ in range(10):
                app.processEvents()
                time.sleep(0.02)

        def js(code: str) -> None:
            widget.document_view.page().runJavaScript(code)

        def shoot(name: str) -> None:
            for theme in ("light", "dark"):
                apply_theme(app, theme)
                widget.resize(width, height)
                settle()
                target = out / f"{name.format(theme=theme)}.png"
                if not widget.grab().save(str(target)):
                    raise OSError(f"could not write {target}")
                print(target)

        def fresh(orders_done: int = 38) -> None:
            """A session in progress, waiting for an order."""
            widget.reset_for_new_session()
            js(CLEAR_FLASH)
            widget.update_session_progress(orders_done, 120)
            for number in range(10400, 10407):
                widget.add_order_to_history(str(number), "[SKIPPED]" if number == 10403 else "")

        def order(packed=(2, 1, 0, 0, 0)) -> None:
            fresh()
            widget.display_order(ITEMS, packed_state(packed), metadata=METADATA, sku_map={})
            widget.show_notification("Order #10407 · 5 items", "status_info")

        def scanned(row: int, count: int, text: str, raw_scan: str) -> None:
            widget.update_item_row(row, count, count >= LINES[row][2])
            widget.show_notification(text, "status_success")
            widget.update_raw_scan_display(raw_scan)
            widget.flash_scan("green")

        settle()
        js(HOLD_FLASH)

        fresh()
        shoot("6a-{theme}")

        # The waiting screen with something to show: 8 couriers, long names,
        # skipped and half-packed orders, the last one packed.
        fresh()
        names = ["Speedy", "DHL Express Worldwide", "DPD", "Econt Express", "FedEx",
                 "GLS", "Lockers and pickup points", "Sameday"]
        overview = {
            "left": 81,
            "couriers": [{"courier": n, "left": 41 - 5 * i} for i, n in enumerate(names)],
            "back": [
                {"order": "10403", "started": False, "reason": {"code": "out_of_stock"}},
                {"order": "10388", "started": False,
                 "reason": {"code": "other", "text": "customer wants it held until Friday"}},
                {"order": "10371", "started": True, "reason": None},
            ],
            "last": {"order": "10406", "courier": "DPD", "items": 6},
        }
        widget.set_waiting_source(lambda: overview)
        shoot("6a-{theme}-waiting")

        order()
        shoot("6b-{theme}")

        order()
        scanned(1, 2, "CRM-50ML confirmed — 2 of 3 packed", "CRM-50ML")
        shoot("6c-{theme}")

        order()
        widget.show_extras_panel({"MSCBLK": 1})
        widget.show_notification("Extra item scanned — keep it or remove it", "status_warning")
        widget.update_raw_scan_display("MSC-BLK")
        widget.flash_scan("orange")
        shoot("6d-{theme}")

        order()
        widget.show_unknown_scans(["4006381333931"])
        widget.show_notification(
            "Unknown SKU 4006381333931 — scan again or map it", "status_danger"
        )
        widget.update_raw_scan_display("4006381333931")
        widget.flash_scan("red")
        shoot("6e-{theme}")

        order()
        bridge.forceItem(3)
        shoot("6f-{theme}")

        order(packed=(2, 3, 1, 8, 0))
        scanned(4, 1, "Order #10407 packed. Scan the next order.", "SER-30ML")
        widget.clear_screen_later(600_000)
        shoot("6g-{theme}")

        fresh(orders_done=120)
        widget.show_session_complete(session_end_payload(120, 120, 0, 1290, 11520))
        shoot("6h-{theme}")
        # Not a mockup frame: the 6i banner stays above the 6h panel.
        widget.set_unsaved(True)
        shoot("6h-{theme}-unsaved")
        widget.set_unsaved(False)

        order()
        scanned(1, 2, "CRM-50ML confirmed — 2 of 3 packed", "CRM-50ML")
        widget.set_unsaved(True)
        shoot("6i-{theme}")

        order()
        widget.show_takeover("Georgi Dimitrov", "acme-packing-07-10")
        shoot("6j-{theme}")

        # The close-up view (handover: packer-look 2026-12-30): a long order,
        # its note, the menu open, and between orders.
        long = [("LIP-RED", "Lip balm, red", 2), ("CRM-50ML", "Day cream 50 ml", 3),
                ("CLN-200", "Gel cleanser 200 ml", 1), ("SPF-50", "Sunscreen SPF 50", 8)]
        long += [(f"SKU-{n:03d}", f"Hand cream {n} ml, travel size", 1) for n in range(75, 87)]
        items = [{"SKU": sku, "Product_Name": name, "Quantity": qty, "Order_Number": "10407"}
                 for sku, name, qty in long]
        state = [{"row": row, "packed": 0, "required": qty}
                 for row, (_sku, _name, qty) in enumerate(long)]
        queue = {"last_seconds": 130, "rows": [
            {"order": str(10407 + n), "courier": ["DPD", "Speedy", "DHL"][n % 3],
             "units": 24 if n == 0 else 1 + n % 5, "state": "left"} for n in range(81)
        ] + [{"order": "10403", "courier": "DPD", "units": 2, "state": "skipped"}]}
        meta = dict(METADATA, destination_country="Bulgaria", order_min_box="M")
        fresh()
        widget.set_close_view(True)
        widget.set_queue_source(lambda: queue)
        widget.display_order(items, state, metadata=meta, sku_map={})
        widget.update_item_row(0, 2, True)
        scanned(1, 2, "Day cream 50 ml — 2 of 3", "CRM-50ML")
        shoot("7a-{theme}-close")
        widget.log_scan("4006381333931", "unknown")
        widget.show_unknown_scans(["4006381333931"])
        widget.show_notification(
            "Unknown SKU 4006381333931 — scan again or map it", "status_danger")
        shoot("7b-{theme}-close-unknown")
        widget.ask_barcode("4006381333931", "Acme Cosmetics")
        settle()
        js("document.querySelector(\".map-line[data-sku='CLN-200']\").click()")
        shoot("7e-{theme}-close-map")
        widget.show_barcode_problem("This barcode already maps to TNR-150.", replacing="TNR-150")
        shoot("7f-{theme}-close-map-clash")
        widget.close_barcode_dialog()
        js("document.querySelector('#near-side [data-action=viewMenu]').click()")
        shoot("7c-{theme}-close-menu")
        js("document.querySelector('#near-side [data-action=viewMenu]').click()")
        widget.set_waiting_source(lambda: overview)
        widget.clear_screen()
        shoot("7d-{theme}-close-waiting")

        widget.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
