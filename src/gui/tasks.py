import threading

from PyQt6.QtCore import QObject, pyqtSignal


class Task(QObject):
    # work(progress, cancel) runs in the background, then exactly one of the result signals follows.
    # A daemon thread never blocks the exit, while a QThread still running when destroyed would abort the process.
    progressed = pyqtSignal(int, int, str)
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, work):
        super().__init__()
        self._work = work
        self._cancel = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def _run(self):
        try:
            result = self._work(self.progressed.emit, self._cancel.is_set)
        except Exception as e:
            self.failed.emit(str(e) or type(e).__name__)
            return
        if self._cancel.is_set():
            self.cancelled.emit()
        else:
            self.succeeded.emit(result)

    def cancel(self):
        self._cancel.set()


def running(task):
    return task is not None and task.thread.is_alive()
