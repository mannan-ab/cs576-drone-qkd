# Local ENU metres <-> WGS-84 latitude/longitude.

from __future__ import annotations

import math

WGS84_A = 6_378_137.0                  # semi-major axis, metres
WGS84_E2 = 6.694_379_990_14e-3         # first eccentricity squared


def _radii(lat0_deg: float) -> tuple:
    # (meridional radius R_M, prime-vertical radius R_N) at latitude lat0, metres.
    s = math.sin(math.radians(lat0_deg))
    w = math.sqrt(1.0 - WGS84_E2 * s * s)
    r_n = WGS84_A / w
    r_m = WGS84_A * (1.0 - WGS84_E2) / (w ** 3)
    return r_m, r_n


def enu_to_geodetic(east_m: float, north_m: float, lat0_deg: float, lon0_deg: float) -> tuple:
    # Metres east/north of (lat0, lon0) -> (lat_deg, lon_deg).
    r_m, r_n = _radii(lat0_deg)
    lat = lat0_deg + math.degrees(north_m / r_m)
    lon = lon0_deg + math.degrees(east_m / (r_n * math.cos(math.radians(lat0_deg))))
    return lat, lon


def geodetic_to_enu(lat_deg: float, lon_deg: float, lat0_deg: float, lon0_deg: float) -> tuple:
    # (lat, lon) -> metres (east, north) of (lat0, lon0).
    r_m, r_n = _radii(lat0_deg)
    north = math.radians(lat_deg - lat0_deg) * r_m
    east = math.radians(lon_deg - lon0_deg) * r_n * math.cos(math.radians(lat0_deg))
    return east, north


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    # Great-circle distance in metres (independent check used by the tests).
    r = 6_371_008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))
