"""Geometry helpers for WorldPop queries (pure WGS84 lon/lat math)."""

from __future__ import annotations

import json
import math
from typing import Any

EARTH_RADIUS_KM = 6371.0088
WORLDPOP_LAT_MIN = -60.0
WORLDPOP_LAT_MAX = 84.0
MAX_VERTICES = 50_000
DEFAULT_CITY_RADIUS_M = 5_000.0

BBox = tuple[float, float, float, float]


class GeometryError(ValueError):
    """Raised when a geometry cannot be used for a WorldPop query."""


def validate_bbox(west: float, south: float, east: float, north: float) -> BBox:
    """Validate a lon/lat bounding box. ``west > east`` means it crosses the antimeridian."""
    values = (west, south, east, north)
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        raise GeometryError("bbox coordinates must be finite numbers")
    if not (-180.0 <= west <= 180.0 and -180.0 <= east <= 180.0):
        raise GeometryError("bbox longitudes must be between -180 and 180")
    if not (-90.0 <= south <= 90.0 and -90.0 <= north <= 90.0):
        raise GeometryError("bbox latitudes must be between -90 and 90")
    if south >= north:
        raise GeometryError("bbox south must be smaller than north")
    if west == east:
        raise GeometryError("bbox west and east must differ")
    return (float(west), float(south), float(east), float(north))


def ensure_worldpop_lat(south: float, north: float) -> None:
    """WorldPop data only covers 60 degrees South to 84 degrees North."""
    if south < WORLDPOP_LAT_MIN or north > WORLDPOP_LAT_MAX:
        raise GeometryError(
            f"area spans latitudes {south:g}..{north:g}; WorldPop data covers "
            f"{WORLDPOP_LAT_MIN:g} to {WORLDPOP_LAT_MAX:g} degrees"
        )


def split_antimeridian(bbox: BBox) -> list[BBox]:
    """Split a bbox that crosses the antimeridian into ordinary west<east boxes."""
    west, south, east, north = bbox
    if west <= east:
        return [bbox]
    return [(west, south, 180.0, north), (-180.0, south, east, north)]


def _ring(west: float, south: float, east: float, north: float) -> list[list[float]]:
    return [[west, south], [east, south], [east, north], [west, north], [west, south]]


def bbox_to_geojson(west: float, south: float, east: float, north: float) -> dict[str, Any]:
    """Convert a bbox to a GeoJSON Polygon (or MultiPolygon when crossing the antimeridian)."""
    if west <= east:
        return {"type": "Polygon", "coordinates": [_ring(west, south, east, north)]}
    return {
        "type": "MultiPolygon",
        "coordinates": [
            [_ring(west, south, 180.0, north)],
            [_ring(-180.0, south, east, north)],
        ],
    }


def bbox_area_km2(west: float, south: float, east: float, north: float) -> float:
    """Approximate spherical area of a lon/lat bbox in square kilometres."""
    if west > east:
        return bbox_area_km2(west, south, 180.0, north) + bbox_area_km2(-180.0, south, east, north)
    dlon = math.radians(east - west)
    return (
        EARTH_RADIUS_KM**2 * dlon * (math.sin(math.radians(north)) - math.sin(math.radians(south)))
    )


def _ring_area_km2(ring: list[list[float]]) -> float:
    if len(ring) < 3:
        raise GeometryError("polygon ring needs at least 3 points")
    points = list(ring)
    if points[0][0] != points[-1][0] or points[0][1] != points[-1][1]:
        points.append(points[0])
    total = 0.0
    for (lon1, lat1), (lon2, lat2) in zip(points, points[1:], strict=False):
        dlon = math.radians(lon2 - lon1)
        if dlon > math.pi:
            dlon -= 2.0 * math.pi
        elif dlon < -math.pi:
            dlon += 2.0 * math.pi
        total += dlon * (math.sin(math.radians(lat1)) + math.sin(math.radians(lat2)))
    return abs(total) * EARTH_RADIUS_KM**2 / 2.0


def _polygon_area_km2(rings: Any) -> float:
    if not isinstance(rings, list) or not rings:
        raise GeometryError("polygon has no rings")
    area = _ring_area_km2(rings[0])
    for hole in rings[1:]:
        area -= _ring_area_km2(hole)
    if area < 0:
        raise GeometryError("polygon holes exceed the exterior ring")
    return area


def geojson_area_km2(geometry: dict[str, Any]) -> float:
    """Approximate spherical area of a GeoJSON Polygon or MultiPolygon."""
    if not isinstance(geometry, dict):
        raise GeometryError("geometry must be a GeoJSON object")
    gtype = geometry.get("type")
    if gtype == "Polygon":
        return _polygon_area_km2(geometry.get("coordinates"))
    if gtype == "MultiPolygon":
        parts = geometry.get("coordinates") or []
        return sum(_polygon_area_km2(part) for part in parts)
    raise GeometryError(
        f"unsupported GeoJSON geometry type {gtype!r}: need Polygon or MultiPolygon"
    )


def tile_bbox(
    bbox: BBox,
    max_area_km2: float,
    *,
    safety: float = 0.9,
    max_depth: int = 30,
) -> list[BBox]:
    """Split a bbox into sequential tiles each (safely) below max_area_km2."""
    if max_area_km2 <= 0:
        raise GeometryError("max_area_km2 must be positive")
    west, south, east, north = bbox
    if west > east:
        tiles: list[BBox] = []
        for part in split_antimeridian(bbox):
            tiles.extend(tile_bbox(part, max_area_km2, safety=safety, max_depth=max_depth))
        return tiles

    limit = max_area_km2 * safety

    def _split(bb: BBox, depth: int) -> list[BBox]:
        w, s, e, n = bb
        if bbox_area_km2(w, s, e, n) <= limit:
            return [bb]
        if depth >= max_depth:
            raise GeometryError("could not split bbox below the area limit")
        mid_lat = math.radians((s + n) / 2.0)
        lon_km = 111.32 * (e - w) * max(math.cos(mid_lat), 0.01)
        lat_km = 110.57 * (n - s)
        if lon_km >= lat_km:
            mid = (w + e) / 2.0
            return _split((w, s, mid, n), depth + 1) + _split((mid, s, e, n), depth + 1)
        mid = (s + n) / 2.0
        return _split((w, s, e, mid), depth + 1) + _split((w, mid, e, n), depth + 1)

    return _split((west, south, east, north), 0)


def _count_positions(value: Any) -> int:
    if isinstance(value, (list, tuple)):
        if value and isinstance(value[0], (int, float)):
            return 1
        return sum(_count_positions(item) for item in value)
    return 0


def count_vertices(geometry: dict[str, Any]) -> int:
    """Count coordinate positions in a Polygon/MultiPolygon GeoJSON geometry."""
    if not isinstance(geometry, dict):
        return 0
    gtype = geometry.get("type")
    if gtype in ("Polygon", "MultiPolygon"):
        return _count_positions(geometry.get("coordinates") or [])
    return 0


def simplify_geojson(
    geometry: dict[str, Any],
    max_vertices: int = MAX_VERTICES,
) -> tuple[dict[str, Any], bool]:
    """Simplify a polygon if it exceeds WorldPop's vertices-per-request limit.

    Returns ``(geometry, was_simplified)``.
    """
    if count_vertices(geometry) <= max_vertices:
        return geometry, False
    try:
        from shapely.geometry import mapping, shape
        from shapely.validation import make_valid
    except ImportError as exc:  # pragma: no cover - shapely is a declared dependency
        raise GeometryError(
            "shapely is required to simplify polygons over 50,000 vertices"
        ) from exc

    shp = shape(geometry)
    if not shp.is_valid:
        shp = make_valid(shp)
    if shp.geom_type not in ("Polygon", "MultiPolygon"):
        raise GeometryError(f"could not repair geometry (got {shp.geom_type})")
    for tolerance in (1e-5, 5e-5, 1e-4, 5e-4, 1e-3, 5e-3, 1e-2, 5e-2):
        candidate = shp.simplify(tolerance, preserve_topology=True)
        if candidate.is_empty:
            continue
        simplified = json.loads(json.dumps(mapping(candidate)))
        if count_vertices(simplified) <= max_vertices:
            return simplified, True
    raise GeometryError(f"could not simplify geometry below {max_vertices} vertices")


def circle_polygon(
    lon: float,
    lat: float,
    radius_m: float,
    *,
    segments: int = 64,
) -> dict[str, Any]:
    """Build a GeoJSON Polygon approximating a circle of radius_m around (lon, lat)."""
    if not (math.isfinite(lon) and math.isfinite(lat) and math.isfinite(radius_m)):
        raise GeometryError("circle centre and radius must be finite numbers")
    if radius_m <= 0:
        raise GeometryError("radius must be positive")
    if not (-180.0 <= lon <= 180.0):
        raise GeometryError("longitude must be between -180 and 180")
    if not (-90.0 <= lat <= 90.0):
        raise GeometryError("latitude must be between -90 and 90")
    lat_rad = math.radians(lat)
    if abs(math.cos(lat_rad)) < 1e-6:
        raise GeometryError("cannot build a local circle at a pole")
    if segments < 4:
        raise GeometryError("circle needs at least 4 segments")
    dlat = math.degrees(radius_m / (EARTH_RADIUS_KM * 1000.0))
    dlon = math.degrees(radius_m / (EARTH_RADIUS_KM * 1000.0 * math.cos(lat_rad)))
    points = []
    for index in range(segments):
        angle = 2.0 * math.pi * index / segments
        points.append([lon + dlon * math.cos(angle), lat + dlat * math.sin(angle)])
    points.append(points[0])
    return {"type": "Polygon", "coordinates": [points]}
