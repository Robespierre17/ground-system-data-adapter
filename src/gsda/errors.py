"""Exceptions raised by the public API.

Record-level problems are normally :class:`gsda.models.Issue` values on a
dataset. These exceptions are for calls that cannot return a dataset:
unknown provider, unreadable input, a blocking validation error in strict
mode, or a schema version this release does not read.
"""

from __future__ import annotations

from gsda.models import SCHEMA_VERSION, Issue, format_issues


class GsdaError(Exception):
    """Base error for the Ground Station Data Adapter."""


class UnknownProviderError(GsdaError):
    """The caller named a provider that is not registered."""

    def __init__(self, name: str, known: list[str]) -> None:
        self.name = name
        self.known = known
        joined = ", ".join(known) if known else "(none)"
        super().__init__(f"unknown provider {name!r}; known providers: {joined}")


class SchemaVersionError(GsdaError):
    """A dataset's ``schema_version`` is not the version this release reads."""

    def __init__(self, found: object, *, expected: str = SCHEMA_VERSION) -> None:
        self.found = found
        self.expected = expected
        super().__init__(f"unsupported schema_version {found!r}; this release reads {expected}")


class ConversionError(GsdaError):
    """Strict conversion or merge refused the input.

    ``issues`` includes warnings as well as the errors that caused the refusal,
    so a caller can show every problem in one pass.
    """

    def __init__(self, issues: list[Issue]) -> None:
        self.issues = issues
        super().__init__(format_issues(issues))
