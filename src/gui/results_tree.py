# Numbers stay numbers in the items, so Qt sorts them itself, and a delegate per column formats them.

import os
import time

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import QAbstractItemView, QHeaderView, QStyledItemDelegate, QTreeWidget, QTreeWidgetItem

from src.audio import safe_file_stem
from src.characters import action_label, action_sort_key
from src.gui.results import ResultRow
from src.gui.theme import BUCKET_COLORS, type_swatch
from src.gui.widgets import format_count, format_duration, format_size
from src.model import Kind, WemLocation

# Items carry their ResultRow or WemLocation under this role, action and lookup nodes nothing.
DATA_ROLE = Qt.ItemDataRole.UserRole
DISPLAY_ROLE = Qt.ItemDataRole.DisplayRole
_COLUMNS = ("Name / Source", "Type", "ID", "Language", "Wems", "Size", "Duration", "Tags")
(
    COLUMN_NAME,
    COLUMN_TYPE,
    COLUMN_ID,
    COLUMN_LANGUAGE,
    COLUMN_WEMS,
    COLUMN_SIZE,
    COLUMN_DURATION,
    COLUMN_TAGS,
) = range(len(_COLUMNS))
_DEFAULT_WIDTHS = (500, 104, 116, 66, 56, 72, 76, 240)
_MIN_NAME_WIDTH = 280
_MIN_TAGS_WIDTH = 80
# Qt compares 64-bit numbers as signed, so an id is stored minus 2^63 and shown plus it.
_ID_SHIFT = 1 << 63
_MAX_TAG_TEXT = 160
_PLACEHOLDER = "..."
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
_FORMATTERS = {
    COLUMN_ID: lambda shifted_id: str(shifted_id + _ID_SHIFT),
    COLUMN_WEMS: format_count,
    COLUMN_SIZE: format_size,
    COLUMN_DURATION: format_duration,
}


class _NumberDelegate(QStyledItemDelegate):
    def __init__(self, formatter, align_right, parent):
        super().__init__(parent)
        self.formatter = formatter
        self.align_right = align_right

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if self.align_right:
            option.displayAlignment = _RIGHT

    def displayText(self, value, locale):
        return self.formatter(value) if isinstance(value, int) else ""


class ResultsTree(QTreeWidget):
    play_requested = pyqtSignal()
    toggle_requested = pyqtSignal()
    step_requested = pyqtSignal(int)

    def __init__(self, saved_widths=None):
        super().__init__()
        self.model = None
        self.lookup_item = None
        self._shown = None
        self._is_fitting_columns = False
        self._bucket_icons = {bucket: QIcon(type_swatch(color)) for bucket, color in BUCKET_COLORS.items()}
        self.setHeaderLabels(_COLUMNS)
        header = self.header()
        # Interactive everywhere: a Stretch section would absorb the space but refuse the user's drag.
        # So the fitting is done by hand in _on_section_resized.
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.setCascadingSectionResizes(False)
        header.setMinimumSectionSize(40)
        widths = saved_widths or []
        for column, default_width in enumerate(_DEFAULT_WIDTHS):
            if column < len(widths) and widths[column] > 20:
                self.setColumnWidth(column, widths[column])
            else:
                self.setColumnWidth(column, default_width)
        header.sectionResized.connect(self._on_section_resized)
        # Sorted by hand: with setSortingEnabled every row added, as on an expansion, re-sorts the whole list.
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicatorClearable(True)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        header.sortIndicatorChanged.connect(self._on_sort_changed)
        for column, formatter in _FORMATTERS.items():
            is_quantity = column != COLUMN_ID
            self.setItemDelegateForColumn(column, _NumberDelegate(formatter, is_quantity, self))
            if is_quantity:
                self.headerItem().setTextAlignment(column, _RIGHT)
                self.headerItem().setData(column, Qt.ItemDataRole.InitialSortOrderRole, Qt.SortOrder.DescendingOrder.value)
        self.viewport().installEventFilter(self)
        self.setFont(QFont("Segoe UI", 9))
        self.setUniformRowHeights(True)
        self.setAlternatingRowColors(True)
        self.setRootIsDecorated(True)
        # A double click plays the row, and the arrow still expands it.
        self.setExpandsOnDoubleClick(False)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.itemExpanded.connect(self._on_item_expanded)

    def column_widths(self):
        return [self.columnWidth(column) for column in range(self.columnCount())]

    def eventFilter(self, watched, event):
        if watched is self.viewport() and event.type() == QEvent.Type.Resize and not self._is_fitting_columns:
            name_width = self.viewport().width() - sum(self.column_widths()[1:])
            self._fit_column(COLUMN_NAME, max(_MIN_NAME_WIDTH, name_width))
        return super().eventFilter(watched, event)

    def _on_section_resized(self, section, old_width, new_width):
        # A dragged border follows the mouse and the tags column absorbs the difference, down to its minimum.
        # When the table already overflows, narrowing a column reduces the overflow instead.
        if self._is_fitting_columns or section == COLUMN_TAGS:
            return
        tags_width = self.columnWidth(COLUMN_TAGS)
        free_width = self.viewport().width() - sum(self.column_widths()[:COLUMN_TAGS])
        wanted_width = min(tags_width - (new_width - old_width), max(tags_width, free_width))
        self._fit_column(COLUMN_TAGS, max(_MIN_TAGS_WIDTH, wanted_width))

    def _fit_column(self, column, width):
        self._is_fitting_columns = True
        self.setColumnWidth(column, width)
        self._is_fitting_columns = False

    def keyPressEvent(self, event):
        # Space, Enter and Ctrl+arrows would otherwise select, activate and collapse.
        key = event.key()
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        is_plain = modifiers == Qt.KeyboardModifier.NoModifier
        is_ctrl = modifiers == Qt.KeyboardModifier.ControlModifier
        if is_plain and key == Qt.Key.Key_Space:
            self.toggle_requested.emit()
        elif is_plain and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.is_playable(self.playback_item()):
            self.play_requested.emit()
        elif is_ctrl and key == Qt.Key.Key_Left:
            self.step_requested.emit(-1)
        elif is_ctrl and key == Qt.Key.Key_Right:
            self.step_requested.emit(1)
        else:
            super().keyPressEvent(event)

    def show_selection(self, model, selection, character=""):
        # Rebuilding beats hiding rows one by one: 0.1 s against 1.4 s on 111k rows.
        started = time.time()
        self.model = model
        self._shown = (model, selection, character)
        self.setUpdatesEnabled(False)
        self.clear()
        lookup_items = [self._lookup_item(lookup_id) for lookup_id in selection.lookup_ids]
        self.lookup_item = lookup_items[0] if lookup_items else None
        rows = selection.sync_rows + selection.rows
        action_nodes = []
        if character:
            tagged_row = model.tagged_row(character, rows)
            if tagged_row is not None:
                rows.append(tagged_row)
            action_nodes = self._action_nodes(rows)
            items = lookup_items + action_nodes
        else:
            items = lookup_items + [self._row_item(row) for row in rows]
        self.addTopLevelItems(items)
        for item in lookup_items[:1] + action_nodes:
            item.setExpanded(True)
        self._sort()
        self.setUpdatesEnabled(True)
        if os.environ.get("HSI_TIMING"):
            print(f"[timing] tree with {len(items)} rows: {time.time() - started:.2f}s", flush=True)

    def _sort(self, item=None):
        column = self.header().sortIndicatorSection()
        order = self.header().sortIndicatorOrder()
        if column < 0:
            return
        if item is None:
            self.sortItems(column, order)
        else:
            item.sortChildren(column, order)

    def _on_sort_changed(self, column, _order):
        # The third click on a header clears the sort, and the list goes back to the resolve order.
        if column >= 0:
            self._sort()
        elif self._shown is not None:
            self.show_selection(*self._shown)

    def _action_nodes(self, rows):
        rows_by_action = {}
        for row in rows:
            rows_by_action.setdefault(row.action, []).append(row)
        nodes = []
        for action in sorted(rows_by_action, key=action_sort_key):
            action_rows = rows_by_action[action]
            node = QTreeWidgetItem([action_label(action) or "(other)", f"{len(action_rows)} rows"])
            bold = node.font(COLUMN_NAME)
            bold.setBold(True)
            node.setFont(COLUMN_NAME, bold)
            wem_count = sum(len(row.match.wem_ids) for row in action_rows)
            size = sum(row.size for row in action_rows)
            duration = max(row.duration for row in action_rows)
            _set_numbers(node, None, wem_count, size, duration)
            node.addChildren([self._row_item(row) for row in action_rows])
            nodes.append(node)
        return nodes

    def _row_item(self, row):
        match = row.match
        item = QTreeWidgetItem([match.name, match.kind, "", row.language])
        _set_numbers(item, match.hash_id, len(match.wem_ids), row.size, row.duration)
        item.setIcon(COLUMN_NAME, self._bucket_icons[row.bucket])
        item.setData(COLUMN_NAME, DATA_ROLE, row)
        _set_tags(item, row.tag_text)
        if match.wem_ids:
            item.addChild(QTreeWidgetItem([_PLACEHOLDER]))
        return item

    def _lookup_item(self, lookup_id):
        locations = self.model.index.locations_of(lookup_id)
        if locations:
            item = QTreeWidgetItem([f"(wem {lookup_id})", "WEM"])
            duration = self.model.index.duration_ms_by_wem_id.get(lookup_id, -1)
            _set_numbers(item, lookup_id, 1, locations[0].size, duration)
            _set_tags(item, self.model.tags.wem_text(lookup_id))
            item.addChildren(self._location_items(lookup_id))
        else:
            wem_ids = sorted(self.model.wem_ids_by_bnk_id[lookup_id])
            item = QTreeWidgetItem([f"(bnk {lookup_id})", "BNK"])
            _set_numbers(item, lookup_id, len(wem_ids))
            for wem_id in wem_ids:
                item.addChildren(self._location_items(wem_id))
        return item

    def _location_items(self, wem_id):
        tag_text = self.model.tags.wem_text(wem_id)
        duration = self.model.index.duration_ms_by_wem_id.get(wem_id, -1)
        items = []
        for location in self.model.index.locations_of(wem_id):
            item = QTreeWidgetItem([location.label(), "wem", "", location.language])
            _set_numbers(item, wem_id, 0, location.size, duration)
            item.setData(COLUMN_NAME, DATA_ROLE, location)
            _set_tags(item, tag_text)
            items.append(item)
        return items

    def _on_item_expanded(self, item):
        # Every wem gets its rows, since the biggest row, 28k wems on ZZZ, builds in 0.4 s.
        started = time.time()
        row = item.data(COLUMN_NAME, DATA_ROLE)
        if not isinstance(row, ResultRow) or item.childCount() != 1 or item.child(0).text(COLUMN_NAME) != _PLACEHOLDER:
            return
        item.takeChildren()
        for wem_id in row.match.wem_ids:
            location_items = self._location_items(wem_id)
            if not location_items:
                missing_item = QTreeWidgetItem(["(not found in pcks)", "wem"])
                _set_numbers(missing_item, wem_id)
                _set_tags(missing_item, self.model.tags.wem_text(wem_id))
                location_items.append(missing_item)
            item.addChildren(location_items)
        self._sort(item)
        if os.environ.get("HSI_TIMING"):
            print(f"[timing] expanding {len(row.match.wem_ids)} wems: {time.time() - started:.3f}s", flush=True)

    def playback_item(self):
        item = self.currentItem()
        if item is not None and item.isSelected():
            return item
        selected_items = self.selectedItems()
        return selected_items[0] if selected_items else None

    def is_playable(self, item):
        if item is None:
            return False
        data = item.data(COLUMN_NAME, DATA_ROLE)
        if isinstance(data, ResultRow):
            return any(self.model.index.is_located(wem_id) for wem_id in data.match.wem_ids)
        return isinstance(data, WemLocation) or item.text(COLUMN_TYPE) in ("WEM", "BNK")

    def playback_queue(self):
        # (wem id, location) per wem, the biggest copy of each, and the position to start from, -1 with nothing to play.
        # A row starts from its biggest wem, a wem row from its own copy, which may be a bank's short stub.
        item = self.playback_item()
        if not self.is_playable(item):
            return [], -1
        data = item.data(COLUMN_NAME, DATA_ROLE)
        if isinstance(data, WemLocation):
            queue = self._queue_of(item.parent())
            wem_id = _item_id(item)
            position = [queued_id for queued_id, _ in queue].index(wem_id)
            queue[position] = (wem_id, data)
            return queue, position
        queue = self._queue_of(item)
        sizes = [location.size for _, location in queue]
        return queue, sizes.index(max(sizes))

    def _queue_of(self, item):
        data = item.data(COLUMN_NAME, DATA_ROLE)
        if isinstance(data, ResultRow):
            wem_ids = data.match.wem_ids
        else:
            wem_ids = [_item_id(child) for child, _ in _child_locations(item)]
        queue = []
        queued_ids = set()
        for wem_id in wem_ids:
            locations = self.model.index.locations_of(wem_id)
            if locations and wem_id not in queued_ids:
                queued_ids.add(wem_id)
                queue.append((wem_id, locations[0]))
        return queue

    def selected_export_count(self):
        # A cheap upper bound for the button label that never touches the index.
        count = 0
        for item in self.selectedItems():
            data = item.data(COLUMN_NAME, DATA_ROLE)
            if isinstance(data, WemLocation):
                count += 1
            elif isinstance(data, ResultRow):
                count += len(data.match.wem_ids)
            else:
                count += len(_child_locations(item))
                count += sum(len(row.match.wem_ids) for row in _child_rows(item))
        return count

    def selected_export_jobs(self):
        jobs = []
        seen = set()

        def add_job(stem, location):
            key = (stem, location.file_path, location.offset, location.size)
            if key not in seen:
                seen.add(key)
                jobs.append((stem, location))

        def add_row_jobs(row):
            for wem_id in row.match.wem_ids:
                locations = self.model.index.locations_of(wem_id)
                if locations:
                    add_job(f"{safe_file_stem(row.match.name)}_{wem_id}", locations[0])

        for item in self.selectedItems():
            data = item.data(COLUMN_NAME, DATA_ROLE)
            if isinstance(data, WemLocation):
                add_job(str(_item_id(item)), data)
            elif isinstance(data, ResultRow):
                add_row_jobs(data)
            else:
                for child, location in _child_locations(item):
                    add_job(str(_item_id(child)), location)
                for row in _child_rows(item):
                    add_row_jobs(row)
        return jobs

    def selected_ids(self):
        ids = [_item_id(item) for item in self.selectedItems()]
        return [str(item_id) for item_id in ids if item_id is not None]

    def selected_wem_ids(self):
        wem_ids = []
        for item in self.selectedItems():
            data = item.data(COLUMN_NAME, DATA_ROLE)
            if isinstance(data, ResultRow):
                wem_ids += data.match.wem_ids
            elif isinstance(data, WemLocation) or item.text(COLUMN_TYPE) == "WEM":
                wem_ids.append(_item_id(item))
            else:
                wem_ids += [_item_id(child) for child, _ in _child_locations(item)]
        return [str(wem_id) for wem_id in wem_ids]

    def selected_bnk_ids(self):
        bnk_ids = []
        for item in self.selectedItems():
            data = item.data(COLUMN_NAME, DATA_ROLE)
            locations = []
            if isinstance(data, WemLocation):
                locations = [data]
            elif isinstance(data, ResultRow):
                if data.match.kind == Kind.BNK:
                    bnk_ids.append(data.match.hash_id)
                for wem_id in data.match.wem_ids:
                    locations += self.model.index.locations_of(wem_id)
            elif item.text(COLUMN_TYPE) == "BNK":
                bnk_ids.append(_item_id(item))
            bnk_ids += [location.bnk_id for location in locations if location.bnk_id]
        return [str(bnk_id) for bnk_id in bnk_ids]

    def selected_names(self):
        return [item.text(COLUMN_NAME) for item in self.selectedItems()]

    def selected_rows_text(self):
        lines = []
        for item in self.selectedItems():
            cells = []
            for column in range(self.columnCount()):
                value = item.data(column, DISPLAY_ROLE)
                if column in _FORMATTERS and isinstance(value, int):
                    cells.append(_FORMATTERS[column](value))
                else:
                    cells.append(item.text(column))
            lines.append("\t".join(cells))
        return lines

    def tags_of_item(self, item):
        data = item.data(COLUMN_NAME, DATA_ROLE)
        if isinstance(data, ResultRow):
            return self.model.tags.tags_of_match(data.match)
        if isinstance(data, WemLocation):
            return self.model.tags.tags_of_wem(_item_id(item))
        return []


def _set_numbers(item, item_id, wem_count=0, size=0, duration=-1):
    # Qt sorts an empty cell above every number in a descending sort, so the blanks hold 0 or -1 instead.
    if item_id is not None:
        item.setData(COLUMN_ID, DISPLAY_ROLE, item_id - _ID_SHIFT)
    item.setData(COLUMN_WEMS, DISPLAY_ROLE, wem_count)
    item.setData(COLUMN_SIZE, DISPLAY_ROLE, size)
    item.setData(COLUMN_DURATION, DISPLAY_ROLE, duration)


def _set_tags(item, text):
    if len(text) > _MAX_TAG_TEXT:
        item.setToolTip(COLUMN_TAGS, text.replace("; ", "\n"))
        text = text[:_MAX_TAG_TEXT - 1] + "…"
    if text:
        item.setText(COLUMN_TAGS, text)


def _item_id(item):
    shifted_id = item.data(COLUMN_ID, DISPLAY_ROLE)
    return shifted_id + _ID_SHIFT if isinstance(shifted_id, int) else None


def _child_locations(item):
    locations = []
    for i in range(item.childCount()):
        data = item.child(i).data(COLUMN_NAME, DATA_ROLE)
        if isinstance(data, WemLocation):
            locations.append((item.child(i), data))
    return locations


def _child_rows(item):
    rows = []
    for i in range(item.childCount()):
        data = item.child(i).data(COLUMN_NAME, DATA_ROLE)
        if isinstance(data, ResultRow):
            rows.append(data)
    return rows
