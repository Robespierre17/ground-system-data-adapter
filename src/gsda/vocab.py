"""Shared token parsers for bands, polarization, catalog ids, and failure text."""

from __future__ import annotations

import re

from gsda.models import FailureCategory, OrbitRegime, Polarization, RfBand

_COSPAR = re.compile(r"^\d{4}-\d{3}[A-Z]{1,3}$")

_BANDS: dict[str, RfBand] = {
    "vhf": RfBand.VHF,
    "uhf": RfBand.UHF,
    "l": RfBand.L,
    "s": RfBand.S,
    "c": RfBand.C,
    "x": RfBand.X,
    "ku": RfBand.KU,
    "ka": RfBand.KA,
    "optical": RfBand.OPTICAL,
    "unknown": RfBand.UNKNOWN,
}

_POLARIZATION: dict[str, Polarization] = {
    "rhcp": Polarization.RHCP,
    "rhc": Polarization.RHCP,
    "right_hand": Polarization.RHCP,
    "righthand": Polarization.RHCP,
    "right-hand": Polarization.RHCP,
    "lhcp": Polarization.LHCP,
    "lhc": Polarization.LHCP,
    "left_hand": Polarization.LHCP,
    "lefthand": Polarization.LHCP,
    "left-hand": Polarization.LHCP,
    "linear_horizontal": Polarization.LINEAR_H,
    "linear-horizontal": Polarization.LINEAR_H,
    "horizontal": Polarization.LINEAR_H,
    "h": Polarization.LINEAR_H,
    "linear_vertical": Polarization.LINEAR_V,
    "linear-vertical": Polarization.LINEAR_V,
    "vertical": Polarization.LINEAR_V,
    "v": Polarization.LINEAR_V,
    "none": Polarization.NONE,
    "unknown": Polarization.UNKNOWN,
}

_FAILURE_RULES: tuple[tuple[str, FailureCategory], ...] = (
    ("customer", FailureCategory.CUSTOMER),
    ("rain", FailureCategory.WEATHER),
    ("snow", FailureCategory.WEATHER),
    ("weather", FailureCategory.WEATHER),
    ("fade", FailureCategory.WEATHER),
    ("mask", FailureCategory.MASK),
    ("minimum elevation", FailureCategory.MASK),
    ("ephemeris", FailureCategory.EPHEMERIS),
    ("tle", FailureCategory.EPHEMERIS),
    ("pointing", FailureCategory.EPHEMERIS),
    ("frame", FailureCategory.NO_FRAMES),
    ("lock", FailureCategory.RF_LOCK),
    ("carrier", FailureCategory.RF_LOCK),
    ("antenna", FailureCategory.EQUIPMENT),
    ("hardware", FailureCategory.EQUIPMENT),
    ("preempt", FailureCategory.SCHEDULING),
    ("conflict", FailureCategory.SCHEDULING),
    ("cancel", FailureCategory.SCHEDULING),
)


def canonical_satellite_id(name: str, norad_id: int | None) -> str:
    """Prefer a catalog id. Fall back to a normalized name."""
    if norad_id is not None:
        return f"norad:{norad_id}"
    return f"name:{normalize_name(name)}"


def canonical_station_id(
    network: str,
    *,
    site_code: str | None,
    name: str,
    antenna: str | None = None,
) -> str:
    """Id for an aperture (when ``antenna`` is set) or a site."""
    base = site_code if site_code else name
    ident = f"gs:{network}:{slug(base)}"
    if antenna:
        ident = f"{ident}:{slug(antenna)}"
    return ident


def normalize_name(name: str) -> str:
    """Case-fold and strip separators so ``HELIOS-1`` and ``Helios 1`` match."""
    return "".join(character for character in name.casefold() if character.isalnum())


def slug(value: str) -> str:
    """Lowercase identifier safe to embed in a canonical id."""
    parts: list[str] = []
    pending_dash = False
    for character in value.strip().casefold():
        if character.isalnum():
            if pending_dash and parts:
                parts.append("-")
            pending_dash = False
            parts.append(character)
        else:
            pending_dash = True
    return "".join(parts).strip("-")


def parse_band(value: str) -> RfBand | None:
    """Parse a band token such as ``X``, ``S-band``, or ``Ka``. Unknown tokens return None."""
    token = value.strip().casefold().replace("_", "-").replace(" ", "-")
    token = token.removesuffix("-band")
    return _BANDS.get(token)


def parse_polarization(value: str) -> Polarization | None:
    """Parse a polarization token. ``RIGHT_HAND`` maps to ``RHCP``."""
    token = value.strip().casefold().replace(" ", "_")
    return _POLARIZATION.get(token)


def parse_orbit_regime(value: str) -> OrbitRegime | None:
    """Parse an orbit regime token. Unknown tokens return None."""
    token = value.strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = {"sunsynchronous": "sso", "sun_synchronous": "sso"}
    token = aliases.get(token, token)
    try:
        return OrbitRegime(token)
    except ValueError:
        return None


def cospar_is_plausible(value: str) -> bool:
    """True for an international designator like ``2026-101A``."""
    return _COSPAR.match(value.strip()) is not None


def classify_failure(reason: str | None) -> FailureCategory | None:
    """Best-effort category for a free-text failure reason.

    This is a keyword heuristic for filtering, not a CCSDS or vendor taxonomy.
    The original text is always preserved on the contact.
    """
    if reason is None:
        return None
    text = reason.casefold()
    if not text.strip():
        return None
    for needle, category in _FAILURE_RULES:
        if needle in text:
            return category
    return FailureCategory.UNKNOWN
