"""Command-line interface: ``wpop fetch``, ``wpop geocode``, ``wpop point``."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, NoReturn

import click

from . import __version__
from .cache import JsonCache, default_cache_dir
from .client import WorldPopAPIError, WorldPopClient
from .geocode import (
    DEFAULT_NOMINATIM_URL,
    DEFAULT_PHOTON_URL,
    GeocodeUnavailable,
    NominatimGeocoder,
    PhotonGeocoder,
    geocode_city,
)
from .geometry import GeometryError
from .models import (
    DEFAULT_USER_AGENT,
    DEFAULT_YEAR,
    WORLDPOP_API_BASE,
    PointEnvelope,
)
from .output import render
from .service import (
    DEFAULT_MAX_AREA_KM2,
    MAX_YEAR,
    MIN_YEAR,
    AmbiguousCityError,
    AreaTooLargeError,
    CityNotFoundError,
    InputError,
    fetch_bbox_from_values,
    fetch_city,
    fetch_point,
    parse_years,
)


def _fail(error: str, message: str, *, code: int = 1, **extra: Any) -> NoReturn:
    payload: dict[str, Any] = {"error": error, "message": message}
    payload.update(extra)
    click.echo(json.dumps(payload, indent=2, ensure_ascii=False), err=True)
    raise click.exceptions.Exit(code)


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _user_agent() -> str:
    return os.environ.get("NOMINATIM_USER_AGENT", DEFAULT_USER_AGENT)


def _build_geocoders(
    provider: str,
) -> tuple[NominatimGeocoder | None, PhotonGeocoder | None]:
    nominatim = None
    photon = None
    user_agent = _user_agent()
    if provider in ("auto", "nominatim"):
        nominatim = NominatimGeocoder(
            base_url=os.environ.get("NOMINATIM_BASE_URL", DEFAULT_NOMINATIM_URL),
            user_agent=user_agent,
        )
    if provider in ("auto", "photon"):
        photon = PhotonGeocoder(
            base_url=os.environ.get("PHOTON_BASE_URL", DEFAULT_PHOTON_URL),
            user_agent=user_agent,
        )
    return nominatim, photon


def _build_client(cache: JsonCache | None) -> WorldPopClient:
    return WorldPopClient(
        base_url=os.environ.get("WORLDPOP_BASE_URL", WORLDPOP_API_BASE),
        api_key=os.environ.get("WORLDPOP_API_KEY") or None,
        timeout=_env_float("WORLDPOP_TIMEOUT", 60.0),
        cache=cache,
    )


def _build_cache(no_cache: bool, cache_dir: Path | None) -> JsonCache | None:
    if no_cache:
        return None
    return JsonCache(cache_dir or default_cache_dir())


def _resolve_format(fmt: str | None, out: Path | None) -> str:
    if fmt:
        return fmt
    if out is not None:
        suffix = out.suffix.lower()
        if suffix == ".csv":
            return "csv"
        if suffix == ".geojson":
            return "geojson"
    return "json"


def _emit(envelope: Any, fmt: str, out: Path | None) -> None:
    try:
        text = render(envelope, fmt)
    except ValueError as exc:
        raise InputError(str(exc)) from exc
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    else:
        click.echo(text, nl=False)


def _report_api_error(error: WorldPopAPIError) -> NoReturn:
    extra: dict[str, Any] = {"status_code": error.status_code}
    hint = error.hint()
    if hint:
        extra["hint"] = hint
    if error.details is not None:
        extra["details"] = error.details
    _fail(error.code, error.message, code=1, **extra)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, "--version", prog_name="wpop")
def cli() -> None:
    """WorldPop population estimates for a city, a lon/lat bbox, or a point."""


@cli.command("fetch")
@click.option(
    "--city",
    metavar="NAME",
    help="City name to geocode. May be ambiguous: use --pick or --country.",
)
@click.option(
    "--bbox",
    nargs=4,
    type=float,
    metavar="W S E N",
    help="west south east north in degrees; west > east crosses the antimeridian.",
)
@click.option(
    "--country",
    metavar="CC",
    help="ISO 3166-1 alpha-2 country code to constrain --city (e.g. NG).",
)
@click.option(
    "--pick",
    type=int,
    metavar="N",
    help="1-based geocode candidate to use when --city is ambiguous.",
)
@click.option(
    "--radius-m",
    type=float,
    metavar="METRES",
    help="Use a circle of this radius around the city centre instead of its boundary.",
)
@click.option(
    "--geocoder",
    type=click.Choice(["auto", "nominatim", "photon"]),
    default="auto",
    show_default=True,
    help="Geocoder provider; auto tries Nominatim then falls back to Photon.",
)
@click.option("--year", type=int, help=f"Year {MIN_YEAR}-{MAX_YEAR} (default {DEFAULT_YEAR}).")
@click.option(
    "--years",
    "years_spec",
    metavar="SPEC",
    help="Year range '2015-2030' or comma list '2015,2020,2030' (max 16).",
)
@click.option(
    "--max-area-km2",
    type=float,
    default=DEFAULT_MAX_AREA_KM2,
    show_default=True,
    help="Per-request area limit; larger bboxes are split into tiles.",
)
@click.option("--no-cache", is_flag=True, help="Do not read or write the on-disk cache.")
@click.option(
    "--cache-dir",
    metavar="PATH",
    type=click.Path(path_type=Path),
    help="Cache directory (default: $XDG_CACHE_HOME/worldpop-download).",
)
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["json", "csv", "geojson"]),
    default=None,
    help="Output format (default json, or inferred from --out suffix).",
)
@click.option(
    "--out",
    "-o",
    metavar="PATH",
    type=click.Path(path_type=Path),
    help="Write output to PATH instead of stdout.",
)
def fetch_command(
    city: str | None,
    bbox: tuple[float, float, float, float] | None,
    country: str | None,
    pick: int | None,
    radius_m: float | None,
    geocoder: str,
    year: int | None,
    years_spec: str | None,
    max_area_km2: float,
    no_cache: bool,
    cache_dir: Path | None,
    fmt: str | None,
    out: Path | None,
) -> None:
    """Fetch population for a city or a lon/lat bounding box."""
    try:
        if bool(city) == bool(bbox):
            raise InputError("pass exactly one of --city or --bbox")
        if max_area_km2 <= 0:
            raise InputError("--max-area-km2 must be positive")
        year_list = parse_years(year, years_spec)
        output_format = _resolve_format(fmt, out)
        cache = _build_cache(no_cache, cache_dir)

        with _build_client(cache) as client:
            if bbox is not None:
                envelope = fetch_bbox_from_values(
                    client,
                    bbox,
                    year_list,
                    max_area_km2=max_area_km2,
                )
            else:
                assert city is not None
                nominatim, photon = _build_geocoders(geocoder)
                try:
                    envelope = fetch_city(
                        client,
                        city,
                        years=year_list,
                        country_code=country,
                        pick=pick,
                        radius_m=radius_m,
                        geocoder_provider=geocoder,
                        max_area_km2=max_area_km2,
                        nominatim=nominatim,
                        photon=photon,
                        cache=cache,
                    )
                finally:
                    if nominatim is not None:
                        nominatim.close()
                    if photon is not None:
                        photon.close()
        _emit(envelope, output_format, out)
    except AmbiguousCityError as exc:
        payload = exc.payload()
        _fail(
            "ambiguous_city",
            payload["message"],
            code=2,
            candidates=payload["candidates"],
        )
    except CityNotFoundError as exc:
        _fail("city_not_found", str(exc), code=2, notes=exc.notes)
    except AreaTooLargeError as exc:
        _fail("area_too_large", str(exc), code=2)
    except (InputError, GeometryError) as exc:
        _fail("invalid_request", str(exc), code=2)
    except WorldPopAPIError as exc:
        _report_api_error(exc)


@cli.command("geocode")
@click.argument("query")
@click.option(
    "--country",
    metavar="CC",
    help="ISO 3166-1 alpha-2 country code to constrain results (e.g. NG).",
)
@click.option(
    "--limit",
    type=click.IntRange(1, 20),
    default=5,
    show_default=True,
    help="Maximum number of candidates.",
)
@click.option(
    "--geocoder",
    type=click.Choice(["auto", "nominatim", "photon"]),
    default="auto",
    show_default=True,
    help="Geocoder provider; auto tries Nominatim then falls back to Photon.",
)
@click.option("--no-cache", is_flag=True, help="Do not read or write the on-disk cache.")
@click.option(
    "--cache-dir",
    metavar="PATH",
    type=click.Path(path_type=Path),
    help="Cache directory (default: $XDG_CACHE_HOME/worldpop-download).",
)
def geocode_command(
    query: str,
    country: str | None,
    limit: int,
    geocoder: str,
    no_cache: bool,
    cache_dir: Path | None,
) -> None:
    """Show geocoding candidates for a city name without fetching population."""
    cache = _build_cache(no_cache, cache_dir)
    nominatim, photon = _build_geocoders(geocoder)
    try:
        outcome = geocode_city(
            query,
            country_code=country,
            limit=limit,
            provider=geocoder,
            nominatim=nominatim,
            photon=photon,
            cache=cache,
        )
    except GeocodeUnavailable as exc:
        _fail("geocoder_unavailable", "no geocoder was reachable", code=1, notes=exc.notes)
    except ValueError as exc:
        _fail("invalid_request", str(exc), code=2)
    finally:
        if nominatim is not None:
            nominatim.close()
        if photon is not None:
            photon.close()
    payload = {
        "query": query,
        "provider": outcome.provider,
        "notes": outcome.notes,
        "candidates": [candidate.to_summary() for candidate in outcome.candidates],
    }
    click.echo(json.dumps(payload, indent=2, ensure_ascii=False))


@cli.command("point")
@click.option("--lon", type=float, required=True, help="Longitude in degrees.")
@click.option("--lat", type=float, required=True, help="Latitude in degrees.")
@click.option("--year", type=int, help=f"Year {MIN_YEAR}-{MAX_YEAR} (default {DEFAULT_YEAR}).")
@click.option(
    "--years",
    "years_spec",
    metavar="SPEC",
    help="Year range '2015-2030' or comma list '2015,2020,2030' (max 16).",
)
@click.option("--no-cache", is_flag=True, help="Do not read or write the on-disk cache.")
@click.option(
    "--cache-dir",
    metavar="PATH",
    type=click.Path(path_type=Path),
    help="Cache directory (default: $XDG_CACHE_HOME/worldpop-download).",
)
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["json", "csv"]),
    default=None,
    help="Output format (default json, or inferred from --out suffix).",
)
@click.option(
    "--out",
    "-o",
    metavar="PATH",
    type=click.Path(path_type=Path),
    help="Write output to PATH instead of stdout.",
)
def point_command(
    lon: float,
    lat: float,
    year: int | None,
    years_spec: str | None,
    no_cache: bool,
    cache_dir: Path | None,
    fmt: str | None,
    out: Path | None,
) -> None:
    """Fetch the population of the 100 m grid cell under a lon/lat point."""
    try:
        year_list = parse_years(year, years_spec)
        output_format = _resolve_format(fmt, out)
        cache = _build_cache(no_cache, cache_dir)
        with _build_client(cache) as client:
            envelope: PointEnvelope = fetch_point(client, lon, lat, year_list)
        _emit(envelope, output_format, out)
    except (InputError, GeometryError) as exc:
        _fail("invalid_request", str(exc), code=2)
    except WorldPopAPIError as exc:
        _report_api_error(exc)


if __name__ == "__main__":
    cli()
