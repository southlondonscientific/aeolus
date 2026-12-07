# Aeolus: download UK and standardise air quality data
# Copyright (C) 2025 Ruaraidh Dobson, South London Scientific

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.

# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""
AirGradient Data Source.

AirGradient make open-source low-cost monitors (PM, CO2, TVOC/NOx indices,
and on the Open Air Max NO2 and O3 electrochemical cells). Their public API
splits in two:

- **Public monitors** (``/world/...``): about 3,000 monitors whose owners made
  them public. Current readings only, no token needed.
- **Your own place** (``/locations/...``): history and current readings for
  the monitors in the place that issued ``AIRGRADIENT_TOKEN``. History is not
  served for anyone else's monitors.

API Documentation: https://api.airgradient.com/public/docs/api/v1/
Token: https://app.airgradient.com/settings/place
"""

import json
import os
import warnings
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from importlib import resources
from logging import getLogger

import pandas as pd
import requests

from .._dates import to_utc
from ..decorators import retry_on_network_error
from ..registry import register_source
from ..schema import legacy_mirror
from ..transforms import add_column, compose, select_columns
from ..types import AeolusDataWarning, empty_data_frame, empty_metadata_frame

logger = getLogger(__name__)

AIRGRADIENT_API_BASE = "https://api.airgradient.com/public/api/v1"
TOKEN_ENV = "AIRGRADIENT_TOKEN"
TOKEN_URL = "https://app.airgradient.com/settings/place"

WORLD_CURRENT_PATH = "world/locations/measures/current"
PLACE_CURRENT_PATH = "locations/measures/current"

# Models whose /raw ``measureN`` gas channels have been identified (on SLS's
# own units, 2026-12-07). Other Open Air Max variants may wire them differently,
# so they get no gas measurands rather than possibly wrong ones.
VERIFIED_GAS_MODELS = frozenset({"O-M-1PPSTON-CE"})

# /raw returns the Open Air Max electrochemical channels as generic measureN
# fields; /current names them. Identified on O-M-1PPSTON-CE units, 2026-12-07.
OPEN_AIR_MAX_FIELD_MAP = {
    "measure0": "o3WorkingElectrode",    # mV
    "measure1": "o3AuxiliaryElectrode",  # mV
    "measure2": "no2WorkingElectrode",   # mV
    "measure3": "no2AuxiliaryElectrode",  # mV
    "measure4": "afeTemp_mV",            # raw mV, not degC
    "measure6": "no2",                   # ppb, AirGradient's conversion
    "measure14": "no2_ugm3",             # ug/m3, AirGradient's conversion (not emitted)
}

# Normalised measurands: (wide column, measurand, units, qa_code). PM2.5 is
# built separately from pm02_corrected, falling back to pm02.
_MELT = [
    ("pm01", "PM1", "ug/m3", "uncorrected"),
    ("pm10", "PM10", "ug/m3", "uncorrected"),
    ("no2", "NO2", "ppb", "manufacturer_conversion"),
    ("rco2", "CO2", "ppm", None),
    ("atmp", "Temperature", "C", None),
    ("rhum", "Humidity", "%", None),
]

RESOLUTIONS = ("hourly", "raw")

# /measures/raw serves at most a 2-day window per call.
RAW_MAX_WINDOW = timedelta(days=2)

# Status codes with which the API refuses a location the token cannot read.
_REFUSED = (401, 403, 422)

# Which measurand each current-reading field evidences, for site metadata.
_FIELD_MEASURANDS = {
    "pm01": "PM1", "pm02": "PM2.5", "pm10": "PM10",
    "rco2": "CO2", "atmp": "Temperature", "rhum": "Humidity",
}


# ============================================================================
# LOW-LEVEL API FUNCTIONS
# ============================================================================


def _get_api_token() -> str | None:
    """The place token from the environment, or None (public calls need none)."""
    token = os.getenv(TOKEN_ENV)
    return token.strip() if token and token.strip() else None


def _require_token() -> str:
    """The place token, or a ValueError that says how to get one."""
    token = _get_api_token()
    if not token:
        raise ValueError(
            f"AirGradient API token required for history and private monitors. "
            f"Set {TOKEN_ENV} in .env file. Get a place token at: {TOKEN_URL}"
        )
    return token


def _basic_iso(t: datetime) -> str:
    """ISO 8601 basic UTC, as the AirGradient API wants: 20261207T140000Z."""
    return to_utc(t).strftime("%Y%m%dT%H%M%SZ")


@retry_on_network_error
def _call_airgradient_api(path: str, params: dict | None = None, auth: bool = False):
    """
    GET one AirGradient endpoint and return its JSON.

    Args:
        path: Path below the API base, e.g. ``"world/locations/measures/current"``.
        params: Query parameters.
        auth: Add the place token (``?token=``). Public world endpoints don't need it.

    Raises:
        ValueError: ``auth`` is set but no token is configured.
        requests.HTTPError: The API returned an error status (5xx is retried).
    """
    params = dict(params or {})
    if auth:
        params["token"] = _require_token()
    response = requests.get(
        f"{AIRGRADIENT_API_BASE}/{path}",
        params=params,
        headers={"Accept": "application/json"},
        timeout=60,
    )
    response.raise_for_status()
    return response.json()


def _safe_error(e: Exception) -> str:
    """Describe *e* without leaking the token.

    The token travels in the query string and ``requests`` embeds the full URL
    in its exception messages. Our own errors carry no URL and keep their text.
    """
    if isinstance(e, requests.exceptions.RequestException):
        status = getattr(getattr(e, "response", None), "status_code", None)
        return f"{type(e).__name__}" + (f" (HTTP {status})" if status else "")
    return str(e)


# ============================================================================
# METADATA FETCHER
# ============================================================================


@lru_cache(maxsize=1)
def _tz_country_table() -> dict[str, str]:
    path = resources.files("aeolus") / "data" / "tz_country.json"
    return json.loads(path.read_text(encoding="utf-8"))


def rebuild_tz_country(zone_tab: str = "/usr/share/zoneinfo/zone.tab") -> int:
    """Regenerate the shipped ``data/tz_country.json`` (IANA timezone -> ISO 3166).

    AirGradient's public feed has a timezone per monitor but no country, so
    ``country=`` filters through this table. It is shipped (like the SOS
    mapping) because Windows has no zone.tab. Run from a source checkout:

        >>> from aeolus.sources.airgradient import rebuild_tz_country
        >>> rebuild_tz_country()

    Also folds in the ``tzdata.zi`` link lines beside *zone_tab*, so old
    names (Europe/Kiev, Asia/Calcutta) resolve. Returns the number of zones.
    """
    from pathlib import Path

    tab = Path(zone_tab)
    table: dict[str, str] = {}
    for line in tab.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or not line.strip():
            continue
        code, _coords, tz = line.split("\t")[:3]
        table[tz] = code
    links = tab.parent / "tzdata.zi"
    if links.exists():  # "L Target Alias"
        for line in links.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[0] == "L" and parts[1] in table:
                table.setdefault(parts[2], table[parts[1]])
    out = Path(__file__).resolve().parent.parent / "data" / "tz_country.json"
    out.write_text(json.dumps(dict(sorted(table.items())), indent=0) + "\n", encoding="utf-8")
    _tz_country_table.cache_clear()
    return len(table)


def _timezone_country(tz: str | None) -> str | None:
    """ISO 3166 alpha-2 country for an IANA timezone name, or None if unknown."""
    if not tz:
        return None
    return _tz_country_table().get(tz)


def _site_measurands(rec: dict, owned: bool) -> list[str]:
    found = [m for field, m in _FIELD_MEASURANDS.items() if rec.get(field) is not None]
    # Gases come only from the place endpoints: a public monitor you don't own has none
    if owned and rec.get("model") in VERIFIED_GAS_MODELS:
        found.append("NO2")
    return found


def _warn(message: str) -> None:
    logger.warning(message)
    warnings.warn(message, AeolusDataWarning, stacklevel=3)


def _current_records(include_private: bool) -> list[tuple[dict, bool]]:
    """(record, owned) pairs: public world list, then the token's place (which wins)."""
    return _current_records_with_status(include_private)[0]


def _current_records_with_status(include_private: bool) -> tuple[list[tuple[dict, bool]], str]:
    """As ``_current_records``, plus the place listing's outcome:
    ``"ok"``, ``"rejected"`` (token refused), ``"failed"`` or ``"skipped"``."""
    by_id: dict[int, tuple[dict, bool]] = {}
    place = "skipped"
    try:
        for rec in _call_airgradient_api(WORLD_CURRENT_PATH) or []:
            by_id[rec.get("locationId")] = (rec, False)
    except requests.RequestException as e:
        _warn(f"Failed to fetch the AirGradient public monitor list: {_safe_error(e)}")

    if include_private:
        if _get_api_token() is None:
            _warn(
                f"{TOKEN_ENV} not set: listing public AirGradient monitors only; "
                f"download() history needs a token ({TOKEN_URL})"
            )
        else:
            try:
                for rec in _call_airgradient_api(PLACE_CURRENT_PATH, auth=True) or []:
                    # The place endpoint omits timezone, placeId and public names:
                    # keep the public record's values where the place has none.
                    public = by_id.get(rec.get("locationId"), ({}, False))[0]
                    merged = {**public, **{k: v for k, v in rec.items() if v is not None}}
                    by_id[rec.get("locationId")] = (merged, True)
                place = "ok"
            except requests.HTTPError as e:
                if getattr(e.response, "status_code", None) in (401, 403):
                    place = "rejected"
                    _warn(f"{TOKEN_ENV} was rejected by AirGradient; check or renew it at {TOKEN_URL}")
                else:
                    place = "failed"
                    _warn(f"Failed to fetch your AirGradient place's monitors: {_safe_error(e)}")
            except requests.RequestException as e:
                place = "failed"
                _warn(f"Failed to fetch your AirGradient place's monitors: {_safe_error(e)}")
    return [v for k, v in by_id.items() if k is not None], place


def fetch_airgradient_metadata(
    bbox: tuple[float, float, float, float] | None = None,
    country: str | None = None,
    include_private: bool = True,
    location_ids: list[str] | None = None,
) -> pd.DataFrame:
    """
    List AirGradient monitors: every public one, plus your own place's when
    ``AIRGRADIENT_TOKEN`` is set (those may be private).

    The API has no server-side search, so the public list (~3,000 monitors,
    ~1.6 MB) is fetched whole and filtered here.

    Args:
        bbox: ``(min_lon, min_lat, max_lon, max_lat)``.
        country: ISO 3166 alpha-2 code (case-insensitive), derived from each
            monitor's timezone.
        include_private: Also list the token's own place (default True).
        location_ids: Keep only these location ids.

    Returns:
        pd.DataFrame: ``site_code`` (location id), ``site_name``, ``latitude``,
        ``longitude``, ``source_network``, ``measurands``, plus ``model``,
        ``firmware``, ``timezone``, ``country_code``, ``place_id``, ``owned``,
        ``offline``, ``last_seen``.

    Example:
        >>> sites = fetch_airgradient_metadata(bbox=(-0.5, 51.3, 0.3, 51.7))
    """
    pairs = _current_records(include_private)
    if not pairs:
        return empty_metadata_frame()

    df = pd.DataFrame(
        {
            "site_code": [str(r["locationId"]) for r, _ in pairs],
            "site_name": [r.get("publicLocationName") or r.get("locationName") for r, _ in pairs],
            "latitude": [r.get("latitude") for r, _ in pairs],
            "longitude": [r.get("longitude") for r, _ in pairs],
            "measurands": [_site_measurands(r, owned) for r, owned in pairs],
            "model": [r.get("model") for r, _ in pairs],
            "firmware": [r.get("firmwareVersion") for r, _ in pairs],
            "timezone": [r.get("timezone") for r, _ in pairs],
            "place_id": [r.get("placeId") for r, _ in pairs],
            "owned": [owned for _, owned in pairs],
            "offline": [bool(r.get("offline")) for r, _ in pairs],
            "last_seen": [r.get("timestamp") for r, _ in pairs],
        }
    )
    df = _create_metadata_normaliser()(df)

    if location_ids is not None:
        df = df[df["site_code"].isin({str(s) for s in location_ids})]
    if bbox is not None:
        min_lon, min_lat, max_lon, max_lat = bbox
        df = df[
            df["longitude"].between(min_lon, max_lon) & df["latitude"].between(min_lat, max_lat)
        ]
    if country is not None:
        # Your own monitors may carry no timezone (private, or no location set):
        # keep those rather than silently dropping them.
        unknown_own = df["owned"].astype(bool) & df["country_code"].isna()
        df = df[(df["country_code"] == country.upper()) | unknown_own]
    return df.reset_index(drop=True)


def _create_metadata_normaliser():
    """Types, country and network label for AirGradient site metadata."""

    def convert(df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df["latitude"] = pd.to_numeric(df["latitude"], errors="coerce")
        df["longitude"] = pd.to_numeric(df["longitude"], errors="coerce")
        df["last_seen"] = pd.to_datetime(df["last_seen"], utc=True, errors="coerce")
        return df

    return compose(
        convert,
        add_column("country_code", lambda df: df["timezone"].map(_timezone_country)),
        add_column("source_network", "AIRGRADIENT"),
    )


# ============================================================================
# SCHEMA NORMALISATION
# ============================================================================


def _flatten_raw_records(records: list[dict], site_code: str, model: str | None) -> pd.DataFrame:
    """
    Wide frame from /raw (or /current) records for one location.

    Nested ``channel1``/``channel2`` PM become ``pm02_ch1``/``pm02_ch2``; the
    Open Air Max ``measureN`` gas fields are renamed only for models in
    ``VERIFIED_GAS_MODELS`` (others keep ``measureN``, unmapped).
    """
    if not records:
        return pd.DataFrame(columns=["site_code", "timestamp"])
    rows = []
    for rec in records:
        row = {k: v for k, v in rec.items() if k not in ("channel1", "channel2")}
        for n in (1, 2):
            row[f"pm02_ch{n}"] = (rec.get(f"channel{n}") or {}).get("pm02")
        rows.append(row)
    df = pd.DataFrame(rows)
    if model in VERIFIED_GAS_MODELS:
        df = df.rename(columns=OPEN_AIR_MAX_FIELD_MAP)
    else:  # /current names gas fields outright; unverified models emit none
        df = df.drop(columns=["no2"], errors="ignore")
    df["site_code"] = str(site_code)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
    return df


def _melt(df: pd.DataFrame) -> pd.DataFrame:
    """Wide records -> long rows with value, units and qa_code; nulls dropped."""
    parts = []
    def numeric(column: str) -> pd.Series:
        if column not in df.columns:
            return pd.Series(float("nan"), index=df.index)
        return pd.to_numeric(df[column], errors="coerce")

    if "pm02_corrected" in df.columns or "pm02" in df.columns:
        corrected, plain = numeric("pm02_corrected"), numeric("pm02")
        parts.append(pd.DataFrame({
            "site_code": df["site_code"], "timestamp": df["timestamp"],
            "measurand": "PM2.5", "units": "ug/m3",
            "value": corrected.fillna(plain),
            "qa_code": corrected.notna().map({True: "corrected", False: "uncorrected"}),
        }))
    for column, measurand, units, qa in _MELT:
        if column not in df.columns:
            continue
        parts.append(pd.DataFrame({
            "site_code": df["site_code"], "timestamp": df["timestamp"],
            "measurand": measurand, "units": units,
            "value": numeric(column),
            "qa_code": qa,
        }))
    if not parts:
        return pd.DataFrame()
    long = pd.concat(parts, ignore_index=True)
    long = long[long["value"].notna() & long["timestamp"].notna()]
    long["qa_code"] = long["qa_code"].astype(object).where(long["qa_code"].notna(), None)
    return long.reset_index(drop=True)


def _hourly(long: pd.DataFrame) -> pd.DataFrame:
    """Mean per interval-start hour. An hour with any corrected PM2.5 uses only those."""
    long = long.assign(date_time=long["timestamp"].dt.floor("h"))
    keys = ["site_code", "measurand", "units", "date_time"]
    is_corrected = long["qa_code"].eq("corrected")
    has_corrected = is_corrected.groupby([long[k] for k in keys]).transform("any")
    long = long[~((long["measurand"] == "PM2.5") & has_corrected & ~is_corrected)]
    out = long.groupby(keys, as_index=False).agg(
        value=("value", "mean"), qa_code=("qa_code", "first")
    )
    out["qa_code"] = out["qa_code"].astype(object).where(out["qa_code"].notna(), None)
    return out


def create_airgradient_normaliser(resolution: str = "hourly"):
    """
    Normaliser from the wide records of ``_flatten_raw_records`` to the adapter
    schema (plus ``qa_code``).

    Args:
        resolution: ``"hourly"`` (default) means each hour into an interval-start
            bin; ``"raw"`` keeps one row per ~3-minute record.

    Emitted: PM2.5 (``pm02_corrected``, else ``pm02``), PM1, PM10, NO2 (ppb,
    verified gas models only), CO2, Temperature, Humidity. O3 is not emitted
    (no factory calibration yet); TVOC/NOx indices, counts and voltages stay
    in ``raw=True`` output.
    """
    if resolution not in RESOLUTIONS:
        raise ValueError(f"resolution must be one of {RESOLUTIONS}, not {resolution!r}")

    pipeline = compose(
        add_column("ratification", lambda df: legacy_mirror("AIRGRADIENT", df["qa_code"])),
        add_column("source_network", "AIRGRADIENT"),
        add_column("created_at", lambda df: datetime.now(timezone.utc)),
        select_columns(
            "site_code", "date_time", "measurand", "value", "units",
            "source_network", "ratification", "created_at", "qa_code",
            require_all=True,
        ),
    )

    def normalise(df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return empty_data_frame(qa=True)
        long = _melt(df)
        if long.empty:
            return empty_data_frame(qa=True)
        if resolution == "hourly":
            long = _hourly(long)
        else:
            long = long.rename(columns={"timestamp": "date_time"})
        return pipeline(long.reset_index(drop=True))

    return normalise


# ============================================================================
# DATA FETCHER
# ============================================================================


def _windows(start: datetime, end: datetime):
    start, end = to_utc(start), to_utc(end)
    while start < end:
        stop = min(start + RAW_MAX_WINDOW, end)
        yield start, stop
        start = stop


def _not_in_place(site: str) -> str:
    return (
        f"AirGradient only serves history for monitors in your token's place; "
        f"skipping site {site}"
    )


def _site_records(site: str, start: datetime, end: datetime) -> list[dict] | None:
    """Every /raw record for *site* in [start, end); None if the API refused the site.

    A window that fails for another reason (5xx after retries, 429, timeout) is
    skipped and the rest kept; one warning per site names how many failed.
    """
    path = f"locations/{site}/measures/raw"
    windows = list(_windows(start, end))
    records: list[dict] = []
    failed: list[tuple[datetime, datetime, str]] = []
    for a, b in windows:
        try:
            params = {"from": _basic_iso(a), "to": _basic_iso(b)}
            records.extend(_call_airgradient_api(path, params, auth=True) or [])
        except requests.HTTPError as e:
            status = getattr(e.response, "status_code", None)
            if status == 404:  # "no data available" for this window
                continue
            if status in _REFUSED:
                _warn(_not_in_place(site))
                return None
            failed.append((a, b, _safe_error(e)))
        except requests.RequestException as e:
            failed.append((a, b, _safe_error(e)))
    if failed:
        a, b, why = failed[0]
        _warn(
            f"AirGradient history for site {site} is incomplete: {len(failed)} of "
            f"{len(windows)} 2-day windows failed (first {a:%Y-%m-%d}..{b:%Y-%m-%d}: {why})"
        )
    return records


def fetch_airgradient_data(
    sites: list[str],
    start_date: datetime,
    end_date: datetime,
    raw: bool = False,
    resolution: str = "hourly",
) -> pd.DataFrame:
    """
    Fetch history for AirGradient monitors in your token's place.

    AirGradient serves history only to the place that owns a monitor, so this
    needs ``AIRGRADIENT_TOKEN``; public monitors elsewhere give current
    readings only (see ``aeolus.get_current``).

    Data comes from ``/measures/raw`` (~3-minute records) in 2-day chunks: the
    5-minute ``/past`` endpoint drops the gas channels.

    Args:
        sites: AirGradient location ids (``site_code`` from ``find_sites``).
        start_date: Start of the range (inclusive).
        end_date: End of the range (exclusive).
        raw: Return the wide records (every field, Open Air Max gas channels
            renamed, ``pm02_ch1``/``pm02_ch2``) instead of the normalised
            long frame. For calibration and colocation work.
        resolution: ``"hourly"`` (default, interval-start means) or ``"raw"``.

    Returns:
        pd.DataFrame: The adapter schema plus ``qa_code`` (or wide, if ``raw``).

    Example:
        >>> from datetime import datetime
        >>> df = fetch_airgradient_data(["216915"], datetime(2026, 12, 1), datetime(2026, 12, 8))
    """
    normaliser = create_airgradient_normaliser(resolution)  # validates resolution

    def empty() -> pd.DataFrame:
        return pd.DataFrame(columns=["site_code", "timestamp"]) if raw else empty_data_frame(qa=True)

    try:
        _require_token()
    except ValueError as e:
        _warn(str(e))
        return empty()

    pairs, place = _current_records_with_status(include_private=True)
    if place == "rejected":  # every /raw call would be refused too
        return empty()
    known = {str(r["locationId"]): (r.get("model"), owned) for r, owned in pairs}

    frames = []
    warned_models: set[str] = set()
    for site in (str(s) for s in sites):
        model, owned = known.get(site, (None, None))
        if place == "ok" and owned is False:
            _warn(_not_in_place(site))
            continue
        if model and model.startswith("O-M-") and model not in VERIFIED_GAS_MODELS:
            if model not in warned_models:
                warned_models.add(model)
                _warn(
                    f"AirGradient gas fields are unverified for model {model}: no gas "
                    f"measurands emitted; they are available unmapped with raw=True"
                )
        logger.info(f"Fetching AirGradient history for site {site}...")
        records = _site_records(site, start_date, end_date)
        if records is None:
            continue
        if not records:
            logger.warning(f"No AirGradient data returned for site {site}")
            continue
        frames.append(_flatten_raw_records(records, site, model))

    if not frames:
        return empty()
    wide = (
        pd.concat(frames, ignore_index=True)
        .drop_duplicates(["site_code", "timestamp"], keep="last")
        .sort_values(["site_code", "timestamp"])
        .reset_index(drop=True)
    )
    return wide if raw else normaliser(wide)


# ============================================================================
# CURRENT READINGS
# ============================================================================


def fetch_airgradient_latest(sites: list[str]) -> pd.DataFrame:
    """
    Latest reading for each site: any public monitor without a token, and
    your own place's monitors (including private ones, and with NO2 for the
    verified Open Air Max model) when ``AIRGRADIENT_TOKEN`` is set.

    One call for the public list, one for the place when a token is set, and
    one per owned Open Air Max (the only endpoint with gas fields).
    ``date_time`` is the reading's own timestamp, not an hour bin.
    """
    has_token = _get_api_token() is not None
    pairs, _ = _current_records_with_status(include_private=has_token)
    by_id = {str(r["locationId"]): r for r, _owned in pairs}

    wanted = [str(s) for s in sites]
    owned_ids = {str(r["locationId"]) for r, owned in pairs if owned}
    for site in wanted:
        # Only the per-location endpoint carries the named gas fields
        if site in owned_ids and by_id[site].get("model") in VERIFIED_GAS_MODELS:
            try:
                detail = _call_airgradient_api(f"locations/{site}/measures/current", auth=True)
                by_id[site] = {**by_id[site], **{k: v for k, v in (detail or {}).items() if v is not None}}
            except requests.RequestException as e:
                logger.warning(f"AirGradient gas readings unavailable for site {site}: {_safe_error(e)}")
    missing = [s for s in wanted if s not in by_id]
    if missing:
        hint = "" if has_token else f"; private monitors need {TOKEN_ENV}"
        _warn(f"No current AirGradient reading for site(s) {', '.join(missing)}{hint}")

    frames = [
        _flatten_raw_records([by_id[s]], s, by_id[s].get("model"))
        for s in wanted if s in by_id
    ]
    if not frames:
        return empty_data_frame(qa=True)
    return create_airgradient_normaliser("raw")(pd.concat(frames, ignore_index=True))


# ============================================================================
# SOURCE REGISTRATION
# ============================================================================

register_source(
    "AIRGRADIENT",
    {
        "type": "portal",
        "name": "AirGradient",
        "fetch_metadata": fetch_airgradient_metadata,
        "fetch_data": fetch_airgradient_data,
        "normalise": create_airgradient_normaliser(),
        "fetch_latest": fetch_airgradient_latest,
        "requires_api_key": True,
        "bbox_aware": True,
        "default_measurands": ["PM1", "PM2.5", "PM10"],
        "status": "experimental",
        "status_note": (
            "History needs AIRGRADIENT_TOKEN and covers your own place only; "
            "gas fields verified for O-M-1PPSTON-CE only."
        ),
    },
)
