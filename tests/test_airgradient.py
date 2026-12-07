"""
Tests for the AirGradient data source.

Public monitors (world endpoints) need no token; history and own-place
current readings need AIRGRADIENT_TOKEN. HTTP is mocked with ``responses``;
the live tests at the bottom are marked ``live``.
"""

import os
import warnings
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
import requests
import responses
from responses import matchers

from aeolus.sources.airgradient import (
    AIRGRADIENT_API_BASE,
    _basic_iso,
    _call_airgradient_api,
    _require_token,
    _safe_error,
    _flatten_raw_records,
    _timezone_country,
    create_airgradient_normaliser,
    fetch_airgradient_data,
    fetch_airgradient_latest,
    fetch_airgradient_metadata,
)
import aeolus
from aeolus.registry import get_source
from aeolus.schema import finalise_data_frame
from aeolus.types import AeolusDataWarning, empty_data_frame

WORLD_URL = f"{AIRGRADIENT_API_BASE}/world/locations/measures/current"
PLACE_CURRENT_URL = f"{AIRGRADIENT_API_BASE}/locations/measures/current"
LONDON_BBOX = (-0.5, 51.3, 0.3, 51.7)

UTC = timezone.utc

# Captured at import (conftest has loaded .env); the autouse fixture below then
# hides it from every mocked test. Only the live tests put it back.
_REAL_TOKEN = os.environ.get("AIRGRADIENT_TOKEN")


@pytest.fixture(autouse=True)
def _no_real_token(monkeypatch):
    """conftest loads .env; never let a real token reach a mocked test."""
    monkeypatch.delenv("AIRGRADIENT_TOKEN", raising=False)


# ============================================================================
# Low-level API client
# ============================================================================


class TestCallAirGradientApi:
    @responses.activate
    def test_public_call_sends_no_token(self, monkeypatch):
        monkeypatch.setenv("AIRGRADIENT_TOKEN", "test_token_123")
        responses.add(responses.GET, f"{AIRGRADIENT_API_BASE}/ping", json={}, status=200)

        _call_airgradient_api("ping")

        assert "token=" not in responses.calls[0].request.url

    @responses.activate
    def test_auth_call_adds_token(self, monkeypatch):
        monkeypatch.setenv("AIRGRADIENT_TOKEN", "test_token_123")
        responses.add(responses.GET, f"{AIRGRADIENT_API_BASE}/place", json={}, status=200)

        _call_airgradient_api("place", auth=True)

        assert "token=test_token_123" in responses.calls[0].request.url

    def test_require_token_message(self):
        with pytest.raises(ValueError, match="AIRGRADIENT_TOKEN") as err:
            _require_token()
        assert "https://app.airgradient.com/settings/place" in str(err.value)

    def test_basic_iso(self):
        assert _basic_iso(datetime(2026, 12, 7, 14, 0, tzinfo=UTC)) == "20261207T140000Z"
        assert _basic_iso(datetime(2026, 12, 7, 14, 0)) == "20261207T140000Z"

    def test_safe_error_hides_token(self):
        class _Resp:
            status_code = 500

        err = requests.HTTPError(
            "500 Server Error for url: https://x/?token=SECRET", response=_Resp()
        )
        text = _safe_error(err)
        assert "SECRET" not in text
        assert "HTTP 500" in text

    @responses.activate
    def test_500_retried_then_raises(self, monkeypatch):
        monkeypatch.setenv("AIRGRADIENT_TOKEN", "test_token_123")
        responses.add(responses.GET, f"{AIRGRADIENT_API_BASE}/place", status=500)

        with pytest.raises(requests.HTTPError):
            _call_airgradient_api("place", auth=True)
        assert len(responses.calls) == 3


# ============================================================================
# Fixtures modelled on real payloads (2026-12-07)
# ============================================================================


def _world_record(location_id, name, lat, lon, tz, model, **over):
    rec = {
        "locationId": location_id, "locationName": name, "publicLocationName": name,
        "latitude": lat, "longitude": lon, "offline": False,
        "pm01": 12.3, "pm02": 21.2, "pm10": 22.7, "pm003Count": 801,
        "atmp": 22.2, "rhum": 82, "rco2": 486, "tvoc": 83.8, "wifi": -61,
        "timestamp": "2026-12-07T14:43:24.000Z", "tvocIndex": 89, "noxIndex": 5,
        "heatindex": 22, "placeId": 6, "publicPlaceName": None, "publicPlaceUrl": None,
        "publicContributorName": None, "timezone": tz, "model": model,
        "firmwareVersion": "3.7.0",
    }
    rec.update(over)
    return rec


@pytest.fixture
def mock_world_response():
    return [
        _world_record(1001, "Peckham Rye", 51.465, -0.069, "Europe/London", "O-1PST"),
        _world_record(
            89, "Prem Tinsulanonda International School 1", 18.96255421231335,
            98.91562786546136, "Asia/Bangkok", "I-9PSL-DE",
        ),
        _world_record(
            216915, "SLS A", 51.47, -0.07, "Europe/London", "O-M-1PPSTON-CE", placeId=33532,
        ),
    ]


def _place_record(location_id, serial, lat, lon):
    """Shape of /locations/measures/current as served live (2026-12-07): no timezone,
    placeId or public name, no gas fields, and coordinates can be null."""
    rec = _world_record(location_id, serial, lat, lon, None, "O-M-1PPSTON-CE",
                        publicLocationName=None, placeId=None)
    for k in ("heatindex", "publicPlaceName", "publicPlaceUrl", "publicContributorName", "offline"):
        rec.pop(k)
    rec.update({"pm02_corrected": 20.0, "serialno": serial, "locationType": "outdoor"})
    return rec


@pytest.fixture
def mock_place_current_response():
    return [
        _place_record(216915, "588c8135a058", 51.477, -0.053),
        _place_record(216916, "588c81402118", None, None),
    ]


@pytest.fixture
def mock_location_current_216915():
    """/locations/216915/measures/current: the only current endpoint with named gas fields."""
    rec = _place_record(216915, "588c8135a058", 51.477, -0.053)
    rec.update({"no2": 14.2, "no2WorkingElectrode": 260.1, "no2AuxiliaryElectrode": 251.3,
                "o3WorkingElectrode": 310.0, "o3AuxiliaryElectrode": 296.0})
    return rec


# ============================================================================
# Metadata
# ============================================================================


class TestFetchAirGradientMetadata:
    @responses.activate
    def test_world_only_without_token(self, mock_world_response):
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)

        with pytest.warns(AeolusDataWarning, match="AIRGRADIENT_TOKEN"):
            df = fetch_airgradient_metadata()

        assert len(df) == 3
        assert not df["owned"].any()
        assert len(responses.calls) == 1

    @responses.activate
    def test_union_with_place_when_token_set(
        self, mock_world_response, mock_place_current_response, monkeypatch
    ):
        monkeypatch.setenv("AIRGRADIENT_TOKEN", "test_token_123")
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)
        responses.add(responses.GET, PLACE_CURRENT_URL, json=mock_place_current_response)

        df = fetch_airgradient_metadata()

        assert len(df) == 4
        assert (df["site_code"] == "216915").sum() == 1
        owned = df.set_index("site_code")["owned"]
        assert owned["216915"] and owned["216916"]
        assert not owned["1001"]
        assert df.set_index("site_code").loc["216916", "site_name"] == "588c81402118"

    @responses.activate
    def test_owned_site_takes_public_fields_and_passes_country_filter(
        self, mock_world_response, mock_place_current_response, monkeypatch
    ):
        """The place endpoint has no timezone: a public own monitor borrows it from the
        world list, and an own monitor whose country is unknown is kept by country=."""
        monkeypatch.setenv("AIRGRADIENT_TOKEN", "test_token_123")
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)
        responses.add(responses.GET, PLACE_CURRENT_URL, json=mock_place_current_response)

        df = fetch_airgradient_metadata(country="GB").set_index("site_code")

        assert {"1001", "216915", "216916"} <= set(df.index)
        assert df.loc["216915", "timezone"] == "Europe/London"
        assert df.loc["216915", "country_code"] == "GB"
        assert df.loc["216915", "site_name"] == "SLS A"
        assert df.loc["216915", "owned"]
        assert pd.isna(df.loc["216916", "country_code"])
        assert "89" not in df.index

    @responses.activate
    def test_owned_site_without_country_kept_for_any_country(
        self, mock_world_response, mock_place_current_response, monkeypatch
    ):
        monkeypatch.setenv("AIRGRADIENT_TOKEN", "test_token_123")
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)
        responses.add(responses.GET, PLACE_CURRENT_URL, json=mock_place_current_response)

        df = fetch_airgradient_metadata(country="TH")

        # 216915 is known to be GB and is dropped; 216916 has no location at all
        assert set(df["site_code"]) == {"89", "216916"}

    @responses.activate
    def test_place_failure_keeps_world_rows(self, mock_world_response, monkeypatch):
        monkeypatch.setenv("AIRGRADIENT_TOKEN", "test_token_123")
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)
        responses.add(responses.GET, PLACE_CURRENT_URL, status=500)

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            df = fetch_airgradient_metadata()

        assert len(df) == 3
        assert caught
        assert all("test_token_123" not in str(w.message) for w in caught)

    @responses.activate
    def test_bbox_filter(self, mock_world_response):
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)

        with pytest.warns(AeolusDataWarning):
            df = fetch_airgradient_metadata(bbox=LONDON_BBOX)

        assert set(df["site_code"]) == {"1001", "216915"}

    @responses.activate
    def test_country_filter(self, mock_world_response):
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)

        with pytest.warns(AeolusDataWarning):
            gb = fetch_airgradient_metadata(country="GB")
            th = fetch_airgradient_metadata(country="th")

        assert set(gb["site_code"]) == {"1001", "216915"}
        assert set(th["site_code"]) == {"89"}
        assert set(gb["country_code"]) == {"GB"}

    @responses.activate
    def test_measurands_include_no2_only_for_verified_model(
        self, mock_world_response, mock_place_current_response, monkeypatch
    ):
        monkeypatch.setenv("AIRGRADIENT_TOKEN", "test_token_123")
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)
        responses.add(responses.GET, PLACE_CURRENT_URL, json=mock_place_current_response)

        df = fetch_airgradient_metadata().set_index("site_code")

        assert "NO2" in df.loc["216915", "measurands"]
        assert "NO2" not in df.loc["1001", "measurands"]
        assert {"PM1", "PM2.5", "PM10", "CO2", "Temperature", "Humidity"} <= set(
            df.loc["1001", "measurands"]
        )

    @responses.activate
    def test_public_gas_monitor_not_owned_lists_no_no2(self, mock_world_response):
        """The public list has no gas fields and history is refused: NO2 can't be fetched."""
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)

        with pytest.warns(AeolusDataWarning):
            df = fetch_airgradient_metadata().set_index("site_code")

        assert not df.loc["216915", "owned"]
        assert "NO2" not in df.loc["216915", "measurands"]

    @responses.activate
    def test_location_ids_filter(self, mock_world_response):
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)

        with pytest.warns(AeolusDataWarning):
            df = fetch_airgradient_metadata(location_ids=["89"])

        assert list(df["site_code"]) == ["89"]

    @responses.activate
    def test_world_failure_returns_empty_metadata(self):
        responses.add(responses.GET, WORLD_URL, status=500)

        with pytest.warns(AeolusDataWarning):
            df = fetch_airgradient_metadata()

        assert df.empty
        assert "site_code" in df.columns

    def test_timezone_country(self):
        assert _timezone_country("Europe/London") == "GB"
        assert _timezone_country(None) is None
        assert _timezone_country("Mars/Base") is None


# ============================================================================
# /raw records and the normaliser
# ============================================================================


def _raw_record(ts, pm02_corrected=None, pm02=12.0, null_pm=False, no2=14.2):
    """One Open Air Max /raw record: gases as measureN, PM channels nested."""
    rec = {
        "timestamp": ts, "serialno": "588c8135a058", "model": "O-M-1PPSTON-CE",
        "pm01": 8.0, "pm02": pm02, "pm10": 15.0, "pm003Count": 800,
        "atmp": 9.5, "rhum": 85, "rco2": 420, "tvoc": 80.0, "tvocIndex": 100,
        "noxIndex": 1, "wifi": -70, "batteryVoltage": 11.6, "panelVoltage": 0.0,
        "measure0": 572.1, "measure1": 520.9, "measure2": 317.9, "measure3": 325.2,
        "measure4": 2499.1, "measure6": no2, "measure14": no2 * 1.9125,
        "channel1": {"pm02": 11.0}, "channel2": {"pm02": 13.0},
    }
    if pm02_corrected is not None:
        rec["pm02_corrected"] = pm02_corrected
    if null_pm:
        for k in ("pm01", "pm02", "pm10"):
            rec[k] = None
        rec["channel1"] = rec["channel2"] = None
    return rec


@pytest.fixture
def mock_raw_records():
    return [
        _raw_record("2026-12-07T14:01:00.000Z", pm02_corrected=10.0, no2=10.0),
        _raw_record("2026-12-07T14:04:00.000Z", pm02_corrected=14.0, no2=20.0),
        _raw_record("2026-12-07T14:58:00.000Z", pm02=21.0, no2=30.0),
        _raw_record("2026-12-07T15:02:00.000Z", null_pm=True, no2=40.0),
    ]


def _rows(df, measurand):
    return df[df["measurand"] == measurand].sort_values("date_time").reset_index(drop=True)


class TestAirGradientNormaliser:
    def test_flatten_maps_gas_fields_for_verified_model(self, mock_raw_records):
        wide = _flatten_raw_records(mock_raw_records, "216915", "O-M-1PPSTON-CE")

        assert {"no2", "o3WorkingElectrode", "no2_ugm3", "pm02_ch1", "pm02_ch2"} <= set(wide.columns)
        assert "measure6" not in wide.columns
        assert set(wide["site_code"]) == {"216915"}
        assert str(wide["timestamp"].dt.tz) == "UTC"

    def test_flatten_leaves_measureN_for_unverified_model(self, mock_raw_records):
        wide = _flatten_raw_records(mock_raw_records, "1", "O-M-OTHER")

        assert "measure6" in wide.columns
        assert "no2" not in wide.columns

    def test_hourly_bins_are_interval_start(self, mock_raw_records):
        wide = _flatten_raw_records(mock_raw_records, "216915", "O-M-1PPSTON-CE")
        out = create_airgradient_normaliser()(wide)

        times = list(_rows(out, "NO2")["date_time"])
        assert times == [
            pd.Timestamp("2026-12-07 14:00", tz="UTC"),
            pd.Timestamp("2026-12-07 15:00", tz="UTC"),
        ]
        assert list(_rows(out, "PM2.5")["date_time"]) == [pd.Timestamp("2026-12-07 14:00", tz="UTC")]

    def test_hourly_mean_value(self, mock_raw_records):
        wide = _flatten_raw_records(mock_raw_records, "216915", "O-M-1PPSTON-CE")
        out = create_airgradient_normaliser()(wide)

        assert list(_rows(out, "NO2")["value"]) == pytest.approx([20.0, 40.0])
        pm25 = _rows(out, "PM2.5")
        # An hour with corrected values averages only those: (10 + 14) / 2
        assert pm25.loc[0, "value"] == pytest.approx(12.0)
        assert pm25.loc[0, "qa_code"] == "corrected"

    def test_hour_with_no_corrected_value_is_uncorrected(self):
        recs = [_raw_record("2026-12-07T16:10:00.000Z", pm02=5.0),
                _raw_record("2026-12-07T16:20:00.000Z", pm02=7.0)]
        out = create_airgradient_normaliser()(_flatten_raw_records(recs, "1", "O-1PST"))

        pm25 = _rows(out, "PM2.5")
        assert pm25.loc[0, "value"] == pytest.approx(6.0)
        assert pm25.loc[0, "qa_code"] == "uncorrected"

    def test_pm25_falls_back_to_uncorrected(self, mock_raw_records):
        wide = _flatten_raw_records(mock_raw_records, "216915", "O-M-1PPSTON-CE")
        out = create_airgradient_normaliser("raw")(wide)

        pm25 = _rows(out, "PM2.5").set_index("date_time")
        assert pm25.loc[pd.Timestamp("2026-12-07 14:01", tz="UTC"), "qa_code"] == "corrected"
        late = pm25.loc[pd.Timestamp("2026-12-07 14:58", tz="UTC")]
        assert late["qa_code"] == "uncorrected"
        assert late["value"] == pytest.approx(21.0)

    def test_all_null_record_yields_no_pm_rows(self, mock_raw_records):
        wide = _flatten_raw_records(mock_raw_records, "216915", "O-M-1PPSTON-CE")
        out = create_airgradient_normaliser("raw")(wide)

        at_1502 = out[out["date_time"] == pd.Timestamp("2026-12-07 15:02", tz="UTC")]
        assert not at_1502["measurand"].isin(["PM1", "PM2.5", "PM10"]).any()
        assert at_1502["value"].notna().all()

    def test_units_and_no_o3(self, mock_raw_records):
        wide = _flatten_raw_records(mock_raw_records, "216915", "O-M-1PPSTON-CE")
        out = create_airgradient_normaliser()(wide)

        assert set(out["units"]) <= {"ug/m3", "ppb", "ppm", "C", "%"}
        assert "O3" not in set(out["measurand"])
        assert set(_rows(out, "NO2")["units"]) == {"ppb"}
        assert set(_rows(out, "NO2")["qa_code"]) == {"manufacturer_conversion"}
        assert set(_rows(out, "CO2")["units"]) == {"ppm"}

    def test_unknown_resolution_rejected(self):
        with pytest.raises(ValueError, match="resolution"):
            create_airgradient_normaliser("daily")

    def test_empty_input_returns_conformant_empty(self):
        out = create_airgradient_normaliser()(pd.DataFrame(columns=["site_code", "timestamp"]))

        assert out.empty
        assert list(out.columns) == list(empty_data_frame(qa=True).columns)

    def test_finalised_qa_tier(self, mock_raw_records):
        wide = _flatten_raw_records(mock_raw_records, "216915", "O-M-1PPSTON-CE")
        public = finalise_data_frame(create_airgradient_normaliser()(wide), "AIRGRADIENT")

        assert set(_rows(public, "PM2.5")["qa_tier"]) == {"lcs_factory_only"}
        assert set(_rows(public, "Temperature")["qa_tier"]) == {"unknown"}
        assert set(public["network"]) == {"AIRGRADIENT"}


# ============================================================================
# History
# ============================================================================


def _raw_url(site):
    return f"{AIRGRADIENT_API_BASE}/locations/{site}/measures/raw"


def _window(frm, to, token="test_token_123"):
    return [matchers.query_param_matcher({"from": frm, "to": to, "token": token})]


@pytest.fixture
def owned_place(mock_world_response, mock_place_current_response, monkeypatch):
    """Token set; world list + own place (216915, 216916) mocked."""
    monkeypatch.setenv("AIRGRADIENT_TOKEN", "test_token_123")
    responses.add(responses.GET, WORLD_URL, json=mock_world_response)
    responses.add(responses.GET, PLACE_CURRENT_URL, json=mock_place_current_response)


START, END = datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 12, 6, tzinfo=UTC)


class TestFetchAirGradientData:
    @responses.activate
    def test_five_day_range_makes_three_chunk_calls(self, owned_place):
        for frm, to, ts in [
            ("20261201T000000Z", "20261203T000000Z", "2026-12-02T10:00:00.000Z"),
            ("20261203T000000Z", "20261205T000000Z", "2026-12-04T10:00:00.000Z"),
            ("20261205T000000Z", "20261206T000000Z", "2026-12-05T10:00:00.000Z"),
        ]:
            responses.add(responses.GET, _raw_url(216915), json=[_raw_record(ts)],
                          match=_window(frm, to))

        out = fetch_airgradient_data(["216915"], START, END)

        raw_calls = [c for c in responses.calls if "/measures/raw" in c.request.url]
        assert len(raw_calls) == 3
        assert len(_rows(out, "NO2")) == 3

    @responses.activate
    def test_404_chunk_is_skipped_silently(self, owned_place):
        responses.add(responses.GET, _raw_url(216915), json=[_raw_record("2026-12-02T10:00:00.000Z")],
                      match=_window("20261201T000000Z", "20261203T000000Z"))
        responses.add(responses.GET, _raw_url(216915), status=404,
                      json={"message": "no data available"},
                      match=_window("20261203T000000Z", "20261205T000000Z"))
        responses.add(responses.GET, _raw_url(216915), json=[_raw_record("2026-12-05T10:00:00.000Z")],
                      match=_window("20261205T000000Z", "20261206T000000Z"))

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            out = fetch_airgradient_data(["216915"], START, END)

        assert len(_rows(out, "NO2")) == 2
        assert not [w for w in caught if issubclass(w.category, AeolusDataWarning)]

    @responses.activate
    def test_public_site_not_in_place_warns_and_skips(self, owned_place):
        responses.add(responses.GET, _raw_url(216915), json=[_raw_record("2026-12-02T10:00:00.000Z")])

        with pytest.warns(AeolusDataWarning, match=r"token's place.*89"):
            out = fetch_airgradient_data(["89", "216915"], START, END)

        assert set(out["site_code"]) == {"216915"}
        assert not [c for c in responses.calls if "/locations/89/" in c.request.url]

    @responses.activate
    def test_unknown_site_refused_by_api_warns_and_skips(self, owned_place):
        responses.add(responses.GET, _raw_url(555), status=422,
                      json={"errors": [{"msg": "Invalid value"}]})
        responses.add(responses.GET, _raw_url(216915), json=[_raw_record("2026-12-02T10:00:00.000Z")])

        with pytest.warns(AeolusDataWarning, match=r"token's place.*555"):
            out = fetch_airgradient_data(["555", "216915"], START, END)

        assert set(out["site_code"]) == {"216915"}
        assert len([c for c in responses.calls if "/locations/555/" in c.request.url]) == 1

    def test_missing_token_returns_empty_with_actionable_warning(self):
        with pytest.warns(AeolusDataWarning, match="AIRGRADIENT_TOKEN"):
            out = fetch_airgradient_data(["216915"], START, END)

        assert out.empty
        assert list(out.columns) == list(empty_data_frame(qa=True).columns)

    @responses.activate
    def test_raw_true_returns_wide_frame(self, owned_place):
        # Both chunks return the boundary record: it must appear once
        edge = _raw_record("2026-12-03T00:00:00.000Z")
        responses.add(responses.GET, _raw_url(216915), json=[_raw_record("2026-12-02T10:00:00.000Z"), edge],
                      match=_window("20261201T000000Z", "20261203T000000Z"))
        responses.add(responses.GET, _raw_url(216915), json=[edge],
                      match=_window("20261203T000000Z", "20261204T000000Z"))

        wide = fetch_airgradient_data(["216915"], START, datetime(2026, 12, 4, tzinfo=UTC), raw=True)

        assert {"no2WorkingElectrode", "pm02_ch2", "timestamp", "site_code"} <= set(wide.columns)
        assert len(wide) == 2
        assert not wide.duplicated(["site_code", "timestamp"]).any()

    @responses.activate
    def test_unverified_gas_model_warns_once(self, monkeypatch):
        monkeypatch.setenv("AIRGRADIENT_TOKEN", "test_token_123")
        others = [_world_record(n, f"X{n}", 51.4, -0.1, "Europe/London", "O-M-OTHER", placeId=33532)
                  for n in (7, 8)]
        responses.add(responses.GET, WORLD_URL, json=[])
        responses.add(responses.GET, PLACE_CURRENT_URL, json=others)
        for n in (7, 8):
            responses.add(responses.GET, _raw_url(n), json=[_raw_record("2026-12-02T10:00:00.000Z")])

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            out = fetch_airgradient_data(["7", "8"], START, datetime(2026, 12, 2, tzinfo=UTC))

        model_warnings = [w for w in caught if "O-M-OTHER" in str(w.message)]
        assert len(model_warnings) == 1
        assert "NO2" not in set(out["measurand"])

    @responses.activate
    def test_failed_window_keeps_other_windows(self, owned_place):
        responses.add(responses.GET, _raw_url(216915), json=[_raw_record("2026-12-02T10:00:00.000Z")],
                      match=_window("20261201T000000Z", "20261203T000000Z"))
        responses.add(responses.GET, _raw_url(216915), json=[_raw_record("2026-12-04T10:00:00.000Z")],
                      match=_window("20261203T000000Z", "20261205T000000Z"))
        responses.add(responses.GET, _raw_url(216915), status=503,
                      match=_window("20261205T000000Z", "20261206T000000Z"))

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            out = fetch_airgradient_data(["216915"], START, END)

        assert len(_rows(out, "NO2")) == 2
        site_warnings = [w for w in caught if "216915" in str(w.message)]
        assert len(site_warnings) == 1
        assert "1 of 3" in str(site_warnings[0].message)

    @responses.activate
    def test_rejected_token_says_so_once(self, mock_world_response, monkeypatch):
        monkeypatch.setenv("AIRGRADIENT_TOKEN", "expired")
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)
        responses.add(responses.GET, PLACE_CURRENT_URL, status=401)

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            out = fetch_airgradient_data(["216915", "216916"], START, END)

        assert out.empty
        messages = [str(w.message) for w in caught if issubclass(w.category, AeolusDataWarning)]
        assert any("AIRGRADIENT_TOKEN was rejected" in m for m in messages)
        assert not any("token's place" in m for m in messages)
        assert not [c for c in responses.calls if "/measures/raw" in c.request.url]

    @responses.activate
    def test_token_not_in_any_warning(self, mock_world_response, monkeypatch):
        monkeypatch.setenv("AIRGRADIENT_TOKEN", "canary-XYZ")
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)
        responses.add(responses.GET, PLACE_CURRENT_URL, status=500)
        responses.add(responses.GET, _raw_url(216915), status=500)

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            out = fetch_airgradient_data(["216915"], START, END)

        assert out.empty
        assert caught
        assert all("canary-XYZ" not in str(w.message) for w in caught)


# ============================================================================
# Current readings
# ============================================================================


class TestFetchAirGradientLatest:
    @responses.activate
    def test_public_sites_without_token(self, mock_world_response):
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)

        out = fetch_airgradient_latest(["89", "1001"])

        pm25 = _rows(out, "PM2.5")
        assert set(pm25["site_code"]) == {"89", "1001"}
        assert set(pm25["date_time"]) == {pd.Timestamp("2026-12-07T14:43:24", tz="UTC")}
        assert len(responses.calls) == 1

    @responses.activate
    def test_owned_gas_site_includes_no2_from_place(self, owned_place, mock_location_current_216915):
        responses.add(responses.GET, f"{AIRGRADIENT_API_BASE}/locations/216915/measures/current",
                      json=mock_location_current_216915)

        out = fetch_airgradient_latest(["216915"])

        no2 = _rows(out, "NO2")
        assert list(no2["value"]) == pytest.approx([14.2])
        assert set(no2["units"]) == {"ppb"}

    @responses.activate
    def test_owned_gas_site_falls_back_when_location_call_fails(self, owned_place):
        responses.add(responses.GET, f"{AIRGRADIENT_API_BASE}/locations/216915/measures/current",
                      status=500)

        out = fetch_airgradient_latest(["216915"])

        assert "PM2.5" in set(out["measurand"])
        assert "NO2" not in set(out["measurand"])

    @responses.activate
    def test_private_site_without_token_warns(self, mock_world_response):
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)

        with pytest.warns(AeolusDataWarning, match=r"216916.*AIRGRADIENT_TOKEN"):
            out = fetch_airgradient_latest(["89", "216916"])

        assert set(out["site_code"]) == {"89"}

    @responses.activate
    def test_unverified_model_named_no2_not_emitted(self, monkeypatch):
        monkeypatch.setenv("AIRGRADIENT_TOKEN", "test_token_123")
        other = _world_record(7, "X7", 51.4, -0.1, "Europe/London", "O-M-OTHER", no2=99.0)
        responses.add(responses.GET, WORLD_URL, json=[])
        responses.add(responses.GET, PLACE_CURRENT_URL, json=[other])

        out = fetch_airgradient_latest(["7"])

        assert "NO2" not in set(out["measurand"])
        assert "PM2.5" in set(out["measurand"])


# ============================================================================
# Registration and the public API
# ============================================================================


class TestRegistration:
    def test_registered_spec(self):
        spec = get_source("AIRGRADIENT")
        assert spec["type"] == "portal"
        assert spec["requires_api_key"] is True
        # By name: other test modules reload source modules, minting new objects
        assert spec["fetch_latest"].__name__ == fetch_airgradient_latest.__name__
        assert spec["fetch_data"].__name__ == fetch_airgradient_data.__name__
        assert spec["fetch_metadata"].__name__ == fetch_airgradient_metadata.__name__
        assert spec["status"] == "experimental"

    def test_find_sites_requires_filter(self):
        with pytest.warns(AeolusDataWarning, match="requires search filters"):
            sites = aeolus.find_sites("AIRGRADIENT")

        assert sites.empty

    @responses.activate
    def test_find_sites_near(self, mock_world_response):
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            sites = aeolus.find_sites("AIRGRADIENT", near=(51.47, -0.07), radius_km=20)

        assert set(sites["site_code"]) == {"1001", "216915"}
        assert "distance_km" in sites.columns
        assert set(sites["network"]) == {"AIRGRADIENT"}

    @responses.activate
    def test_get_current_routes_to_fetch_latest(self, mock_world_response):
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            out = aeolus.get_current("AIRGRADIENT", sites=["89"])

        assert set(out["network"]) == {"AIRGRADIENT"}
        assert "qa_tier" in out.columns
        assert not out.empty

    @responses.activate
    def test_download_round_trip(self, owned_place):
        responses.add(responses.GET, _raw_url(216915), json=[_raw_record("2026-12-02T10:00:00.000Z")])

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            out = aeolus.download(
                "AIRGRADIENT", ["216915"],
                start_date=datetime(2026, 12, 2), end_date=datetime(2026, 12, 3),
            )

        assert set(out["backend"]) == {"AIRGRADIENT"}
        assert set(out["network"]) == {"AIRGRADIENT"}
        assert "NO2" in set(out["measurand"])


# ============================================================================
# Live (hits api.airgradient.com)
# ============================================================================


@pytest.mark.live
class TestLive:
    def test_world_endpoint_shape(self):
        records = _call_airgradient_api("world/locations/measures/current")

        assert len(records) > 0
        assert {"locationId", "latitude", "timestamp"} <= set(records[0])

    def test_raw_measure6_matches_current_no2(self, monkeypatch):
        """The SLS field map says /raw measure6 is /current no2 (ppb)."""
        if not _REAL_TOKEN:
            pytest.skip("AIRGRADIENT_TOKEN not set")
        monkeypatch.setenv("AIRGRADIENT_TOKEN", _REAL_TOKEN)

        current = _call_airgradient_api("locations/216915/measures/current", auth=True)
        if current.get("no2") is None:
            pytest.skip("216915 reported no current no2")
        ts = pd.Timestamp(current["timestamp"])
        raw = _call_airgradient_api(
            "locations/216915/measures/raw",
            {"from": _basic_iso(ts - timedelta(minutes=10)),
             "to": _basic_iso(ts + timedelta(minutes=10))},
            auth=True,
        )
        same = [r for r in raw if pd.Timestamp(r["timestamp"]) == ts]
        if not same:
            pytest.skip("no /raw record with the current reading's timestamp")
        assert same[0]["measure6"] == pytest.approx(current["no2"], rel=1e-6)
