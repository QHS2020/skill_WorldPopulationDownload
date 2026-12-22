from worldpop_download.models import (
    POPULATION_CITATION,
    FetchEnvelope,
    PointEnvelope,
    PointResponse,
    PointYear,
    PopulationResponse,
    YearPopulation,
)


def test_population_response_single_year():
    resp = PopulationResponse.model_validate(
        {
            "total_population": 293988.6,
            "area_km2": 34.2524,
            "population_density": 8583.01,
            "data_year": 2025,
            "data_source": "WorldPop Global2 R2025A, 100 m",
            "processing_time_ms": 23,
            "task_id": "abc",
            "polygons": None,
        }
    )
    years = resp.to_years()
    assert len(years) == 1
    assert years[0].data_year == 2025
    assert years[0].total_population == 293988.6
    assert years[0].population_density == 8583.01


def test_population_response_multi_year_sorts():
    resp = PopulationResponse.model_validate(
        {
            "area_km2": 34.2524,
            "data_source": "WorldPop Global2 R2025A, 100 m",
            "processing_time_ms": 27,
            "years": [
                {"data_year": 2025, "total_population": 293988.6, "population_density": 8583.01},
                {"data_year": 2020, "total_population": 266229.26, "population_density": 7772.58},
            ],
        }
    )
    assert [year.data_year for year in resp.to_years()] == [2020, 2025]


def test_population_response_allows_null_total():
    resp = PopulationResponse.model_validate(
        {
            "area_km2": 1.0,
            "data_source": "x",
            "years": [{"data_year": 2025, "total_population": None, "population_density": None}],
        }
    )
    assert resp.to_years()[0].total_population is None


def test_point_response_single_and_years():
    single = PointResponse.model_validate(
        {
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
    )
    assert single.to_years()[0].population == 153.67

    multi = PointResponse.model_validate(
        {
            "lon": 3.39,
            "lat": 6.45,
            "cell_area_km2": 0.008495,
            "iso3": "NGA",
            "country": "Nigeria",
            "unit_id": 1,
            "unit": "Lagos",
            "years": [
                {"data_year": 2025, "population": 153.67},
                {"data_year": 2020, "population": 140.0},
            ],
        }
    )
    assert [year.data_year for year in multi.to_years()] == [2020, 2025]


def test_fetch_envelope_defaults_and_serialization():
    envelope = FetchEnvelope(
        kind="bbox",
        geometry={"type": "Polygon", "coordinates": []},
        years=[YearPopulation(data_year=2025, total_population=1.0, population_density=1.0)],
        area_km2=1.0,
        data_source="WorldPop",
        retrieved_at="2026-01-01T00:00:00+00:00",
    )
    assert envelope.citation == POPULATION_CITATION
    assert envelope.licence == "CC BY 4.0"
    assert envelope.tiles == 1
    assert envelope.tiled is False
    payload = envelope.model_dump(mode="json")
    assert payload["kind"] == "bbox"
    assert payload["citation"] == POPULATION_CITATION


def test_point_envelope_serialization():
    envelope = PointEnvelope(
        lon=3.39,
        lat=6.45,
        years=[PointYear(data_year=2025, population=153.67)],
        retrieved_at="2026-01-01T00:00:00+00:00",
    )
    payload = envelope.model_dump(mode="json")
    assert payload["kind"] == "point"
    assert payload["years"][0]["population"] == 153.67
    assert payload["citation"] == POPULATION_CITATION
