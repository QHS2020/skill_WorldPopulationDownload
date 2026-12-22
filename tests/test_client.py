import json

import httpx
import pytest
import respx

from worldpop_download.cache import JsonCache
from worldpop_download.client import WorldPopAPIError, WorldPopClient

BASE = "https://api.worldpop.org/v3"
GEOM = {
    "type": "Polygon",
    "coordinates": [[[3.35, 6.44], [3.42, 6.44], [3.42, 6.48], [3.35, 6.48], [3.35, 6.44]]],
}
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


def test_population_single_year_request_and_parse():
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE}/population").mock(return_value=httpx.Response(200, json=SINGLE))
        with WorldPopClient() as client:
            result = client.population(GEOM, [2025])
        assert result.area_km2 == 34.2524
        assert result.to_years()[0].total_population == 293988.6
        request = route.calls.last.request
        body = json.loads(request.content)
        assert body["geojson"] == GEOM
        assert body["years"] == [2025]
        assert request.headers["accept"] == "application/json"


def test_population_multi_year_sends_years():
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE}/population").mock(return_value=httpx.Response(200, json=MULTI))
        with WorldPopClient() as client:
            result = client.population(GEOM, [2020, 2025])
        assert [year.data_year for year in result.to_years()] == [2020, 2025]
        body = json.loads(route.calls.last.request.content)
        assert body["years"] == [2020, 2025]


def test_api_key_header_sent():
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE}/population").mock(return_value=httpx.Response(200, json=SINGLE))
        with WorldPopClient(api_key="secret") as client:
            client.population(GEOM, [2025])
        assert route.calls.last.request.headers["x-api-key"] == "secret"


def test_error_mapping_area_limit():
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{BASE}/population").mock(
            return_value=httpx.Response(
                413,
                json={
                    "error": "area_limit_exceeded",
                    "message": "too big",
                    "details": {"max_area_km2": 100000},
                },
            )
        )
        with WorldPopClient() as client:
            with pytest.raises(WorldPopAPIError) as excinfo:
                client.population(GEOM, [2025])
    error = excinfo.value
    assert error.status_code == 413
    assert error.code == "area_limit_exceeded"
    assert error.message == "too big"
    assert error.details == {"max_area_km2": 100000}
    assert error.hint() is not None


def test_retry_on_429_uses_retry_after():
    slept: list[float] = []
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE}/population")
        route.side_effect = [
            httpx.Response(
                429,
                headers={"Retry-After": "2"},
                json={"error": "minute_limit_exceeded", "message": "slow down"},
            ),
            httpx.Response(200, json=SINGLE),
        ]
        with WorldPopClient(sleep=slept.append) as client:
            result = client.population(GEOM, [2025])
        assert result.area_km2 == 34.2524
        assert route.call_count == 2
    assert slept == [2.0]


def test_daily_429_is_not_retried():
    slept: list[float] = []
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE}/population").mock(
            return_value=httpx.Response(
                429,
                headers={"Retry-After": "3600"},
                json={"error": "rate_limit_exceeded", "message": "daily quota used"},
            )
        )
        with WorldPopClient(sleep=slept.append) as client:
            with pytest.raises(WorldPopAPIError) as excinfo:
                client.population(GEOM, [2025])
        assert route.call_count == 1
    assert slept == []
    assert excinfo.value.code == "rate_limit_exceeded"


def test_retry_exhaustion_raises_429():
    slept: list[float] = []
    response = httpx.Response(
        429,
        headers={"Retry-After": "1"},
        json={"error": "minute_limit_exceeded", "message": "slow"},
    )
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE}/population")
        route.side_effect = [response, response, response]
        with WorldPopClient(sleep=slept.append, max_retries=2) as client:
            with pytest.raises(WorldPopAPIError):
                client.population(GEOM, [2025])
        assert route.call_count == 3
    assert slept == [1.0, 1.0]


def test_network_error_is_wrapped():
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{BASE}/population").mock(side_effect=httpx.ConnectError("no route"))
        with WorldPopClient() as client:
            with pytest.raises(WorldPopAPIError) as excinfo:
                client.population(GEOM, [2025])
    assert excinfo.value.code == "network_error"
    assert excinfo.value.status_code == 0


def test_invalid_shape_is_wrapped():
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{BASE}/population").mock(
            return_value=httpx.Response(200, json={"unexpected": True})
        )
        with WorldPopClient() as client:
            with pytest.raises(WorldPopAPIError) as excinfo:
                client.population(GEOM, [2025])
    assert excinfo.value.code == "invalid_response"


def test_population_uses_cache(tmp_path):
    cache = JsonCache(tmp_path)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE}/population").mock(return_value=httpx.Response(200, json=SINGLE))
        with WorldPopClient(cache=cache) as client:
            first = client.population(GEOM, [2025])
            second = client.population(GEOM, [2025])
        assert first.area_km2 == second.area_km2 == 34.2524
        assert route.call_count == 1


def test_population_cache_can_be_bypassed(tmp_path):
    cache = JsonCache(tmp_path)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE}/population").mock(return_value=httpx.Response(200, json=SINGLE))
        with WorldPopClient(cache=cache) as client:
            client.population(GEOM, [2025])
            client.population(GEOM, [2025], use_cache=False)
        assert route.call_count == 2


def test_point_single_year():
    payload = {
        "lon": 3.39,
        "lat": 6.45,
        "cell_area_km2": 0.008495,
        "iso3": "NGA",
        "country": "Nigeria",
        "unit_id": 1,
        "unit": "Lagos",
        "data_year": 2025,
        "population": 153.67,
    }
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(f"{BASE}/point").mock(return_value=httpx.Response(200, json=payload))
        with WorldPopClient() as client:
            result = client.point(3.39, 6.45, [2025])
        assert result.to_years()[0].population == 153.67
        params = route.calls.last.request.url.params
        assert params["lon"] == "3.39"
        assert params["lat"] == "6.45"
        assert params["year"] == "2025"


def test_point_multi_years():
    payload = {
        "lon": 3.39,
        "lat": 6.45,
        "cell_area_km2": 0.008495,
        "iso3": "NGA",
        "country": "Nigeria",
        "unit_id": 1,
        "unit": "Lagos",
        "years": [
            {"data_year": 2020, "population": 140.0},
            {"data_year": 2025, "population": 153.67},
        ],
    }
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(f"{BASE}/point").mock(return_value=httpx.Response(200, json=payload))
        with WorldPopClient() as client:
            result = client.point(3.39, 6.45, [2020, 2025])
        assert [year.data_year for year in result.to_years()] == [2020, 2025]
        params = route.calls.last.request.url.params
        assert params["years"] == "2020,2025"
        assert "year" not in params
