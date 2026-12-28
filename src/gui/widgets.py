from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QStyle, QVBoxLayout

from src.gui.theme import type_swatch


def set_style_property(widget, name, value):
    # A dynamic property needs the stylesheet applied again, for the [on="true"] selectors.
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def format_ms(ms):
    seconds = max(0, int(ms)) // 1000
    return f"{seconds // 60}:{seconds % 60:02d}"


def format_count(count):
    return f"{count:,}" if count > 0 else ""


def format_size(size):
    if size <= 0:
        return ""
    if size < 1024:
        return f"{size} B"
    size /= 1024
    for unit in ("KB", "MB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def format_duration(ms):
    # Tenths of a second, since most sound effects last less than one.
    if ms < 0:
        return ""
    minutes, tenths = divmod(ms // 100, 600)
    return f"{minutes}:{tenths // 10:02d}.{tenths % 10}"


def rail_header(text):
    label = QLabel(text)
    label.setObjectName("railHeader")
    return label


class ClickSlider(QSlider):
    clickedValue = pyqtSignal(int)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > self.minimum():
            click_x = int(event.position().x())
            value = QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), click_x, self.width())
            self.setValue(value)
            self.clickedValue.emit(value)
        super().mousePressEvent(event)


class FacetRow(QFrame):
    clicked = pyqtSignal(str)

    def __init__(self, key, text, color):
        super().__init__()
        self.key = key
        self.setObjectName("facetRow")
        self.setProperty("on", False)
        self.setProperty("off", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 3, 6, 3)
        row.setSpacing(7)
        dot = QLabel()
        dot.setPixmap(type_swatch(color))
        dot.setFixedWidth(9)
        row.addWidget(dot)
        row.addWidget(QLabel(text))
        row.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setObjectName("facetCount")
        row.addWidget(self.count_label)

    def mouseReleaseEvent(self, event):
        if self.isEnabled():
            self.clicked.emit(self.key)

    def set_active(self, active):
        set_style_property(self, "on", active)

    def set_count(self, count, usable):
        self.count_label.setText(format_count(count))
        self.setEnabled(usable)
        set_style_property(self, "off", not usable)


class SourceBox(QFrame):
    def __init__(self, title, tag_text="", button_text=""):
        super().__init__()
        self.setObjectName("sourceBox")
        self.setProperty("on", False)
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 5, 8, 6)
        column.setSpacing(4)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.check = QCheckBox(title)
        self.check.toggled.connect(self._on_toggled)
        top_row.addWidget(self.check)
        top_row.addStretch(1)
        self.tag = QLabel(tag_text)
        self.tag.setObjectName("sourceTag")
        top_row.addWidget(self.tag)
        column.addLayout(top_row)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(6)
        self.value = QLabel("—")
        self.value.setObjectName("sourceValue")
        bottom_row.addWidget(self.value, 1)
        self.button = None
        if button_text:
            self.button = QPushButton(button_text)
            self.button.setMaximumHeight(22)
            bottom_row.addWidget(self.button)
        column.addLayout(bottom_row)

    def _on_toggled(self, checked):
        set_style_property(self, "on", checked)
