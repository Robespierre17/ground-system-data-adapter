"""Shared paths and a fixed clock so checked-in examples stay reproducible."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures" / "synthetic"
NOW = datetime(2027, 1, 19, 12, 0, tzinfo=UTC)
