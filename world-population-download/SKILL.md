---
name: world-population-download
description: "Use when the user asks how many people live in a city, town, area, or longitude/latitude bounding box, or wants the population, population density, or WorldPop 100 m population estimate of a place for any year 2015-2030. Fetches WorldPop estimates via the `wpop` CLI."
license: MIT
metadata:
  version: "0.1"
  author: "QHS2020"
---

# World Population Download

Fetch WorldPop population estimates for a city, a lon/lat bounding box, or a single point.
The `wpop` CLI does the work: geocoding, area-limit tiling, caching, retries, and provenance.
Data: WorldPop Global2 (R2025A), 100 m grid, years 2015-2030, CC BY 4.0.

## How to run

This skill ships the `wpop` CLI as a Python project at the repository root (the parent of the
`world-population-download/` folder that holds this `SKILL.md`). From the repository root:

```bash
uv sync        # first run only: create the environment and install the CLI
uv run wpop --help
```

From another directory, point uv at the repository root:
`uv run --project <repository-root> wpop fetch ...`. If `wpop` is already installed (for example
with `uv tool install .` or `pip install .`), call it directly. Network access is needed to
`api.worldpop.org` and a geocoder. No API key is required (anonymous limits apply);
`WORLDPOP_API_KEY` raises them.

## Workflow

1. **Decode the request**
   - City or town name -> `--city NAME` (add `--country CC`, an ISO 3166-1 alpha-2 code, when the
     name may exist in several countries).
   - Explicit box -> `--bbox W S E N` (west south east north, decimal degrees; `west > east`
     crosses the antimeridian).
   - A single location -> `wpop point --lon LON --lat LAT` (one ~100 m grid cell, not a city).
   - Year: default 2025; use `--year 2020`, `--years 2015-2030`, or `--years 2015,2020,2025`
     (max 16 years per request).
2. **Resolve ambiguity before fetching.** For common names, `wpop fetch --city` exits 2 with
   `{"error":"ambiguous_city","candidates":[...]}`. Use `--country CC` when the user's intent
   clearly implies a country, or ask the user which candidate and pass `--pick N`.
   `wpop geocode "<name>" [--country CC]` lists candidates without fetching. Never silently pick.
3. **Fetch.** Default output is a JSON envelope on stdout. Use `--out PATH` (`.json`, `.csv`,
   `.geojson`) to write a file, `--format` to force a format.
4. **Read the envelope**
   - `years[].total_population` (people), `years[].population_density` (people/km²),
     `area_km2`, `data_source`, `citation`, `licence`, `tiles`, `notes`.
   - `resolved.geometry_source` says what area was actually counted:
     - `nominatim_polygon` - the geocoded administrative boundary (preferred)
     - `nominatim_bbox` - geocoder returned only a bounding box
     - `geocoder_circle` - geocoder returned a point only; a circle of `resolved.radius_m`
       (default 5000 m) around the centre was used
     - `circle` - user-requested `--radius-m`
     - `bbox` - explicit `--bbox` (`resolved` is null)
5. **Answer** with the population (rounded sensibly), the year, the area, the density, the
   citation, and what area was counted (boundary vs bbox vs circle). Surface `notes` when a
   circle approximation or tiling was used.

## Commands

Run these from the repository root (or prefix them with `uv run --project <repository-root>`):

```bash
# bounding box (west south east north)
uv run wpop fetch --bbox 3.35 6.44 3.42 6.48 --year 2025

# city via its geocoded boundary, disambiguated by country
uv run wpop fetch --city "Lagos" --country NG --year 2025

# city with an explicit 2 km radius instead of its boundary
uv run wpop fetch --city "Lagos" --country NG --radius-m 2000 --year 2025

# multiple years, written to CSV
uv run wpop fetch --city "Lagos" --country NG --years 2015-2030 --out lagos.csv

# candidates for an ambiguous name
uv run wpop geocode "Springfield" --country US

# one ~100 m grid cell at a point
uv run wpop point --lon 3.3941795 --lat 6.4550575 --year 2025

# force a geocoder: nominatim has boundaries; photon returns points (circle fallback)
uv run wpop fetch --city "Lagos" --geocoder photon --year 2025
```

Useful options: `--no-cache` (bypass the on-disk cache), `--cache-dir PATH` (default
`$XDG_CACHE_HOME/worldpop-download`), `--max-area-km2 N` (per-request area limit, default
100000). `--geocoder auto` (default) tries Nominatim and falls back to Photon when Nominatim is
unreachable.

Env overrides: `WORLDPOP_API_KEY`, `WORLDPOP_BASE_URL`, `WORLDPOP_TIMEOUT`,
`NOMINATIM_USER_AGENT`, `NOMINATIM_BASE_URL`, `PHOTON_BASE_URL`, `XDG_CACHE_HOME`.
Set `NOMINATIM_USER_AGENT` with your contact info if you use Nominatim regularly.

## Constraints and gotchas

- **Modelled estimates, not census counts.** Say "WorldPop estimates" and report `data_source`
  (e.g. "WorldPop Global2 R2025A, 100 m"). Never present the figure as an official census count.
- **Coverage:** 2015-2030, latitude 60°S to 84°N. Outside that the API has no data.
- **Resolution:** 3 arc-seconds (~100 m at the equator). `wpop point` is one grid cell's people,
  not a city total.
- **Attribution:** CC BY 4.0. Always include the `citation` field in an answer or export
  (DOI 10.5258/SOTON/WP00839).
- **Area limits:** anonymous requests are limited to 100,000 km². Larger `--bbox` values are
  split into sequential tiles automatically and summed (`tiles`, `tiled`, `notes`). City
  polygons above the limit are rejected: use `--bbox` or `--radius-m`. `--max-area-km2` may be
  raised with an API key.
- **Rate limits:** anonymous ~1000 requests/day and 60/min; requests are sequential. 429s are
  retried only when `Retry-After` is short (<= 30 s). Follow the `hint` field in error payloads.
- **Errors:** JSON on stderr, e.g. `{"error","message",...}`. Exit 0 = success; 2 = usage,
  ambiguous city, not found, or area too large; 1 = API or network failure.
- **Privacy:** never use the user's current location unless they explicitly provide it.
- A `geocoder_circle` result is a 5 km circle around the city centre, not the municipal
  boundary; say so. For boundary totals, prefer Nominatim and report `resolved.display_name`.

## Author and licence

- Author: QHS2020 (https://github.com/QHS2020)
- Repository: https://github.com/QHS2020/skill_WorldPopulationDownload
- Code licence: MIT (see `LICENSE`); WorldPop data: CC BY 4.0, cite DOI 10.5258/SOTON/WP00839
