import sys
import traceback

from PyQt6.QtWidgets import QApplication, QMessageBox

from src.config import APP_NAME
from src.gui import test_hooks
from src.gui.main_window import MainWindow
from src.gui.theme import STYLESHEET, use_dark_titlebar


def run_gui():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)

    # Each open box stays referenced until closed, or it would vanish at once.
    open_boxes = []

    def show_uncaught_error(error_type, error, error_traceback):
        traceback.print_exception(error_type, error, error_traceback)
        text = f"Unexpected error: {error_type.__name__}: {error}"
        box = QMessageBox(QMessageBox.Icon.Critical, APP_NAME, text, parent=app.activeWindow())
        # Not modal, so a headless run never waits for a click.
        box.setModal(False)
        box.finished.connect(lambda _result: open_boxes.remove(box))
        open_boxes.append(box)
        box.show()

    # PyQt aborts the application when an exception escapes a slot, unless a hook of our own is set.
    sys.excepthook = show_uncaught_error
    window = MainWindow()
    window.show()
    use_dark_titlebar(window)
    test_hooks.on_startup(window)
    sys.exit(app.exec())
