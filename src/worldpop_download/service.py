"""Orchestration: turn CLI-level queries into WorldPop results and envelopes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol

from .cache import JsonCache
from .geocode import (
    CityCandidate,
    Geocoder,
    GeocodeUnavailable,
    geocode_city,
)
from .geometry import (
    DEFAULT_CITY_RADIUS_M,
    MAX_VERTICES,
    GeometryError,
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
from .models import (
    DEFAULT_YEAR,
    FetchEnvelope,
    PointEnvelope,
    PointResponse,
    PopulationResponse,
    ResolvedPlace,
    YearPopulation,
)


class PopulationClient(Protocol):
    def population(
        self,
        geometry: dict[str, Any],
        years: list[int],
        *,
        use_cache: bool = True,
    ) -> PopulationResponse: ...

    def point(
        self,
        lon: float,
        lat: float,
        years: list[int],
        *,
        use_cache: bool = True,
    ) -> PointResponse: ...


MIN_YEAR = 2015
MAX_YEAR = 2030
MAX_YEARS_PER_REQUEST = 16
DEFAULT_MAX_AREA_KM2 = 100_000.0
MIN_POINT_LAT = -60.0
MAX_POINT_LAT = 84.0


class InputError(ValueError):
    """Bad user input (usage-level problem)."""


class AreaTooLargeError(ValueError):
    """The geometry is larger than the per-request WorldPop area limit."""


class CityNotFoundError(LookupError):
    def __init__(self, query: str, notes: list[str] | None = None) -> None:
        super().__init__(f"no city matched {query!r}")
        self.query = query
        self.notes = notes or []


class AmbiguousCityError(LookupError):
    def __init__(self, query: str, candidates: list[CityCandidate]) -> None:
        super().__init__(f"{len(candidates)} candidates matched {query!r}")
        self.query = query
        self.candidates = candidates

    def payload(self) -> dict[str, Any]:
        return {
            "error": "ambiguous_city",
            "message": (
                f"{len(self.candidates)} candidates matched {self.query!r}; "
                "re-run with --pick N or add --country CC"
            ),
            "candidates": [item.to_summary() for item in self.candidates],
        }


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def parse_years(year: int | None, years: str | None) -> list[int]:
    """Parse --year / --years into a sorted, de-duplicated list of valid years."""
    if year is not None and years is not None:
        raise InputError("use either --year or --years, not both")
    if years is None:
        selected = [DEFAULT_YEAR if year is None else year]
    else:
        raw = years.strip()
        if not raw:
            raise InputError("--years must not be empty")
        try:
            if "-" in raw and "," not in raw:
                start_text, end_text = raw.split("-", 1)
                start, end = int(start_text), int(end_text)
                if end < start:
                    raise InputError(f"--years range {raw!r} is descending")
                selected = list(range(start, end + 1))
            else:
                selected = [int(part.strip()) for part in raw.split(",") if part.strip()]
        except ValueError as exc:
            raise InputError(
                "--years must be a range like 2015-2030 or a comma list "
                f"like 2015,2020,2030: {raw!r}"
            ) from exc
        if not selected:
            raise InputError("--years selected no years")
    selected = sorted(set(selected))
    for value in selected:
        if not (MIN_YEAR <= value <= MAX_YEAR):
            raise InputError(f"year {value} is outside WorldPop's range {MIN_YEAR}-{MAX_YEAR}")
    if len(selected) > MAX_YEARS_PER_REQUEST:
        raise InputError(f"at most {MAX_YEARS_PER_REQUEST} years per request")
    return selected


def _find_worldpop_bbox_limits(bbox: tuple[float, float, float, float]) -> None:
    west, south, east, north = bbox
    validate_bbox(west, south, east, north)
    ensure_worldpop_lat(south, north)


def _combine_responses(
    geometry: dict[str, Any],
    years: list[int],
    responses: list[Any],
    *,
    kind: str,
    resolved: ResolvedPlace | None,
    notes: list[str],
    geometry_for_output: dict[str, Any] | None = None,
) -> FetchEnvelope:
    if len(responses) == 1:
        result = responses[0]
        year_rows = result.to_years()
        area = result.area_km2
        data_source = result.data_source
    else:
        totals: dict[int, float | None] = {year: 0.0 for year in years}
        area = 0.0
        data_source = responses[0].data_source
        for result in responses:
            area += result.area_km2
            for row in result.to_years():
                current = totals.get(row.data_year)
                if row.total_population is None or current is None:
                    totals[row.data_year] = None
                else:
                    totals[row.data_year] = current + row.total_population
        year_rows = []
        for year in sorted(totals):
            total = totals[year]
            density = (total / area) if (total is not None and area > 0) else None
            year_rows.append(
                YearPopulation(
                    data_year=year,
                    total_population=total,
                    population_density=density,
                )
            )

    return FetchEnvelope(
        kind="city" if kind == "city" else "bbox",
        geometry=geometry_for_output if geometry_for_output is not None else geometry,
        resolved=resolved,
        years=year_rows,
        area_km2=area,
        data_source=data_source,
        tiles=len(responses),
        tiled=len(responses) > 1,
        retrieved_at=utc_now(),
        notes=list(notes),
    )


def fetch_bbox(
    client: PopulationClient,
    bbox: tuple[float, float, float, float],
    years: list[int],
    *,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
    kind: str = "bbox",
    resolved: ResolvedPlace | None = None,
    notes: list[str] | None = None,
) -> FetchEnvelope:
    """Fetch population for a bbox, tiling it automatically when it exceeds max_area_km2."""
    west, south, east, north = bbox
    _find_worldpop_bbox_limits((west, south, east, north))
    tiles: list[tuple[float, float, float, float]] = []
    for part in split_antimeridian((west, south, east, north)):
        tiles.extend(tile_bbox(part, max_area_km2))
    output_geometry = bbox_to_geojson(west, south, east, north)
    all_notes = list(notes or [])
    if len(tiles) > 1:
        all_notes.append(
            f"bbox was split into {len(tiles)} tiles to stay below {max_area_km2:g} km2 per request"
        )
    responses = []
    for tile in tiles:
        tile_geometry = bbox_to_geojson(*tile)
        responses.append(client.population(tile_geometry, years))
    return _combine_responses(
        output_geometry,
        years,
        responses,
        kind=kind,
        resolved=resolved,
        notes=all_notes,
        geometry_for_output=output_geometry,
    )


def fetch_geometry(
    client: PopulationClient,
    geometry: dict[str, Any],
    years: list[int],
    *,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
    kind: str = "city",
    resolved: ResolvedPlace | None = None,
    notes: list[str] | None = None,
) -> FetchEnvelope:
    """Fetch population for a single Polygon/MultiPolygon geometry."""
    area = geojson_area_km2(geometry)
    if area > max_area_km2:
        raise AreaTooLargeError(
            f"geometry area ~{area:,.0f} km2 exceeds the {max_area_km2:,.0f} km2 request limit; "
            "use --bbox (auto-tiled) or a smaller area"
        )
    result = client.population(geometry, years)
    return _combine_responses(
        geometry,
        years,
        [result],
        kind=kind,
        resolved=resolved,
        notes=list(notes or []),
        geometry_for_output=geometry,
    )


def _select_candidate(
    candidates: list[CityCandidate],
    query: str,
    pick: int | None,
    notes: list[str],
) -> CityCandidate:
    if not candidates:
        raise CityNotFoundError(query, notes)
    if pick is None:
        if len(candidates) == 1:
            return candidates[0]
        wanted = query.split(",", 1)[0].strip().casefold()
        exact = [item for item in candidates if item.name.strip().casefold() == wanted]
        if len(exact) == 1:
            notes.append(
                f"selected the exact-name match '{exact[0].display_name}' among "
                f"{len(candidates)} candidates (use --pick to override)"
            )
            return exact[0]
        raise AmbiguousCityError(query, candidates)
    if pick < 1 or pick > len(candidates):
        raise InputError(f"--pick must be between 1 and {len(candidates)} (got {pick})")
    return candidates[pick - 1]


def _resolved_for(
    candidate: CityCandidate,
    query: str,
    geometry_source: str,
    radius_m: float | None,
    notes: list[str],
) -> ResolvedPlace:
    return ResolvedPlace(
        query=query,
        display_name=candidate.display_name,
        geocoder=candidate.source,
        osm_type=candidate.osm_type,
        osm_id=candidate.osm_id,
        country_code=candidate.country_code,
        geometry_source=geometry_source,
        radius_m=radius_m,
        notes=list(notes),
    )


def fetch_city(
    client: PopulationClient,
    query: str,
    *,
    years: list[int],
    country_code: str | None = None,
    pick: int | None = None,
    radius_m: float | None = None,
    geocoder_provider: str = "auto",
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
    nominatim: Geocoder | None = None,
    photon: Geocoder | None = None,
    cache: JsonCache | None = None,
) -> FetchEnvelope:
    """Geocode a city, choose a boundary (or circle), then fetch its population."""
    try:
        outcome = geocode_city(
            query,
            country_code=country_code,
            provider=geocoder_provider,
            nominatim=nominatim,
            photon=photon,
            cache=cache,
        )
    except GeocodeUnavailable as exc:
        raise InputError(
            "no geocoder was reachable; check your network or pass --bbox instead. "
            + " ".join(exc.notes)
        ) from exc

    notes = list(outcome.notes)
    candidate = _select_candidate(outcome.candidates, query, pick, notes)

    if radius_m is not None:
        if candidate.lat is None or candidate.lon is None:
            raise InputError("geocoder returned no coordinates for the selected candidate")
        if radius_m <= 0:
            raise InputError("--radius-m must be positive")
        geometry = circle_polygon(candidate.lon, candidate.lat, radius_m)
        resolved = _resolved_for(candidate, query, "circle", radius_m, notes)
        return fetch_geometry(
            client,
            geometry,
            years,
            max_area_km2=max_area_km2,
            kind="city",
            resolved=resolved,
            notes=notes,
        )

    if candidate.geometry_kind == "polygon" and candidate.geometry is not None:
        geometry = candidate.geometry
        if count_vertices(geometry) > MAX_VERTICES:
            geometry, _ = simplify_geojson(geometry, MAX_VERTICES)
            notes.append(f"geocoder boundary simplified to stay under {MAX_VERTICES:,} vertices")
        source_label = f"{candidate.source}_polygon"
        resolved = _resolved_for(candidate, query, source_label, None, notes)
        return fetch_geometry(
            client,
            geometry,
            years,
            max_area_km2=max_area_km2,
            kind="city",
            resolved=resolved,
            notes=notes,
        )

    if candidate.geometry_kind == "bbox" and candidate.bbox is not None:
        bbox = candidate.bbox
        source_label = f"{candidate.source}_bbox"
        resolved = _resolved_for(candidate, query, source_label, None, notes)
        return fetch_bbox(
            client,
            bbox,
            years,
            max_area_km2=max_area_km2,
            kind="city",
            resolved=resolved,
            notes=notes,
        )

    # Last resort: geocoder gave only a point. Approximate the city as a circle.
    if candidate.lat is None or candidate.lon is None:
        raise InputError("geocoder returned no usable geometry for the selected candidate")
    circle_radius = radius_m if radius_m is not None else DEFAULT_CITY_RADIUS_M
    notes.append(
        f"geocoder returned a point only; used a {circle_radius:g} m circle around the city centre "
        "(override with --radius-m)"
    )
    geometry = circle_polygon(candidate.lon, candidate.lat, circle_radius)
    resolved = _resolved_for(candidate, query, "geocoder_circle", circle_radius, notes)
    return fetch_geometry(
        client,
        geometry,
        years,
        max_area_km2=max_area_km2,
        kind="city",
        resolved=resolved,
        notes=notes,
    )


def fetch_point(
    client: PopulationClient,
    lon: float,
    lat: float,
    years: list[int],
    *,
    notes: list[str] | None = None,
) -> PointEnvelope:
    """Fetch the population of the 100 m grid cell under a point."""
    if not (-180.0 <= lon <= 180.0):
        raise InputError("longitude must be between -180 and 180")
    if not (MIN_POINT_LAT <= lat <= MAX_POINT_LAT):
        raise InputError(
            f"latitude must be between {MIN_POINT_LAT:g} and {MAX_POINT_LAT:g} (WorldPop coverage)"
        )
    result = client.point(lon, lat, years)
    return PointEnvelope(
        lon=result.lon,
        lat=result.lat,
        cell_area_km2=result.cell_area_km2,
        iso3=result.iso3,
        country=result.country,
        unit_id=result.unit_id,
        unit=result.unit,
        years=result.to_years(),
        retrieved_at=utc_now(),
        notes=list(notes or []),
    )


def fetch_bbox_from_values(
    client: PopulationClient,
    values: tuple[float, float, float, float],
    years: list[int],
    *,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
) -> FetchEnvelope:
    """Small wrapper that maps GeometryError to InputError for the CLI."""
    try:
        return fetch_bbox(client, values, years, max_area_km2=max_area_km2)
    except GeometryError as exc:
        raise InputError(str(exc)) from exc
