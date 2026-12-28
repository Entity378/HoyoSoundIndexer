from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.config import APP_NAME, save_config
from src.games import GAME_PROFILES, blocks_folder
from src.gui.tasks import Task, running
from src.harvest import default_harvest_prefixes, harvest_folder, load_saved_harvest, save_harvest
from src.online.sources import source_for

_PREVIEW_NAMES = 5000
_PREVIEW_PREFIXES = 40
_PREVIEW_SOURCES = 3000
_LABEL_WIDTH = 80
_BUTTON_WIDTH = 96


class GenerateTab(QWidget):
    progressed = pyqtSignal(int, int, str)
    status = pyqtSignal(str)
    # The harvest ended either way, so the window hides its progress bar.
    finished = pyqtSignal()
    harvested = pyqtSignal(object)

    def __init__(self, config):
        super().__init__()
        self.config = config
        self.game = None
        self.result = None
        self.task = None
        # The blocks folder follows the game folder until the user picks one by hand.
        self.follows_install = True
        column = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(_form_label("Blocks folder:"))
        self.blocks_edit = QLineEdit(config.get("harvest_folder", ""))
        self.blocks_edit.setPlaceholderText("derived from the game folder — override only if needed")
        row.addWidget(self.blocks_edit, 1)
        override_button = QPushButton("Override…")
        override_button.setFixedWidth(_BUTTON_WIDTH)
        override_button.clicked.connect(self.pick_blocks_folder)
        row.addWidget(override_button)
        column.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(_form_label("Prefixes:"))
        self.prefixes_edit = QLineEdit(config.get("prefixes") or default_harvest_prefixes(config.get("game")))
        row.addWidget(self.prefixes_edit, 1)
        self.harvest_button = QPushButton("Harvest")
        self.harvest_button.setFixedWidth(_BUTTON_WIDTH)
        self.harvest_button.clicked.connect(self.start_harvest)
        row.addWidget(self.harvest_button)
        column.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(7)
        self.names_header = QLabel()
        self.names_preview = _add_preview(row, self.names_header, "harvested candidate names will appear here")
        self.voice_header = QLabel()
        self.voice_preview = _add_preview(row, self.voice_header, "voice prefixes and file names will appear here")
        column.addLayout(row, 1)

        row = QHBoxLayout()
        self.save_names_button = QPushButton("Save names TXT...")
        self.save_names_button.clicked.connect(self.save_names)
        row.addWidget(self.save_names_button)
        self.save_voice_button = QPushButton("Save voice data JSON...")
        self.save_voice_button.clicked.connect(self.save_voice)
        row.addWidget(self.save_voice_button)
        row.addStretch(1)
        hint = QLabel("Harvested names feed Scan through the \"Client harvest\" box in the Search tab, "
                      "and are kept for the next start.")
        hint.setStyleSheet("color: gray")
        row.addWidget(hint)
        column.addLayout(row)

    def set_game(self, game):
        self.game = game
        self.result = None
        self.names_header.setText("Harvested event names")
        self.names_preview.clear()
        self.save_names_button.setEnabled(False)
        self.voice_header.setText("Harvested voice data")
        self.voice_preview.clear()
        self.save_voice_button.setEnabled(False)
        self.follows_install = True
        # The prefixes follow the game unless typed by hand, those saved in the settings included.
        default_prefixes = [default_harvest_prefixes(any_game) for any_game in GAME_PROFILES]
        if self.prefixes_edit.text().strip() in default_prefixes:
            self.prefixes_edit.setText(default_harvest_prefixes(game))
        saved_harvest = load_saved_harvest(game)
        if saved_harvest is not None:
            self._show_harvest(saved_harvest)

    def follow_install(self, install_root):
        if not self.follows_install or not install_root:
            return
        folder = blocks_folder(install_root, self.game)
        if folder is not None:
            self.blocks_edit.setText(str(folder))

    def pick_blocks_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Blocks folder", self.blocks_edit.text())
        if path:
            self.follows_install = False
            self.blocks_edit.setText(path)

    def start_harvest(self):
        if running(self.task):
            self.task.cancel()
            return
        folder = self.blocks_edit.text().strip()
        if not folder or not Path(folder).is_dir():
            QMessageBox.warning(self, APP_NAME, "Select a valid folder")
            return
        prefixes = self.prefixes_edit.text()
        if not prefixes.replace(",", "").strip():
            QMessageBox.warning(self, APP_NAME, "Enter at least one prefix")
            return
        game = self.game
        self.config.update({"harvest_folder": folder, "prefixes": prefixes, "game": game})
        save_config(self.config)
        self.harvest_button.setText("Cancel")

        def harvest(progress, cancel):
            result = harvest_folder(folder, prefixes, progress=progress, cancel=cancel, game=game)
            # A cancelled harvest is not saved, so the cache keeps the last complete one.
            if not result.cancelled:
                save_harvest(game, folder, result)
            return result

        self.task = Task(harvest)
        self.task.progressed.connect(self.progressed)
        self.task.succeeded.connect(lambda result: self._on_harvested(game, result))
        self.task.failed.connect(self._on_stopped)
        self.task.cancelled.connect(lambda: self._on_stopped("Harvest cancelled"))
        self.task.start()

    def _on_harvested(self, game, result):
        message = f"{len(result.names)} candidate names harvested"
        if result.voice.sources:
            message += f", {len(result.voice.sources)} voice names"
        self._on_stopped(message)
        # One landing after a game switch is only saved for its own game, or its names would feed the other's scans.
        if game == self.game:
            self._show_harvest(result)

    def _on_stopped(self, message):
        self.harvest_button.setText("Harvest")
        self.finished.emit()
        self.status.emit(message)

    def _show_harvest(self, result):
        self.result = result
        names, voice = result.names, result.voice
        date_text = f" · {result.harvested_on}" if result.harvested_on else ""
        self.names_header.setText(f"Harvested event names — {len(names):,}{date_text}")
        names_text = "\n".join(names[:_PREVIEW_NAMES])
        if len(names) > _PREVIEW_NAMES:
            names_text += f"\n... {len(names) - _PREVIEW_NAMES} more"
        self.names_preview.setPlainText(names_text)
        self.save_names_button.setEnabled(bool(names))

        self.voice_header.setText(f"Harvested voice data — {len(voice.sources):,}")
        source = source_for(self.game, self.config)
        if source.get("voice_subtree") or source.get("voice_files"):
            lines = ["This game keeps only partial voice data in the client — use \"Online names\" in the Search tab.\n"]
        else:
            lines = ["The client carries the full voice paths: no online source needed.\n"]
        lines.append(f"vo_prefixes ({len(voice.prefixes)}):")
        lines += [f"  {prefix}" for prefix in voice.prefixes[:_PREVIEW_PREFIXES]]
        lines.append(f"\nvo_sources ({len(voice.sources)}):")
        lines += [f"  {voice_source}" for voice_source in voice.sources[:_PREVIEW_SOURCES]]
        self.voice_preview.setPlainText("\n".join(lines))
        self.save_voice_button.setEnabled(bool(voice.sources))
        self.harvested.emit(result)

    def save_names(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save harvested names", "harvested_names.txt", "Text (*.txt)")
        if not path:
            return
        try:
            Path(path).write_text("\n".join(self.result.names) + "\n", encoding="utf-8")
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Save failed: {e}")
            return
        self.status.emit(f"Saved {len(self.result.names)} names to {Path(path).name}")

    def save_voice(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save voice data", "voice_data.json", "JSON (*.json)")
        if not path:
            return
        try:
            self.result.voice.save(path)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Save failed: {e}")
            return
        self.status.emit(f"Saved voice data to {Path(path).name}")


def _form_label(text):
    label = QLabel(text)
    label.setFixedWidth(_LABEL_WIDTH)
    label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return label


def _add_preview(row, header, placeholder):
    column = QVBoxLayout()
    column.setSpacing(3)
    column.addWidget(header)
    preview = QPlainTextEdit()
    preview.setReadOnly(True)
    preview.setPlaceholderText(placeholder)
    column.addWidget(preview, 1)
    row.addLayout(column, 1)
    return preview
