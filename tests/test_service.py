from typing import Any

import pytest

from worldpop_download.geocode import CityCandidate
from worldpop_download.geometry import (
    GeometryError,
    bbox_to_geojson,
    circle_polygon,
    geojson_area_km2,
)
from worldpop_download.models import (
    PointResponse,
    PointYear,
    PopulationResponse,
    YearPopulation,
)
from worldpop_download.service import (
    AmbiguousCityError,
    AreaTooLargeError,
    CityNotFoundError,
    InputError,
    fetch_bbox,
    fetch_bbox_from_values,
    fetch_city,
    fetch_point,
    parse_years,
)


class FakeClient:
    def __init__(
        self, *, total: float = 100.0, area: float = 10.0, data_source: str = "Fake Source"
    ):
        self.total = total
        self.area = area
        self.data_source = data_source
        self.calls: list[Any] = []

    def population(self, geometry, years, *, use_cache=True):
        self.calls.append(geometry)
        return PopulationResponse(
            area_km2=self.area,
            data_source=self.data_source,
            years=[
                YearPopulation(
                    data_year=year,
                    total_population=self.total,
                    population_density=self.total / self.area,
                )
                for year in years
            ],
        )

    def point(self, lon, lat, years, *, use_cache=True):
        self.calls.append((lon, lat, years))
        return PointResponse(
            lon=lon,
            lat=lat,
            cell_area_km2=0.0085,
            iso3="NGA",
            country="Nigeria",
            unit_id=1,
            unit="Lagos",
            years=[PointYear(data_year=year, population=153.67) for year in years],
        )


class StubGeocoder:
    def __init__(self, candidates, name: str = "nominatim"):
        self.name = name
        self.base_url = "https://stub.example"
        self.candidates = candidates

    def search(self, query, *, country_code=None, limit=5):
        return self.candidates

    def close(self) -> None:
        pass


def make_candidate(**overrides) -> CityCandidate:
    defaults = {
        "index": 1,
        "name": "Lagos",
        "display_name": "Lagos, Nigeria",
        "source": "nominatim",
        "country_code": "NG",
        "country": "Nigeria",
        "state": "Lagos",
        "lat": 6.4550575,
        "lon": 3.3941795,
        "bbox": None,
        "osm_type": "relation",
        "osm_id": 1234,
        "geometry": None,
        "geometry_kind": "point",
    }
    defaults.update(overrides)
    return CityCandidate(**defaults)


def test_parse_years_default_and_ranges():
    assert parse_years(None, None) == [2025]
    assert parse_years(2020, None) == [2020]
    assert parse_years(None, "2016-2018") == [2016, 2017, 2018]
    assert parse_years(None, "2020, 2015") == [2015, 2020]
    assert parse_years(None, "2020,2020") == [2020]


@pytest.mark.parametrize(
    "year,years_spec",
    [
        (2025, "2020-2021"),
        (None, "2031"),
        (None, "2014"),
        (None, "2010-2030"),
        (None, "2022-2021"),
        (None, "not-a-year"),
        (None, ""),
    ],
)
def test_parse_years_rejects_bad_inputs(year, years_spec):
    with pytest.raises(InputError):
        parse_years(year, years_spec)


def test_fetch_bbox_single_tile():
    client = FakeClient()
    bbox = (3.35, 6.44, 3.42, 6.48)
    envelope = fetch_bbox(client, bbox, [2025], max_area_km2=100_000)
    assert envelope.kind == "bbox"
    assert envelope.tiles == 1
    assert envelope.tiled is False
    assert envelope.years[0].data_year == 2025
    assert envelope.years[0].total_population == 100.0
    assert envelope.area_km2 == 10.0
    assert envelope.data_source == "Fake Source"
    assert "10.5258/SOTON/WP00839" in envelope.citation
    assert envelope.geometry == bbox_to_geojson(*bbox)
    assert envelope.retrieved_at.endswith("+00:00")
    assert len(client.calls) == 1


def test_fetch_bbox_tiles_and_sums():
    client = FakeClient()
    bbox = (32.0, 0.0, 38.0, 6.0)
    envelope = fetch_bbox(client, bbox, [2020, 2025], max_area_km2=100_000)
    tile_count = len(client.calls)
    assert tile_count > 1
    assert envelope.tiles == tile_count
    assert envelope.tiled is True
    assert envelope.kind == "bbox"
    assert [year.data_year for year in envelope.years] == [2020, 2025]
    assert envelope.years[0].total_population == 100.0 * tile_count
    assert envelope.area_km2 == 10.0 * tile_count
    assert envelope.years[0].population_density == pytest.approx(10.0)
    assert any("split into" in note for note in envelope.notes)


def test_fetch_bbox_antimeridian():
    client = FakeClient()
    envelope = fetch_bbox(client, (179, -1, -179, 1), [2025], max_area_km2=100_000)
    assert envelope.geometry["type"] == "MultiPolygon"
    assert envelope.tiles == 2
    assert all(call["type"] == "Polygon" for call in client.calls)


def test_fetch_bbox_rejects_out_of_worldpop_extent():
    client = FakeClient()
    with pytest.raises(GeometryError):
        fetch_bbox(client, (-10, -61, 10, 0), [2025])
    with pytest.raises(GeometryError):
        fetch_bbox(client, (-10, 0, 10, 85), [2025])
    with pytest.raises(InputError):
        fetch_bbox_from_values(client, (-10, -61, 10, 0), [2025])


def test_fetch_geometry_rejects_too_large_area_without_calling_api():
    client = FakeClient()
    geometry = bbox_to_geojson(32, 0, 38, 6)
    with pytest.raises(AreaTooLargeError):
        from worldpop_download.service import fetch_geometry

        fetch_geometry(client, geometry, [2025], max_area_km2=100_000)
    assert client.calls == []


def test_fetch_city_polygon_candidate():
    geometry = bbox_to_geojson(3.3, 6.4, 3.5, 6.5)
    candidate = make_candidate(geometry_kind="polygon", geometry=geometry)
    client = FakeClient()
    envelope = fetch_city(
        client,
        "Lagos",
        years=[2025],
        nominatim=StubGeocoder([candidate]),
        photon=StubGeocoder([], "photon"),
    )
    assert envelope.kind == "city"
    assert envelope.resolved is not None
    assert envelope.resolved.geometry_source == "nominatim_polygon"
    assert envelope.resolved.display_name == "Lagos, Nigeria"
    assert envelope.years[0].total_population == 100.0
    assert client.calls[0] == geometry


def test_fetch_city_is_ambiguous_without_pick():
    first = make_candidate(display_name="Lagos, Nigeria")
    second = make_candidate(index=2, display_name="Lagos, Portugal", country_code="PT")
    client = FakeClient()
    with pytest.raises(AmbiguousCityError) as excinfo:
        fetch_city(
            client,
            "Lagos",
            years=[2025],
            nominatim=StubGeocoder([first, second]),
            photon=StubGeocoder([], "photon"),
        )
    payload = excinfo.value.payload()
    assert payload["error"] == "ambiguous_city"
    assert len(payload["candidates"]) == 2
    assert client.calls == []


def test_fetch_city_exact_name_match_resolves_single_exact_candidate():
    exact = make_candidate(display_name="Lagos, Nigeria")
    partial = make_candidate(index=2, name="Lagos Island", display_name="Lagos Island, Nigeria")
    client = FakeClient()
    envelope = fetch_city(
        client,
        "Lagos",
        years=[2025],
        nominatim=StubGeocoder([exact, partial]),
        photon=StubGeocoder([], "photon"),
    )
    assert envelope.resolved is not None
    assert envelope.resolved.display_name == "Lagos, Nigeria"
    assert any("exact-name match" in note for note in envelope.notes)


def test_fetch_city_two_exact_name_matches_still_ambiguous():
    first = make_candidate(display_name="Lagos, Nigeria")
    second = make_candidate(index=2, display_name="Lagos, Portugal", country_code="PT")
    client = FakeClient()
    with pytest.raises(AmbiguousCityError):
        fetch_city(
            client,
            "Lagos",
            years=[2025],
            nominatim=StubGeocoder([first, second]),
            photon=StubGeocoder([], "photon"),
        )


def test_fetch_city_pick_selects_candidate():
    first = make_candidate(display_name="Lagos, Nigeria")
    second = make_candidate(index=2, display_name="Lagos, Portugal", country_code="PT")
    client = FakeClient()
    envelope = fetch_city(
        client,
        "Lagos",
        years=[2025],
        pick=2,
        nominatim=StubGeocoder([first, second]),
        photon=StubGeocoder([], "photon"),
    )
    assert envelope.resolved is not None
    assert envelope.resolved.display_name == "Lagos, Portugal"


def test_fetch_city_pick_out_of_range_is_input_error():
    candidate = make_candidate()
    client = FakeClient()
    with pytest.raises(InputError):
        fetch_city(
            client,
            "Lagos",
            years=[2025],
            pick=3,
            nominatim=StubGeocoder([candidate]),
            photon=StubGeocoder([], "photon"),
        )


def test_fetch_city_not_found():
    client = FakeClient()
    with pytest.raises(CityNotFoundError):
        fetch_city(
            client,
            "Nowhereville",
            years=[2025],
            nominatim=StubGeocoder([]),
            photon=StubGeocoder([], "photon"),
        )


def test_fetch_city_point_candidate_uses_default_circle():
    candidate = make_candidate(geometry_kind="point")
    client = FakeClient()
    envelope = fetch_city(
        client,
        "Lagos",
        years=[2025],
        nominatim=StubGeocoder([candidate]),
        photon=StubGeocoder([], "photon"),
    )
    assert envelope.resolved is not None
    assert envelope.resolved.geometry_source == "geocoder_circle"
    assert envelope.resolved.radius_m == 5000.0
    assert envelope.geometry["type"] == "Polygon"
    assert any("5000 m circle" in note for note in envelope.notes)


def test_fetch_city_radius_overrides_polygon():
    geometry = bbox_to_geojson(3.3, 6.4, 3.5, 6.5)
    candidate = make_candidate(geometry_kind="polygon", geometry=geometry)
    client = FakeClient()
    envelope = fetch_city(
        client,
        "Lagos",
        years=[2025],
        radius_m=2000,
        nominatim=StubGeocoder([candidate]),
        photon=StubGeocoder([], "photon"),
    )
    assert envelope.resolved is not None
    assert envelope.resolved.geometry_source == "circle"
    assert envelope.resolved.radius_m == 2000.0
    assert geojson_area_km2(envelope.geometry) == pytest.approx(3.14159 * 4, rel=0.03)


def test_fetch_city_bbox_candidate_tiles():
    candidate = make_candidate(geometry_kind="bbox", bbox=(32.0, 0.0, 38.0, 6.0))
    client = FakeClient()
    envelope = fetch_city(
        client,
        "Lagos",
        years=[2025],
        nominatim=StubGeocoder([candidate]),
        photon=StubGeocoder([], "photon"),
    )
    assert envelope.kind == "city"
    assert envelope.resolved is not None
    assert envelope.resolved.geometry_source == "nominatim_bbox"
    assert envelope.tiles == len(client.calls)
    assert envelope.tiled is True


def test_fetch_point():
    client = FakeClient()
    envelope = fetch_point(client, 3.3941795, 6.4550575, [2025])
    assert envelope.kind == "point"
    assert envelope.country == "Nigeria"
    assert envelope.unit == "Lagos"
    assert envelope.years[0].population == 153.67
    assert client.calls == [(3.3941795, 6.4550575, [2025])]


def test_fetch_point_rejects_out_of_range():
    client = FakeClient()
    with pytest.raises(InputError):
        fetch_point(client, 3.39, -61.0, [2025])
    with pytest.raises(InputError):
        fetch_point(client, 181.0, 6.45, [2025])
    assert client.calls == []


def test_circle_geometry_helper_matches_service_expectations():
    geom = circle_polygon(3.3941795, 6.4550575, 5000)
    assert geojson_area_km2(geom) == pytest.approx(3.14159 * 25, rel=0.02)
