"""One cooperative job per plugin. Only the worker function runs outside the GUI thread."""
from threading import Event
from time import monotonic

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import QApplication, QProgressDialog


class TaskCancelled(Exception):
    pass


class TaskContext:
    def __init__(self, report):
        self._stop = Event()
        self._report = report
        self._last = 0.0

    @property
    def cancelled(self):
        return self._stop.is_set()

    def cancel(self):
        self._stop.set()

    def checkpoint(self):
        if self.cancelled:
            raise TaskCancelled()

    def progress(self, percent, text=""):
        self.checkpoint()
        now = monotonic()
        if now - self._last >= 0.05:
            self._last = now
            self._report(max(0, min(100, int(percent))), str(text)[:256])


class _Job(QThread):
    reported = Signal(int, str)

    def __init__(self, work):
        super().__init__()
        self.work = work
        self.context = TaskContext(self.reported.emit)
        self.result = None
        self.error = None

    def run(self):
        try:
            self.context.checkpoint()
            self.result = self.work(self.context)
        except TaskCancelled:
            self.context.cancel()
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"


class PluginTasks(QObject):
    # Failed page constructors can leave a cancelling job with no widget owner.
    _running = set()

    def __init__(self, parent_widget, log, notify):
        super().__init__()
        self._parent_widget = parent_widget
        self._log = log
        self._notify = notify
        self._job = self._dialog = None
        self._closed = False

    @property
    def busy(self):
        return self._job is not None

    def run(self, title, work, *, on_done=None, on_error=None, on_cancel=None, show_progress=True, on_progress=None):
        if QThread.currentThread() != QApplication.instance().thread():
            raise RuntimeError("请从界面线程提交任务。")
        if self.busy or self._closed:
            raise RuntimeError("插件仍有任务运行或已停用。")
        if not callable(work) or any(f is not None and not callable(f) for f in (on_done, on_error, on_cancel, on_progress)):
            raise TypeError("任务及回调必须可调用。")
        self._callbacks = on_done, on_error, on_cancel
        self._on_progress = on_progress
        job = _Job(work)
        if show_progress:
            dialog = QProgressDialog(str(title), "取消", 0, 0, self._parent_widget)
            dialog.setWindowTitle(str(title))
            dialog.setMinimumDuration(0)
            dialog.setAutoClose(False)
            dialog.setAutoReset(False)
            dialog.canceled.connect(job.context.cancel)
            self._dialog = dialog
            dialog.show()
        self._job = job
        self._running.add(self)
        job.reported.connect(self._progress)
        job.finished.connect(self._finish)
        job.start()
        return job.context.cancel

    @Slot(int, str)
    def _progress(self, percent, text):
        if self.busy and not self._closed and self._on_progress:
            try:
                self._on_progress(percent)
            except Exception as exc:
                self._log(f"task progress: {exc}")
        if self._dialog and self.busy and not self._job.context.cancelled:
            self._dialog.setMaximum(100)
            self._dialog.setValue(percent)
            if text:
                self._dialog.setLabelText(text)

    @classmethod
    def any_running(cls):
        return bool(cls._running)

    def cancel(self):
        if self.busy:
            self._job.context.cancel()

    def _dismiss(self):
        if self._dialog:
            self._dialog.hide()
            self._dialog.deleteLater()
            self._dialog = None

    def dispose(self):
        self._closed = True
        self.cancel()
        self._dismiss()

    @Slot()
    def _finish(self):
        job, self._job = self._job, None
        done, failed, cancelled = self._callbacks
        self._callbacks = ()
        self._on_progress = None
        self._running.discard(self)
        self._dismiss()
        job.deleteLater()
        if self._closed:
            return
        try:
            if job.error:
                self._log(job.error)
                if failed:
                    failed(job.error)
                else:
                    self._notify("插件任务失败：" + job.error)
            elif job.context.cancelled:
                if cancelled:
                    cancelled()
            elif done:
                done(job.result)
        except Exception as exc:
            self._log(f"task callback: {exc}")
            self._notify("插件任务回调失败：" + str(exc))
