from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from src.gui.results import TYPE_BUCKETS
from src.gui.theme import BUCKET_COLORS
from src.gui.widgets import FacetRow, rail_header


class FilterRail(QFrame):
    changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("filterRail")
        self.setFixedWidth(198)
        self.active_bucket = "all"
        self.active_character = ""
        self.language_checks = {}
        self.character_rows = {}
        self._character_search_texts = {}
        column = QVBoxLayout(self)
        column.setContentsMargins(7, 7, 7, 7)
        column.setSpacing(3)

        column.addWidget(rail_header("TYPE"))
        self.bucket_rows = {}
        for bucket, label in TYPE_BUCKETS:
            row = FacetRow(bucket, label, BUCKET_COLORS[bucket])
            row.clicked.connect(self.select_bucket)
            column.addWidget(row)
            self.bucket_rows[bucket] = row
        self._paint_buckets()

        column.addSpacing(8)
        self.language_header = rail_header("LANGUAGE")
        column.addWidget(self.language_header)
        self.language_column = QVBoxLayout()
        self.language_column.setSpacing(3)
        column.addLayout(self.language_column)

        column.addSpacing(8)
        column.addWidget(rail_header("SHOW"))
        self.audio_only_check = QCheckBox("Only with audio")
        self.audio_only_check.stateChanged.connect(self._on_check_changed)
        column.addWidget(self.audio_only_check)

        column.addSpacing(8)
        self.character_header = rail_header("CHARACTER")
        column.addWidget(self.character_header)
        self.character_filter = QLineEdit()
        self.character_filter.setObjectName("charFilter")
        self.character_filter.setPlaceholderText("filter characters")
        self.character_filter.textChanged.connect(self._paint_characters)
        column.addWidget(self.character_filter)
        # The scroll area stays visible with no character too, since it holds the rail's spare room.
        character_scroll = QScrollArea()
        character_scroll.setWidgetResizable(True)
        character_scroll.setFrameShape(QFrame.Shape.NoFrame)
        character_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        character_host = QWidget()
        self.character_column = QVBoxLayout(character_host)
        self.character_column.setContentsMargins(0, 0, 12, 0)
        self.character_column.setSpacing(3)
        self.character_column.addStretch(1)
        character_scroll.setWidget(character_host)
        column.addWidget(character_scroll, 1)
        self._show_character_search(False)

    def wanted_languages(self):
        return {language for language, check in self.language_checks.items() if check.isChecked()}

    def _on_check_changed(self, _state):
        self.changed.emit()

    def select_bucket(self, bucket):
        self.active_bucket = bucket
        self._paint_buckets()
        self.changed.emit()

    def select_character(self, character):
        self.active_character = "" if character == self.active_character else character
        self._paint_characters()
        self.changed.emit()

    def refresh(self, model):
        bucket_counts = model.bucket_counts()
        bucket_counts["all"] = len(model.rows)
        for bucket, row in self.bucket_rows.items():
            row.set_count(bucket_counts[bucket], bucket == "all" or bucket_counts[bucket] > 0)
        if not bucket_counts[self.active_bucket]:
            self.active_bucket = "all"
        self._paint_buckets()

        _clear_layout(self.language_column)
        self.language_checks = {}
        language_counts = model.language_counts()
        self.language_header.setVisible(bool(language_counts))
        for language, count in sorted(language_counts.items()):
            row = QHBoxLayout()
            row.setSpacing(6)
            check = QCheckBox(language)
            check.setChecked(True)
            check.stateChanged.connect(self._on_check_changed)
            row.addWidget(check)
            row.addStretch(1)
            count_label = QLabel(f"{count:,}")
            count_label.setObjectName("facetCount")
            row.addWidget(count_label)
            self.language_column.addLayout(row)
            self.language_checks[language] = check

        _clear_layout(self.character_column)
        self.character_rows = {}
        character_counts = model.character_counts()
        self._show_character_search(bool(character_counts))
        if self.active_character not in character_counts:
            self.active_character = ""
        if not character_counts:
            return
        other_names, self._character_search_texts = model.character_spellings()
        self._add_character_row("", "All", model.character_row_total())
        for character, count in sorted(character_counts.items(), key=lambda item: (-item[1], item[0])):
            text = character
            if other_names[character]:
                others_text = ", ".join(sorted(other_names[character]))
                text = f"{character} ({others_text})"
            self._add_character_row(character, text, count)
        self.character_column.addStretch(1)
        self._paint_characters()

    def _add_character_row(self, character, text, count):
        row = FacetRow(character, text, BUCKET_COLORS["vo"])
        row.setToolTip(text)
        row.set_count(count, True)
        row.clicked.connect(self.select_character)
        self.character_column.addWidget(row)
        self.character_rows[character] = row

    def _show_character_search(self, visible):
        self.character_header.setVisible(visible)
        self.character_filter.setVisible(visible)

    def _paint_buckets(self):
        for bucket, row in self.bucket_rows.items():
            row.set_active(bucket == self.active_bucket)

    def _paint_characters(self):
        wanted_text = self.character_filter.text().strip().lower()
        for character, row in self.character_rows.items():
            search_text = self._character_search_texts.get(character, character.lower())
            row.set_active(character == self.active_character)
            row.setVisible(not character or wanted_text in search_text)


def _clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().deleteLater()
        if item.layout() is not None:
            _clear_layout(item.layout())
            item.layout().deleteLater()
