"""Cooperative operation deadlines and client disconnects."""

from contextvars import ContextVar
from threading import Event, Lock
from time import monotonic
from .contracts import ContractError

deadline = ContextVar("deadline", default=None)
cancellation = ContextVar("cancellation", default=None)


class Cancellation:
    """One request owns its cancellation signal and live connection interrupts."""

    def __init__(self):
        self.event = Event()
        self.lock = Lock()
        self.callbacks = set()

    def cancel(self):
        with self.lock:
            self.event.set()
            for callback in self.callbacks:
                callback()

    def register(self, callback):
        with self.lock:
            if self.event.is_set():
                raise ContractError("deadline_exceeded")
            self.callbacks.add(callback)

    def unregister(self, callback):
        with self.lock:
            self.callbacks.discard(callback)


def remaining():
    end = deadline.get()
    return None if end is None else max(0, end - monotonic())


def check_deadline():
    signal = cancellation.get()
    left = remaining()
    if (signal is not None and signal.event.is_set()) or (
        left is not None and left <= 0
    ):
        raise ContractError("deadline_exceeded")
