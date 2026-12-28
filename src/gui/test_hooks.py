# HSI_* environment switches drive the GUI headless: HSI_AUTOSCAN, HSI_SCREENSHOT, HSI_CHARACTER and more.
# Headless runs need QT_QPA_PLATFORM=offscreen and QT_QPA_FONTDIR=C:/Windows/Fonts, or text renders as boxes.

import os

from PyQt6.QtCore import QPoint, Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QAbstractItemView, QApplication

from src.gui.results import TYPE_BUCKETS
from src.gui.results_tree import COLUMN_NAME, COLUMN_TYPE, DATA_ROLE
from src.model import WemLocation


def _screenshot_and_quit(window):
    window.grab().save(os.environ["HSI_SCREENSHOT"])
    QApplication.instance().quit()


def on_startup(window):
    if os.environ.get("HSI_TAB"):
        window.tabs.setCurrentIndex(int(os.environ["HSI_TAB"]))
    if os.environ.get("HSI_AUTOSCAN"):
        QTimer.singleShot(300, window.start_scan)
    elif os.environ.get("HSI_AUTOHARVEST"):
        window.tabs.setCurrentIndex(1)
        QTimer.singleShot(300, window.generate_tab.start_harvest)
    elif os.environ.get("HSI_SCREENSHOT"):
        QTimer.singleShot(1500, lambda: _screenshot_and_quit(window))


def after_harvest(window):
    if os.environ.get("HSI_SCREENSHOT") and os.environ.get("HSI_AUTOHARVEST"):
        QTimer.singleShot(800, lambda: _screenshot_and_quit(window))


def after_scan(window):
    if os.environ.get("HSI_CLICKALL"):
        _click_every_filter(window)
    if not os.environ.get("HSI_SCREENSHOT"):
        return
    if os.environ.get("HSI_CHARACTER"):
        window.rail.select_bucket("vo")
        window.rail.select_character(os.environ["HSI_CHARACTER"])
        QTest.qWait(700)
        QTimer.singleShot(3000, lambda: _screenshot_and_quit(window))
        return
    if os.environ.get("HSI_FILTER"):
        window.filter_edit.setFocus()
        QTest.keyClicks(window.filter_edit, os.environ["HSI_FILTER"])
        QTest.qWait(700)
        lookup_item = window.tree.lookup_item
        if lookup_item is not None and lookup_item.childCount():
            _play_child(window, lookup_item.child(0))
        QTimer.singleShot(4000, lambda: _screenshot_and_quit(window))
        return
    _play_first_wem(window)
    QTimer.singleShot(4000, lambda: _screenshot_after_checks(window))


def _click_every_filter(window):
    failure_count = 0
    characters = [""] + sorted(window.rail.character_rows)
    for bucket, _ in TYPE_BUCKETS:
        for character in characters:
            window.rail.active_bucket = bucket
            window.rail.active_character = character
            try:
                window.apply_filter()
            except Exception as e:
                failure_count += 1
                print(f"[clickall] {bucket} / {character or 'all'}: {e!r}", flush=True)
    character_count = len(window.rail.character_rows)
    print(f"[clickall] {len(TYPE_BUCKETS)} buckets x {character_count} characters, {failure_count} failures", flush=True)
    QApplication.instance().quit()


def _play_child(window, child):
    window.tree.setCurrentItem(child)
    if isinstance(child.data(COLUMN_NAME, DATA_ROLE), WemLocation):
        window.play_or_pause()


def _play_first_wem(window):
    tree = window.tree
    for i in range(tree.topLevelItemCount()):
        row = tree.topLevelItem(i).data(COLUMN_NAME, DATA_ROLE)
        if row is None or not row.match.wem_ids:
            continue
        window.filter_edit.setText(str(row.match.wem_ids[0]))
        window.apply_filter()
        # apply_filter rebuilds the tree, so the item read above is already destroyed.
        item = tree.topLevelItem(0)
        tree.expandItem(item)
        if item.childCount():
            _play_child(window, item.child(0))
            tree.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtTop)
        return


def _screenshot_after_checks(window):
    if os.environ.get("HSI_COLTEST"):
        widths = window.tree.column_widths()
        window.tree.header().resizeSection(COLUMN_TYPE, widths[COLUMN_TYPE] + 120)
        print("widths before:", widths, "after:", window.tree.column_widths(), flush=True)
    if os.environ.get("HSI_CLICKTEST"):
        slider = window.seek_bar.seek_slider
        click_position = QPoint(int(slider.width() * 0.8), slider.height() // 2)
        QTest.mouseClick(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, click_position)
        QTest.qWait(400)
    _screenshot_and_quit(window)
