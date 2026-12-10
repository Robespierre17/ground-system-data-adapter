"""Hand-written site table used only to decide that two apertures are one place.

Station records are still not merged across networks. This catalog answers a
narrower question: do these two contacts mean Svalbard, or two different sites?
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from gsda.models import GroundStation
from gsda.vocab import slug

_MATCH_RADIUS_KM = 5.0


@dataclass(frozen=True)
class Site:
    """One physical place, with the aliases providers use for it."""

    id: str
    name: str
    latitude_deg: float
    longitude_deg: float
    altitude_m: float
    min_elevation_deg: float
    aliases: frozenset[str]


@cache
def load_sites() -> tuple[Site, ...]:
    """Return the packaged site table."""
    raw = files("gsda").joinpath("data/sites.json").read_text(encoding="utf-8")
    payload = json.loads(raw)
    sites: list[Site] = []
    for item in payload["sites"]:
        aliases = {slug(alias) for alias in item["aliases"]}
        aliases.add(slug(item["id"]))
        aliases.add(slug(item["name"]))
        sites.append(
            Site(
                id=item["id"],
                name=item["name"],
                latitude_deg=float(item["latitude_deg"]),
                longitude_deg=float(item["longitude_deg"]),
                altitude_m=float(item["altitude_m"]),
                min_elevation_deg=float(item["min_elevation_deg"]),
                aliases=frozenset(aliases),
            )
        )
    return tuple(sites)


def resolve_site(station: GroundStation) -> Site | None:
    """Match a station to the catalog by alias, then by coordinates within 5 km."""
    tokens = _tokens(station)
    for site in load_sites():
        if any(_alias_hit(token, alias) for token in tokens for alias in site.aliases):
            return site
    if station.latitude_deg is None or station.longitude_deg is None:
        return None
    nearest: Site | None = None
    nearest_km = _MATCH_RADIUS_KM
    for site in load_sites():
        distance = haversine_km(
            station.latitude_deg,
            station.longitude_deg,
            site.latitude_deg,
            site.longitude_deg,
        )
        if distance <= nearest_km:
            nearest = site
            nearest_km = distance
    return nearest


def same_physical_site(left: GroundStation, right: GroundStation) -> bool:
    """True when both stations resolve to one catalog site, or lie within 5 km."""
    left_site = resolve_site(left)
    right_site = resolve_site(right)
    if left_site is not None and right_site is not None:
        return left_site.id == right_site.id
    if None in (
        left.latitude_deg,
        left.longitude_deg,
        right.latitude_deg,
        right.longitude_deg,
    ):
        return False
    assert left.latitude_deg is not None and left.longitude_deg is not None
    assert right.latitude_deg is not None and right.longitude_deg is not None
    return (
        haversine_km(
            left.latitude_deg,
            left.longitude_deg,
            right.latitude_deg,
            right.longitude_deg,
        )
        <= _MATCH_RADIUS_KM
    )


def site_mask_deg(station: GroundStation) -> float | None:
    """Catalog minimum elevation, when the station matches a site."""
    site = resolve_site(station)
    if site is None:
        return None
    return site.min_elevation_deg


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    radius = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    chord = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(chord)))


def _tokens(station: GroundStation) -> set[str]:
    values = [station.site_code, station.name, station.antenna]
    if station.site_code and station.antenna:
        values.append(f"{station.site_code}-{station.antenna}")
    return {slug(value) for value in values if value}


def _alias_hit(token: str, alias: str) -> bool:
    return token == alias or token.startswith(alias + "-") or alias.startswith(token + "-")
