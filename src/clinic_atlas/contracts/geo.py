"""Pure-stdlib geospatial guards, Haversine math, and Encoded Polyline helpers."""

from __future__ import annotations

import math
from collections.abc import Sequence

_EARTH_RADIUS_METERS: float = 6_371_008.8
_METERS_PER_MILE: float = 1_609.344

# Exclusion polygons for LA County Channel Islands (must never appear in Mainland LA cohorts)
SANTA_CATALINA_EXCLUSION_RING: tuple[tuple[float, float], ...] = (
    (-118.63, 33.28),
    (-118.28, 33.28),
    (-118.28, 33.50),
    (-118.63, 33.50),
    (-118.63, 33.28),
)

SAN_CLEMENTE_EXCLUSION_RING: tuple[tuple[float, float], ...] = (
    (-118.64, 32.78),
    (-118.32, 32.78),
    (-118.32, 33.06),
    (-118.64, 33.06),
    (-118.64, 32.78),
)

# Deterministic M0 Mainland Los Angeles County outer boundary guard (lon, lat).
# Official TIGER/Line mainland polygon replaces/augments this guard in Layer 1 (M1).
MAINLAND_LA_COUNTY_GUARD_RING: tuple[tuple[float, float], ...] = (
    (-118.9500, 34.0400),  # Leo Carrillo / Ventura coast
    (-118.9300, 34.1100),  # Western Santa Monica Mtns
    (-118.8200, 34.1500),  # Westlake Village LA side (south of Thousand Oaks)
    (-118.7950, 34.1600),  # Westlake / Agoura Hills north border
    (-118.7400, 34.1650),  # Agoura / Calabasas border
    (-118.6680, 34.1800),  # East of Bell Canyon (Ventura)
    (-118.6680, 34.2750),  # East of Rocky Peak / Simi Valley East
    (-118.7050, 34.3400),  # Santa Susana / Oat Mtn border
    (-118.7500, 34.4200),  # Santa Clarita / Ventura border
    (-118.8900, 34.8233),  # NW Kern / Ventura / LA tripoint (west of Gorman)
    (-117.6460, 34.8233),  # NE Kern / San Bernardino / LA tripoint
    (-117.6460, 34.2600),  # Wrightwood / Mt Baldy eastern border
    (-117.6850, 34.1400),  # San Antonio Canyon stepping west of Upland
    (-117.7050, 34.1100),  # San Antonio Creek east of Claremont, west of Upland/Montclair
    (-117.7150, 34.0400),  # East of Pomona, west of Montclair/Ontario/Chino
    (-117.7600, 34.0100),  # South Pomona / Phillips Ranch west of Chino
    (-117.7850, 33.9800),  # Diamond Bar south border west of Chino Hills
    (-117.8600, 33.9650),  # Brea Canyon / Rowland Heights north of Brea
    (-117.9500, 33.9550),  # La Habra Heights north of La Habra
    (-117.9950, 33.9200),  # La Mirada NE border
    (-118.0050, 33.9050),  # La Mirada SE border (west of Buena Park)
    (-118.0350, 33.8750),  # Coyote Creek NW of Buena Park
    (-118.0550, 33.8550),  # Cerritos east border (west of West La Palma)
    (-118.0580, 33.8350),  # Hawaiian Gardens east border (west of Cypress)
    (-118.0680, 33.8220),  # Hawaiian Gardens south border (north of Los Alamitos)
    (-118.0950, 33.8220),  # San Gabriel River NW of Los Alamitos
    (-118.1100, 33.7450),  # Alamitos Bay (west of Seal Beach)
    (-118.1900, 33.7400),  # Long Beach harbor coastline
    (-118.2950, 33.7000),  # San Pedro / Point Fermin
    (-118.4280, 33.7380),  # Rancho Palos Verdes / Point Vicente
    (-118.4320, 33.7720),  # Rancho Palos Verdes / Lunada Bay (west of -118.425)
    (-118.4200, 33.8050),  # Palos Verdes Estates / Malaga Cove
    (-118.4050, 33.8450),  # Redondo Beach coastline
    (-118.4350, 33.9200),  # El Segundo / Playa del Rey coast
    (-118.4750, 33.9750),  # Venice / Marina del Rey coast
    (-118.5150, 34.0150),  # Santa Monica coast
    (-118.6800, 34.0200),  # Malibu east coast
    (-118.8100, 34.0000),  # Point Dume
    (-118.9500, 34.0400),  # Close ring
)


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in meters between two WGS84 points."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    sin_half_phi = math.sin(d_phi / 2.0)
    sin_half_lam = math.sin(d_lambda / 2.0)
    a = sin_half_phi * sin_half_phi + math.cos(phi1) * math.cos(phi2) * sin_half_lam * sin_half_lam
    a = min(1.0, max(0.0, a))
    return 2.0 * _EARTH_RADIUS_METERS * math.asin(math.sqrt(a))


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in statute miles between two WGS84 points."""
    return haversine_meters(lat1, lon1, lat2, lon2) / _METERS_PER_MILE


def _point_on_segment(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
    eps: float = 1e-12,
) -> bool:
    cross = (px - ax) * (by - ay) - (py - ay) * (bx - ax)
    if abs(cross) > eps:
        return False
    return (
        min(ax, bx) - eps <= px <= max(ax, bx) + eps
        and min(ay, by) - eps <= py <= max(ay, by) + eps
    )


def point_in_ring(lon: float, lat: float, ring: Sequence[tuple[float, float]]) -> bool:
    """Determine if (lon, lat) lies inside or on the boundary of a closed polygon ring."""
    if len(ring) < 4:
        return False
    inside = False
    for idx in range(len(ring) - 1):
        ax, ay = ring[idx]
        bx, by = ring[idx + 1]
        if _point_on_segment(lon, lat, ax, ay, bx, by):
            return True
        if (ay > lat) != (by > lat):
            x_intersect = (bx - ax) * (lat - ay) / (by - ay) + ax
            if lon < x_intersect:
                inside = not inside
    return inside


def ring_signed_area(ring: Sequence[tuple[float, float]]) -> float:
    """Compute shoelace signed area of a closed polygon ring in coordinate space."""
    if len(ring) < 4:
        return 0.0
    total = 0.0
    for idx in range(len(ring) - 1):
        x1, y1 = ring[idx]
        x2, y2 = ring[idx + 1]
        total += x1 * y2 - x2 * y1
    return 0.5 * total


def assert_mainland_la_point(lat: float, lon: float) -> None:
    """Reject Channel Islands and non-Mainland-LA coordinates."""
    if not (math.isfinite(lat) and math.isfinite(lon)):
        raise ValueError("Coordinates must be finite floats.")
    if point_in_ring(lon, lat, SANTA_CATALINA_EXCLUSION_RING):
        raise ValueError(
            f"Point ({lat}, {lon}) falls inside excluded Santa Catalina Island boundary."
        )
    if point_in_ring(lon, lat, SAN_CLEMENTE_EXCLUSION_RING):
        raise ValueError(
            f"Point ({lat}, {lon}) falls inside excluded San Clemente Island boundary."
        )
    if not point_in_ring(lon, lat, MAINLAND_LA_COUNTY_GUARD_RING):
        raise ValueError(f"Point ({lat}, {lon}) is outside Mainland Los Angeles County boundary.")


def _encode_signed_value(value: int) -> str:
    shifted = ~(value << 1) if value < 0 else (value << 1)
    chunks: list[str] = []
    while shifted >= 0x20:
        chunks.append(chr((0x20 | (shifted & 0x1F)) + 63))
        shifted >>= 5
    chunks.append(chr(shifted + 63))
    return "".join(chunks)


def encode_polyline(coords: Sequence[tuple[float, float]], precision: int = 5) -> str:
    """Encode (lat, lon) coordinates using Google Encoded Polyline format."""
    if len(coords) < 2:
        raise ValueError("Polyline requires at least 2 (lat, lon) coordinates.")
    if precision <= 0:
        raise ValueError("Polyline precision must be positive.")
    factor = 10**precision
    encoded: list[str] = []
    prev_lat = 0
    prev_lon = 0
    for lat, lon in coords:
        if not (math.isfinite(lat) and math.isfinite(lon)):
            raise ValueError("Polyline coordinates must be finite.")
        ilat = round(lat * factor)
        ilon = round(lon * factor)
        encoded.append(_encode_signed_value(ilat - prev_lat))
        encoded.append(_encode_signed_value(ilon - prev_lon))
        prev_lat = ilat
        prev_lon = ilon
    return "".join(encoded)


def _decode_next_varint(encoded: str, index: int) -> tuple[int, int]:
    result = 0
    shift = 0
    length = len(encoded)
    while True:
        if index >= length:
            raise ValueError("Truncated encoded polyline varint.")
        code = ord(encoded[index]) - 63
        index += 1
        if code < 0 or code > 63:
            raise ValueError("Invalid character in encoded polyline.")
        if shift >= 35:
            raise ValueError("Encoded polyline varint overflow.")
        result |= (code & 0x1F) << shift
        shift += 5
        if code < 0x20:
            break
    signed = ~(result >> 1) if (result & 1) else (result >> 1)
    return signed, index


def decode_polyline(encoded: str, precision: int = 5) -> tuple[tuple[float, float], ...]:
    """Decode Google Encoded Polyline into (lat, lon) coordinate pairs."""
    if not encoded:
        raise ValueError("Encoded polyline must not be empty.")
    if precision <= 0:
        raise ValueError("Polyline precision must be positive.")
    factor = float(10**precision)
    coords: list[tuple[float, float]] = []
    index = 0
    lat = 0
    lon = 0
    length = len(encoded)
    while index < length:
        d_lat, index = _decode_next_varint(encoded, index)
        d_lon, index = _decode_next_varint(encoded, index)
        lat += d_lat
        lon += d_lon
        coords.append((round(lat / factor, precision), round(lon / factor, precision)))
    if len(coords) < 2:
        raise ValueError("Decoded polyline must contain at least 2 points.")
    return tuple(coords)
