"""Qt <-> engine bridge.

Engine callbacks arrive on the engine thread; they are turned into Qt signals
(delivered queued to the GUI thread). Progress is not signalled per update:
the latest snapshot is stored and the GUI samples it on a timer, so a fast
download cannot flood the event queue.
"""

from __future__ import annotations

import copy

from PySide6.QtCore import QObject, Signal

from fastfetch.core.errors import FastFetchError
from fastfetch.core.runtime import ManagerRuntime


def error_text(err: BaseException) -> str:
    if isinstance(err, FastFetchError):
        return err.user_message()
    return f"{type(err).__name__}: {err}"


class EngineBridge(QObject):
    recordChanged = Signal(int)
    recordAdded = Signal(int)
    recordDeleted = Signal(int)
    listChanged = Signal()
    eventLogged = Signal(int, str)
    externalRequest = Signal(dict)
    errorRaised = Signal(str)
    _callback = Signal(object, object, object)

    def __init__(self, runtime: ManagerRuntime):
        super().__init__()
        self.runtime = runtime
        self.manager = runtime.manager
        self.latest_progress: dict = {}
        self._callback.connect(self._dispatch)
        self.manager.add_listener(self._on_engine)

    def _on_engine(self, kind: str, rid, payload) -> None:
        if kind == "progress":
            self.latest_progress[rid] = payload
        elif kind == "event":
            self.eventLogged.emit(int(rid), str(payload))
        elif kind == "added":
            self.recordAdded.emit(int(rid))
        elif kind == "deleted":
            self.latest_progress.pop(rid, None)
            self.recordDeleted.emit(int(rid))
        elif kind == "reordered" or rid is None:
            self.listChanged.emit()
        else:
            self.recordChanged.emit(int(rid))

    def call(self, fn, *args, on_done=None, on_error=None, **kwargs) -> None:
        """Run fn on the engine loop; callbacks run on the GUI thread."""
        future = self.runtime.call(fn, *args, **kwargs)

        def done(f):
            if f.cancelled():  # the engine is shutting down
                return
            try:
                result, err = f.result(), None
            except BaseException as exc:  # delivered to the GUI, never swallowed
                result, err = None, exc
            self._callback.emit((on_done, on_error), result, err)
        future.add_done_callback(done)

    def _dispatch(self, callbacks, result, err) -> None:
        on_done, on_error = callbacks
        if err is not None:
            if on_error is not None:
                on_error(err)
            else:
                self.errorRaised.emit(error_text(err))
        elif on_done is not None:
            on_done(result)

    def call_sync(self, fn, *args, timeout: float = 10.0, **kwargs):
        return self.runtime.call_sync(fn, *args, timeout=timeout, **kwargs)

    def record(self, rid: int):
        return self.call_sync(lambda: copy.copy(self.manager.record(rid)))

    def records(self):
        return self.call_sync(lambda: [copy.copy(r) for r in self.manager.list()])
