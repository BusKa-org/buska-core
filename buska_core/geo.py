"""Geospatial primitives with no framework or model dependencies."""

import math
from collections.abc import Iterable
from itertools import pairwise

EARTH_RADIUS_METERS = 6371000


def haversine_distance_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two lat/lon points, in meters."""
    phi1, phi2 = math.radians(float(lat1)), math.radians(float(lat2))
    delta_phi = math.radians(float(lat2) - float(lat1))
    delta_lambda = math.radians(float(lon2) - float(lon1))
    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    return EARTH_RADIUS_METERS * (2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)))


def path_length_meters(points: Iterable[tuple[float, float]]) -> float:
    """Total length of a polyline of (lat, lon) points, in meters."""
    return sum(
        haversine_distance_meters(lat1, lon1, lat2, lon2)
        for (lat1, lon1), (lat2, lon2) in pairwise(points)
    )
