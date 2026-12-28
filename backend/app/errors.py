"""Shared API error types. Messages never use banned terminology."""

from __future__ import annotations


class ApiError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class QueueFullError(Exception):
    """The single matcher queue is full (maxsize 1000)."""
