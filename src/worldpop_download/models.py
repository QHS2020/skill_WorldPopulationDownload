"""Pydantic models exchanged by the CLI, the WorldPop client, and output writers."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

WORLDPOP_API_BASE = "https://api.worldpop.org/v3"
POPULATION_CITATION = (
    "WorldPop R2025A v1 (Global2, 100 m), DOI 10.5258/SOTON/WP00839 "
    "(https://hub.worldpop.org/doi/10.5258/SOTON/WP00839)"
)
LICENCE = "CC BY 4.0"
DEFAULT_YEAR = 2025
DEFAULT_USER_AGENT = (
    "worldpop-download/0.1 (OpenCode skill; set NOMINATIM_USER_AGENT to add contact info)"
)


class YearPopulation(BaseModel):
    data_year: int
    total_population: float | None = None
    population_density: float | None = None


class PopulationResponse(BaseModel):
    """Shape returned by POST /population, for either one year or several."""

    model_config = ConfigDict(extra="ignore")

    area_km2: float
    data_source: str
    processing_time_ms: int | None = None
    total_population: float | None = None
    population_density: float | None = None
    data_year: int | None = None
    years: list[YearPopulation] | None = None

    def to_years(self) -> list[YearPopulation]:
        if self.years is not None:
            return sorted(self.years, key=lambda item: item.data_year)
        if self.data_year is None:
            raise ValueError("population response has neither 'years' nor 'data_year'")
        return [
            YearPopulation(
                data_year=self.data_year,
                total_population=self.total_population,
                population_density=self.population_density,
            )
        ]


class PointYear(BaseModel):
    data_year: int
    population: float | None = None


class PointResponse(BaseModel):
    """Shape returned by GET /point, for either one year or several."""

    model_config = ConfigDict(extra="ignore")

    lon: float
    lat: float
    cell_area_km2: float | None = None
    iso3: str | None = None
    country: str | None = None
    unit_id: int | None = None
    unit: str | None = None
    data_year: int | None = None
    population: float | None = None
    years: list[PointYear] | None = None

    def to_years(self) -> list[PointYear]:
        if self.years is not None:
            return sorted(self.years, key=lambda item: item.data_year)
        if self.data_year is None:
            raise ValueError("point response has neither 'years' nor 'data_year'")
        return [PointYear(data_year=self.data_year, population=self.population)]


class ResolvedPlace(BaseModel):
    query: str
    display_name: str
    geocoder: str
    osm_type: str | None = None
    osm_id: int | None = None
    country_code: str | None = None
    geometry_source: str
    radius_m: float | None = None
    notes: list[str] = Field(default_factory=list)


class FetchEnvelope(BaseModel):
    kind: Literal["bbox", "city"]
    geometry: dict[str, Any]
    resolved: ResolvedPlace | None = None
    years: list[YearPopulation]
    area_km2: float | None = None
    data_source: str
    tiles: int = 1
    tiled: bool = False
    source: str = "WorldPop API v3 (https://api.worldpop.org/v3)"
    citation: str = POPULATION_CITATION
    licence: str = LICENCE
    retrieved_at: str
    notes: list[str] = Field(default_factory=list)


class PointEnvelope(BaseModel):
    kind: Literal["point"] = "point"
    lon: float
    lat: float
    cell_area_km2: float | None = None
    iso3: str | None = None
    country: str | None = None
    unit_id: int | None = None
    unit: str | None = None
    years: list[PointYear]
    source: str = "WorldPop API v3 (https://api.worldpop.org/v3)"
    citation: str = POPULATION_CITATION
    licence: str = LICENCE
    retrieved_at: str
    notes: list[str] = Field(default_factory=list)
