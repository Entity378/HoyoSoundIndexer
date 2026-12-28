from pathlib import Path
from typing import NamedTuple

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from src.audio import export_wems, extract_wem_bytes
from src.config import APP_NAME, load_config, save_config
from src.durations import read_durations
from src.games import DEFAULT_GAME, GAME_PROFILES, detect_game_from_path, locate_game_folder
from src.gui import test_hooks
from src.gui.filter_rail import FilterRail
from src.gui.generate_tab import GenerateTab
from src.gui.player import Player, SeekBar
from src.gui.results import ResultModel
from src.gui.results_tree import ResultsTree
from src.gui.tasks import Task, running
from src.gui.theme import media_icon
from src.gui.widgets import SourceBox
from src.names_io import export_json, export_txt, merge_unique, read_names_file
from src.online.data import has_online_cache, load_online_data, read_online_cache
from src.online.sources import source_for
from src.pipeline import resolve_all_matches
from src.resolve_cache import load_saved_resolve, resolve_key, restore_resolve, save_resolve
from src.scan import scan_folder

_FILTER_DELAY_MS = 250
# Long enough that holding an arrow key converts only the row it stops on.
_AUTOPLAY_DELAY_MS = 180
_EXPORT_CONFIRM_FILES = 500
_CLOSE_WAIT_SECONDS = 3
_MENU_TAGS = 8
_FOLDER_PLACEHOLDER = "game root folder works too — pck files are found recursively (Persistent included)"


class ScanOutcome(NamedTuple):
    index: object
    result: object
    model: object
    # The date of the cracked names brought back from the cache, empty when resolved now.
    restored_from: str


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1180, 760)
        self.config = load_config()
        self.index = None
        self.model = None
        self.matches = []
        self.unmatched = []
        self.scan_root = ""
        self.names_path = self.config.get("names", "")
        self.harvest = None
        self.online = None
        self.scan_task = None
        self.online_task = None
        self.export_task = None
        self._is_setting_folder = False
        self.filter_timer = QTimer(self)
        self.filter_timer.setSingleShot(True)
        self.filter_timer.setInterval(_FILTER_DELAY_MS)
        self.filter_timer.timeout.connect(self.apply_filter)
        self.autoplay_timer = QTimer(self)
        self.autoplay_timer.setSingleShot(True)
        self.autoplay_timer.setInterval(_AUTOPLAY_DELAY_MS)
        self.autoplay_timer.timeout.connect(self._autoplay)
        volume = int(self.config.get("volume", 80))
        self.player = Player(volume, self)
        self.player.state_changed.connect(self._on_playback_state_changed)
        self.player.queue_changed.connect(self._on_queue_changed)

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        search_tab = QWidget()
        self.tabs.addTab(search_tab, "Search")
        column = QVBoxLayout(search_tab)

        row = QHBoxLayout()
        self.game_buttons = {}
        self.game_group = QButtonGroup(self)
        for game, profile in GAME_PROFILES.items():
            button = QRadioButton(profile.label)
            button.setToolTip(f"{game}: .blk decryption {profile.blk_format}")
            button.clicked.connect(lambda _checked=False, game=game: self._on_game_clicked(game))
            self.game_group.addButton(button)
            self.game_buttons[game] = button
            row.addWidget(button)
        row.addSpacing(10)
        self.folder_edit = QLineEdit(self.config.get("folder", ""))
        self.folder_edit.setPlaceholderText(_FOLDER_PLACEHOLDER)
        self.folder_edit.textChanged.connect(self._on_folder_changed)
        row.addWidget(self.folder_edit, 1)
        browse_button = QPushButton("Browse...")
        browse_button.clicked.connect(self.pick_folder)
        row.addWidget(browse_button)
        self.crack_check = QCheckBox("Crack")
        self.crack_check.setChecked(bool(self.config.get("crack", True)))
        self.crack_check.setToolTip("Deep name cracking (a minute or two): the game's own tables, tags, event families, context.\n"
                                    "The result is saved per game and comes back in seconds on the next scans,\n"
                                    "until the game files, the name sources or the tool change.")
        row.addWidget(self.crack_check)
        self.scan_button = QPushButton("Scan")
        self.scan_button.setDefault(True)
        self.scan_button.clicked.connect(self.start_scan)
        row.addWidget(self.scan_button)
        column.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(7)
        self.harvest_box = SourceBox("Client harvest")
        self.harvest_box.check.setChecked(True)
        self.harvest_box.check.setToolTip("Use the names harvested in the \"Generate names\" tab")
        row.addWidget(self.harvest_box, 1)
        self.online_box = SourceBox("Online names", "", "Update")
        self.online_box.check.setChecked(True)
        self.online_box.button.clicked.connect(self.start_online_fetch)
        row.addWidget(self.online_box, 1)
        self.file_box = SourceBox("Names file", "txt / json", "Browse...")
        self.file_box.button.clicked.connect(self.pick_names)
        row.addWidget(self.file_box, 1)
        column.addLayout(row)

        body = QHBoxLayout()
        body.setSpacing(7)
        self.rail = FilterRail()
        self.rail.changed.connect(self.apply_filter)
        body.addWidget(self.rail)
        results_column = QVBoxLayout()
        results_column.setSpacing(5)
        row = QHBoxLayout()
        row.addWidget(QLabel("Search:"))
        self.filter_edit = QLineEdit()
        self.filter_edit.setObjectName("searchEdit")
        self.filter_edit.setPlaceholderText("search by name, by tag (state/switch name or id) or by ID — event/bank/wem id")
        self.filter_edit.textChanged.connect(self._on_filter_text_changed)
        row.addWidget(self.filter_edit, 1)
        results_column.addLayout(row)
        self.tree = ResultsTree(self.config.get("column_widths_v4"))
        self.tree.itemSelectionChanged.connect(self._on_selection_changed)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.play_requested.connect(self.play_from_start)
        self.tree.toggle_requested.connect(self._on_toggle_requested)
        self.tree.step_requested.connect(self.player.step)
        self.tree.customContextMenuRequested.connect(self._on_tree_menu)
        copy_action = QAction("Copy IDs", self.tree)
        copy_action.setShortcut(QKeySequence.StandardKey.Copy)
        copy_action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        copy_action.triggered.connect(self.copy_ids)
        self.tree.addAction(copy_action)
        results_column.addWidget(self.tree, 1)
        body.addLayout(results_column, 1)
        column.addLayout(body, 1)

        self.seek_bar = SeekBar(self.player, volume)
        self.seek_bar.volume_changed.connect(self._on_volume_changed)
        column.addWidget(self.seek_bar)

        row = QHBoxLayout()
        icon_color = self.palette().buttonText().color()
        self.play_icon = media_icon("play", icon_color)
        self.pause_icon = media_icon("pause", icon_color)
        self.play_button = QPushButton("Play")
        self.play_button.setIcon(self.play_icon)
        self.play_button.setToolTip("Play or pause the selection (Space).\nEnter or a double click plays it from the start.")
        self.play_button.clicked.connect(self.play_or_pause)
        self.play_button.setEnabled(False)
        row.addWidget(self.play_button)
        self.stop_button = QPushButton("Stop")
        self.stop_button.setIcon(media_icon("stop", icon_color))
        self.stop_button.clicked.connect(self.player.stop)
        self.stop_button.setEnabled(False)
        row.addWidget(self.stop_button)
        self.previous_button = QPushButton()
        self.previous_button.setIcon(media_icon("previous", icon_color))
        self.previous_button.setToolTip("Previous wem of the event (Ctrl+Left)")
        self.previous_button.clicked.connect(lambda: self.player.step(-1))
        self.previous_button.setEnabled(False)
        row.addWidget(self.previous_button)
        self.next_button = QPushButton()
        self.next_button.setIcon(media_icon("next", icon_color))
        self.next_button.setToolTip("Next wem of the event (Ctrl+Right)")
        self.next_button.clicked.connect(lambda: self.player.step(1))
        self.next_button.setEnabled(False)
        row.addWidget(self.next_button)
        self.queue_label = QLabel("")
        row.addWidget(self.queue_label)
        row.addSpacing(6)
        self.autoplay_check = QCheckBox("Play on select")
        self.autoplay_check.setToolTip("Play each row as it gets selected, so the arrow keys browse the sounds")
        self.autoplay_check.setChecked(bool(self.config.get("autoplay", False)))
        row.addWidget(self.autoplay_check)
        row.addSpacing(12)
        self.export_button = QPushButton("Export WEM...")
        self.export_button.setToolTip("Export the selected wems (ctrl/shift click selects more than one;\n"
                                      "selecting an event exports every wem it uses)")
        self.export_button.clicked.connect(self.export_selected)
        self.export_button.setEnabled(False)
        row.addWidget(self.export_button)
        self.copy_button = QPushButton("Copy IDs")
        self.copy_button.setToolTip("Copy the ID of the selected rows (Ctrl+C).\n"
                                    "Right click on the tree for the other copy options.")
        self.copy_button.clicked.connect(self.copy_ids)
        self.copy_button.setEnabled(False)
        row.addWidget(self.copy_button)
        self.export_names_button = QPushButton("Export names...")
        self.export_names_button.clicked.connect(self.export_names)
        self.export_names_button.setEnabled(False)
        row.addWidget(self.export_names_button)
        row.addStretch(1)
        self.message_label = QLabel("")
        self.player.message.connect(self.message_label.setText)
        if not self.player.vgmstream:
            self.message_label.setText("vgmstream missing: it downloads on first play")
        row.addWidget(self.message_label)
        column.addLayout(row)

        status_bar = self.statusBar()
        self.status_label = QLabel("Ready")
        status_bar.addWidget(self.status_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setMaximumHeight(12)
        self.progress_bar.setFixedWidth(170)
        self.progress_bar.setVisible(False)
        status_bar.addPermanentWidget(self.progress_bar)
        self.detail_label = QLabel("")
        status_bar.addPermanentWidget(self.detail_label)

        self.generate_tab = GenerateTab(self.config)
        self.generate_tab.progressed.connect(self._on_progress)
        self.generate_tab.status.connect(self.status_label.setText)
        self.generate_tab.finished.connect(self._on_harvest_finished)
        self.generate_tab.harvested.connect(self._on_harvested)
        self.tabs.addTab(self.generate_tab, "Generate names")

        self.file_box.value.setText(Path(self.names_path).name or "no file loaded")
        self.file_box.check.setChecked(bool(self.names_path))
        folder = self.folder_edit.text().strip()
        game = self.config.get("game")
        if game not in GAME_PROFILES:
            game = detect_game_from_path(folder) or DEFAULT_GAME
        self._set_game(game)
        self.generate_tab.follow_install(folder)

    def _on_progress(self, done, total, message):
        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(max(total, 1))
        self.progress_bar.setValue(done)
        self.status_label.setText(message)

    def _on_game_clicked(self, game):
        # Setting the game again would throw its harvest away.
        if game == self.game:
            return
        folders = dict(self.config.get("folders") or {})
        folder = self.folder_edit.text().strip()
        if folder:
            folders[self.game] = folder
        self.config["folders"] = folders
        self._set_game(game)
        # No install found: better an empty field than another game's path scanned as this game.
        game_folder = folders.get(game) or locate_game_folder(game, near=folder)
        self._is_setting_folder = True
        self.folder_edit.setText(game_folder)
        self._is_setting_folder = False
        if game_folder:
            self.folder_edit.setPlaceholderText(_FOLDER_PLACEHOLDER)
            self.generate_tab.follow_install(game_folder)
        else:
            self.folder_edit.setPlaceholderText(f"select the {GAME_PROFILES[game].label} folder")
            self.generate_tab.blocks_edit.clear()

    def _on_folder_changed(self, text):
        if self._is_setting_folder:
            return
        game = detect_game_from_path(text)
        if game and game != self.game:
            self._set_game(game)
        self.generate_tab.follow_install(text.strip())

    def _set_game(self, game):
        # Names and voices belong to the previous game, and keeping them would mix two games.
        self.game = game
        self.config["game"] = game
        self.game_buttons[game].setChecked(True)
        self.harvest = None
        self.online = None
        self.harvest_box.value.setText("nothing harvested yet")
        self.generate_tab.set_game(game)
        self._show_sources()

    def _show_sources(self):
        blk_text = f".blk {GAME_PROFILES[self.game].blk_format}"
        source_name = source_for(self.game, self.config)["project"].split("/")[-1]
        self.harvest_box.tag.setText(blk_text)
        self.online_box.tag.setText(source_name)
        self.detail_label.setText(f"{blk_text} · {source_name}")
        self.online_box.button.setEnabled(not running(self.online_task))
        if self.online is None and has_online_cache(self.game):
            self.online_box.value.setText("cached — loaded on Scan, Update to refresh")
        elif self.online is None:
            self.online_box.value.setText("not fetched yet — press Update")
        else:
            # An old cache has no roster, and saying so is how the user knows to press Update.
            avatar_text = "no avatar names (Update)"
            if self.online.roster:
                avatar_text = f"{len(self.online.roster):,} avatar names"
            voice_count, label_count = len(self.online.voice_paths), len(self.online.id_names)
            self.online_box.value.setText(f"{voice_count:,} voice · {label_count:,} labels · {avatar_text}")

    def pick_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Game folder", self.folder_edit.text())
        if path:
            self.folder_edit.setText(path)

    def pick_names(self):
        path, _ = QFileDialog.getOpenFileName(self, "Names file", self.names_path, "Names (*.txt *.json);;All files (*)")
        if path:
            self.names_path = path
            self.file_box.value.setText(Path(path).name)
            self.file_box.check.setChecked(True)

    def _on_harvested(self, harvest):
        self.harvest = harvest
        date_text = f" · {harvest.harvested_on}" if harvest.harvested_on else ""
        self.harvest_box.value.setText(f"{len(harvest.names):,} names{date_text}")
        self.harvest_box.check.setChecked(bool(harvest.names))

    def _on_harvest_finished(self):
        self.progress_bar.setVisible(False)
        test_hooks.after_harvest(self)

    def start_online_fetch(self):
        game, config = self.game, dict(self.config)
        self.online_box.button.setEnabled(False)
        self.online_box.value.setText("downloading...")
        self.online_task = Task(lambda progress, cancel: load_online_data(game, config, force=True, progress=progress))
        self.online_task.progressed.connect(self._on_progress)
        self.online_task.succeeded.connect(self._on_online_ready)
        self.online_task.failed.connect(self._on_online_failed)
        self.online_task.start()

    def _on_online_ready(self, online):
        self.progress_bar.setVisible(False)
        # One landing after a game switch has only refreshed that game's cache.
        if online.game == self.game:
            self.online = online
            self.online_box.check.setChecked(True)
        self._show_sources()
        self.online_box.button.setEnabled(True)
        folder = self.folder_edit.text().strip()
        if online.game == self.game and folder and Path(folder).is_dir() and not running(self.scan_task):
            self.start_scan()

    def _on_online_failed(self, message):
        self.progress_bar.setVisible(False)
        self.online_box.button.setEnabled(True)
        self.online_box.value.setText("download failed")
        QMessageBox.warning(self, APP_NAME, f"Could not fetch names:\n{message}")

    def start_scan(self):
        if running(self.scan_task):
            self.scan_task.cancel()
            return
        folder = self.folder_edit.text().strip()
        # An empty field is not a folder, although Path("") is the current directory.
        if not folder or not Path(folder).is_dir():
            QMessageBox.warning(self, APP_NAME, "Select a valid folder")
            return
        names_path = self.names_path if self.file_box.check.isChecked() else ""
        if names_path and not Path(names_path).is_file():
            QMessageBox.warning(self, APP_NAME, "The selected names file no longer exists")
            return
        harvest = self.harvest if self.harvest_box.check.isChecked() else None
        if self.online is None and self.online_box.check.isChecked():
            self.online = read_online_cache(self.game)
            self._show_sources()
        online = self.online if self.online_box.check.isChecked() else None
        if not names_path and harvest is None and online is None:
            message = "No name source: pick a names file, run a harvest, or fetch the online names"
            QMessageBox.warning(self, APP_NAME, message)
            return

        crack = self.crack_check.isChecked()
        folders = dict(self.config.get("folders") or {})
        folders[self.game] = folder
        self.config.update({"names": self.names_path, "folder": folder, "game": self.game, "folders": folders, "crack": crack})
        save_config(self.config)
        self.scan_root = folder
        self.tree.clear()
        self.export_names_button.setEnabled(False)
        self.scan_button.setText("Cancel")
        game = self.game

        def scan(progress, cancel):
            return _scan_and_resolve(game, folder, names_path, harvest, online, crack, progress, cancel)

        self.scan_task = Task(scan)
        self.scan_task.progressed.connect(self._on_progress)
        self.scan_task.succeeded.connect(self._on_scan_done)
        self.scan_task.failed.connect(self._on_scan_failed)
        self.scan_task.cancelled.connect(lambda: self._on_scan_stopped("Scan cancelled"))
        self.scan_task.start()

    def _on_scan_stopped(self, message):
        self.progress_bar.setVisible(False)
        self.scan_button.setText("Scan")
        self.status_label.setText(message)

    def _on_scan_failed(self, message):
        self._on_scan_stopped(message)
        QMessageBox.warning(self, APP_NAME, message)

    def _on_scan_done(self, outcome):
        self.index = outcome.index
        self.model = outcome.model
        self.matches = outcome.result.matches
        self.unmatched = outcome.result.unmatched
        stats = self.index.stats
        message = (f"{stats['pck']:,} pck, {stats['objects']:,} objects, {stats['wem_ids']:,} wems — "
                   f"matches: {len(self.matches):,}, unmatched: {len(self.unmatched):,}")
        if outcome.restored_from:
            message += f" — cracked names restored from {outcome.restored_from}"
        self._on_scan_stopped(message)
        self.export_names_button.setEnabled(bool(self.matches))
        self.rail.refresh(self.model)
        self.apply_filter()
        self._show_sources()
        test_hooks.after_scan(self)

    def _on_filter_text_changed(self, _text):
        self.filter_timer.start()

    def apply_filter(self):
        if self.model is None:
            return
        rail = self.rail
        selection = self.model.filter(self.filter_edit.text(), rail.active_bucket, rail.active_character,
                                      rail.wanted_languages(), rail.audio_only_check.isChecked())
        self.tree.show_selection(self.model, selection, rail.active_character)
        shown_count, row_count = len(selection.rows), len(self.model.rows)
        if shown_count != row_count:
            self.status_label.setText(f"{shown_count:,} of {row_count:,} results shown")

    def play_from_start(self):
        # A double click with Ctrl held leaves nothing selected.
        queue, position = self.tree.playback_queue()
        if position < 0:
            self.player.toggle()
        else:
            self.player.play(queue, position)

    def play_or_pause(self):
        queue, position = self.tree.playback_queue()
        if position < 0 or self.player.is_current(queue[position][1]):
            self.player.toggle()
        else:
            self.player.play(queue, position)

    def _on_toggle_requested(self):
        if not self.player.toggle():
            self.play_or_pause()

    def _on_double_click(self, item, _column):
        # A node without audio of its own, like a character's action, folds and unfolds instead.
        if self.tree.is_playable(item):
            self.play_from_start()
        else:
            item.setExpanded(not item.isExpanded())

    def _on_selection_changed(self):
        self._update_buttons()
        if self.autoplay_check.isChecked():
            self.autoplay_timer.start()

    def _autoplay(self):
        queue, position = self.tree.playback_queue()
        if position >= 0 and not self.player.is_current(queue[position][1]):
            self.player.play(queue, position)

    def _on_queue_changed(self):
        position, queue_length = self.player.position, len(self.player.queue)
        queue_text = f"{position + 1} / {queue_length}" if queue_length > 1 else ""
        self.queue_label.setText(queue_text)
        self.previous_button.setEnabled(position > 0)
        self.next_button.setEnabled(position < queue_length - 1)

    def _on_playback_state_changed(self):
        if self.player.is_playing():
            self.play_button.setText("Pause")
            self.play_button.setIcon(self.pause_icon)
        else:
            self.play_button.setText("Play")
            self.play_button.setIcon(self.play_icon)
        self.stop_button.setEnabled(not self.player.is_stopped())
        self._update_buttons()

    def _on_volume_changed(self, percent):
        self.config["volume"] = percent

    def _update_buttons(self):
        wem_count = self.tree.selected_export_count()
        is_playable = self.tree.is_playable(self.tree.playback_item())
        self.play_button.setEnabled(is_playable or not self.player.is_stopped())
        self.export_button.setEnabled(wem_count > 0 and not running(self.export_task))
        if wem_count < 2:
            self.export_button.setText("Export WEM...")
        else:
            self.export_button.setText(f"Export {wem_count:,} WEM...")
        self.copy_button.setEnabled(bool(self.tree.selectedItems()))

    def export_selected(self):
        jobs = self.tree.selected_export_jobs()
        if not jobs:
            return
        if len(jobs) == 1:
            stem, location = jobs[0]
            path, _ = QFileDialog.getSaveFileName(self, "Export WEM", f"{stem}.wem", "WEM (*.wem)")
            if not path:
                return
            try:
                Path(path).write_bytes(extract_wem_bytes(location))
                self.message_label.setText(f"Exported {Path(path).name}")
            except OSError as e:
                QMessageBox.warning(self, APP_NAME, f"Export failed: {e}")
            return
        if len(jobs) > _EXPORT_CONFIRM_FILES:
            buttons = QMessageBox.StandardButton
            question = f"Export {len(jobs):,} wem files?"
            answer = QMessageBox.question(self, APP_NAME, question, buttons.Yes | buttons.No, buttons.Yes)
            if answer != buttons.Yes:
                return
        start_folder = self.config.get("export_dir") or self.folder_edit.text().strip()
        folder = QFileDialog.getExistingDirectory(self, f"Export {len(jobs):,} WEM files to folder", start_folder)
        if not folder:
            return
        self.config["export_dir"] = folder
        self.export_button.setEnabled(False)
        self.progress_bar.setRange(0, len(jobs))
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.export_task = Task(lambda progress, cancel: export_wems(jobs, folder, progress, cancel))
        self.export_task.progressed.connect(self._on_export_progress)
        self.export_task.succeeded.connect(lambda counts: self._on_export_done(folder, counts))
        self.export_task.failed.connect(self._on_export_failed)
        self.export_task.start()

    def _on_export_progress(self, done, total, message):
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(done)
        self.message_label.setText(message)

    def _on_export_done(self, folder, counts):
        written_count, failed_count = counts
        message = f"Exported {written_count:,} wems to {Path(folder).name}"
        if failed_count:
            message += f", {failed_count:,} failed"
        self.progress_bar.setVisible(False)
        self.message_label.setText(message)
        self._update_buttons()

    def _on_export_failed(self, message):
        self.progress_bar.setVisible(False)
        self._update_buttons()
        QMessageBox.warning(self, APP_NAME, f"Export failed: {message}")

    def export_names(self):
        file_types = "JSON (*.json);;Text (*.txt)"
        path, selected_type = QFileDialog.getSaveFileName(self, "Export names", "event_names.json", file_types)
        if not path:
            return
        if not Path(path).suffix:
            path += ".txt" if selected_type.startswith("Text") else ".json"
        try:
            if Path(path).suffix.lower() == ".txt":
                count = export_txt(self.matches, path)
                self.message_label.setText(f"Exported {count} event names to {Path(path).name}")
            else:
                count = export_json(self.matches, self.unmatched, self.index, self.scan_root, self.names_path, path)
                self.message_label.setText(f"Exported {count} events to {Path(path).name}")
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Export failed: {e}")

    def _copy_lines(self, lines, label):
        lines = merge_unique(lines)
        if not lines:
            self.message_label.setText(f"No {label} in the selection")
            return
        QApplication.clipboard().setText("\n".join(lines))
        if len(lines) == 1:
            self.message_label.setText(f"Copied 1 {label}")
        else:
            self.message_label.setText(f"Copied {len(lines):,} {label}s")

    def copy_ids(self):
        self._copy_lines(self.tree.selected_ids(), "ID")

    def _on_tree_menu(self, position):
        tree = self.tree
        item = tree.itemAt(position)
        if item is not None and not item.isSelected():
            tree.setCurrentItem(item)
        if not tree.selectedItems():
            return
        menu = QMenu(self)
        play_action = menu.addAction("Play")
        play_action.setEnabled(tree.is_playable(tree.playback_item()))
        play_action.triggered.connect(self.play_from_start)
        export_action = menu.addAction(self.export_button.text())
        export_action.setEnabled(self.export_button.isEnabled())
        export_action.triggered.connect(self.export_selected)
        menu.addSeparator()
        copy_action = menu.addAction("Copy ID")
        copy_action.setShortcut(QKeySequence.StandardKey.Copy)
        copy_action.triggered.connect(self.copy_ids)
        menu.addAction("Copy WEM IDs").triggered.connect(lambda: self._copy_lines(tree.selected_wem_ids(), "wem id"))
        menu.addAction("Copy BNK IDs").triggered.connect(lambda: self._copy_lines(tree.selected_bnk_ids(), "bnk id"))
        menu.addAction("Copy name").triggered.connect(lambda: self._copy_lines(tree.selected_names(), "name"))
        menu.addAction("Copy row (tab separated)").triggered.connect(lambda: self._copy_lines(tree.selected_rows_text(), "row"))
        tags = tree.tags_of_item(item) if item is not None else []
        if tags:
            menu.addSeparator()
        for group_id, value_id in tags[:_MENU_TAGS]:
            tag_text = self.model.tags.render([(group_id, value_id)])
            sync_id_text = str(value_id or group_id)
            tag_action = menu.addAction(f"Search tag {tag_text}")
            tag_action.triggered.connect(lambda _checked=False, text=sync_id_text: self.filter_edit.setText(text))
        menu.exec(tree.viewport().mapToGlobal(position))

    def closeEvent(self, event):
        folder = self.folder_edit.text().strip()
        folders = dict(self.config.get("folders") or {})
        if folder:
            folders[self.game] = folder
        self.config.update({
            "column_widths_v4": self.tree.column_widths(),
            "game": self.game,
            "folder": folder,
            "folders": folders,
            "names": self.names_path,
            "crack": self.crack_check.isChecked(),
            "autoplay": self.autoplay_check.isChecked(),
        })
        save_config(self.config)
        for task in (self.scan_task, self.export_task, self.generate_tab.task):
            if running(task):
                task.cancel()
                task.thread.join(_CLOSE_WAIT_SECONDS)
        self.player.shutdown()
        super().closeEvent(event)


def _scan_and_resolve(game, folder, names_path, harvest, online, crack, progress, cancel):
    # Runs in the scan task, which also reads the names file there, once: an export runs to 200 MB.
    file_names, export = [], None
    if names_path:
        try:
            file_names, export = read_names_file(names_path)
        except OSError as e:
            raise RuntimeError(f"Cannot read names file: {e}") from e
    harvested_names = harvest.names if harvest is not None else []
    harvested_voice = harvest.voice if harvest is not None else None
    online_names = online.names if online is not None else []
    names = merge_unique(file_names, harvested_names, online_names)
    index = scan_folder(folder, progress=progress, cancel=cancel)
    if cancel():
        return None
    index.duration_ms_by_wem_id = read_durations(index, game, progress=progress, cancel=cancel)
    if cancel():
        return None
    saved = key = None
    if crack:
        progress(0, 1, "Looking for saved cracked names...")
        key = resolve_key(index, folder, names, names_path, online, harvested_voice)
        saved = load_saved_resolve(game, key)
    if saved is not None:
        result = restore_resolve(index, saved, folder, progress=progress, cancel=cancel)
    else:
        result = resolve_all_matches(index, names, folder, export=export, online=online, harvested_voice=harvested_voice,
                                     progress=progress, cancel=cancel, crack=crack)
    if result is None:
        return None
    if crack and saved is None:
        progress(0, 1, "Saving the cracked names...")
        save_resolve(game, key, result, index)
    progress(0, 1, "Preparing the result list...")
    restored_from = saved.document["saved"] if saved is not None else ""
    return ScanOutcome(index, result, ResultModel(index, result.matches), restored_from)
