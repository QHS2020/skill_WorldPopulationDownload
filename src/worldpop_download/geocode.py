"""City geocoding: Nominatim (polygon/bbox boundaries) with a Photon fallback."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, Field

from .cache import JsonCache, make_key
from .models import DEFAULT_USER_AGENT

DEFAULT_NOMINATIM_URL = "https://nominatim.openstreetmap.org"
DEFAULT_PHOTON_URL = "https://photon.komoot.io"
GEOCODE_CACHE_TTL_S = 30 * 24 * 3600
NOMINATIM_MIN_INTERVAL_S = 1.0
PHOTON_MIN_INTERVAL_S = 0.5


class GeocodeError(Exception):
    """Base class for geocoding failures."""


class GeocodeUnavailable(GeocodeError):
    def __init__(self, notes: list[str]) -> None:
        super().__init__("no geocoder was reachable")
        self.notes = notes


class CityCandidate(BaseModel):
    index: int
    name: str
    display_name: str
    source: str
    country_code: str | None = None
    country: str | None = None
    state: str | None = None
    lat: float | None = None
    lon: float | None = None
    bbox: tuple[float, float, float, float] | None = None
    osm_type: str | None = None
    osm_id: int | None = None
    geometry: dict[str, Any] | None = None
    geometry_kind: Literal["polygon", "bbox", "point"] = "point"

    def to_summary(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "display_name": self.display_name,
            "source": self.source,
            "country_code": self.country_code,
            "country": self.country,
            "state": self.state,
            "lat": self.lat,
            "lon": self.lon,
            "bbox": list(self.bbox) if self.bbox is not None else None,
            "geometry_kind": self.geometry_kind,
            "osm_type": self.osm_type,
            "osm_id": self.osm_id,
        }


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.lstrip("-").isdigit():
        return int(value)
    return None


def _candidate_from_nominatim(item: dict[str, Any], index: int) -> CityCandidate:
    display_name = str(item.get("display_name") or item.get("name") or "").strip()
    name = str(item.get("name") or display_name.split(",")[0]).strip()
    raw_address = item.get("address")
    address: dict[str, Any] = raw_address if isinstance(raw_address, dict) else {}
    country_code = str(address.get("country_code") or "").upper() or None
    country = address.get("country") or None
    state = address.get("state") or address.get("region") or None
    lat = _to_float(item.get("lat"))
    lon = _to_float(item.get("lon"))

    bbox: tuple[float, float, float, float] | None = None
    raw_bbox = item.get("boundingbox")
    if isinstance(raw_bbox, list) and len(raw_bbox) == 4:
        south = _to_float(raw_bbox[0])
        north = _to_float(raw_bbox[1])
        west = _to_float(raw_bbox[2])
        east = _to_float(raw_bbox[3])
        if south is not None and north is not None and west is not None and east is not None:
            bbox = (west, south, east, north)

    raw_geojson = item.get("geojson")
    geometry: dict[str, Any] | None = None
    geometry_kind: Literal["polygon", "bbox", "point"] = "point"
    if isinstance(raw_geojson, dict) and raw_geojson.get("type") in (
        "Polygon",
        "MultiPolygon",
    ):
        geometry = raw_geojson
        geometry_kind = "polygon"
    elif bbox is not None:
        geometry_kind = "bbox"

    return CityCandidate(
        index=index,
        name=name,
        display_name=display_name,
        source="nominatim",
        country_code=country_code,
        country=country,
        state=state,
        lat=lat,
        lon=lon,
        bbox=bbox,
        osm_type=item.get("osm_type") or None,
        osm_id=_to_int(item.get("osm_id")),
        geometry=geometry,
        geometry_kind=geometry_kind,
    )


def _candidate_from_photon(feature: dict[str, Any], index: int) -> CityCandidate:
    raw_props = feature.get("properties")
    props: dict[str, Any] = raw_props if isinstance(raw_props, dict) else {}
    raw_geom = feature.get("geometry")
    geom: dict[str, Any] = raw_geom if isinstance(raw_geom, dict) else {}
    coords = geom.get("coordinates") if geom.get("type") == "Point" else None
    lon = lat = None
    if isinstance(coords, list) and len(coords) >= 2:
        lon, lat = _to_float(coords[0]), _to_float(coords[1])

    name = str(props.get("name") or "").strip()
    parts = [
        name,
        props.get("city"),
        props.get("county"),
        props.get("state"),
        props.get("country"),
    ]
    seen: list[str] = []
    for part in parts:
        if part and str(part) not in seen:
            seen.append(str(part))
    display_name = ", ".join(seen) or name

    return CityCandidate(
        index=index,
        name=name or display_name,
        display_name=display_name,
        source="photon",
        country_code=str(props.get("countrycode") or "").upper() or None,
        country=props.get("country") or None,
        state=props.get("state") or None,
        lat=lat,
        lon=lon,
        bbox=None,
        osm_type=props.get("osm_type") or None,
        osm_id=_to_int(props.get("osm_id")),
        geometry=None,
        geometry_kind="point",
    )


class NominatimGeocoder:
    name = "nominatim"

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_NOMINATIM_URL,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout: float = 15.0,
        min_interval: float = NOMINATIM_MIN_INTERVAL_S,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.min_interval = min_interval
        self._sleep = sleep
        self._clock = clock
        self._last_call: float | None = None
        self._http = httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout, connect=min(timeout, 6.0)),
            headers={"User-Agent": user_agent, "Accept": "application/json"},
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def _throttle(self) -> None:
        if self.min_interval <= 0:
            return
        if self._last_call is not None:
            wait = self.min_interval - (self._clock() - self._last_call)
            if wait > 0:
                self._sleep(wait)
        self._last_call = self._clock()

    def search(
        self,
        query: str,
        *,
        country_code: str | None = None,
        limit: int = 5,
    ) -> list[CityCandidate]:
        self._throttle()
        params: dict[str, Any] = {
            "q": query,
            "format": "jsonv2",
            "polygon_geojson": 1,
            "addressdetails": 1,
            "limit": limit,
        }
        if country_code:
            params["countrycodes"] = country_code.upper()
        response = self._http.get("/search", params=params)
        response.raise_for_status()
        try:
            data = response.json()
        except ValueError as exc:
            raise GeocodeError("Nominatim returned non-JSON content") from exc
        if not isinstance(data, list):
            raise GeocodeError("Nominatim returned an unexpected payload")
        return [
            _candidate_from_nominatim(item, index)
            for index, item in enumerate(data, start=1)
            if isinstance(item, dict)
        ]


class PhotonGeocoder:
    name = "photon"

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_PHOTON_URL,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout: float = 15.0,
        min_interval: float = PHOTON_MIN_INTERVAL_S,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.min_interval = min_interval
        self._sleep = sleep
        self._clock = clock
        self._last_call: float | None = None
        self._http = httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout, connect=min(timeout, 6.0)),
            headers={"User-Agent": user_agent, "Accept": "application/json"},
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def _throttle(self) -> None:
        if self.min_interval <= 0:
            return
        if self._last_call is not None:
            wait = self.min_interval - (self._clock() - self._last_call)
            if wait > 0:
                self._sleep(wait)
        self._last_call = self._clock()

    def search(
        self,
        query: str,
        *,
        country_code: str | None = None,
        limit: int = 5,
    ) -> list[CityCandidate]:
        self._throttle()
        fetch_limit = min(max(limit * 2, 10), 20) if country_code else limit
        params: dict[str, Any] = {"q": query, "limit": fetch_limit, "layer": "city"}
        response = self._http.get("/api/", params=params)
        response.raise_for_status()
        try:
            data = response.json()
        except ValueError as exc:
            raise GeocodeError("Photon returned non-JSON content") from exc
        features = data.get("features") if isinstance(data, dict) else None
        if not isinstance(features, list):
            raise GeocodeError("Photon returned an unexpected payload")
        candidates: list[CityCandidate] = []
        wanted = country_code.upper() if country_code else None
        for feature in features:
            if not isinstance(feature, dict):
                continue
            candidate = _candidate_from_photon(feature, 0)
            if wanted and candidate.country_code != wanted:
                continue
            candidates.append(candidate)
            if len(candidates) >= limit:
                break
        for index, candidate in enumerate(candidates, start=1):
            candidate.index = index
        return candidates


class Geocoder(Protocol):
    name: str
    base_url: str

    def search(
        self,
        query: str,
        *,
        country_code: str | None = None,
        limit: int = 5,
    ) -> list[CityCandidate]: ...


class GeocodeOutcome(BaseModel):
    provider: str
    candidates: list[CityCandidate] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def geocode_city(
    query: str,
    *,
    country_code: str | None = None,
    limit: int = 5,
    provider: str = "auto",
    nominatim: Geocoder | None = None,
    photon: Geocoder | None = None,
    cache: JsonCache | None = None,
) -> GeocodeOutcome:
    """Geocode a city name. ``auto`` tries Nominatim, then falls back to Photon."""
    if provider not in ("auto", "nominatim", "photon"):
        raise ValueError(f"unknown geocoder: {provider}")
    query = query.strip()
    if not query:
        raise ValueError("city name must not be empty")

    geocoders: list[Geocoder] = []
    if provider in ("auto", "nominatim"):
        geocoders.append(nominatim or NominatimGeocoder())
    if provider in ("auto", "photon"):
        geocoders.append(photon or PhotonGeocoder())

    notes: list[str] = []
    empty_outcome: GeocodeOutcome | None = None
    for geocoder in geocoders:
        cache_key: str | None = None
        if cache is not None:
            cache_key = make_key(
                "geocode",
                geocoder.name,
                query.lower(),
                (country_code or "").upper(),
                limit,
                geocoder.base_url,
            )
            cached = cache.get(cache_key, ttl_seconds=GEOCODE_CACHE_TTL_S)
            if cached is not None:
                cached_candidates = [CityCandidate.model_validate(item) for item in cached]
                if cached_candidates:
                    return GeocodeOutcome(
                        provider=geocoder.name,
                        candidates=cached_candidates,
                        notes=list(notes),
                    )
                empty_outcome = GeocodeOutcome(
                    provider=geocoder.name,
                    candidates=[],
                    notes=list(notes),
                )
                continue
        try:
            candidates = geocoder.search(query, country_code=country_code, limit=limit)
        except (httpx.HTTPError, GeocodeError) as exc:
            notes.append(f"{geocoder.name} unavailable: {type(exc).__name__}: {exc}")
            continue
        if cache is not None and cache_key is not None:
            cache.set(cache_key, [item.model_dump(mode="json") for item in candidates])
        if candidates:
            return GeocodeOutcome(
                provider=geocoder.name,
                candidates=candidates,
                notes=list(notes),
            )
        empty_outcome = GeocodeOutcome(
            provider=geocoder.name,
            candidates=[],
            notes=list(notes),
        )

    if empty_outcome is not None:
        return empty_outcome
    raise GeocodeUnavailable(notes)
