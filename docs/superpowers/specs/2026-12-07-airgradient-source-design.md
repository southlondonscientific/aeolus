# AirGradient source — design

Date: 2026-12-07 · Branch: `feat/airgradient` · Status: draft for approval

## Intent

Add AirGradient as a general-purpose Aeolus source, in the spirit of PurpleAir: anyone can discover
AirGradient monitors and read them through the standard Aeolus calls and schema. The immediate trigger is
SLS's two Open Air Max units (NO2 + O3, location ids 216915/216916), whose ad-hoc collector lives in
`~/code/sls/airgradient/collect.py`; this source should make that collector unnecessary for anything except
the colocation plot.

## What the API allows (verified 2026-12-07 against `swagger.json` and live calls)

| Endpoint | Auth | Gives |
|---|---|---|
| `/world/locations/measures/current` | none | ~3,000 public monitors worldwide (~110 in GB): id, names, lat/lon, model, firmware, timezone, `placeId`, current PM1/PM2.5/PM10, PM0.3 count, CO2, temp, RH, TVOC, TVOC/NOx index. No gases, no history. ~1.6 MB. |
| `/world/locations/{id}/measures/current` | none | same, one monitor |
| `/locations/measures/current`, `/locations/{id}/measures/current` | token | current readings for locations in the token's place, incl. named gas fields |
| `/locations/{id}/measures/raw?from&to` | token | ~3-min records, ≤ 2-day window; gases as generic `measureN`; PM channels nested as `channel1`/`channel2` |
| `/locations/{id}/measures/past?from&to` | token | 5- or 60-min buckets, ≤ 10-day window; **drops gas fields** |
| `/place` | token | the token's place |

A token is place-scoped. History without a token returns HTTP 422. Whether a token can read history for a
public monitor outside its place is unverified; nothing in the docs suggests it can. Time params are ISO 8601
basic UTC (`20261207T140000Z`); auth is `?token=`; `/raw` returns 404 "no data available" for empty windows.

## Approaches considered

1. **Hybrid (chosen).** Discovery and current readings for every public monitor without a token; history
   for the token's own place. Covers everything the API allows.
2. Own place only. Simpler, but ignores the public feed, the most PurpleAir-like part of the API.
3. Hybrid plus a poller that snapshots the public feed to build history. Rejected for Aeolus: a long-running
   collector isn't a download library's job; possible separate project later.

## Goals

- `aeolus.find_sites("AIRGRADIENT", near=…/bbox=…/country=…)` lists public monitors (no token), plus the
  token's own locations (public or private) when `AIRGRADIENT_TOKEN` is set.
- `aeolus.get_current("AIRGRADIENT", sites=[…])` returns the latest readings for any public monitor, and for
  own-place monitors when a token is set.
- `aeolus.download("AIRGRADIENT", sites=[…], start_date, end_date)` returns hourly history for own-place
  monitors in the 13-column schema.
- `fetch_airgradient_data(..., raw=True)` returns the wide ~3-minute `/raw` records with the Open Air Max gas
  channels renamed (the `collect.py` mapping), for calibration and colocation work. Like PurpleAir's
  `raw=`, this is on the module function only; `aeolus.download()` passes no extra arguments and always
  returns the hourly long frame (*call made in review: changing `download()` would touch every source and
  the cache key*).

## Non-goals

- History for monitors outside the token's place (API doesn't serve it).
- Polling/archiving the public feed.
- O3 as a measurand: no factory calibration until AirGradient ship one (expected Q1/Q2 2027). Raw O3
  WE/AE mV stay available via `raw=True`.
- Device control endpoints (CO2 calibration, LED mode). Read-only source.
- Applying our own NO2/O3 calibration. That belongs downstream (e.g. the colocation analysis).

## Anti-goals

- The token must never appear in logs, warnings or exception text (it travels in the query string; reuse
  AirQo's `_safe_error` pattern).
- No silent truncation: chunk history requests to the 2-day `/raw` limit; warn when a monitor returns nothing.
- Requesting history for a non-owned monitor must not look like "no data": warn, naming the reason.

## Design

**Module** `src/aeolus/sources/airgradient.py`, plain `requests` client in the AirQo style (no SDK, so it
imports unconditionally in `sources/__init__.py`). `AIRGRADIENT_API_BASE`, `_get_api_token()` reading
`AIRGRADIENT_TOKEN`, `@retry_on_network_error` `_call_airgradient_api(path, params, auth=bool)`, `_safe_error`.

**Registration** `"AIRGRADIENT"`: `type="portal"` (unbounded global list, so `find_sites` requires a filter or
spatial constraint, like PurpleAir); `requires_api_key=True` (history needs it, and this keeps 3,000 global
monitors out of the default free-source `find_sites()`); `fetch_metadata`, `fetch_data`, `normalise`,
`fetch_latest`; `bbox_aware=True`; `default_measurands=["PM1","PM2.5","PM10"]`; `status="experimental"` with
a note on the gas-field mapping being verified for one model only.

**QA vocabulary** `src/aeolus/data/qa_vocabularies/AIRGRADIENT.yaml`: country `*`, `instrument_class: LCS`,
`qa_model: point_in_time_validation`, default stage `not_applicable`. Codes:
`corrected` (PM2.5 from AirGradient's `pm02_corrected`) → `lcs_factory_only`;
`uncorrected` (plain sensor output) → `lcs_factory_only`;
`manufacturer_conversion` (NO2 from AirGradient's mV→ppb conversion) → `lcs_factory_only`.
All `lcs_factory_only` because none of these are locally colocated calibrations; the code records which
transform AirGradient applied.

**Metadata** (`fetch_airgradient_metadata(bbox=None, country=None, include_private=True, model=None)`):
fetch the world list (no auth); if a token is set, also `/place` + `/locations/measures/current` and union by
`locationId`, marking `owned=True` (own locations may be private and absent from the world list). Filter
`bbox` client-side (the API has no spatial filter). `country` filter: map from the `timezone` field's
region is unreliable, so derive country by point-in-bbox only when the caller asks — **builder's call**
whether to support `country=` at all (`find_sites` passes unknown keywords through harmlessly). Columns:
`site_code` (= `locationId` as str), `site_name` (`publicLocationName` or `locationName`), lat/lon,
`measurands` (from which fields are non-null, gases added for owned `O-M-*` models), extras `model`,
`firmware`, `timezone`, `place_id`, `owned`, `offline`, `last_seen`.

**Current readings** (`fetch_airgradient_latest(sites)`): one world-list call when every site is public
(cheaper than N single calls); for owned sites with a token, `/locations/measures/current`, whose gas fields are named (`no2`,
`no2WorkingElectrode`, …; swagger `GoMeasure` has no µg/m³ NO2 field).
Normalised with the same melt as history, `date_time` = the reading's timestamp (not hour-floored).

**History** (`fetch_airgradient_data(sites, start_date, end_date, raw=False, resolution="hourly")`):
per site, `/raw` in 2-day chunks (`/raw` rather than `/past` because `/past` drops gases). 404 → empty chunk.
401/403/422 for a site → `AeolusDataWarning` "AirGradient only serves history for monitors in your
token's place" and skip the site. Flatten `channel1`/`channel2` to `pm02_ch1`/`pm02_ch2`; rename `measureN`
via `OPEN_AIR_MAX_FIELD_MAP` only for models in `VERIFIED_GAS_MODELS = {"O-M-1PPSTON-CE"}` (exact match).
Any other `O-M-*` model gets no gas measurands and one `AeolusDataWarning` per model saying its gas fields
are unverified and available unmapped via `raw=True` (*call made in review: a prefix rule could emit
wrong NO2 silently*). The model comes from metadata (world list or place call), fetched once per download. `raw=True` returns this wide
frame. Otherwise the normaliser melts to long and, for `resolution="hourly"`, means each hour into an
interval-start bin (Aeolus convention). `resolution="raw"` keeps ~3-min rows. No capture threshold in the
adapter: `aeolus.time_average` owns that.

**Measurand mapping** (normalised path):

| Field | Measurand | Units | qa_code |
|---|---|---|---|
| `pm02_corrected` (fallback `pm02` if absent) | PM2.5 | ug/m3 | `corrected` / `uncorrected` |
| `pm01` | PM1 | ug/m3 | `uncorrected` |
| `pm10` | PM10 | ug/m3 | `uncorrected` |
| `measure6` on `/raw`, `no2` on `/current` (verified models) | NO2 | ppb | `manufacturer_conversion` |
| `rco2` | CO2 | ppm | null |
| `atmp` | Temperature | C | null |
| `rhum` | Humidity | % | null |

Not emitted: TVOC/NOx indices (unitless indices), `pm003Count`, `wifi`, battery/panel voltages, O3,
`measure14` (NO2 µg/m³; only on `/raw`, so using it would make history and current disagree), unidentified
`measure7..12`. NO2 stays in ppb, as the network reports it (the schema's rule; AirNow does the same).
(*Call made in review.* The `measure6` = `no2` ppb identity is from SLS's own field map; the integration
test should confirm `/raw` measure6 equals `/current` `no2` for the same timestamp.) All remain in `raw=True`.

## Testing (mirrors `tests/test_airqo.py` and `tests/test_purpleair.py`)

`tests/test_airgradient.py`, `responses`-mocked, fixtures modelled on real payloads (one world record, one
own-place Open Air Max `/raw` record with `measureN` and `channel1/2`). Classes: API client (token param,
missing-token message, 401/422/500, token never in warning text); metadata (world-only, world+place union,
bbox, `owned` flag); history (2-day chunking for an 5-day range, 404 empty chunk, non-owned site warns and
skips, gas mapping only for verified models and a warning for other `O-M-*`, `raw=True` shape); normaliser (hourly interval-start bins, PM2.5
corrected/uncorrected fallback, units); latest (world path vs place path); registration (spec keys,
`find_sites` portal guard). Existing `test_source_consistency.py` and `test_network_registry.py` must pass
unchanged. One `@pytest.mark.integration` test hitting the live world endpoint.

## Docs and housekeeping

`docs/sources/airgradient.md` (modelled on `purpleair.md`), entries in `docs/guide/sources.md`, `README.md`
and `CLAUDE.md` source tables, `.env.example` (`AIRGRADIENT_TOKEN`), `CHANGELOG.md` under 0.5.0.

## Left to the builder

Internal function boundaries; whether to support `country=`; fixture sizes; exact warning wording; whether
`get_current` batches owned sites via the place-wide call or per-location calls.
