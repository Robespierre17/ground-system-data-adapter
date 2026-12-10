"""Ground Station Data Adapter.

Convert contact schedules from several ground networks into one canonical
dataset, then merge those datasets into a single timeline.
"""

from gsda.adapters.base import ProviderInfo
from gsda.errors import ConversionError, GsdaError, SchemaVersionError, UnknownProviderError
from gsda.models import (
    SCHEMA_VERSION,
    CanonicalDataset,
    Commitment,
    Contact,
    ContactStatus,
    FailureCategory,
    GroundStation,
    Issue,
    LinkEvent,
    LinkEventKind,
    OrbitRegime,
    Overlap,
    OverlapDisposition,
    OverlapKind,
    Polarization,
    RfBand,
    Satellite,
    SourceDescriptor,
    StationOutage,
    WindowKind,
    export_json_schema,
)
from gsda.overlap import detect_overlaps
from gsda.service import convert, list_providers, load_dataset, merge

__version__ = "1.1.0"

__all__ = [
    "SCHEMA_VERSION",
    "CanonicalDataset",
    "Commitment",
    "Contact",
    "ContactStatus",
    "ConversionError",
    "FailureCategory",
    "GroundStation",
    "GsdaError",
    "Issue",
    "LinkEvent",
    "LinkEventKind",
    "OrbitRegime",
    "Overlap",
    "OverlapDisposition",
    "OverlapKind",
    "Polarization",
    "ProviderInfo",
    "RfBand",
    "Satellite",
    "SchemaVersionError",
    "SourceDescriptor",
    "StationOutage",
    "UnknownProviderError",
    "WindowKind",
    "__version__",
    "convert",
    "detect_overlaps",
    "export_json_schema",
    "list_providers",
    "load_dataset",
    "merge",
]
