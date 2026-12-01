"""Cooperative operation deadline shared by HTTP and DuckDB connections."""

from contextvars import ContextVar
from time import monotonic
from .contracts import ContractError

deadline = ContextVar("deadline", default=None)


def remaining():
    end = deadline.get()
    return None if end is None else max(0, end - monotonic())


def check_deadline():
    left = remaining()
    if left is not None and left <= 0:
        raise ContractError("deadline_exceeded")
