"""Stable issue codes.

Downstream tools may branch on these strings. Add codes; do not rename them
without a schema major version bump.
"""

from __future__ import annotations


class Code:
    """Machine-readable issue codes emitted by adapters and merge."""

    PARSE_ERROR = "parse_error"
    MISSING_COLUMN = "missing_column"
    MISSING_FIELD = "missing_field"
    INVALID_TYPE = "invalid_type"
    INVALID_TIMESTAMP = "invalid_timestamp"
    NAIVE_TIMESTAMP = "naive_timestamp"
    INVALID_TIMEZONE = "invalid_timezone"
    TIMEZONE_IGNORED = "timezone_ignored"
    INVALID_UNIT = "invalid_unit"
    AMBIGUOUS_UNIT = "ambiguous_unit"
    INVALID_NUMBER = "invalid_number"
    OUT_OF_RANGE = "out_of_range"
    UNKNOWN_STATUS = "unknown_status"
    UNKNOWN_BAND = "unknown_band"
    UNKNOWN_POLARIZATION = "unknown_polarization"
    UNKNOWN_FIELD = "unknown_field"
    UNKNOWN_VALUE = "unknown_value"
    EMPTY_SCHEDULE = "empty_schedule"
    EMPTY_INPUT = "empty_input"
    SKIPPED_NON_SPACECRAFT = "skipped_non_spacecraft"
    ORPHAN_LINK_EVENT = "orphan_link_event"
    INVALID_RECORD = "invalid_record"
    COSPAR_FORMAT = "cospar_format"
    DUPLICATE_CONTACT_ID = "duplicate_contact_id"
    DUPLICATE_STATUS_DISAGREEMENT = "duplicate_status_disagreement"
    SATELLITE_FIELD_CONFLICT = "satellite_field_conflict"
    SATELLITE_NAME_COLLISION = "satellite_name_collision"
    MERGE_SATELLITE_CONFLICT = "merge_satellite_conflict"
    STATION_FIELD_CONFLICT = "station_field_conflict"
    MERGE_STATION_CONFLICT = "merge_station_conflict"
    OUTSIDE_SCHEDULE_WINDOW = "outside_schedule_window"
    ROUNDED_QUANTITY = "rounded_quantity"
    VOLUME_EXCEEDS_CAPACITY = "volume_exceeds_capacity"
    ELEVATION_BELOW_MASK = "elevation_below_mask"
    NONEXISTENT_LOCAL_TIME = "nonexistent_local_time"
    AMBIGUOUS_LOCAL_TIME = "ambiguous_local_time"

    # Produced by merge (or overlap detection) and recomputed from the contacts.
    # Copies on input datasets are dropped so merging a timeline again does not
    # report the same disagreement twice. Adapter-level field conflicts are not
    # in this set: those warnings are the only record of a value that was dropped.
    MERGE_DERIVED = frozenset(
        {
            DUPLICATE_STATUS_DISAGREEMENT,
            SATELLITE_NAME_COLLISION,
            MERGE_SATELLITE_CONFLICT,
            MERGE_STATION_CONFLICT,
        }
    )


STRUCTURAL_CODES = frozenset(
    {
        Code.PARSE_ERROR,
        Code.MISSING_COLUMN,
        Code.EMPTY_INPUT,
    }
)
