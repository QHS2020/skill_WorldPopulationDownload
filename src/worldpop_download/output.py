"""Serialize envelopes to JSON, CSV, and GeoJSON."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from .models import FetchEnvelope, PointEnvelope

Envelope = FetchEnvelope | PointEnvelope

FETCH_CSV_FIELDS = [
    "kind",
    "year",
    "total_population",
    "population_density",
    "area_km2",
    "data_source",
    "place",
    "geometry_source",
    "tiles",
    "citation",
    "retrieved_at",
]
POINT_CSV_FIELDS = [
    "kind",
    "year",
    "population",
    "cell_area_km2",
    "lon",
    "lat",
    "iso3",
    "country",
    "unit",
    "citation",
    "retrieved_at",
]


def _to_json_text(payload: Any) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def render_json(envelope: Envelope) -> str:
    return _to_json_text(envelope.model_dump(mode="json"))


def render_csv(envelope: Envelope) -> str:
    buffer = io.StringIO(newline="")
    if isinstance(envelope, PointEnvelope):
        writer = csv.DictWriter(buffer, fieldnames=POINT_CSV_FIELDS)
        writer.writeheader()
        for year in envelope.years:
            writer.writerow(
                {
                    "kind": envelope.kind,
                    "year": year.data_year,
                    "population": year.population,
                    "cell_area_km2": envelope.cell_area_km2,
                    "lon": envelope.lon,
                    "lat": envelope.lat,
                    "iso3": envelope.iso3,
                    "country": envelope.country,
                    "unit": envelope.unit,
                    "citation": envelope.citation,
                    "retrieved_at": envelope.retrieved_at,
                }
            )
        return buffer.getvalue()

    writer = csv.DictWriter(buffer, fieldnames=FETCH_CSV_FIELDS)
    writer.writeheader()
    place = envelope.resolved.display_name if envelope.resolved else ""
    geometry_source = envelope.resolved.geometry_source if envelope.resolved else "bbox"
    for year in envelope.years:
        writer.writerow(
            {
                "kind": envelope.kind,
                "year": year.data_year,
                "total_population": year.total_population,
                "population_density": year.population_density,
                "area_km2": envelope.area_km2,
                "data_source": envelope.data_source,
                "place": place,
                "geometry_source": geometry_source,
                "tiles": envelope.tiles,
                "citation": envelope.citation,
                "retrieved_at": envelope.retrieved_at,
            }
        )
    return buffer.getvalue()


def render_geojson(envelope: Envelope) -> str:
    if isinstance(envelope, PointEnvelope):
        raise ValueError("geojson output is only available for fetch results (not point)")
    properties = envelope.model_dump(mode="json")
    geometry = properties.pop("geometry")
    feature_collection = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": geometry,
                "properties": properties,
            }
        ],
    }
    return _to_json_text(feature_collection)


def render(envelope: Envelope, fmt: str = "json") -> str:
    if fmt == "json":
        return render_json(envelope)
    if fmt == "csv":
        return render_csv(envelope)
    if fmt == "geojson":
        return render_geojson(envelope)
    raise ValueError(f"unknown output format: {fmt}")
