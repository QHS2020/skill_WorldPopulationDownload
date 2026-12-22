import csv
import io
import json
from typing import Any

import httpx
import pytest
import respx
from click.testing import CliRunner

from worldpop_download.cli import cli
from worldpop_download.geometry import tile_bbox

BASE = "https://api.worldpop.org/v3"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
PHOTON_URL = "https://photon.komoot.io/api/"

SINGLE = {
    "total_population": 293988.6,
    "area_km2": 34.2524,
    "population_density": 8583.01,
    "data_year": 2025,
    "data_source": "WorldPop Global2 R2025A, 100 m",
    "processing_time_ms": 23,
    "task_id": "t",
}
MULTI = {
    "area_km2": 34.2524,
    "data_source": "WorldPop Global2 R2025A, 100 m",
    "processing_time_ms": 27,
    "years": [
        {"data_year": 2020, "total_population": 266229.26, "population_density": 7772.58},
        {"data_year": 2025, "total_population": 293988.6, "population_density": 8583.01},
    ],
}
POINT = {
    "lon": 3.3941795,
    "lat": 6.4550575,
    "cell_area_km2": 0.008495,
    "iso3": "NGA",
    "country": "Nigeria",
    "unit_id": 4012,
    "unit": "Lagos",
    "data_year": 2025,
    "population": 153.67,
}
NOMINATIM_ITEM = {
    "place_id": 1,
    "osm_type": "relation",
    "osm_id": 1234,
    "lat": "6.4550575",
    "lon": "3.3941795",
    "display_name": "Lagos, Lagos State, Nigeria",
    "name": "Lagos",
    "boundingbox": ["6.39", "6.70", "3.05", "3.55"],
    "geojson": {
        "type": "Polygon",
        "coordinates": [[[3.05, 6.39], [3.55, 6.39], [3.55, 6.70], [3.05, 6.70], [3.05, 6.39]]],
    },
    "address": {
        "city": "Lagos",
        "state": "Lagos State",
        "country": "Nigeria",
        "country_code": "ng",
    },
}
PHOTON_FEATURE = {
    "type": "Feature",
    "properties": {
        "osm_type": "N",
        "osm_id": 27565124,
        "name": "Lagos",
        "state": "Lagos",
        "country": "Nigeria",
        "countrycode": "NG",
    },
    "geometry": {"type": "Point", "coordinates": [3.3941795, 6.4550575]},
}


def run(*args: str):
    return CliRunner().invoke(cli, list(args))


def test_fetch_bbox_json_to_stdout():
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE}/population").mock(return_value=httpx.Response(200, json=SINGLE))
        result = run(
            "fetch",
            "--bbox",
            "3.35",
            "6.44",
            "3.42",
            "6.48",
            "--year",
            "2025",
            "--no-cache",
        )
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["kind"] == "bbox"
    assert payload["years"] == [
        {
            "data_year": 2025,
            "total_population": 293988.6,
            "population_density": 8583.01,
        }
    ]
    assert payload["tiles"] == 1
    assert payload["licence"] == "CC BY 4.0"
    assert "10.5258/SOTON/WP00839" in payload["citation"]
    assert payload["resolved"] is None
    assert route.call_count == 1


def test_fetch_requires_exactly_one_selector():
    result = run("fetch", "--no-cache")
    assert result.exit_code == 2
    assert json.loads(result.stderr)["error"] == "invalid_request"

    result = run("fetch", "--city", "Lagos", "--bbox", "3.35", "6.44", "3.42", "6.48", "--no-cache")
    assert result.exit_code == 2
    assert json.loads(result.stderr)["error"] == "invalid_request"


def test_fetch_bbox_requires_four_values():
    result = run("fetch", "--bbox", "1", "2", "3")
    assert result.exit_code == 2


def test_fetch_rejects_year_out_of_range():
    result = run("fetch", "--bbox", "3.35", "6.44", "3.42", "6.48", "--year", "2031", "--no-cache")
    assert result.exit_code == 2
    assert "2031" in json.loads(result.stderr)["message"]


def test_fetch_city_ambiguous():
    second: dict[str, Any] = dict(
        NOMINATIM_ITEM, osm_id=999, display_name="Lagos, Portugal", name="Lagos"
    )
    second["address"] = {"country": "Portugal", "country_code": "pt"}
    with respx.mock(assert_all_called=False) as mock:
        mock.get(NOMINATIM_URL).mock(
            return_value=httpx.Response(200, json=[NOMINATIM_ITEM, second])
        )
        result = run("fetch", "--city", "Lagos", "--geocoder", "nominatim", "--no-cache")
    assert result.exit_code == 2
    error = json.loads(result.stderr)
    assert error["error"] == "ambiguous_city"
    assert len(error["candidates"]) == 2
    assert error["candidates"][0]["display_name"] == "Lagos, Lagos State, Nigeria"
    assert "geometry" not in error["candidates"][0]


def test_fetch_city_unique_with_country():
    with respx.mock(assert_all_called=False) as mock:
        nom_route = mock.get(NOMINATIM_URL).mock(
            return_value=httpx.Response(200, json=[NOMINATIM_ITEM])
        )
        mock.post(f"{BASE}/population").mock(return_value=httpx.Response(200, json=SINGLE))
        result = run(
            "fetch",
            "--city",
            "Lagos",
            "--country",
            "NG",
            "--geocoder",
            "nominatim",
            "--year",
            "2025",
            "--no-cache",
        )
        assert nom_route.calls.last.request.url.params["countrycodes"] == "NG"
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["kind"] == "city"
    assert payload["resolved"]["display_name"] == "Lagos, Lagos State, Nigeria"
    assert payload["resolved"]["geometry_source"] == "nominatim_polygon"
    assert payload["resolved"]["geocoder"] == "nominatim"
    assert payload["geometry"]["type"] == "Polygon"


def test_fetch_city_auto_falls_back_to_photon():
    with respx.mock(assert_all_called=False) as mock:
        mock.get(NOMINATIM_URL).mock(side_effect=httpx.ConnectError("blocked"))
        mock.get(PHOTON_URL).mock(
            return_value=httpx.Response(
                200, json={"type": "FeatureCollection", "features": [PHOTON_FEATURE]}
            )
        )
        mock.post(f"{BASE}/population").mock(return_value=httpx.Response(200, json=SINGLE))
        result = run("fetch", "--city", "Lagos", "--year", "2025", "--no-cache")
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["resolved"]["geocoder"] == "photon"
    assert payload["resolved"]["geometry_source"] == "geocoder_circle"
    assert payload["resolved"]["radius_m"] == 5000.0
    assert any("nominatim unavailable" in note for note in payload["notes"])
    assert any("5000 m circle" in note for note in payload["notes"])
    assert payload["geometry"]["type"] == "Polygon"


def test_fetch_city_not_found():
    with respx.mock(assert_all_called=False) as mock:
        mock.get(NOMINATIM_URL).mock(return_value=httpx.Response(200, json=[]))
        mock.get(PHOTON_URL).mock(
            return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
        )
        result = run("fetch", "--city", "Nowhereville", "--no-cache")
    assert result.exit_code == 2
    assert json.loads(result.stderr)["error"] == "city_not_found"


def test_fetch_years_csv_out(tmp_path):
    out = tmp_path / "out.csv"
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{BASE}/population").mock(return_value=httpx.Response(200, json=MULTI))
        result = run(
            "fetch",
            "--bbox",
            "3.35",
            "6.44",
            "3.42",
            "6.48",
            "--years",
            "2020,2025",
            "--no-cache",
            "--out",
            str(out),
        )
    assert result.exit_code == 0, result.stderr
    assert result.stdout == ""
    rows = list(csv.DictReader(io.StringIO(out.read_text(encoding="utf-8"))))
    assert [row["year"] for row in rows] == ["2020", "2025"]
    assert rows[0]["total_population"] == "266229.26"
    assert rows[0]["kind"] == "bbox"
    assert rows[0]["geometry_source"] == "bbox"
    assert "10.5258/SOTON/WP00839" in rows[0]["citation"]


def test_out_extension_infers_csv(tmp_path):
    out = tmp_path / "out.csv"
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{BASE}/population").mock(return_value=httpx.Response(200, json=SINGLE))
        result = run(
            "fetch",
            "--bbox",
            "3.35",
            "6.44",
            "3.42",
            "6.48",
            "--no-cache",
            "--out",
            str(out),
        )
    assert result.exit_code == 0, result.stderr
    assert out.read_text(encoding="utf-8").startswith("kind,year,total_population")


def test_fetch_geojson_out(tmp_path):
    out = tmp_path / "out.geojson"
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{BASE}/population").mock(return_value=httpx.Response(200, json=SINGLE))
        result = run(
            "fetch",
            "--bbox",
            "3.35",
            "6.44",
            "3.42",
            "6.48",
            "--format",
            "geojson",
            "--no-cache",
            "--out",
            str(out),
        )
    assert result.exit_code == 0, result.stderr
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["type"] == "FeatureCollection"
    feature = data["features"][0]
    assert feature["geometry"] == {
        "type": "Polygon",
        "coordinates": [[[3.35, 6.44], [3.42, 6.44], [3.42, 6.48], [3.35, 6.48], [3.35, 6.44]]],
    }
    assert feature["properties"]["kind"] == "bbox"
    assert feature["properties"]["years"][0]["total_population"] == 293988.6


def test_fetch_bbox_tiles_large_area():
    bbox = (32.0, 0.0, 38.0, 6.0)
    tile_count = len(tile_bbox(bbox, 100_000))
    assert tile_count > 1
    tile_response = {
        "area_km2": 1000.0,
        "data_source": "Fake Source",
        "years": [{"data_year": 2025, "total_population": 100.0, "population_density": 0.1}],
    }
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE}/population")
        route.side_effect = [httpx.Response(200, json=tile_response) for _ in range(tile_count)]
        result = run("fetch", "--bbox", "32", "0", "38", "6", "--year", "2025", "--no-cache")
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["tiles"] == tile_count
    assert payload["tiled"] is True
    assert payload["years"][0]["total_population"] == pytest.approx(100.0 * tile_count)
    assert payload["area_km2"] == pytest.approx(1000.0 * tile_count)
    assert payload["years"][0]["population_density"] == pytest.approx(0.1)
    assert route.call_count == tile_count


def test_fetch_api_error_json_on_stderr():
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{BASE}/population").mock(
            return_value=httpx.Response(
                413, json={"error": "area_limit_exceeded", "message": "too big"}
            )
        )
        result = run("fetch", "--bbox", "3.35", "6.44", "3.42", "6.48", "--no-cache")
    assert result.exit_code == 1
    error = json.loads(result.stderr)
    assert error["error"] == "area_limit_exceeded"
    assert error["status_code"] == 413
    assert "hint" in error


def test_geocode_command_outputs_candidates():
    with respx.mock(assert_all_called=False) as mock:
        mock.get(NOMINATIM_URL).mock(return_value=httpx.Response(200, json=[NOMINATIM_ITEM]))
        result = run("geocode", "Lagos", "--geocoder", "nominatim", "--country", "NG", "--no-cache")
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["provider"] == "nominatim"
    assert payload["query"] == "Lagos"
    candidate = payload["candidates"][0]
    assert candidate["display_name"] == "Lagos, Lagos State, Nigeria"
    assert candidate["geometry_kind"] == "polygon"
    assert candidate["source"] == "nominatim"
    assert "geometry" not in candidate


def test_point_command():
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{BASE}/point").mock(return_value=httpx.Response(200, json=POINT))
        result = run(
            "point",
            "--lon",
            "3.3941795",
            "--lat",
            "6.4550575",
            "--year",
            "2025",
            "--no-cache",
        )
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["kind"] == "point"
    assert payload["years"][0]["population"] == 153.67
    assert payload["country"] == "Nigeria"
    assert payload["unit"] == "Lagos"
    assert payload["licence"] == "CC BY 4.0"


def test_point_command_rejects_bad_latitude():
    result = run("point", "--lon", "3.39", "--lat", "-75", "--no-cache")
    assert result.exit_code == 2
    assert json.loads(result.stderr)["error"] == "invalid_request"
