# worldpop-download

An agent skill + Python CLI (`wpop`) that fetches **WorldPop** population
estimates for a city, a lon/lat bounding box, or a single point, using the
public WorldPop API v3 (Global2 R2025A, 100 m grid, years 2015-2030). No API
key is required.

## What it does

- `wpop fetch --city NAME` - geocodes the city (Nominatim, with Photon fallback)
  and returns the population of its administrative boundary, bounding box, or a
  circle around the centre.
- `wpop fetch --bbox W S E N` - explicit lon/lat box; boxes larger than the
  anonymous 100,000 km2 request limit are split into sequential tiles and
  summed automatically.
- `wpop point --lon LON --lat LAT` - people in the single ~100 m grid cell under
  a point.
- Output: a JSON envelope (default), CSV, or GeoJSON, with population, density,
  area, source, licence citation, tiling/provenance info and notes.
- On-disk response cache, retry on short 429s, and structured JSON errors.

## Install and run

Requires Python >= 3.11 and [uv](https://docs.astral.sh/uv/). From the repository
root:

```bash
uv sync                 # first run only
uv run wpop --help
```

From another directory: `uv run --project <repository-root> wpop ...`.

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
```

### Options (main)

- `--city NAME` or `--bbox W S E N` (one required for `fetch`); `--country CC`;
  `--pick N` (1-based geocode candidate); `--radius-m M` (circle instead of boundary).
- `--geocoder auto|nominatim|photon` (default `auto`: Nominatim then Photon).
- `--year Y` (default 2025) or `--years SPEC` (`2015-2030` or `2015,2020,2025`, max 16).
- `--max-area-km2 N` (default 100000), `--no-cache`, `--cache-dir PATH`.
- `--format json|csv|geojson` (default inferred from `--out` suffix), `--out PATH`.
- `wpop point --lon LON --lat LAT [--year/--years] [--format json|csv]`.

## Outputs

The `fetch` envelope includes `years[].total_population`, `population_density`,
`area_km2`, `data_source`, `citation`, `licence`, `tiles`, `tiled`, `resolved`
and `notes`. `resolved.geometry_source` states what area was actually counted:
`nominatim_polygon`, `nominatim_bbox`, `geocoder_circle` (default 5 km circle
when the geocoder returns only a point), `circle` (`--radius-m`) or `bbox`
(`resolved` is null).

## Data and attribution

- **WorldPop Global2 R2025A, 100 m** - modelled population estimates, not census
  counts. CC BY 4.0, DOI 10.5258/SOTON/WP00839. Always keep the `citation` field.
- Coverage 2015-2030, latitudes 60 deg S to 84 deg N; 3 arc-seconds (~100 m at the
  equator). Anonymous rate limits ~1000 requests/day and 60/min.
- Geocoding uses Nominatim or Photon over OpenStreetMap data -
  (c) OpenStreetMap contributors, ODbL 1.0.

Environment overrides: `WORLDPOP_API_KEY`, `WORLDPOP_BASE_URL`,
`WORLDPOP_TIMEOUT`, `NOMINATIM_USER_AGENT`, `NOMINATIM_BASE_URL`,
`PHOTON_BASE_URL`, `XDG_CACHE_HOME`.

## Repository layout

```
src/worldpop_download/      # cli, client (WorldPop v3), service (tiling/envelopes),
                            # geocode (Nominatim+Photon), geometry, cache, models, output
tests/                      # offline pytest suite (respx-mocked HTTP)
world-population-download/SKILL.md   # agent-facing skill definition
```

## Tests

```bash
uv run pytest       # 92 tests, mocked HTTP (no live network needed)
```

## Author, maintainer and licence

- Author / maintainer: QHS2020 (https://github.com/QHS2020) -
  18337736+QHS2020@users.noreply.github.com
- Repository: https://github.com/QHS2020/skill_WorldPopulationDownload
- Copyright (c) 2026 QHS2020. Code licence: MIT (see `LICENSE`).
