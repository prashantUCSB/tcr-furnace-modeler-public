"""
Generic background calculation worker (QThread wrapper).

Usage pattern in a panel:
    def run_calculation(self):
        params = self._gather_params()
        acc    = self._accuracy.get_config()

        def _fn(progress_cb, cancel_check):
            return self._do_compute(params, acc, progress_cb, cancel_check)

        self._worker = CalcWorker(_fn, parent=self)
        self._worker.progress_updated.connect(self.progress_updated)   # int 0-100
        self._worker.result_ready.connect(self._on_result)
        self._worker.error_occurred.connect(self._on_error)
        self._worker.cancelled.connect(self._on_cancelled)
        self._worker.finished.connect(self._on_worker_done)
        self.computation_started.emit("Calculating…")
        self._worker.start()

The compute function `_do_compute` must NOT touch any Qt widgets — only
NumPy arrays, dataclasses, and engine calls.  All Qt / Matplotlib updates
go in `_on_result`, which is called on the main thread via signal.
"""
from __future__ import annotations

from typing import Callable, Any
from PyQt6.QtCore import QThread, pyqtSignal


class _CancelledError(Exception):
    """Raised inside a compute function when the user requests cancellation."""


def make_cancel_raiser(worker: "CalcWorker") -> Callable[[], None]:
    """
    Return a callable that raises _CancelledError when the worker has been
    asked to stop.  Pass this as `cancel_check` into `_do_compute`.

        cancel_check()   # raises _CancelledError if cancelled
    """
    def _check():
        if worker.is_cancelled:
            raise _CancelledError()
    return _check


class CalcWorker(QThread):
    """
    Runs a callable in a background thread and reports progress + result
    back to the main thread via Qt signals.

    The callable signature must be::

        fn(progress_cb: Callable[[float], None],
           cancel_check: Callable[[], None]) -> Any

    where:
      - progress_cb(pct)  emits a progress value in [0, 100]
      - cancel_check()    raises _CancelledError if cancellation was requested
    """

    progress_updated = pyqtSignal(int)     # 0–100
    result_ready     = pyqtSignal(object)  # the return value of fn()
    error_occurred   = pyqtSignal(str)     # stringified exception
    cancelled        = pyqtSignal()        # emitted when cancel was requested

    def __init__(self, fn: Callable, parent=None):
        super().__init__(parent)
        self._fn = fn
        self._cancelled = False

    def request_cancel(self):
        """Signal the worker to stop after the current engine call returns."""
        self._cancelled = True

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled

    # ------------------------------------------------------------------

    def run(self):
        try:
            result = self._fn(self._emit_progress, make_cancel_raiser(self))
            if not self._cancelled:
                self.result_ready.emit(result)
            else:
                self.cancelled.emit()
        except _CancelledError:
            self.cancelled.emit()
        except Exception as exc:
            import traceback
            traceback.print_exc()
            self.error_occurred.emit(str(exc))

    def _emit_progress(self, pct: float):
        if not self._cancelled:
            self.progress_updated.emit(int(max(0.0, min(100.0, pct))))
