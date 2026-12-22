"""Packer Assistant — entry point."""
import logging
import sys
import time
from pathlib import Path

from PySide6.QtCore import QLocale, QSettings
from PySide6.QtWidgets import QApplication

from gui.main_window import DEFAULT_CONFIG_PATH, MainWindow
from gui.theme import load_saved_theme
from packing_tool import APP_NAME, __version__
from packing_tool.timing import timed
from shared import i18n
from shared.icons import brand_icon
from shared.logger import install_crash_logging
from shared.server_connection import enable_test_build_mode

APP_ROOT = Path(__file__).resolve().parent


def apply_saved_language() -> str:
    code = str(QSettings("PackingTool", "Language").value("language", i18n.DEFAULT_LANGUAGE))
    i18n.set_language(code, i18n.catalogue_files(APP_ROOT, code))
    # Date fields in the web pages follow this: day first, never the US order.
    QLocale.setDefault(QLocale("bg_BG" if i18n.language() == "bg" else "en_GB"))
    return i18n.language()


if __name__ == "__main__":
    import argparse
    t0 = time.perf_counter()
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument(
        '--config',
        default=DEFAULT_CONFIG_PATH,
        metavar='PATH',
        help=f'Path to config file (default: {DEFAULT_CONFIG_PATH}). '
             'Use config.dev.ini for local development / mock server.'
    )
    args = parser.parse_args()

    install_crash_logging()

    app = QApplication(sys.argv)
    apply_saved_language()
    enable_test_build_mode(__version__)
    app.setWindowIcon(brand_icon("packer-assistant"))
    load_saved_theme(app)
    with timed("startup: main window"):
        window = MainWindow(config_path=args.config)
    window.show()
    logging.getLogger(__name__).info("startup: to first show took %d ms", int((time.perf_counter() - t0) * 1000))
    sys.exit(app.exec())
