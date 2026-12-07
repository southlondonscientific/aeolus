# Changelog

All notable changes to Aeolus will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **AirGradient source (`AIRGRADIENT`, experimental portal).** Find any of the ~3,000 public AirGradient monitors and read their current values with no token; download hourly history for your own place's monitors with `AIRGRADIENT_TOKEN` (AirGradient serve no history for anyone else's). History comes from the ~3-minute `/raw` records in 2-day chunks; `fetch_airgradient_data(..., raw=True)` returns them wide, with the Open Air Max electrode voltages. Emits PM1/PM2.5/PM10 (PM2.5 from AirGradient's `pm02_corrected` where present), CO2, temperature, humidity and, for the `O-M-1PPSTON-CE` Open Air Max only, NO2 in ppb. O3 is not emitted until AirGradient ship a calibration. All rows are `qa_tier = lcs_factory_only`. `country=` filters by each monitor's timezone, via a shipped `data/tz_country.json` (`aeolus.sources.airgradient.rebuild_tz_country()` regenerates it).

### Fixed

- **Sensor.Community history works again for past years.** The archive has moved earlier years into year folders and gzipped them (`/{YYYY}/{date}/{date}_{type}_sensor_{id}.csv.gz`); only the current year stays at the root. The fetcher only tried the root, and 404s were suppressed, so every fetch before the current year returned an empty frame without any warning. Both locations are now tried (likeliest first) and gzipped files are decompressed.
- **A fetch that finds no archive files at all now warns** (`AeolusDataWarning`, naming the look-up count and date range) instead of returning an empty frame silently. Individual missing sensor-days stay quiet, as before.
- **SPS30 sensors are now found.** Sensors of unknown type are probed as SDS011, SPS30, PMS5003, PMS7003, then BME280; SPS30 was missing, so those sensors were re-probed every day and never fetched.
- The User-Agent now carries the installed aeolus version (it said 0.3.0).

## [0.5.0a2] - 2026-10-05

### Fixed

- **A 4xx from SOS no longer trips the circuit-breaker.** The process-wide SOS breaker counted every error, so five 404s from retired timeseries IDs opened it for 60 s and every later SOS call in that window failed fast. In Argus, AQE's retired IDs opened it each cycle just before the SAQN poll, which then returned nothing (live SAQN empty since at least 2 Oct 2026). A 4xx now counts as the host answering, the same rule as the RData breaker; connection errors, timeouts, 5xx, 408 and 429 still count.
- **Static SOS station mapping rebuilt (2026-10-05).** The March file held timeseries IDs Defra has since retired (they 404). Of 187 dropped IDs, 184 404. Three Warrington series (2362 PM10, 2365 PM2.5, 4126 NO) still answer but Defra now serves them with no station location (`GB_SamplingFeature_missingFOI`), so location matching cannot map them; AURN WAR drops out and AQE WAR keeps NO2/NOx only (the site has reported no valid data since about 9 Sep 2026). AURN 199 → 189 sites, SAQN 23 → 22, WAQN 12 → 11, NI 7, AQE 15 → 13.
- **The mapping rebuild now warns about timeseries it skips for having no station location**, naming them, instead of dropping them silently.

## [0.5.0a1] - 2026-09-22 (alpha for internal consumers)

First alpha of the 0.5 contract for Hermes, RHEA, Clara and Argus to migrate against. Not for general use. Migration guide: `docs/guide/migrating-to-0.5.md`.

The correctness scrub planned as v0.4.6, held to ship as part of v0.5.0 (one re-baseline event). Work packages from `docs/dev/v046_fix_plan.md`. Many of these change emitted values; consumers (Hermes, RHEA, Clara, Argus) should re-baseline.

### Fixed (silent wrong numbers — please re-baseline)

- **SOS rows carried the unit `ug/m-3`** — the near-real-time UK sources (`AURN-SOS` etc., and therefore `get_current()`) built their unit from the upstream `ug.m-3` with a half-right string replace, and the shipped station mapping holds 1,345 such entries. Nothing downstream recognises `ug/m-3`: metrics warned "unknown unit" and treated CO `mg/m-3` as µg/m³. All unit strings now go through one canonicaliser (`aeolus.units.canonical_unit`), used by every adapter and by the metrics.
- **CO was labelled `ug/m3` by SOS and Sonitus** — both hard-coded the unit. SOS now uses the `uom` it already derives per timeseries and Sonitus labels per measurand, so CO is `mg/m3`. The number is unchanged; the label was wrong by ~1000×. EEA now canonicalises every unit notation (`µ`/`μ`→`u`, `.m-3`→`/m3`), not only `ug.m-3`.
- **Missing-data sentinels and NaNs reached the `value` column** — AirNow `-999` is dropped (and a non-numeric `Value` no longer aborts the site), SOS JSON nulls no longer crash the timeseries, regulatory/Sonitus/EEA drop NaN values, Sensor.Community skips `NaT` timestamps. Means and exceedance counts for AirNow and SOS change.
- **AQI of a missing reading was the worst band** — all five index `calculate()` functions now return an unknown result for NaN (EU CAQI, China and India reported the worst category; US EPA and UK DAQI crashed). `get_current()` returns the latest *valid* reading rather than a NaN row.
- **`aq_stats()` ignored the `units` column** — exceedance thresholds are defined in µg/m³ but were applied to the raw value, so NO2 in ppb (AirNow, some OpenAQ) never exceeded 200 and `annual_mean` was ppb labelled as µg/m³. Values in mg/m³, ppb and ppm are now converted first. ppb and ppm are converted; CO in mg/m³ stays in mg/m³, as LAQM reports it. `aq_stats()` output gains a **`units` column** saying which unit each row's statistics are in.
- **Mixed-unit groups were averaged across scales** — `time_average()`, `trend()`, `prepare_timeseries()` and the temporal plots pooled e.g. CO in mg/m³ with CO in µg/m³ and labelled the result with whichever unit came first. A pollutant reported in more than one unit is now converted to µg/m³ (with an `AeolusDataWarning`); single-unit data is left exactly as the network reported it.
- **Duplicate timestamps counted twice** — duplicate `(site_code, measurand, date_time)` rows (typically overlapping downloads concatenated together) inflated `data_capture` to 100 %, were averaged as independent observations, and corrupted rolling AQI windows in `aqi_summary()` / `aqi_timeseries()`. Each set now collapses to its mean, with a warning.
- **`time_average()` period bins were end-labelled with the wrong denominator** — for `ME`/`QE`/`YE` (and legacy `M`/`Q`/`Y`) each bin's expected count was taken from the *next* period, so a complete February reported 90 % capture and marginal months crossed the 75 % threshold the wrong way. Bins are now left-closed and **labelled at the period start** (`2023-02-01`, not `2023-02-28`), matching the documented convention; `W` bins are whole Mon–Sun weeks labelled on the Monday.
- **`aqi_summary()` coverage used 720/2160/8760 hours** regardless of the actual month, quarter or leap year, and counted sub-hourly readings as hours (15-minute data always read as 100 %). Coverage now uses the real period span and the data's own cadence.
- **A single month or weekday was drawn across every bar** — `plot_monthly(style="bar")` and `plot_weekly()` broadcast a one-row aggregate across the whole axis, so any download within one calendar month drew twelve identical bars.
- **EEA timestamps were an hour late, and not timezone-aware.** The EEA download service publishes hourly `Start`/`End` in fixed UTC+1 (its own page says so; confirmed against the German UBA API and Luchtmeetnet). Aeolus passed them through as if UTC. They are now converted, and `date_time` is tz-aware like every other source. Italy's up-to-date feed is on local clock time instead and is treated as Europe/Rome.
- **OpenAQ values were labelled with the END of their hour**, so the same hour from OpenAQ and from AURN sat one hour apart. OpenAQ now uses the start of the period, like every other source.
- **Sonitus values were labelled with the end of each 15-minute bin** (now the start), and **Sonitus downloads lost their first hour in summer** — the server filters by Dublin local time. Aeolus now requests an hour either side and trims to the requested window. After these fixes Sonitus and its EEA Irish twins agree at zero lag, r = 1.0000.
- **`get_current("AIRNOW")` was off by the site's UTC offset.** AirNow's current-observation endpoint gives a local date and hour plus a zone abbreviation, which was read as UTC.
- **Request windows depended on the machine's time zone, or mislabelled aware datetimes.** PurpleAir and Sonitus converted naive dates with `.timestamp()` (a New York machine asked for a window five hours off); Breathe London, EEA, SOS and AirQo formatted timezone-aware non-UTC dates with a literal `Z`. All request windows now go through `aeolus._dates.to_utc()`: naive means UTC, aware is converted.
- `LAQN-ERG` returned whole days regardless of the requested hours; it now trims to the window, as `LAQN` does.
- **LAQN gases were ppb labelled `ug/m3` — values roughly half what they should be.** The londonair openair files (`aeolus.download("LAQN", ...)`) store gases in volume units (ppb; CO in ppm), which R's `openair::importImperial()` converts on read. Aeolus read the raw file and labelled it `ug/m3`, so NO2 and NOx were low by 1.91×, O3 by 2.00×, SO2 by 2.66× and CO by 1.16× — for every year of LAQN data, in every release since the RData feed was adopted (0.4.5). Marylebone Road's 2023 mean NO2 read 21.8 instead of 41.6. Aeolus now converts with Defra's published 20 °C factors (1.9125, 1.9957, 2.6609, 1.1642), which reproduce the AURN twin files exactly for ratified years; a live conformance test pins `LAQN` to `AURN` at Marylebone Road. `LAQN-ERG` was always correct. Particulates are unaffected. **Anything that stored LAQN gas values must re-download them.** A units audit of the other routes (stoichiometry test on every RData host and all six LMAM providers; Sonitus against EEA twins) found no other case.
- **EEA `ratification` labels were inverted** — the EIONET vocabulary is 1 = Verified, 2 = Preliminary verified, 3 = Not verified; Aeolus mapped 1 → `Provisional` and 2/3 → `Verified`. Under 0.4 (which queried only the up-to-date feed, all code 2) every EEA row was therefore labelled `Verified`; those rows are now `Provisional`, and code-1 rows from the verified archive are `Ratified`. Anything filtering EEA data on `ratification == "Verified"` was selecting exactly the unverified rows.
- **AirNow silently skipped most of the final day** — daily chunks were formatted as `T00`, so a window such as `last="1d"` (14:30 → 14:30) never requested the second day's hours, returned unrequested hours from the first, and fetched each boundary hour twice. Chunks are now non-overlapping 24-hour windows that honour the hour.
- **AirQo dropped genuine 0 µg/m³ readings** — the filter was `> 0`; every other source keeps zeros.
- **UK DAQI official colours used the last band of each category** — ten band colours were collapsed onto four category keys, so "Low" was band 3's colour and "High" band 9's. Each category now uses its middle band.

### Fixed

- **`find_sites()` listed long-closed AURN-family sites, many times each.** The openair metadata has one row per site-parameter, with `end_date` for series that have ended; Aeolus listed every row, so the nearest AURN site to central London was one closed in 1978, repeated once per pollutant. Sites whose every series has ended are now dropped (as openair's `importMeta(all = FALSE)` does) and metadata has one row per site, with `start_date` the earliest series and `end_date` `ongoing` while any series runs; the per-parameter `ratified_to` column is no longer in the site list (each row's `qa_code` carries that information). `find_sites(..., include_closed=True)` / `networks.get_metadata(..., include_closed=True)` keep them.
- **Network retries never happened for AURN-family, AirNow, PurpleAir and Sensor.Community downloads** — `@retry_on_network_error` only retries exceptions that propagate, and these fetchers caught them internally, so one dropped connection silently lost a site-year. Retries now work (3 attempts; a 404 is still never retried) and each function's return contract is unchanged. PurpleAir retries a single request, never a whole download.
- **Retry log lines could contain API keys** — tenacity's default logger prints the exception message, which includes the request URL and its `?API_KEY=`/`token=` query string. This already affected AirQo. Retry logs now name only the exception type.
- **Empty lookups were cached for the life of the process** — a transient failure building the EEA sampling-point mapping or an SOS network mapping latched `{}`, silencing that source until restart.
- **EEA downloads for earlier years came back empty.** Aeolus asked the EEA download API only for dataset 1, believing it to be the verified archive; it is the *up-to-date* feed (recent months). Every download now queries the verified archive and the up-to-date feed (and Airbase for windows reaching 2012 or earlier), serves each site-pollutant-day from the highest-priority dataset that holds it, and records which in `backend` (`EEA_E1A`, `EEA_E2A`, `EEA_AIRBASE`). Clocks are handled per dataset and country: Ireland's verified archive is on plain UTC, unlike the EEA's stated UTC+1, and Italy's up-to-date feed is on local time. EEA remains `experimental`: those clocks are verified for a handful of countries only.
- **AirNow `find_sites` intermittently found no sites** — site discovery asked only for the current hour, which is usually unpublished. It now asks for the two hours before it.
- `find_sites(near=...)` near the poles or the antimeridian built an invalid bounding box (latitude > 90, longitude > 180), which upstreams rejected and Aeolus reported as zero sites.
- `networks.list_networks()` listed hidden backends (`AURN-SOS`, `LAQN-ERG`, …); pass `include_all=True` to see them.
- Breathe London `find_sites` with a location filter raised `KeyError` when the API omitted coordinates.
- Sensor.Community re-probed every candidate sensor type on every day of a download, even after learning the type.
- **`find_sites("LMAM", measurand=...)` returned no sites** — LMAM emitted `measurands` as a comma-separated string where every other source emits a list. It is now a sorted list.
- `find_sites()` raised `KeyError` for a source whose metadata omitted `measurands` or coordinates, and returned a frame with **no columns** when `near=` matched nothing and `measurand=` was also given. The core metadata columns are now always present.
- AURN-family, LAQN and LMAM data frames now have the documented column order (`units` and `ratification` were swapped relative to `DATA_COLUMNS`).
- A normaliser that loses a schema column (upstream drift) now warns and returns an empty full-schema frame, rather than silently emitting seven columns.
- **OpenAQ downloads failed on a fresh install** — OpenAQ SDK 1.0.0 final moved `OpenAQError` from `openaq.shared.exceptions` to `openaq.core.exceptions`. Aeolus requires `openaq>=1.0.0rc2` but imported the release-candidate path, so any environment resolving the current SDK raised `ModuleNotFoundError` inside `download("OPENAQ", ...)`. Both locations are now supported. (Found by the new CI job; verified live against SDK 1.1.0.)
- **The cache could keep serving values this release corrects.** Cache entries now live under a versioned directory (`~/.cache/aeolus/v4/`), so Parquet files written by earlier versions — LAQN in ppb, inverted EEA labels, sentinel rows — are never served again. `cache_info()["legacy_files"]` counts them and `clear_cache()` removes them. Also: a date range that ended *after* it was fetched is refreshed like a rolling window rather than kept forever; a rolling window's TTL scales with its length (`last="2h"` refreshes every 12 minutes, not hourly); entries are written atomically, and an unreadable entry is a miss rather than a crash.
- **`summarise()` over-reported data capture for UK networks.** Sources now drop missing values, so a frame spans only first-to-last *valid* reading — an analyser that died in week one read as 100 % capture. `download()` records the requested range on the frame (`df.attrs["aeolus_requested_range"]`) and `summarise()` measures capture against it.
- **`aqi_summary()` coverage** inferred the data's cadence separately in each period, so a day with two readings twelve hours apart read as complete 12-hourly data. Cadence is now inferred once per site and pollutant.
- **AirQo's API token could appear in warnings.** AirQo authenticates in the query string and `requests` puts the URL in its error messages; metadata and grid failures now report the error type and HTTP status only. AirQo site paging advances by the number of sites returned (not requested) and warns if the listing comes back short; existing `latitude`/`longitude` are no longer overwritten with NaN.
- **`last=` downloads never hit the cache and grew it without bound** — the window was keyed on `datetime.now()` to the microsecond. Rolling windows are now keyed on the shorthand and refreshed after `AEOLUS_CACHE_VOLATILE_TTL_S` seconds (default 3600); windows of an hour or less are always fetched live. Parquet files written by earlier versions for `last=` calls are orphaned — `clear_cache()` removes them.
- **A transient per-site failure was cached permanently** — a result missing a requested site now expires after the same TTL instead of being served forever.
- **Cache keys depended on timezone-awareness** — the same instant as a naive and a UTC-aware datetime keyed differently. Existing naive-keyed entries remain valid.
- `cache_info()` and `clear_cache()` no longer crash if a file is removed concurrently.
- **Temporal plots crashed on sparse data** — `plot_diurnal`, `plot_weekly`, `plot_monthly`, `plot_time_variation` and `plot_distribution(group_by="weekday"|"month")` raised a shape mismatch when the data did not cover every hour, weekday or month.
- `downsample_timeseries()` — `decimate` and `mean` now honour `target_points` (a floored step returned every point for inputs under twice the target); sub-second `mean` no longer raises `ZeroDivisionError`; series already under the target have their NaNs dropped like every other path.
- `get_official_colours("WHO")` degrades to the Aeolus compliance palette instead of raising, so `plot_aqi_card(..., index="WHO", official_colours=True)` works.
- `plot_trend()` labels its axis with the trended pollutant's units rather than the first row's.
- `ensure_ugm3_array()` warns on unknown units and on ppb/ppm without a molecular weight, matching the scalar `ensure_ugm3()`.

### Changed (breaking) — the v0.5.0 wire format

- **Every download returns 13 columns instead of 8.** New: `network` (who produced the data), `backend` (which fetcher served it), and the three-column data-quality model — `qa_code` (the upstream's own token, verbatim), `qa_tier` (six cross-network tiers) and `ratification_stage` (four stages or null). `source_network` and `ratification` remain as deprecated mirrors until 1.0; Aeolus raises one `DeprecationWarning` per process while they are on. Set `AEOLUS_LEGACY_COLUMNS=0` (or `aeolus.options.legacy_columns = False`) to drop them and prove your code has migrated. `find_sites()` gains `network`, `country`, `instrument_class`, `provider` and `backend`.
- **Real QA codes.** `qa_code` is now the upstream's own token for the AURN family (`verified`/`unverified` for AURN, `Ratified`/`Provisional` for SAQN, WAQN, NI and AQE — derived per site and pollutant from the openair metadata's `ratified_to` date), for the SOS near-real-time sources (always the unratified token), EEA (the EIONET `Verification` code, `"1"`/`"2"`/`"3"`), PurpleAir (the channel/confidence label), Breathe London (`RatificationStatus`, null where absent) and AirNow (`Provisional`). LAQN, LMAM, Sensor.Community, Sonitus, OpenAQ and AirQo remain `unknown`: those feeds publish no per-row flag (AirQo's may; it is uncharacterised until the key is renewed). `Supplied` is in the UK vocabularies but is never emitted yet — the metadata carries no signal for it.
- **The `ratification` mirror is now derived from the QA columns, and changes for wired networks:** AURN family `None` → `Ratified`/`Provisional`; EEA (inverted in 0.4) `Verified` → `Provisional` for codes 2/3 and `Provisional` → `Ratified` for code 1; PurpleAir `Single Channel (A/B)` → `Validated` and `Channel Disagreement`/`Sensor Saturation`/`Invalid` → `Invalid`; Breathe London `Indicative`/`P` → `Unvalidated`/`Provisional`. The verbatim token is always in `qa_code`.
- A wired adapter returns `types.ADAPTER_DATA_COLUMNS_QA` (the old eight plus `qa_code`). Each AURN-family download now also fetches that network's metadata once per process for the `ratified_to` join.
- `network=` is accepted as an alias for the first argument of `download()`, `fetch()`, `find_sites()` and `get_current()`.
- `summarise()` and `time_average()` report `network` (and the mirror while it is on) and still accept pre-0.5.0 frames.
- A network registry (`aeolus.network_registry`, data in `src/aeolus/data/qa_vocabularies/*.yaml`) carries each network's identity, QA vocabulary, ratification timing and licence. **PyYAML is a new runtime dependency.**
- The cache moves to `~/.cache/aeolus/v4/`; nothing written by an earlier version is served.

### Changed

- **Documentation of the time convention was backwards.** The guide said `13:00` meant 12:00–13:00; every UK source has always labelled the *start* of the hour (openair's "date beginning"). The guide now says so, and adapters whose upstream differs convert to it.
- Multi-site input to the temporal plots is pooled into one mean, as before; this is now documented on each function.

### Added

- **Source status.** `aeolus.get_source_info()` now reports `status` (`"stable"` or `"experimental"`) and a `status_note`. An experimental source raises one `AeolusExperimentalWarning` per process on first use. **EEA is marked experimental**: its timestamp clocks (UTC+1, with per-country exceptions) are verified for a handful of countries only.
- NOx (`NOX`, `NOXasNO2`) now has a molecular weight (as NO2, by convention), so NOx in ppb can be converted by `aq_stats()` and friends.
- GitHub Actions workflow running the offline test suite on pushes to `main` and on pull requests; the release workflow now requires it to pass before publishing.
- **Per-host circuit-breaker for the openair RData hosts** (`sources/regulatory.py`). Now that retries work, a dead host costs ~6 s per site-year file; after `AEOLUS_RDATA_BREAKER_FAILURES` (default 3) consecutive failed fetches, requests to that host fail fast for `AEOLUS_RDATA_BREAKER_COOLDOWN_S` (default 60) seconds. Other hosts are unaffected, and a 404 for a missing site-year counts as the host being up. `reset_rdata_circuit()` clears it.

## [0.4.5.4] - 2026-06-08

### Fixed (silent wrong numbers — please re-baseline)

- **`LAQN-ERG` live source dropped the current day, parking ~a day stale** — ERG's `Data/Site` `EndDate` is date-granular *and exclusive*: a request for `EndDate=D` returns rows strictly before date `D`. `_fetch_erg_site_data` formatted `EndDate` from `end.date()` with no `+1 day`, and the same-day guard only padded windows *within one calendar day*. A live poll asks for `<yesterday> → now` (a window crossing midnight), so it sent `EndDate=<today>` and got back only through yesterday 23:00 — and since the next poll's window also crossed midnight, it never advanced into the current day. Net effect: `aeolus.download("LAQN-ERG", …, last=<short window>)` returned data ~24h stale, defeating the entire purpose of the live source (the regression that 0.4.5.3 was meant to fix for downstream live dashboards like Argus). `_fetch_erg_site_data` now advances `end` by a day before chunking so the requested end day survives the exclusive boundary; verified against the live ERG API (e.g. MY1 returns the current hour to within ~1h). **Migration**: re-poll recent `LAQN-ERG` windows; data fetched with 0.4.5.3 was capped at the previous day.

## [0.4.5.3] - 2026-06-08

### Added

- **Live LAQN data via a new non-primary `LAQN-ERG` source** (`sources/laqn.py`). The default `LAQN` source fetches hourly data from the openair RData feed (`londonair.org.uk/r_data/`) — the right choice for bulk/backfill (~600× faster than the old ERG REST path), but those files regenerate only ~daily, so their newest rows lag real time by a day or more. That made the default `LAQN` source unusable for live polling: a consumer requesting a short trailing window (e.g. "last 2 hours") got nothing recent back, and LAQN silently dropped out of live consumers (Argus's 15-minute poller) when the RData switch landed. The upstream ERG REST API is healthy and current to within a few hours; it was just no longer wired to a data fetcher (the default source uses it for *metadata only*). This restores the ERG REST hourly-data path as a separate, **non-primary** `LAQN-ERG` source — mirroring the existing `AURN-SOS`-live / `AURN`-RData-backfill split — so callers that want live data opt into it explicitly while bulk/backfill keeps the fast RData default. `LAQN-ERG` also exposes `fetch_latest` (last-4h max per site/measurand), matching the SOS sources. Metadata is shared between both (the ERG JSON API). **Migration**: consumers needing near-real-time LAQN should set their source to `LAQN-ERG`; `LAQN` is unchanged and remains primary for bulk/backfill. Note `get_current("LAQN")` does **not** auto-route to `LAQN-ERG` (no `sos_backend` declared) — opt in explicitly.

## [0.4.5.2] - 2026-05-30

### Fixed (silent wrong numbers — please re-baseline)

- **AQI indices reported the WORST category for below-range and in-gap concentrations** — `calculate_aqi_from_breakpoints` (`metrics/base.py`) returned `None` for *any* concentration outside the breakpoint table, and every index (UK DAQI, US EPA, China, India NAQI, EU CAQI) substituted the *maximum* band when it got `None`. Two consequences reached users through `aqi_summary()` and `aqi_timeseries()`: (1) a slightly-negative reading — routine for low-cost sensors hovering near zero, which this library keeps as `ratification='Unvalidated'` — was reported as the most hazardous category (PM2.5 = −1 µg/m³ → US EPA **"Hazardous" / 500**, UK DAQI **"Very High" / 10**, China/India **500**, EU CAQI **"Extremely Poor" / 6**); and (2) the EU CAQI tables leave 0.1 µg/m³ gaps between bands, so a clean real-valued rolling mean landing in a gap (NO₂ = 40.05 µg/m³, genuinely band 2 "Fair") was reported as **"Extremely Poor"**. Because the overall index is the max across pollutants, one such value corrupted the overall AQI for the whole site/period. Below-scale values now map to the lowest band, in-gap values snap up to the correct band, and only genuinely *above-scale* values map to the worst band. **Migration**: re-run any AQI computation on data that can contain negative/near-zero readings (low-cost sensors), and any EU CAQI results.

### Fixed

- **`aqi_summary(..., format="wide")` crashed when a site/period's AQI values were all NaN** — `_get_dominant_pollutant` called `idxmax()` on the group's `aqi_value` column, which raises `ValueError: Encountered all NA values` when no pollutant in the group has an AQI value (e.g. a site reporting only pollutants with no breakpoint for the chosen index, or a sparse period). This propagated out of the public `aqi_summary` wide-format path as an unhandled exception. It now returns `"unknown"` as the dominant pollutant for such groups, matching the existing empty-group behaviour.
- **`downsample_timeseries()` (default LTTB method) corrupted timestamps to 1970 and dropped the timezone** — the LTTB path converted the datetime column to `int64` then rebuilt it with `pd.to_datetime()` without specifying the unit or timezone. For aeolus's standard `datetime64[us, UTC]` data, pandas defaulted to nanosecond interpretation, collapsing every timestamp to ~1970-01-20 and producing a tz-naive result, so any series built through this utility had a meaningless x-axis. It now reconstructs with the source resolution and timezone, matching the already-correct `prepare_timeseries`.

### Added

- **Process-level circuit-breaker on the Defra SOS endpoint** (`sources/sos.py`). When `uk-air.defra.gov.uk/sos-ukair/*` goes down — which it does, unannounced, for hours at a time — every `getData` call previously sat in `tenacity` retry-backoff for ~7 seconds before raising, and the per-timeseries `RequestException` was caught and logged inside `make_sos_data_fetcher` so the overall call returned an *empty DataFrame* rather than raising. A single `get_current("AURN", [site])` fans out to ~8 pollutants per site; observed wall-clock cost during the 2026-05-13 outage was 410 s for one AURN site and 154 s for one SAQN site, with the consumer seeing zero rows and no exception — making exception-based downstream circuit-breakers blind to the failure. After `AEOLUS_SOS_BREAKER_FAILURES` (default 5) consecutive failures, `_fetch_sos_json` now fails fast with `RequestException` for `AEOLUS_SOS_BREAKER_COOLDOWN_S` (default 60) seconds; the first call after the cooldown probes upstream again and a success closes the breaker. Both thresholds are env-overridable. New public hook `aeolus.sources.sos.reset_sos_circuit()` for tests and ops. **Migration**: no behaviour change when SOS is healthy; during SOS outages, calls now raise (or return empty after the documented retries) within seconds rather than minutes, and consumers who watch for `RequestException` to short-circuit will start seeing the signal.

## [0.4.5.1] - 2026-05-11

### Fixed (silent wrong numbers — please re-baseline)

- **Breathe London PM2.5 data was dropped by downstream consumers** — the live BL `SensorData` endpoint emits PM2.5 concentration rows as `Species="PM25"` (no dot), but `SPECIES_MAP` only contained the no-op `"PM2.5": "PM2.5"` entry. The `.fillna(df["measurand"])` fallback in `standardise_species` then let `"PM25"` pass through unchanged, so `aeolus.download("BREATHE_LONDON", ...)` returned `measurand="PM25"` rather than the documented `"PM2.5"`. Any consumer filtering by the standard name (per the docs / `default_measurands=["NO2", "PM2.5"]`) silently dropped every PM2.5 row. Surfaced by Argus, which had zero BL PM2.5 rows since BL polling began ~2026-05-01. Now maps `PM25 → PM2.5` explicitly. **Migration**: re-fetch BL PM2.5 data; previous output had `measurand="PM25"` not `"PM2.5"`.
- **Breathe London DAQI Index rows leaked into the `value` column** — the same BL API also emits `Species="NO2Index"` and `Species="PM25Index"` alongside concentration rows. These are DAQI-style 1-10 categorical ratings with units `"DAQI"`, not µg/m³ concentrations. The previous `standardise_species` let them fall through with their raw names, so `aeolus.download("BREATHE_LONDON", ...)` returned a dataframe whose `value` column mixed µg/m³ concentrations with DAQI 1-10 ratings, with `units=""` on the Index rows. Any mean / percentile / AQI computation that didn't explicitly filter by measurand would corrupt. The standardiser now drops rows whose species isn't in `SPECIES_MAP`, an explicit allow-list — Index variants and any future unmapped species are dropped at the adapter rather than polluting the output.

## [0.4.5] - 2026-05-11

### Fixed (silent wrong numbers — please re-baseline)

- **OpenAQ `find_sites(country=...)` was silently capped at 100 results** — `fetch_openaq_metadata` made a single SDK call with `limit=100`, so country-level queries returned only the first 100 stations for every country. Korea returned 100 of ~765; India 100 of ~723; Ghana 100 of 98 (full coverage by coincidence). Anyone who's done a country-wide OpenAQ site discovery since the SDK migration has been working from a 100-station sample, not the full network. `fetch_openaq_metadata` now auto-paginates with the SDK's maximum page size (1000) until exhausted, with a 50-page (~50 000-site) safety cap that warns rather than truncating. User-supplied `limit=N` still works as a total cap. **Migration**: re-run any cached country-level `find_sites("OPENAQ", country=...)` results — the previous output was a non-deterministic 100-site sample, not a representative one.
- **PurpleAir historical-data fetch was silently capped at 14 days per sensor** — `fetch_purpleair_data` made one `request_sensor_historic_data()` call per sensor. The PurpleAir API caps each response by averaging window (60-min average → 14 days max), so any multi-week pull silently returned only the most recent fortnight of data with no warning. Now chunks the requested range into 14-day blocks per sensor and concatenates. **Migration**: re-run any PurpleAir pulls covering more than ~2 weeks per sensor since the SDK migration — earlier output was truncated to the most recent 14 days.
- **Metadata error paths returned the wrong empty schema (sensor_community, breathe_london, regulatory)** — same bug family fixed for AirNow / AirQo / PurpleAir in v0.4.4. `fetch_sensor_community_metadata`, `fetch_breathe_london_metadata`, and `make_metadata_fetcher` (the factory used by AURN, SAQN, WAQN, NI, AQE, LMAM) returned `empty_data_frame()` (8-col DATA schema) on error/empty paths instead of `empty_metadata_frame()` (6-col METADATA schema). Multi-source `find_sites()` concatenation against these silently produced mixed-column frames with phantom data-schema columns. All three now return the metadata schema.
- **AirQo, PurpleAir, and Breathe London `created_at` was frozen at module-import time** — all three adapters passed `datetime.now(timezone.utc)` as a static value into `add_column`, and because their normalisers are constructed once at `register_source()` (i.e. at module import), every fetched row carried the import timestamp instead of the actual fetch time. The audit column "when did I download this row" was wrong for these three sources. Now passed as a lambda so each fetch evaluates fresh. **Migration**: if you rely on `created_at` for cache-staleness checks or download-provenance audit on AirQo / PurpleAir / Breathe London data, re-fetch.

### Fixed

- **LMAM metadata-cache latch on transient errors** — `_populate_pcode_cache` set the module-global cache to `{}` on any unexpected-shape path (missing `pcode` column, empty normalised frame). Once latched, `_site_path` never re-fetched, so every subsequent LMAM data request in the process silently returned empty with "site not found in metadata" warnings. The cache now stays `None` on error paths so the next call retries the fetch. Only reachable from long-running processes (notebooks, services) since tests reset the cache via an autouse fixture.
- **EEA `_spo_to_eoi` cache latched on transient metadata-fetch failure** — same pattern as LMAM. `_get_spo_mapping()` cached `{}` if `_fetch_metadata_csv()` failed (e.g. network timeout). Once latched, every subsequent `fetch_eea_data()` silently returned empty because Samplingpoint IDs could no longer resolve to EoI codes, with no path to recovery short of restarting the process. The cache now stays `None` on error so the next call retries.
- **Regulatory `_sos_mapping` cache latched on missing or corrupt JSON** — `_load_sos_mapping()` cached `{}` on `FileNotFoundError` / `JSONDecodeError`. Once latched, every SOS-routed call in the process saw `measurands=None`. The cache now stays `None` on error.
- **`parse_last("Ny")` crashed on Feb 29 of leap years** — `parse_last("1y")` (and "2y", "3y", "5y", ...) raised `ValueError: day is out of range for month` when called on Feb 29, because `end.replace(year=end.year - n)` produces `datetime(non_leap_year, 2, 29)` which is invalid. The months path already clamps Feb 29 → Feb 28 in the target month; the years path now does the same.

### Added

- **LMAM source — Locally-Managed Automatic Monitoring** — DEFRA's umbrella feed for 196 active automatic monitoring sites operated by local authorities and regional networks outside the national strategy (AURN, SAQN, WAQN, NI, AQE). Six provider networks: Sussex (53 sites), Kent (44), AQ Data Manager (59), North Lincs (28), Leicester (7), Hampshire (6). Free to use, no API key. URL pattern uses a `{pcode}/` subfolder under `LMAM/R_data/`, looked up lazily from the metadata feed.
- **OpenAQ `monitor=True/False` filter** — flow through to the SDK to restrict results to reference-grade regulatory monitors (`True`) or low-cost sensors (`False`). Omit to return both.
- **OpenAQ country-filter aliases** — `find_sites("OPENAQ", ...)` now accepts `country=`, `countries=`, and `iso=` interchangeably. Passing more than one raises `ValueError` so typos surface.
- **OpenAQ pagination progress** — `fetch_openaq_metadata` shows a progress bar via `tqdm` (when installed) for multi-page country pulls; falls back to logging messages otherwise.
- **`column_map=` and `site_path=` parameters on `regulatory.make_data_fetcher`** — extend the shared regulatory data-fetcher factory to support networks with non-standard column names (lowercase, `FINE` for PM2.5) and per-site URL fragments (LMAM's `{pcode}/`).

### Changed (performance)

- **LAQN data fetch migrated from ERG REST API to openair RData feed** — `~60–160 s/site/year` → `~0.5 s/site/year` (>100× faster). The previous ERG path is gone; LAQN data now flows through `regulatory.make_data_fetcher` like AURN/SAQN/etc. Metadata still comes from the ERG JSON API since LAQN has no openair `LAQN_metadata.RData` file (and `sites.RData` is the broader Imperial superset). Public API unchanged — `aeolus.download("LAQN", ...)` and `aeolus.find_sites("LAQN", ...)` continue to work the same way.

### Notes

- `aeolus.sources.laqn.SPECIES_MAP`, `UNITS_MAP`, and `_month_ranges` are removed (no longer needed — handled by the shared regulatory pipeline). If you imported these privately, switch to standard `aeolus.download("LAQN", ...)`.

## [0.4.4] - 2026-05-07

### Fixed (silent wrong numbers — please re-baseline)

- **`aqi_summary` unit conversion** — US EPA O3/CO require ppm and SO2/NO2 require ppb (40 CFR App. G); China and India NAQI CO breakpoints are mg/m³. The Aeolus standard schema is µg/m³, but the public `aqi_summary` path was handing µg/m³ values straight to each index's `calculate(...)` without converting. Real readings produced AQI values that were off by orders of magnitude — typically near 0 for US EPA O3 and "Excellent" for China CO. Now converts via a new `metrics.base.to_index_unit()` helper that consults each index's `UNITS` mapping. **Migration**: any code asserting on specific AQI values for these pollutants from earlier 0.4.x will see different (now correct) results — re-baseline expected outputs.
- **`aqi_summary` rolling window** — The docstring claimed it "handles the required averaging periods for each index" but the implementation took a flat mean across the whole period. PM2.5 spikes during a 24h window were diluted by clean air; O3 8h peaks weren't captured. Now applies each pollutant's required window (PM 24h, O3 8h, NO2 1h, etc.) with the same 75% min-periods rule as `aqi_timeseries`, and reports the worst rolling-window AQI within the period.
- **`aqi_summary(index="WHO")`** — WHO is a guideline-compliance check, not an AQI; the `who` module exposes `check_guideline()`, not `calculate()`. Calls used to swallow the `AttributeError` and return `AQIResult(value=None)` for every row. Now raises a clear `ValueError` pointing at `aqi_check_who()`.
- **`aqi_summary` coverage denominator** — Used the dataset-wide span instead of the per-(site, pollutant) span, mis-attributing coverage in mixed-pollutant inputs and occasionally exceeding 1.0. Now per-group, capped at 1.0.
- **US EPA O3 8h/1h routing** — A reading of e.g. 0.140 ppm 8-hour was routed to the 1-hour table (which gives ~AQI 131) instead of the 8-hour table (which gives ~AQI 225). The 8-hour table now covers AQI 0-300 (up to 0.200 ppm) per 40 CFR App. G; the 1-hour table is reserved for AQI > 300. Explicitly passing `averaging_period="1h"` still honours the override.
- **China O3 8-hour above 800 µg/m³** — HJ 633-2012 says "for AQI > 300, use the 1-hour table"; the 8-hour breakpoint list ended at 800 µg/m³ (AQI 300), so values above it returned `None` and were silently capped at AQI 500. Extended the 8-hour table to cover AQI 301-500.
- **China and India NAQI breakpoint gaps** — Both specs assume inputs are reported at a fixed precision (CO 1 decimal, India NAQI Pb 2 decimals, others integer). Without rounding, a 2.05 mg/m³ China CO reading fell in no breakpoint band and capped at AQI 500. Inputs are now rounded to the spec's precision before lookup; the original concentration is preserved on the result.
- **`aq_stats` sub-hourly inputs** — 15-minute data produced `data_capture` ≈ 4.0 (35,040 obs / 8,760 expected hours), trivially passing any threshold and double-counting NO2 exceedance hours. Sub-hourly inputs are now resampled to hourly means before the per-year statistics are computed, and `data_capture` is clipped at 1.0.
- **Breathe London `ListSensors` filtering** — The endpoint silently rejects every documented query parameter (`borough`, `sponsor`, `species`, `latitude`/`longitude`/`radius`) with HTTP 400, but the error was swallowed and `fetch_breathe_london_metadata()` returned an empty frame for every filtered call. The adapter now fetches the full sensor list once and applies all filters client-side. The `species` filter is a no-op with a warning since `ListSensors` does not expose per-site measurands.
- **Metadata fetcher empty schemas (AirNow, AirQo, PurpleAir)** — All three returned `empty_data_frame()` (8-col data schema) on error/empty paths instead of `empty_metadata_frame()` (6-col metadata schema). Concatenation against valid metadata silently produced mixed-column frames.
- **Cache bypass via submodules** — `aeolus.networks.download()` and `aeolus.portals.download()` skipped the local Parquet cache entirely; only the top-level `aeolus.download()` cached. Both submodules now route through a new `aeolus.cache.fetch_with_cache()` helper, so direct submodule calls cache the same way.

### Added

- **`bbox_aware`, `sos_backend`, `default_measurands` fields on `SourceSpec`** — Replaces the hardcoded `_BBOX_AWARE_NETWORKS` and `_SOS_BACKENDS` sets in `api.py`. New bbox-aware networks and SOS-backed networks now declare their capabilities at registration time. `default_measurands` declares a fallback list for sources whose metadata feeds don't expose per-site measurands (BREATHE_LONDON: `["NO2", "PM2.5"]`; AIRQO: `["PM2.5", "PM10"]`); `find_sites(measurand=…)` consults it so these sources stop being silently dropped while regulatory networks keep their "old/decommissioned site" semantics.
- **`last="30d"` shorthand on submodule downloads** — `aeolus.networks.download(...)` and `aeolus.portals.download(...)` now accept `last=` the same way the top-level `aeolus.download` does. Date-range parsing extracted to a new shared `aeolus._dates` module.
- **`metrics.base.to_index_unit(values_ugm3, pollutant, target_unit)`** — Convert µg/m³ to the unit each index's breakpoints expect (ppm, ppb, mg/m³, or µg/m³). Drives the unit conversion fix above.
- **`china.UNITS`, `china.get_unit()`, `india_naqi.UNITS`, `india_naqi.get_unit()`** — Public per-index unit mappings, mirroring the existing US EPA exports.
- **Authoritative AQI spec corpus tests** — ~50 parametrised cases drawn directly from each agency's published breakpoint table (US EPA 40 CFR App. G, DEFRA DAQI, China HJ 633-2012, India CPCB) plus end-to-end `aqi_summary` regressions. Locks in numerical correctness so future unit-conversion or routing regressions can't slip through silent.
- **Shared "Unknown source" error message** — `registry.unknown_source_message()` is now used by every public entry point, so submodule errors carry the same available-sources list and optional-SDK install hint that the top-level surfaces.

### Changed (potentially breaking for downstream callers)

- **`find_sites(measurand=…)` now returns more sites for BREATHE_LONDON and AIRQO** — Previously these were silently dropped because their metadata feeds don't expose per-site measurands. They now match against the source's declared `default_measurands`. Code that depended on the strict "exclude unknown" behaviour can read the underlying source's `measurands` column directly.
- **`aqi_summary` numerical AQI values change for non-µg/m³ pollutants** — Per the unit-conversion fix above. UK DAQI and EU CAQI are µg/m³ across all pollutants and are unaffected.

### Notes

- `_BBOX_AWARE_NETWORKS` and `_SOS_BACKENDS` (private symbols on `aeolus.api`) were removed in favour of the new `SourceSpec` fields. No public-API breakage.

## [0.4.3] - 2026-04-19

### Fixed
- **LAQN same-day queries** — LAQN API rejects `StartDate=X/EndDate=X` with HTTP 400. The adapter now pads `end` by one day when start and end fall on the same calendar day, so current-data and same-day historical queries work.
- **LAQN missing `location_type`** — `find_sites("LAQN")` now surfaces `@SiteType` (Roadside, Urban Background, Kerbside, Suburban, Industrial, Rural) as the standard `location_type` column, matching AURN and other regulatory sources.
- **`source_network` inconsistency across six sources** — AIRQO, AIRNOW, BREATHE_LONDON, OPENAQ, PURPLEAIR, and SENSOR_COMMUNITY adapters emitted display names (e.g. `"Breathe London"`) instead of their registry keys (`"BREATHE_LONDON"`). `get_current()` and `download()` lookups by the metadata value silently failed. All sources now emit `source_network` matching their registry key.

### Added
- **Cross-source consistency tests** (`tests/test_source_consistency.py`) — static checks that every source adapter emits `source_network` matching its registry key, that registry keys are uppercase, and that every spec has the required fields. New sources get these checks for free.

## [0.4.2] - 2026-04-10

### Added
- **LAQN data source** — London Air Quality Network (~250 sites across Greater London), backed by the ERG/Imperial College London Air API (`api.erg.ic.ac.uk`). No API key required. Replaces the defunct LMAM and LOCAL sources.
- **EEA data source** — European Environment Agency monitoring network (7,000+ stations across 40+ countries). Uses the EEA Air Quality Download API with Parquet data files. No API key required.
- **Sonitus data source** — Smart Dublin (Sonitus) air quality and noise monitoring network in Dublin, Ireland. Measures NO2, SO2, CO, NO, O3, PM1, PM2.5, PM10, TSP at 15-minute resolution. No API key required.
- **Hypothesis property tests** — Property-based tests for geo, transforms, cache, metrics, download pipeline, and LAQN source normalisation.
- **Conformance test suite** — Live API conformance tests for all data sources, validating schema compliance and data quality against real endpoints.

### Fixed
- **Frequency-aware `data_capture` in `summarise()`** — Data capture calculation now respects the actual data frequency rather than assuming hourly.
- **`data_capture` capped at 1.0 in `summarise()`** — When timestamps were sub-minute apart, the inferred frequency could underestimate expected records, producing `data_capture` > 1.0.
- **CO units corrected to mg/m3** — All sources (regulatory and LAQN) now correctly label CO as mg/m3. Previously, regulatory sources labelled CO as ug/m3 despite the values being in mg/m3.

### Removed
- **LMAM and LOCAL sources** — Both pointed to dead DEFRA RData endpoints (all data URLs returning 404). London coverage is now provided by the LAQN source.

### Known Limitations
- **LAQN does not support `get_current()`** — The London Air API has no real-time endpoint equivalent to the UK-AIR SOS API used by AURN/SAQN/etc. Use `aeolus.download("LAQN", sites, last="1d")` as a workaround for recent data.

## [0.4.1] - 2026-04-05

### Fixed
- **Missing package data in wheel** — `_sos_mapping.json` and bundled IBM Plex Sans fonts were excluded from the published wheel because `pyproject.toml` lacked a `[tool.setuptools.package-data]` section. This caused `get_current()` to fall back to slow live API matching, `find_sites()` metadata to lose the `measurands` column, and plots to use fallback fonts.
- **Stale deleted modules in wheel** — `database_operations.py` and `meteorology.py` (removed in v0.4.0) were leaking back into builds from a stale `build/` directory.
- **Cache filename too long for large site lists** — When downloading all sites from a network (e.g. 321 AURN sites), the cache filename exceeded the macOS 255-byte limit. The human-readable site portion is now truncated; the SHA-256 hash still ensures uniqueness.

### Added
- **`statsmodels` optional dependency** — `pip install aeolus_aq[stats]` installs `statsmodels` for deseasonalisation in `trend()`. Also included in `[all]` and `[dev]` extras.
- **Packaging test suite** — `tests/test_packaging.py` verifies that data files, fonts, and SOS backends are present in the installed package. `scripts/test_wheel.sh` builds a wheel, installs it in an isolated venv, and runs tests against it (not the source tree).

## [0.4.0] - 2026-04-02

### Added

#### User Story Notebooks
- **8 executable Jupyter notebooks** covering real-world air quality workflows, mapped to validated user personas (researcher, consultant, local authority officer, citizen scientist, health researcher, journalist, IoT developer):
  - `01_london_no2_comparison` - Roadside vs background NO2 with diurnal/weekly decomposition
  - `02_pm25_compliance_report` - Monthly PM2.5 report with WHO guidelines and DAQI bands
  - `03_sensor_vs_reference` - PurpleAir vs AURN cross-source comparison with R2/RMSE
  - `04_uk_city_ranking` - Multi-network UK city ranking across 5 regulatory networks
  - `05_exposure_assessment` - Health study exposure estimates using nearest-monitor assignment
  - `06_african_air_quality` - AirQo network analysis with WHO compliance checking
  - `07_global_sensor_comparison` - Cross-network comparison (PurpleAir, Sensor.Community, AirQo)
  - `08_trend_analysis` - Multi-year Theil-Sen trend detection with deseasonalisation

#### Local File Cache
- **`aeolus.cache`** module - Transparent Parquet-based file cache for downloaded data. Enable with `enable_cache()`, manage with `clear_cache()`, `cache_info()`. Avoids redundant API calls when re-running notebooks or analyses. Cache directory defaults to `~/.cache/aeolus/`, configurable via `AEOLUS_CACHE_DIR` env var.

#### Unified Site Discovery
- **`aeolus.find_sites()`** - Top-level function that abstracts the network/portal distinction. Supports circular search (`near=(lat, lon)` + `radius_km`), rectangular filtering (`bbox`), `measurand=` filtering (e.g. `measurand="NO2"`), and automatic source selection (free sources by default, opt-in for API-key sources via `include_all=True`). Returns metadata DataFrame with `distance_km` column when `near` is used, sorted nearest-first.
- **Per-site measurands metadata** - Metadata now includes a `measurands` column (`list[str] | None`) showing which pollutants each site measures. Populated for regulatory networks (from SOS mapping), OpenAQ, and Sensor.Community.
- **`aeolus.geo`** module - Geospatial utilities: `haversine_distance()` (great-circle distance) and `near_to_bbox()` (point+radius to bounding box).
- **`METADATA_COLUMNS`** constant and `empty_metadata_frame()` helper in `aeolus.types`.

#### Analysis Functions (`aeolus.metrics`)
- **`time_average()`** - Time-average air quality data with data capture thresholds. Supports flexible aggregation periods (daily, 8-hourly, weekly, monthly, yearly) and multiple statistics (mean, max, min, percentile). Foundation for regulatory statistics.
- **`aq_stats()`** - Annual regulatory air quality statistics: annual mean, maxima, percentiles (p95, p99), data capture, and pollutant-specific exceedance counts (NO2 hourly >200, PM10 daily >50, O3 8h rolling >120). Output suitable for LAQM Annual Status Reports.
- **`trend()`** - Non-parametric trend analysis using Theil-Sen slope with Mann-Kendall significance test. Supports deseasonalisation (STL decomposition), autocorrelation correction, and configurable confidence intervals. Returns `TrendResult` dataclass.

#### Convenience Features
- **`aeolus.summarise()`** - Quick data overview: sites, pollutants, date range, record counts, and data capture per site+pollutant combination.
- **Date range shorthand** - `aeolus.download("AURN", ["MY1"], last="30d")` as alternative to explicit `start_date`/`end_date`. Supports minutes (`90min`), hours (`6h`), days (`30d`), weeks (`2w`), months (`6m`), years (`1y`).

#### Visualisation (`aeolus.viz`)
- **`plot_time_variation()`** - Combined 2x2 temporal variation plot (diurnal, weekly, monthly, hour x weekday heatmap), equivalent to R openair's `timeVariation`.
- **`plot_trend()`** - Trend analysis plot: scatter of aggregated data with Theil-Sen line, optional CI bands (dashed), and alternating year shading.

#### Documentation
- **`docs/dev/openair_comparison.md`** - Task-by-task comparison between Aeolus and R openair, covering data import, time averaging, trend analysis, plotting, and feature coverage gaps in both directions.

### Removed
- **`aeolus.database_operations` module** — deprecated since v0.3.0. Use `pandas.to_sql()` or similar for database storage.
- **`aeolus.meteorology` module** — deprecated since v0.3.0.
- **`sqlmodel` dependency** — only used by the removed `database_operations` module.

### Changed
- **OpenAQ and PurpleAir SDKs are now optional dependencies** — `pip install aeolus_aq` installs the core library; `pip install aeolus_aq[openaq]`, `pip install aeolus_aq[purpleair]`, or `pip install aeolus_aq[all]` adds portal sources. Helpful error messages guide users to install the right extra. This enables conda-forge distribution where the SDKs are not available.
- **OpenAQ SDK upgraded to 1.0rc2** — automatic rate-limit waiting (`auto_wait=True`), full pagination (previously capped at 1000 measurements per sensor), improved connection tuning.
- **`python-dotenv` removed from runtime dependencies** — only needed by demo scripts and notebooks, not the library itself.

### Fixed
- **`aq_stats()` year filter** - Handle numpy integer types when filtering by year.
- **`plot_trend()` CI band** - CI band now fans from the data centroid rather than the y-intercept.
- **Plot rendering** - Pollutant subscripts (NO₂, PM₂.₅), year-band shading, and dashed CI lines on trend plots.
- **Empty DataFrame schema** - All sources enforce the standard 8-column schema on empty DataFrames, preventing concat failures.
- **Deprecated exports** - Removed deprecated module re-exports; narrowed exception handling across sources.

## [0.3.0rc2] - 2026-02-16

### Fixed
- **Timezone-aware timestamps across all sources** - All data sources now produce UTC-aware `date_time` and `created_at` columns, preventing `TypeError` when comparing against timezone-aware datetime inputs (e.g. `datetime.now(UTC)`). Affected sources: AURN, SAQN, WAQN, NI, AQE, LOCAL, LMAM, OpenAQ, Breathe London, AirQo, PurpleAir, Sensor.Community, AirNow.
- **Regulatory date range filter** - Defensive handling of both naive and aware `start_date`/`end_date` parameters in UK regulatory network downloads.

## [0.3.0] - Unreleased

### Added

#### New Data Sources
- **AirQo** - African cities air quality network (200+ sensors). Requires `AIRQO_API_KEY`.
- **Sensor.Community** - Global citizen science network (35,000+ sensors). No API key required.
- **EPA AirNow** - US EPA real-time data (USA, Canada, Mexico). Requires `AIRNOW_API_KEY`.
- **PurpleAir** - Global low-cost sensors (30,000+) with dual-channel QA/QC. Requires `PURPLEAIR_API_KEY`.

#### Metrics Module (`aeolus.metrics`)
- Calculate air quality indices: UK_DAQI, US_EPA, CHINA, WHO, EU_CAQI, INDIA_NAQI
- `aqi_summary()`, `aqi_timeseries()`, `aqi_check_who()` functions
- Automatic unit conversion (ppb ↔ µg/m³)

#### Visualisation Module (`aeolus.viz`)
- Publication-ready plots: time series, calendar heatmaps, diurnal patterns, boxplots, AQI cards
- Consistent colour scheme and typography

#### Other
- OpenAQ site discovery now fully implemented (search by country, city, bbox)
- [Documentation site](https://southlondonscientific.github.io/aeolus/) with full API reference and guides

### Changed
- OpenAQ migrated to official `openaq` Python SDK
- Consistent `bbox=(min_lon, min_lat, max_lon, max_lat)` format across all sources
- Portal metadata returns `site_code`/`site_name` (consistent with networks)
- `aeolus.portals.download()` parameter: `location_ids` → `sites`

### Breaking Changes

**Removed `aeolus.downloader` module** - Use the v0.2.0 API instead:
- `get_network_metadata()` → `aeolus.networks.get_metadata()`
- `download_regulatory_data()` → `aeolus.download()`
- `get_breathe_london_metadata()` → `aeolus.networks.get_metadata("BREATHE_LONDON")`

**Portal download parameter renamed** - Positional usage still works:
```python
# Keyword argument needs updating
aeolus.portals.download("OPENAQ", sites=ids, ...)  # was location_ids=
```

### Deprecated
- `aeolus.database_operations` module (removal in v0.4.0)
- `aeolus.meteorology` module (removal in v0.4.0)

## [0.2.0] - 2025-01-15

### Added
- OpenAQ data source (download only; metadata search was stub)
- Breathe London data source
- New unified API: `aeolus.download()`, `aeolus.networks`, `aeolus.portals`
- GitHub Actions workflow for automated releases

### Deprecated
- Legacy functions in `aeolus.downloader` (removed in v0.3.0)

## [0.1.0] - 2024-12-01

### Added
- Initial release
- UK regulatory networks: AURN, SAQN, WAQN, NI, AQE, LOCAL, LMAM
- Standardised data schema
