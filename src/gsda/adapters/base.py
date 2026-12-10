"""Adapter interface implemented by each provider."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from gsda.models import CanonicalDataset


@dataclass(frozen=True)
class ProviderInfo:
    """Public description of a registered adapter."""

    name: str
    media_type: str
    summary: str


class ProviderAdapter(Protocol):
    """One provider format.

    ``build`` records every problem it can see and omits only the records that
    had error-severity issues. The caller decides whether those errors refuse
    the file (strict) or travel with the dataset (lenient). Structural failures
    (unreadable input, missing columns) still produce a dataset whose issues
    the caller treats as fatal.
    """

    name: str
    summary: str
    media_type: str

    def build(
        self,
        data: bytes,
        *,
        source_name: str | None,
        now: datetime,
        duplicate_tolerance: timedelta,
    ) -> CanonicalDataset:
        """Parse ``data`` into a canonical dataset."""
