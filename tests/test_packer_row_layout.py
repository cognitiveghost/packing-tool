"""Every view fits its width, in both languages, at the narrowest screen.

Bulgarian is wider than English: the strip, the close-up columns and the key bar with
a selected line's actions are where it would spill.
"""

import json

import pytest
from test_packer_scanner_focus import ITEMS, STATE, _showing

_OVERFLOW_JS = """JSON.stringify(Array.from(
  document.querySelectorAll('.pm-strip, .pm-keys, .pm-rows, .pm-view-button, .nq, .ns, .near-head, .sku-row')
).filter(e => e.offsetParent && e.scrollWidth > e.clientWidth + 1).map(e => e.id || e.className))"""


def _overflowing(qtbot, view):
    found = []
    view.page().runJavaScript(_OVERFLOW_JS, found.append)
    qtbot.waitUntil(lambda: bool(found), timeout=5000)
    return json.loads(found[0])


@pytest.mark.parametrize("language", ["en", "bg"])
def test_no_view_spills_sideways(qtbot, language):
    from main import APP_ROOT
    from shared import i18n

    i18n.set_language(language, i18n.catalogue_files(APP_ROOT, language))
    widget = _showing(qtbot)
    widget.display_order(ITEMS, STATE, metadata={"shipping_provider": "DPD", "notes": "Add a sample " * 6})
    widget.bridge.selectRow(0)
    for name in ("table", "bench", "tiles", "count", "near"):
        widget.set_close_view(name == "near")
        widget.set_view(name, "Desislava")
        qtbot.waitUntil(lambda: widget.bridge.painted_revision >= widget.bridge.revision, timeout=5000)
        assert _overflowing(qtbot, widget.document_view) == [], (language, name)
