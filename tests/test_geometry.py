import math

import pytest

from worldpop_download.geometry import (
    GeometryError,
    bbox_area_km2,
    bbox_to_geojson,
    circle_polygon,
    count_vertices,
    ensure_worldpop_lat,
    geojson_area_km2,
    simplify_geojson,
    split_antimeridian,
    tile_bbox,
    validate_bbox,
)


def test_bbox_to_geojson_polygon_ring_is_closed():
    geom = bbox_to_geojson(3.0, 6.0, 4.0, 7.0)
    assert geom["type"] == "Polygon"
    ring = geom["coordinates"][0]
    assert ring[0] == ring[-1]
    assert ring == [[3.0, 6.0], [4.0, 6.0], [4.0, 7.0], [3.0, 7.0], [3.0, 6.0]]


def test_bbox_to_geojson_antimeridian_multipolygon():
    geom = bbox_to_geojson(179.0, -1.0, -179.0, 1.0)
    assert geom["type"] == "MultiPolygon"
    assert len(geom["coordinates"]) == 2
    assert geom["coordinates"][0][0] == [
        [179.0, -1.0],
        [180.0, -1.0],
        [180.0, 1.0],
        [179.0, 1.0],
        [179.0, -1.0],
    ]
    assert geom["coordinates"][1][0] == [
        [-180.0, -1.0],
        [-179.0, -1.0],
        [-179.0, 1.0],
        [-180.0, 1.0],
        [-180.0, -1.0],
    ]


def test_bbox_area_equator_and_60n():
    equator = bbox_area_km2(0, 0, 1, 1)
    assert equator == pytest.approx(12364, rel=0.01)
    north = bbox_area_km2(0, 60, 1, 61)
    assert north == pytest.approx(equator * 0.5, rel=0.02)


def test_bbox_area_antimeridian_sums_parts():
    crossing = bbox_area_km2(179, 0, -179, 1)
    assert crossing == pytest.approx(2 * bbox_area_km2(0, 0, 1, 1), rel=0.01)


def test_validate_bbox_accepts_antimeridian_and_rejects_bad():
    assert validate_bbox(179, 0, -179, 1) == (179.0, 0.0, -179.0, 1.0)
    with pytest.raises(GeometryError):
        validate_bbox(0, 5, 1, 5)
    with pytest.raises(GeometryError):
        validate_bbox(0, 0, 0, 1)
    with pytest.raises(GeometryError):
        validate_bbox(-181, 0, 1, 1)
    with pytest.raises(GeometryError):
        validate_bbox(float("nan"), 0, 1, 1)


def test_ensure_worldpop_lat():
    ensure_worldpop_lat(-60, 84)
    with pytest.raises(GeometryError):
        ensure_worldpop_lat(-61, 0)
    with pytest.raises(GeometryError):
        ensure_worldpop_lat(0, 85)


def test_split_antimeridian():
    assert split_antimeridian((10, 0, 20, 10)) == [(10, 0, 20, 10)]
    assert split_antimeridian((179, 0, -179, 10)) == [
        (179, 0, 180, 10),
        (-180, 0, -179, 10),
    ]


def test_tile_bbox_small_returns_same():
    assert tile_bbox((0, 0, 1, 1), 100_000) == [(0, 0, 1, 1)]


def test_tile_bbox_splits_area_and_preserves_coverage():
    bbox = (32.0, 0.0, 38.0, 6.0)
    tiles = tile_bbox(bbox, 100_000)
    assert len(tiles) > 1
    for west, south, east, north in tiles:
        assert west < east and south < north
        assert bbox_area_km2(west, south, east, north) <= 100_000
        assert west >= bbox[0] and east <= bbox[2]
        assert south >= bbox[1] and north <= bbox[3]
    assert sum(bbox_area_km2(*tile) for tile in tiles) == pytest.approx(
        bbox_area_km2(*bbox), rel=1e-6
    )


def test_tile_bbox_antimeridian():
    tiles = tile_bbox((179, -1, -179, 1), 100_000)
    assert len(tiles) == 2
    assert tiles[0][0] == 179 and tiles[0][2] == 180
    assert tiles[1][0] == -180 and tiles[1][2] == -179


def test_geojson_area_matches_bbox_area():
    bbox = (3.35, 6.44, 3.42, 6.48)
    geom = bbox_to_geojson(*bbox)
    assert geojson_area_km2(geom) == pytest.approx(bbox_area_km2(*bbox), rel=0.01)


def test_geojson_area_subtracts_hole():
    outer = [[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]]
    hole = [[0.5, 0.5], [1.5, 0.5], [1.5, 1.5], [0.5, 1.5], [0.5, 0.5]]
    polygon = {"type": "Polygon", "coordinates": [outer, hole]}
    expected = geojson_area_km2({"type": "Polygon", "coordinates": [outer]}) - geojson_area_km2(
        {"type": "Polygon", "coordinates": [hole]}
    )
    assert geojson_area_km2(polygon) == pytest.approx(expected, rel=1e-9)


def test_geojson_area_multipolygon_and_errors():
    first = bbox_to_geojson(0, 0, 1, 1)
    second = bbox_to_geojson(2, 0, 3, 1)
    multi = {
        "type": "MultiPolygon",
        "coordinates": [first["coordinates"], second["coordinates"]],
    }
    assert geojson_area_km2(multi) == pytest.approx(2 * bbox_area_km2(0, 0, 1, 1))
    with pytest.raises(GeometryError):
        geojson_area_km2({"type": "Point", "coordinates": [0, 0]})


def test_circle_polygon_area_and_geometry():
    geom = circle_polygon(3.39, 6.45, 5_000)
    ring = geom["coordinates"][0]
    assert geom["type"] == "Polygon"
    assert len(ring) == 65
    assert ring[0] == ring[-1]
    assert geojson_area_km2(geom) == pytest.approx(math.pi * 5.0**2, rel=0.02)


def test_circle_polygon_rejects_bad_values():
    with pytest.raises(GeometryError):
        circle_polygon(0, 0, 0)
    with pytest.raises(GeometryError):
        circle_polygon(0, 90, 100)
    with pytest.raises(GeometryError):
        circle_polygon(181, 0, 100)


def test_count_vertices_and_simplify_geojson():
    geom = circle_polygon(10.0, 45.0, 10_000, segments=2000)
    assert count_vertices(geom) == 2001
    simplified, changed = simplify_geojson(geom, 200)
    assert changed is True
    assert count_vertices(simplified) <= 200
    assert geojson_area_km2(simplified) == pytest.approx(geojson_area_km2(geom), rel=0.05)


def test_simplify_geojson_returns_unchanged_when_under_limit():
    geom = bbox_to_geojson(0, 0, 1, 1)
    unchanged, changed = simplify_geojson(geom, 100)
    assert unchanged is geom
    assert changed is False
