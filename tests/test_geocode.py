import httpx
import pytest
import respx

from worldpop_download.cache import JsonCache
from worldpop_download.geocode import (
    GeocodeUnavailable,
    NominatimGeocoder,
    PhotonGeocoder,
    geocode_city,
)

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
PHOTON_URL = "https://photon.komoot.io/api/"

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

POINT_GEOM = {"type": "Point", "coordinates": [3.3941795, 6.4550575]}


def photon_feature(name: str, country: str, countrycode: str, lon: float, lat: float) -> dict:
    return {
        "type": "Feature",
        "properties": {
            "osm_type": "N",
            "osm_id": 123,
            "name": name,
            "state": "Lagos",
            "country": country,
            "countrycode": countrycode,
        },
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
    }


def test_nominatim_search_parses_polygon_candidate():
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(NOMINATIM_URL).mock(
            return_value=httpx.Response(200, json=[NOMINATIM_ITEM])
        )
        geocoder = NominatimGeocoder(min_interval=0, user_agent="test-agent")
        candidates = geocoder.search("Lagos", country_code="NG", limit=3)
        geocoder.close()
        assert len(candidates) == 1
        candidate = candidates[0]
        assert candidate.geometry_kind == "polygon"
        assert candidate.source == "nominatim"
        assert candidate.country_code == "NG"
        assert candidate.name == "Lagos"
        assert candidate.bbox == (3.05, 6.39, 3.55, 6.70)
        assert candidate.lat == pytest.approx(6.4550575)
        assert candidate.lon == pytest.approx(3.3941795)
        assert candidate.geometry is not None
        assert candidate.osm_type == "relation"
        assert candidate.osm_id == 1234
        request = route.calls.last.request
        params = request.url.params
        assert params["q"] == "Lagos"
        assert params["format"] == "jsonv2"
        assert params["polygon_geojson"] == "1"
        assert params["addressdetails"] == "1"
        assert params["limit"] == "3"
        assert params["countrycodes"] == "NG"
        assert request.headers["user-agent"] == "test-agent"


def test_nominatim_bbox_fallback_when_no_polygon():
    item = dict(NOMINATIM_ITEM)
    item.pop("geojson")
    with respx.mock(assert_all_called=False) as mock:
        mock.get(NOMINATIM_URL).mock(return_value=httpx.Response(200, json=[item]))
        geocoder = NominatimGeocoder(min_interval=0)
        candidates = geocoder.search("Lagos")
        geocoder.close()
    assert candidates[0].geometry_kind == "bbox"
    assert candidates[0].geometry is None
    assert candidates[0].bbox == (3.05, 6.39, 3.55, 6.70)


def test_photon_search_parses_and_filters_country():
    features = [
        photon_feature("Lagos", "Nigeria", "NG", 3.3941795, 6.4550575),
        photon_feature("Lagos", "Portugal", "PT", -8.67, 37.10),
    ]
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(PHOTON_URL).mock(
            return_value=httpx.Response(
                200, json={"type": "FeatureCollection", "features": features}
            )
        )
        geocoder = PhotonGeocoder(min_interval=0)
        candidates = geocoder.search("Lagos", country_code="NG", limit=5)
        geocoder.close()
        assert len(candidates) == 1
        candidate = candidates[0]
        assert candidate.source == "photon"
        assert candidate.name == "Lagos"
        assert candidate.country_code == "NG"
        assert candidate.display_name.startswith("Lagos")
        assert candidate.geometry_kind == "point"
        assert candidate.lon == pytest.approx(3.3941795)
        assert candidate.lat == pytest.approx(6.4550575)
        assert candidate.index == 1
        params = route.calls.last.request.url.params
        assert params["layer"] == "city"
        assert params["q"] == "Lagos"


def test_photon_without_country_uses_limit():
    features = [photon_feature(f"City{i}", "Country", "XX", float(i), float(i)) for i in range(6)]
    with respx.mock(assert_all_called=False) as mock:
        mock.get(PHOTON_URL).mock(
            return_value=httpx.Response(
                200, json={"type": "FeatureCollection", "features": features}
            )
        )
        geocoder = PhotonGeocoder(min_interval=0)
        candidates = geocoder.search("City", limit=3)
        geocoder.close()
    assert len(candidates) == 3
    assert [candidate.index for candidate in candidates] == [1, 2, 3]


def test_geocode_city_auto_falls_back_to_photon():
    with respx.mock(assert_all_called=False) as mock:
        mock.get(NOMINATIM_URL).mock(side_effect=httpx.ConnectError("blocked"))
        mock.get(PHOTON_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "type": "FeatureCollection",
                    "features": [photon_feature("Lagos", "Nigeria", "NG", 3.39, 6.45)],
                },
            )
        )
        nominatim = NominatimGeocoder(min_interval=0)
        photon = PhotonGeocoder(min_interval=0)
        try:
            outcome = geocode_city("Lagos", nominatim=nominatim, photon=photon)
        finally:
            nominatim.close()
            photon.close()
    assert outcome.provider == "photon"
    assert len(outcome.candidates) == 1
    assert any("nominatim unavailable" in note for note in outcome.notes)


def test_geocode_city_auto_raises_when_all_providers_fail():
    with respx.mock(assert_all_called=False) as mock:
        mock.get(NOMINATIM_URL).mock(side_effect=httpx.ConnectError("blocked"))
        mock.get(PHOTON_URL).mock(side_effect=httpx.ConnectError("blocked too"))
        nominatim = NominatimGeocoder(min_interval=0)
        photon = PhotonGeocoder(min_interval=0)
        try:
            with pytest.raises(GeocodeUnavailable) as excinfo:
                geocode_city("Lagos", nominatim=nominatim, photon=photon)
        finally:
            nominatim.close()
            photon.close()
    assert len(excinfo.value.notes) == 2


def test_geocode_city_explicit_provider_does_not_call_other():
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(NOMINATIM_URL).mock(
            return_value=httpx.Response(200, json=[NOMINATIM_ITEM])
        )
        nominatim = NominatimGeocoder(min_interval=0)
        photon = PhotonGeocoder(min_interval=0)
        try:
            outcome = geocode_city(
                "Lagos", provider="nominatim", nominatim=nominatim, photon=photon
            )
        finally:
            nominatim.close()
            photon.close()
        assert outcome.provider == "nominatim"
        assert route.call_count == 1


def test_geocode_city_cache_avoids_second_request(tmp_path):
    cache = JsonCache(tmp_path)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(NOMINATIM_URL).mock(
            return_value=httpx.Response(200, json=[NOMINATIM_ITEM])
        )
        nominatim = NominatimGeocoder(min_interval=0)
        photon = PhotonGeocoder(min_interval=0)
        try:
            first = geocode_city(
                "Lagos", provider="nominatim", nominatim=nominatim, photon=photon, cache=cache
            )
            second = geocode_city(
                "Lagos", provider="nominatim", nominatim=nominatim, photon=photon, cache=cache
            )
        finally:
            nominatim.close()
            photon.close()
        assert route.call_count == 1
    assert first.candidates[0].display_name == second.candidates[0].display_name
    assert second.candidates[0].geometry_kind == "polygon"


def test_nominatim_throttles_calls():
    slept: list[float] = []
    now = {"t": 100.0}

    def clock() -> float:
        return now["t"]

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now["t"] += seconds

    with respx.mock(assert_all_called=False) as mock:
        mock.get(NOMINATIM_URL).mock(return_value=httpx.Response(200, json=[]))
        geocoder = NominatimGeocoder(min_interval=1.0, clock=clock, sleep=sleep)
        geocoder.search("Lagos")
        geocoder.search("Abuja")
        geocoder.close()
    assert slept == [pytest.approx(1.0)]
