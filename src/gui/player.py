import shutil
import tempfile

from PyQt6.QtCore import QCoreApplication, QObject, Qt, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QWidget

from src.audio import download_vgmstream, extract_wem_bytes, find_vgmstream, wem_to_wav
from src.gui.tasks import Task, running
from src.gui.widgets import ClickSlider, format_ms


class Player(QObject):
    # The queue holds (wem id, location) pairs, the wems of one event, which previous and next walk through.
    message = pyqtSignal(str)
    state_changed = pyqtSignal()
    queue_changed = pyqtSignal()

    def __init__(self, volume, parent=None):
        super().__init__(parent)
        self.media = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.output.setVolume(volume / 100)
        self.media.setAudioOutput(self.output)
        self.media.playbackStateChanged.connect(lambda _state: self.state_changed.emit())
        self.vgmstream = find_vgmstream()
        # Made on the first play, and removed however the application ends.
        self.temp_folder = None
        QCoreApplication.instance().aboutToQuit.connect(self.shutdown)
        self.queue = []
        self.position = -1
        self._requested_location = None
        self._loaded_location = None
        self._request_number = 0
        self._convert_task = None
        self._download_task = None

    def is_playing(self):
        return self.media.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def is_stopped(self):
        return self.media.playbackState() == QMediaPlayer.PlaybackState.StoppedState

    def is_current(self, location):
        if location is not self._requested_location:
            return False
        return location is not self._loaded_location or not self.is_stopped()

    def play(self, queue, position):
        self.queue = queue
        self.position = position
        self.queue_changed.emit()
        self._load(queue[position][1])

    def step(self, delta):
        position = self.position + delta
        if 0 <= position < len(self.queue):
            self.play(self.queue, position)

    def toggle(self):
        # False with nothing loaded, so the caller can play the selection instead.
        if self._loaded_location is None:
            return False
        if self.is_playing():
            self.media.pause()
        else:
            self.media.play()
        return True

    def _load(self, location):
        # A copy already converted starts over, and of several conversions only the latest request plays.
        self._requested_location = location
        self._request_number += 1
        if not self.vgmstream:
            # The wem asked for while downloading plays as soon as vgmstream is there.
            if not running(self._download_task):
                self.message.emit("Downloading vgmstream...")
                self._download_task = Task(lambda progress, cancel: download_vgmstream(progress))
                self._download_task.progressed.connect(lambda _done, _total, text: self.message.emit(text))
                self._download_task.succeeded.connect(self._on_vgmstream_ready)
                self._download_task.failed.connect(self._on_vgmstream_failed)
                self._download_task.start()
            return
        if location is self._loaded_location:
            self.message.emit("")
            self.media.setPosition(0)
            self.media.play()
            return
        self.media.stop()
        self.media.setSource(QUrl())
        self._loaded_location = None
        self.message.emit("Converting...")
        if self.temp_folder is None:
            self.temp_folder = tempfile.mkdtemp(prefix="hoyosoundindexer_")
        request_number, vgmstream, temp_folder = self._request_number, self.vgmstream, self.temp_folder

        def convert(progress, cancel):
            return wem_to_wav(extract_wem_bytes(location), vgmstream, temp_folder, f"hsi_{request_number}")

        # Held until the next conversion, or the finished task could be collected before its result arrives.
        self._convert_task = Task(convert)
        self._convert_task.succeeded.connect(lambda wav_path: self._on_wav_ready(request_number, location, wav_path))
        self._convert_task.failed.connect(lambda error: self._on_wav_failed(request_number, error))
        self._convert_task.start()

    def _on_wav_ready(self, request_number, location, wav_path):
        if request_number != self._request_number:
            return
        self.message.emit("")
        self._loaded_location = location
        self.media.setSource(QUrl.fromLocalFile(wav_path))
        self.media.play()

    def _on_wav_failed(self, request_number, error):
        if request_number != self._request_number:
            return
        # The failed copy is no longer current, so Play tries it again.
        self._requested_location = None
        self.message.emit(f"Error: {error}")

    def stop(self):
        self.media.stop()

    def _on_vgmstream_ready(self, vgmstream):
        self.vgmstream = vgmstream
        self.message.emit("")
        self._load(self._requested_location)

    def _on_vgmstream_failed(self, error):
        self._requested_location = None
        self.message.emit(f"vgmstream download failed: {error}")

    def shutdown(self):
        # Safe to call twice, since both the window's close and the application's quit call it.
        self.media.stop()
        self.media.setSource(QUrl())
        if self.temp_folder is not None:
            shutil.rmtree(self.temp_folder, ignore_errors=True)
            self.temp_folder = None


class SeekBar(QWidget):
    volume_changed = pyqtSignal(int)

    def __init__(self, player, volume):
        super().__init__()
        self.player = player
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.seek_slider = ClickSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.sliderMoved.connect(player.media.setPosition)
        self.seek_slider.clickedValue.connect(player.media.setPosition)
        row.addWidget(self.seek_slider, 1)
        self.time_label = QLabel("0:00 / 0:00")
        row.addWidget(self.time_label)
        row.addSpacing(16)
        row.addWidget(QLabel("Vol"))
        self.volume_slider = ClickSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setFixedWidth(110)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(volume)
        self.volume_slider.valueChanged.connect(self._on_volume_changed)
        row.addWidget(self.volume_slider)
        self.volume_label = QLabel(f"{volume}%")
        self.volume_label.setFixedWidth(34)
        row.addWidget(self.volume_label)
        player.media.positionChanged.connect(self._on_position_changed)
        player.media.durationChanged.connect(self._on_duration_changed)
        player.state_changed.connect(self._on_state_changed)

    def _show_time(self, position, duration):
        self.time_label.setText(f"{format_ms(position)} / {format_ms(duration)}")

    def _on_position_changed(self, position):
        if not self.seek_slider.isSliderDown():
            self.seek_slider.setValue(position)
        self._show_time(position, self.player.media.duration())

    def _on_duration_changed(self, duration):
        self.seek_slider.setRange(0, max(0, duration))
        self._show_time(self.player.media.position(), duration)

    def _on_state_changed(self):
        if self.player.is_stopped():
            self.seek_slider.setValue(0)
            self._show_time(0, self.player.media.duration())

    def _on_volume_changed(self, percent):
        self.player.output.setVolume(percent / 100)
        self.volume_label.setText(f"{percent}%")
        self.volume_changed.emit(percent)
