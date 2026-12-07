# AirGradient Source Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an `AIRGRADIENT` portal source to Aeolus: public-monitor discovery and current readings without a token, hourly history for the token's own place.

**Architecture:** One adapter module `src/aeolus/sources/airgradient.py` with a plain-`requests` client in the AirQo style, a metadata fetcher (world list ∪ own place), a history fetcher over `/raw` in 2-day chunks, a normaliser that melts and hour-bins, and a `fetch_latest` for `get_current`. QA vocabulary YAML and a route entry wire it into `finalise_data_frame`.

**Tech Stack:** Python 3.11, pandas, requests, tenacity (`retry_on_network_error`), pytest + `responses`.

**Spec:** `docs/superpowers/specs/2026-12-07-airgradient-source-design.md`

## Global Constraints

- Registry key `"AIRGRADIENT"`; env var `AIRGRADIENT_TOKEN`; base URL `https://api.airgradient.com/public/api/v1`.
- Auth is `?token=` query param. The token must never appear in any log line, warning or exception text.
- Time params are ISO 8601 basic UTC: `%Y%m%dT%H%M%SZ` (use `aeolus._dates.to_utc` first).
- `/raw` max window 2 days; chunk by `timedelta(days=2)`. A 404 means "no data" for that chunk.
- `date_time` is UTC-aware and marks interval START (hourly bins `floor("h")`).
- Adapters emit `types.ADAPTER_DATA_COLUMNS` plus `qa_code`; never a bare `pd.DataFrame()` — use `empty_data_frame(qa=True)` / `empty_metadata_frame()`.
- Units strings from the canonical set: `ug/m3`, `ppb`, `ppm`, `C`, `%`.
- Gas mapping only for `VERIFIED_GAS_MODELS = frozenset({"O-M-1PPSTON-CE"})`.
- NO2 in `ppb` from `/raw` `measure6` and `/current` `no2`; `measure14` not emitted; O3 not emitted.
- Run tests with `source .venv/bin/activate && pytest …` from the repo root.

## Review Focus

1. **History for a monitor outside the token's place** (401/403/422 from `/raw`) → one `AeolusDataWarning` naming "your token's place", site skipped, other sites still returned. Test in Task 4.
2. **Download with no token** → empty conformant frame plus a message naming `AIRGRADIENT_TOKEN`, not an exception from inside a fetch loop. Test in Task 4 (and the shared `test_error_handling.py` row added in Task 6).
3. **A window with a 404 in the middle** (monitor offline for a day) → other chunks kept, no warning per empty chunk. Test in Task 4.
4. **A record where every channel is null / `pm02_corrected` absent** → PM2.5 from `pm02` with `qa_code="uncorrected"`; all-null record yields no rows, not NaN rows. Test in Task 3.
5. **`get_current` for a mix of public and owned-private sites without a token** → public ones returned, private ones warned about, no exception. Test in Task 5.

---

### Task 1: QA vocabulary, route and API client

**Files:**
- Create: `src/aeolus/data/qa_vocabularies/AIRGRADIENT.yaml`
- Modify: `src/aeolus/network_registry.py:88-91` (add `"AIRGRADIENT"` to the self-routed tuple)
- Create: `src/aeolus/sources/airgradient.py` (client section only)
- Modify: `tests/test_network_registry.py:8-11` (add `"AIRGRADIENT"` to `CODES`; rename `test_the_fifteen_networks_load` → `test_the_sixteen_networks_load`)
- Test: `tests/test_airgradient.py`

**Interfaces:**
- Produces: `AIRGRADIENT_API_BASE: str`; `_get_api_token() -> str | None` (None when unset — public calls don't need it); `_require_token() -> str` (raises `ValueError` whose text contains `AIRGRADIENT_TOKEN`, the word "token", and `https://app.airgradient.com/settings/place`); `_call_airgradient_api(path: str, params: dict | None = None, auth: bool = False) -> list | dict` (decorated `@retry_on_network_error`; adds `token` only when `auth`); `_safe_error(e: Exception) -> str` (same contract as `airqo._safe_error`); `_basic_iso(t: datetime) -> str`.

- [ ] **Step 1: Write the YAML** — `code: AIRGRADIENT`, `name: AirGradient`, `country: "*"`, `regulatory: false`, `operators: [AirGradient (monitor owners)]`, `instrument_class: LCS`, `qa_model: point_in_time_validation`, `default_ratification_stage: not_applicable`, vocabulary `corrected`, `uncorrected`, `manufacturer_conversion` each `qa_tier: lcs_factory_only`, `ratification_stage: not_applicable`, `source_url: https://api.airgradient.com/public/docs/api/v1/`; `data_licence: AirGradient API terms (see homepage)`, `homepage_url: https://www.airgradient.com`. Other keys as in `PURPLEAIR.yaml`.

- [ ] **Step 2: Write failing tests** in `tests/test_airgradient.py`, class `TestCallAirGradientApi`, AirQo style (`@responses.activate`, `monkeypatch.setenv("AIRGRADIENT_TOKEN", "test_token_123")`):
  - `test_public_call_sends_no_token` — `auth=False` → request URL has no `token=`.
  - `test_auth_call_adds_token` — `auth=True` → `token=test_token_123` in query.
  - `test_require_token_message` — env unset → `ValueError` matching `AIRGRADIENT_TOKEN`.
  - `test_basic_iso` — `datetime(2026,12,7,14,0,tzinfo=UTC)` → `"20261207T140000Z"`; naive input treated as UTC.
  - `test_safe_error_hides_token` — an `HTTPError` whose message contains `?token=SECRET` → result lacks `SECRET`, contains `HTTP 500`.
  - `test_500_retried_then_raises` — three 500s → `requests.HTTPError` raised.
  Also update `tests/test_network_registry.py` `CODES`.

- [ ] **Step 3: Run** `pytest tests/test_airgradient.py tests/test_network_registry.py -v` → new tests FAIL (import error); registry test FAILs on missing code until YAML+route exist.

- [ ] **Step 4: Implement** the client section of `airgradient.py` (GPL header as in other sources; module docstring with API link and the hybrid scope). Add the route entry.

- [ ] **Step 5: Run** the same command → PASS.

- [ ] **Step 6: Commit** `feat(airgradient): QA vocabulary, route and API client`.

### Task 2: Metadata (world list ∪ own place) and country filter

**Files:**
- Create: `src/aeolus/data/tz_country.json` (IANA timezone → ISO 3166 alpha-2, generated once from `/usr/share/zoneinfo/zone.tab`; add `scripts/build_tz_country.py` that regenerates it)
- Modify: `src/aeolus/sources/airgradient.py`
- Test: `tests/test_airgradient.py`

**Interfaces:**
- Consumes: Task 1 client.
- Produces: `fetch_airgradient_metadata(bbox: tuple[float, float, float, float] | None = None, country: str | None = None, include_private: bool = True, location_ids: list[str] | None = None) -> pd.DataFrame`. Columns: `site_code` (str of `locationId`), `site_name` (`publicLocationName` else `locationName`), `latitude`, `longitude`, `source_network="AIRGRADIENT"`, `measurands` (list), extras `model`, `firmware`, `timezone`, `country_code`, `place_id`, `owned` (bool), `offline` (bool), `last_seen` (UTC datetime). `_timezone_country(tz: str | None) -> str | None`.

Behaviour: world list via `/world/locations/measures/current` (no auth). If a token is set and `include_private`, also `/locations/measures/current` (auth); union on `locationId`, place rows win, `owned=True`. Place call failing → warn with `_safe_error`, keep world rows. No token → one `AeolusDataWarning`: "AIRGRADIENT_TOKEN not set: listing public AirGradient monitors only; download() history needs a token (https://app.airgradient.com/settings/place)". `bbox` and `country` filtered client-side. `measurands`: `PM1/PM2.5/PM10` where those fields non-null, plus `CO2`, `Temperature`, `Humidity` likewise, plus `NO2` when `model in VERIFIED_GAS_MODELS`.

- [ ] **Step 1: Fixtures** — `mock_world_response` (3 records: one London `O-1PST` with `timezone="Europe/London"`, one Chiang Mai `I-9PSL-DE` copied from the real record in the spec's investigation, one London `O-M-1PPSTON-CE` with `locationId=216915`); `mock_place_current_response` (216915 plus a private `216916` absent from the world list, with `no2`, `no2WorkingElectrode` fields).

- [ ] **Step 2: Write failing tests**, class `TestFetchAirGradientMetadata`:
  - `test_world_only_without_token` — 3 rows, all `owned` False, warning text contains `AIRGRADIENT_TOKEN`.
  - `test_union_with_place_when_token_set` — 4 rows; `216915` and `216916` `owned` True; `216915` appears once.
  - `test_place_failure_keeps_world_rows` — place endpoint 500 → 3 rows, warning, `test_token_123` not in any warning.
  - `test_bbox_filter` — `bbox=(-0.5, 51.3, 0.3, 51.7)` keeps only London rows.
  - `test_country_filter` — `country="GB"` keeps London rows; `country="th"` (case-insensitive) keeps Chiang Mai.
  - `test_measurands_include_no2_only_for_verified_model`.
  - `test_timezone_country` — `"Europe/London"` → `"GB"`, `None` → `None`, `"Mars/Base"` → `None`.

- [ ] **Step 3: Run** `pytest tests/test_airgradient.py -k Metadata -v` → FAIL.

- [ ] **Step 4: Implement** `scripts/build_tz_country.py`, generate `tz_country.json` (load it with `importlib.resources` as `network_registry` loads YAML), then the metadata fetcher using `compose`/`add_column` for the normaliser, as `purpleair._create_metadata_normaliser`.

- [ ] **Step 5: Run** → PASS. Also `python -c "import json,importlib.resources as r; d=json.loads(r.files('aeolus.data').joinpath('tz_country.json').read_text()); print(len(d), d['Europe/London'])"` → `~400 GB`. Confirm `tz_country.json` is included by `tests/test_packaging.py` (extend its data-file check if it lists YAMLs explicitly).

- [ ] **Step 6: Commit** `feat(airgradient): site metadata from world list and own place`.

### Task 3: Normaliser (wide records → long, hourly)

**Files:**
- Modify: `src/aeolus/sources/airgradient.py`
- Test: `tests/test_airgradient.py`

**Interfaces:**
- Produces: `OPEN_AIR_MAX_FIELD_MAP: dict[str, str]` (verbatim from spec: `measure0→o3WorkingElectrode`, `measure1→o3AuxiliaryElectrode`, `measure2→no2WorkingElectrode`, `measure3→no2AuxiliaryElectrode`, `measure4→afeTemp_mV`, `measure6→no2`, `measure14→no2_ugm3`); `VERIFIED_GAS_MODELS`; `_flatten_raw_records(records: list[dict], site_code: str, model: str | None) -> pd.DataFrame` (wide: `site_code`, `timestamp` UTC, every top-level numeric field, `pm02_ch1`/`pm02_ch2` from `channel1`/`channel2`, `measureN` renamed only for verified models); `create_airgradient_normaliser(resolution: str = "hourly") -> Callable[[pd.DataFrame], pd.DataFrame]` (`resolution in {"hourly", "raw"}`, else `ValueError`).

Melt mapping (exact):

| wide column | measurand | units | qa_code |
|---|---|---|---|
| `pm02_corrected`, else `pm02` | PM2.5 | ug/m3 | `corrected` / `uncorrected` |
| `pm01` | PM1 | ug/m3 | `uncorrected` |
| `pm10` | PM10 | ug/m3 | `uncorrected` |
| `no2` (only present for verified models) | NO2 | ppb | `manufacturer_conversion` |
| `rco2` | CO2 | ppm | None |
| `atmp` | Temperature | C | None |
| `rhum` | Humidity | % | None |

Hourly: group by `site_code, measurand, units, qa_code (dropna=False), floor("h")`, mean of non-null values. Then `source_network`, legacy `ratification` via `legacy_mirror("AIRGRADIENT", qa_code)`, lazy `created_at`, `select_columns(..., require_all=True)` as PurpleAir.

- [ ] **Step 1: Fixture** `mock_raw_records` — 4 Open Air Max `/raw` records copied in shape from a real one (fields from `collect.py` `KEEP`, `measure0..14`, nested `channel1`/`channel2`), timestamps `14:01`, `14:04`, `14:58` and `15:02` UTC on 2026-12-07; the third record has `pm02_corrected` missing and every PM field null in the fourth.

- [ ] **Step 2: Write failing tests**, class `TestAirGradientNormaliser`:
  - `test_flatten_maps_gas_fields_for_verified_model` — `no2`, `o3WorkingElectrode`, `pm02_ch1` columns exist.
  - `test_flatten_leaves_measureN_for_unverified_model` — model `O-M-OTHER` → `measure6` kept, no `no2`.
  - `test_hourly_bins_are_interval_start` — PM2.5 rows at `14:00` and `15:00` only, UTC-aware.
  - `test_hourly_mean_value` — PM2.5 at 14:00 equals the mean of the three records' values (exact numbers from the fixture).
  - `test_pm25_falls_back_to_uncorrected` — with `resolution="raw"`, the 14:58 PM2.5 row has `qa_code == "uncorrected"`, the 14:01 row `"corrected"`.
  - `test_all_null_record_yields_no_pm_rows` — `resolution="raw"`: no PM rows at 15:02.
  - `test_units_and_no_o3` — `set(units) <= {"ug/m3","ppb","ppm","C","%"}`; no `O3` measurand; NO2 units `ppb`.
  - `test_empty_input_returns_conformant_empty` — returns `empty_data_frame(qa=True)` columns.
  - `test_finalised_qa_tier` — `finalise_data_frame(out, "AIRGRADIENT")` → PM2.5 `qa_tier == "lcs_factory_only"`, Temperature `qa_tier == "unknown"`.

- [ ] **Step 3: Run** `pytest tests/test_airgradient.py -k Normaliser -v` → FAIL.
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run** → PASS; also `pytest tests/test_source_consistency.py -v` → PASS.
- [ ] **Step 6: Commit** `feat(airgradient): normaliser with hourly interval-start bins`.

### Task 4: History fetcher

**Files:**
- Modify: `src/aeolus/sources/airgradient.py`
- Test: `tests/test_airgradient.py`

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces: `fetch_airgradient_data(sites: list[str], start_date: datetime, end_date: datetime, raw: bool = False, resolution: str = "hourly") -> pd.DataFrame`. `RAW_MAX_WINDOW = timedelta(days=2)`.

Behaviour: no token → warn (message from `_require_token`) and return `empty_data_frame(qa=True)` (or `pd.DataFrame(columns=["site_code","timestamp"])` when `raw`). Look up models once via `fetch_airgradient_metadata(location_ids=sites)`; a site with an `O-M-*` model not in `VERIFIED_GAS_MODELS` → one `AeolusDataWarning` per model ("gas fields unverified for model X; available unmapped with raw=True"). Per site, chunk `[start, end)` into 2-day windows; 404 → empty chunk; 401/403/422 → one warning "AirGradient only serves history for monitors in your token's place (site N)" and skip the rest of that site; other `RequestException` → warning via `_safe_error`, skip site. Site with no records at all → `logger.warning`. `raw=True` → concatenated `_flatten_raw_records` output, sorted by `site_code, timestamp`, de-duplicated on them (chunk edges overlap by one record).

- [ ] **Step 1: Write failing tests**, class `TestFetchAirGradientData` (use `responses` with `match=[matchers.query_param_matcher(...)]` for chunk windows):
  - `test_five_day_range_makes_three_chunk_calls` — `/raw` called with `from/to` `20261201T000000Z/20261203T000000Z`, `…03…/…05…`, `…05…/…06…`.
  - `test_404_chunk_is_skipped_silently` — middle chunk 404 → rows from the other two, no warning.
  - `test_non_owned_site_warns_and_skips` — site `89` gets 422, site `216915` 200 → only `216915` rows; one warning containing `token's place` and `89`.
  - `test_missing_token_returns_empty_with_actionable_warning` — warning contains `AIRGRADIENT_TOKEN`; `list(df.columns)` equals `empty_data_frame(qa=True)` columns.
  - `test_raw_true_returns_wide_frame` — has `no2WorkingElectrode`, `pm02_ch2`, `timestamp`; no duplicate `(site_code, timestamp)`.
  - `test_unverified_gas_model_warns_once` — two sites of model `O-M-OTHER` → exactly one warning.
  - `test_token_not_in_any_warning` — 500 on every chunk with token `canary-XYZ` → no warning contains `canary-XYZ`.

- [ ] **Step 2: Run** `pytest tests/test_airgradient.py -k FetchAirGradientData -v` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(airgradient): history from /raw in 2-day chunks`.

### Task 5: Current readings, registration, public-API wiring

**Files:**
- Modify: `src/aeolus/sources/airgradient.py` (latest fetcher + `register_source`)
- Modify: `src/aeolus/sources/__init__.py` (import `airgradient` unconditionally; add to `__all__`)
- Test: `tests/test_airgradient.py`

**Interfaces:**
- Consumes: Tasks 1–4.
- Produces: `fetch_airgradient_latest(sites: list[str]) -> pd.DataFrame` (adapter frame, `date_time` = reading timestamp, not floored). Registration:

```python
register_source("AIRGRADIENT", {
    "type": "portal", "name": "AirGradient",
    "fetch_metadata": fetch_airgradient_metadata, "fetch_data": fetch_airgradient_data,
    "normalise": create_airgradient_normaliser(), "fetch_latest": fetch_airgradient_latest,
    "requires_api_key": True, "bbox_aware": True,
    "default_measurands": ["PM1", "PM2.5", "PM10"],
    "status": "experimental",
    "status_note": "History needs AIRGRADIENT_TOKEN and covers your own place only; gas fields verified for O-M-1PPSTON-CE only.",
})
```

Latest behaviour: one world-list call; sites found there are melted with `resolution="raw"`. With a token, sites not in the world list, plus owned verified-gas-model sites (so NO2 is included), come from one `/locations/measures/current` call; place rows replace world rows for the same site. Sites found nowhere → one warning listing them (mention `AIRGRADIENT_TOKEN` when unset).

- [ ] **Step 1: Write failing tests**, classes `TestFetchAirGradientLatest` and `TestRegistration`:
  - `test_public_sites_without_token` — two world sites → PM2.5 rows for both, `date_time` equals the record timestamp exactly.
  - `test_owned_gas_site_includes_no2_from_place` — token set, `216915` → NO2 row, units `ppb`, value from fixture `no2`.
  - `test_private_site_without_token_warns` — `["89", "216916"]`, no token → rows for 89, warning mentions `216916` and `AIRGRADIENT_TOKEN`.
  - `test_get_current_routes_to_fetch_latest` — `aeolus.get_current("AIRGRADIENT", sites=["89"])` → public 13-column frame with `network == "AIRGRADIENT"`.
  - `test_registered_spec` — `get_source("AIRGRADIENT")` keys and `type == "portal"`.
  - `test_find_sites_requires_filter` — `aeolus.find_sites("AIRGRADIENT")` raises/warns the portal guard message.
  - `test_find_sites_near` — `aeolus.find_sites("AIRGRADIENT", near=(51.47, -0.07), radius_km=20)` → London fixture rows with `distance_km`.
  - `test_download_round_trip` — `aeolus.download("AIRGRADIENT", ["216915"], start, end)` (mocked) → 13-column frame, `backend == "AIRGRADIENT"`. Disable the cache in this test the way `tests/test_purpleair.py` / `tests/test_cache.py` do.

- [ ] **Step 2: Run** `pytest tests/test_airgradient.py -k "Latest or Registration" -v` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the whole suite: `pytest -m "not integration and not live and not conformance" -q` → all PASS (watch `test_source_pattern.py`, `test_api.py`, `test_packaging.py`, `test_find_sites.py` for source-count assumptions; update counts there, not behaviour).
- [ ] **Step 5: Commit** `feat(airgradient): current readings and registration`.

### Task 6: Shared tests, live test, docs

**Files:**
- Modify: `tests/test_error_handling.py:38-42` (add `("AIRGRADIENT", "AIRGRADIENT_TOKEN")` to `API_KEY_SOURCES`)
- Modify: `tests/test_conformance.py` (AIRGRADIENT block beside PURPLEAIR, ~l.379: metadata conformance on `bbox=(-0.15, 51.49, -0.05, 51.53)` without token; data conformance skipped unless `AIRGRADIENT_TOKEN` set, on the first `owned` site)
- Create: `tests/test_airgradient.py::TestLive` with `@pytest.mark.live`: `test_world_endpoint_shape` (non-empty, has `locationId`, `latitude`, `timestamp`); `test_raw_measure6_matches_current_no2` (skip without token; site `216915`; the `/current` `no2` equals the `/raw` `measure6` of the record with the same timestamp, else skip with "no matching timestamp")
- Create: `docs/sources/airgradient.md` (modelled on `docs/sources/purpleair.md`: what's public vs token-only, the examples `find_sites`/`get_current`/`download`/`fetch_airgradient_data(raw=True)`, measurand table, O3 and model caveats)
- Modify: `mkdocs.yml` (nav entry after PurpleAir), `docs/guide/sources.md`, `docs/getting-started/configuration.md`, `README.md`, `CLAUDE.md` (portal table row `AIRGRADIENT | Public: no; history: AIRGRADIENT_TOKEN | Global AirGradient monitors (~3,000 public)`, env-var list, test-file list), `.env.example`, `CHANGELOG.md` (0.5.0 entry)

- [ ] **Step 1: Add the shared-test rows**; run `pytest tests/test_error_handling.py -k AIRGRADIENT -v` → PASS (if `test_missing_api_key_message_is_actionable` fails, the Task 2 no-token warning wording is wrong — fix there).
- [ ] **Step 2: Add live/conformance tests**; run `pytest tests/test_airgradient.py -m live -v` → world test PASS; token test SKIP or PASS.
- [ ] **Step 3: Write docs**; run `mkdocs build --strict` → no warnings; `pytest tests/test_docs_vocabulary.py -v` → PASS.
- [ ] **Step 4: Full suite** `pytest -m "not integration and not live and not conformance" -q` → PASS.
- [ ] **Step 5: Commit** `docs(airgradient): source page, config and changelog; shared and live tests`.
