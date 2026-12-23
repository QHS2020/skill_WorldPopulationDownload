# AGENTS.md - worldpop-download

Guidance for AI agents working on this repository (the `wpop` CLI and its
`world-population-download` skill). Read this before editing code.

## What this repo is

- Python package `worldpop_download` with console script `wpop`; skill folder
  `world-population-download/SKILL.md` (frontmatter name must stay
  `world-population-download`).
- Data source: WorldPop API v3 (`https://api.worldpop.org/v3`), `POST /population`
  and `GET /point`, possibly `/batch`; 100 m Global2 R2025A grid, 2015-2030.
- Network endpoints: WorldPop API; Nominatim (default) with Photon fallback for
  city geocoding.

## Commands

```bash
uv run wpop --help
uv run pytest                      # 92 tests, respx-mocked, no network
uv run ruff check src tests
uv run ruff format --check src tests
```

The project-local `.venv` may be created via `uv sync`; do not commit it.

## Layout and responsibilities

- `src/worldpop_download/client.py` - HTTP client: `WorldPopClient.population`,
  `.point`; error mapping (`WorldPopAPIError` with `code`, `status_code`,
  `hint()`); short 429 retry (`Retry-After <= 30 s`, max 2 retries); cache
  lookup/store keyed by sha256 of base URL + canonical body/params.
- `service.py` - orchestration: `parse_years` (2015-2030, max 16, dedupe, sorted),
  `fetch_bbox` (antimeridian split via `split_antimeridian`, recursive
  `tile_bbox` with 0.9 safety, sequential requests, summed years + recomputed
  density), `fetch_geometry` (area-limit check), `fetch_city` (geocode ->
  candidate select -> geometry: polygon / bbox / circle / radius override ->
  fetch), `fetch_point`, envelope construction (`FetchEnvelope`, `PointEnvelope`
  in `models.py`, citation in `models.py`).
- `geometry.py` - `validate_bbox` (W S E N, antimeridian `west > east` allowed),
  `ensure_worldpop_lat` (-60..84), `bbox_to_geojson`, spherical `bbox_area_km2`,
  `tile_bbox`, `geojson_area_km2`, `simplify_geojson` (shapely, <= 50,000
  vertices), `circle_polygon`.
- `geocode.py` - `NominatimGeocoder` (polygon_geojson, addressdetails, 1 req/s
  throttle) and `PhotonGeocoder` (fallback, points only); `select_candidate`:
  unique exact-name match or single candidate; otherwise `AmbiguousCityError`
  (exit 2 with `candidates`). `--pick N` overrides.
- `cache.py` - `JsonCache` (atomic JSON files, sha256 keys, optional TTL for
  geocodes).
- `cli.py` - click group `wpop`; commands `fetch`, `geocode`, `point`; JSON
  errors on stderr; exit codes: 0 ok, 2 usage/ambiguous/not-found/area-too-large,
  1 API/network.

## Invariants / pitfalls

- Never present WorldPop numbers as census counts; keep `citation` and
  `data_source` in every output envelope. The citation string lives in
  `models.POPULATION_CITATION`.
- Keep the anonymous limit defaults: `DEFAULT_MAX_AREA_KM2 = 100_000`; bbox
  tiling must stay sequential (anonymous API allows 3 concurrent only; we use 1).
- Geometry coordinates are `(lon, lat)` everywhere; bbox argument order is
  `west south east north`. Do not reorder.
- Response shapes differ between single-year (`data_year`, `total_population`)
  and year-range (`years[]`) calls; `PopulationResponse.to_years()` normalizes
  both - preserve that if you touch `models.py`.
- `--format geojson` is valid for fetch results only; point rejects geojson.
- Do not require network in tests: mock httpx with `respx`. Live smoke tests must
  stay manual.
- No absolute local paths or personal emails in code/docs; author contact is the
  GitHub noreply address in `pyproject.toml`.
- If you change CLI flags or output fields, update
  `world-population-download/SKILL.md`, this repo's README and the tests together.
- Do not commit `*.csv`/`*.json` outputs, caches, `.venv`, or `*.log`.

## Common changes

- New output format: add writer in `output.py`, wire `--format` in `cli.py`, test
  in `tests/test_output`-style cases + CLI tests.
- New geocoder: implement `.name`, `.search(query, country_code, limit)` and plug
  into `geocode_city`; keep ambiguity behaviour explicit.
- Changing default year or citation: update `models.py`, README, SKILL.md.
