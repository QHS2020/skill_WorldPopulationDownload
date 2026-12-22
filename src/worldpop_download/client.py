"""HTTP client for the WorldPop API v3 (https://api.worldpop.org/v3)."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx
from pydantic import ValidationError

from .cache import JsonCache, make_key
from .models import (
    DEFAULT_USER_AGENT,
    WORLDPOP_API_BASE,
    PointResponse,
    PopulationResponse,
)

DEFAULT_TIMEOUT = 60.0
MAX_RETRY_AFTER = 30.0
MAX_RETRIES = 2


class WorldPopAPIError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"error": self.code, "message": self.message}
        if self.details is not None:
            payload["details"] = self.details
        return payload

    def hint(self) -> str | None:
        if self.code == "area_limit_exceeded":
            return (
                "split the area into smaller pieces or use --bbox (automatic tiling), "
                "or raise --max-area-km2 with an API key"
            )
        if self.code in ("too_many_parts", "geometry_too_complex"):
            return "simplify the polygon or query a bounding box instead"
        if self.code in (
            "concurrency_limit_exceeded",
            "minute_limit_exceeded",
            "rate_limit_exceeded",
        ):
            return "wait for Retry-After seconds before trying again"
        if self.code in ("invalid_api_key", "key_not_authorized"):
            return "check WORLDPOP_API_KEY (anonymous use works without a key)"
        if self.status_code == 504:
            return "split the area into smaller pieces or request fewer years"
        return None


def _retry_after_seconds(response: httpx.Response) -> float:
    raw = response.headers.get("Retry-After")
    if raw:
        try:
            return max(float(raw), 0.0)
        except ValueError:
            pass
    return 1.0


def _error_from_response(response: httpx.Response) -> WorldPopAPIError:
    code = f"http_{response.status_code}"
    message = response.reason_phrase or f"HTTP {response.status_code}"
    details: Any = None
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        code = str(body.get("error") or code)
        message = str(body.get("message") or message)
        details = body.get("details")
    return WorldPopAPIError(response.status_code, code, message, details)


class WorldPopClient:
    """Thin client for the two WorldPop v3 endpoints the CLI needs."""

    def __init__(
        self,
        *,
        base_url: str = WORLDPOP_API_BASE,
        api_key: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = MAX_RETRIES,
        cache: JsonCache | None = None,
        sleep: Callable[[float], None] = time.sleep,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or None
        self.max_retries = max_retries
        self.cache = cache
        self._sleep = sleep
        headers = {"Accept": "application/json", "User-Agent": DEFAULT_USER_AGENT}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        self._http = httpx.Client(
            base_url=self.base_url + "/",
            headers=headers,
            timeout=httpx.Timeout(timeout, connect=min(timeout, 10.0)),
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> WorldPopClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        attempt = 0
        while True:
            try:
                response = self._http.request(method, path, json=json_body, params=params)
            except httpx.HTTPError as exc:
                raise WorldPopAPIError(
                    0,
                    "network_error",
                    f"request to {self.base_url}/{path} failed: {exc}",
                ) from exc
            if response.is_success:
                try:
                    data = response.json()
                except ValueError as exc:
                    raise WorldPopAPIError(
                        response.status_code,
                        "invalid_response",
                        "WorldPop API returned non-JSON content",
                    ) from exc
                if not isinstance(data, dict):
                    raise WorldPopAPIError(
                        response.status_code,
                        "invalid_response",
                        "WorldPop API returned unexpected JSON",
                    )
                return data
            if response.status_code == 429 and attempt < self.max_retries:
                retry_after = _retry_after_seconds(response)
                if retry_after <= MAX_RETRY_AFTER:
                    attempt += 1
                    self._sleep(retry_after)
                    continue
            raise _error_from_response(response)

    def population(
        self,
        geometry: dict[str, Any],
        years: list[int],
        *,
        use_cache: bool = True,
    ) -> PopulationResponse:
        """Count people inside a GeoJSON Polygon/MultiPolygon for the given years."""
        body = {"geojson": geometry, "years": list(years)}
        cache = self.cache if use_cache else None
        key = make_key("population", self.base_url, body) if cache is not None else None
        if cache is not None and key is not None:
            cached = cache.get(key)
            if cached is not None:
                return _validate_population(cached)
        data = self._request("POST", "population", json_body=body)
        parsed = _validate_population(data)
        if cache is not None and key is not None:
            cache.set(key, data)
        return parsed

    def point(
        self,
        lon: float,
        lat: float,
        years: list[int],
        *,
        use_cache: bool = True,
    ) -> PointResponse:
        """People in the 100 m grid cell under a point, for the given years."""
        if len(years) == 1:
            params: dict[str, Any] = {"lon": lon, "lat": lat, "year": years[0]}
        else:
            params = {"lon": lon, "lat": lat, "years": ",".join(str(y) for y in years)}
        cache = self.cache if use_cache else None
        key = make_key("point", self.base_url, params) if cache is not None else None
        if cache is not None and key is not None:
            cached = cache.get(key)
            if cached is not None:
                return _validate_point(cached)
        data = self._request("GET", "point", params=params)
        parsed = _validate_point(data)
        if cache is not None and key is not None:
            cache.set(key, data)
        return parsed


def _validate_population(data: Any) -> PopulationResponse:
    try:
        return PopulationResponse.model_validate(data)
    except ValidationError as exc:
        raise WorldPopAPIError(
            200,
            "invalid_response",
            f"unexpected WorldPop population response ({exc.error_count()} validation errors)",
        ) from exc


def _validate_point(data: Any) -> PointResponse:
    try:
        return PointResponse.model_validate(data)
    except ValidationError as exc:
        raise WorldPopAPIError(
            200,
            "invalid_response",
            f"unexpected WorldPop point response ({exc.error_count()} validation errors)",
        ) from exc
