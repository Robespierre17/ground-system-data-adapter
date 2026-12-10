"""Explicit adapter registry.

Adding a provider is one class plus one line in ``_load``. There is no
entrypoint scan: a reviewer can see every format this release accepts.
"""

from __future__ import annotations

from gsda.adapters.aws_ground_station import AwsGroundStationAdapter
from gsda.adapters.base import ProviderAdapter, ProviderInfo
from gsda.adapters.ccsds_simple_schedule import CcsdsSimpleScheduleAdapter
from gsda.adapters.ksat import KsatAdapter
from gsda.errors import UnknownProviderError


def load_adapters() -> dict[str, ProviderAdapter]:
    """Return the adapters shipped with this release, keyed by provider id."""
    adapters: list[ProviderAdapter] = [
        AwsGroundStationAdapter(),
        KsatAdapter(),
        CcsdsSimpleScheduleAdapter(),
    ]
    return {adapter.name: adapter for adapter in adapters}


def get_adapter(name: str) -> ProviderAdapter:
    """Return the adapter for ``name`` or raise ``UnknownProviderError``."""
    adapters = load_adapters()
    try:
        return adapters[name]
    except KeyError as exc:
        raise UnknownProviderError(name, sorted(adapters)) from exc


def list_providers() -> list[ProviderInfo]:
    """Provider ids, media types, and one-line summaries, in registry order."""
    return [
        ProviderInfo(name=adapter.name, media_type=adapter.media_type, summary=adapter.summary)
        for adapter in load_adapters().values()
    ]
