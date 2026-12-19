"""Blocking I/O in a worker, with an application-modal GUI event loop."""
from time import monotonic
from PySide6.QtCore import QThread, QTimer, Qt
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QVBoxLayout


class _Call(QThread):
    result = error = None

    def __init__(self, operation):
        super().__init__()
        self.operation = operation

    def run(self):
        try:
            self.result = self.operation()
        except Exception as exc:
            self.error = exc


class _Wait(QDialog):
    def reject(self):
        # Never dismiss a commit in progress with Escape.
        pass


def run_io(host, title, operation):
    if getattr(host, "_io_busy", False):
        raise RuntimeError("请等待当前操作完成。")
    dialog = _Wait(host)
    dialog.setWindowTitle(title)
    dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.setMinimumWidth(360)
    layout = QVBoxLayout(dialog)
    label = QLabel(title)
    layout.addWidget(label)
    bar = QProgressBar()
    bar.setRange(0, 0)
    layout.addWidget(bar)
    start = monotonic()
    timer = QTimer(dialog)
    timer.timeout.connect(lambda: label.setText(f"{title}   ·   {monotonic()-start:.0f} 秒"))
    job = _Call(operation)
    job.finished.connect(dialog.accept, Qt.ConnectionType.QueuedConnection)
    host._io_busy = True
    try:
        timer.start(500)
        job.start()
        dialog.exec()
        job.wait()
        if job.error is not None:
            raise job.error
        return job.result
    finally:
        timer.stop()
        host._io_busy = False
        dialog.deleteLater()
