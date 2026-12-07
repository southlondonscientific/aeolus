"""
Tests for the AirGradient data source.

Public monitors (world endpoints) need no token; history and own-place
current readings need AIRGRADIENT_TOKEN. HTTP is mocked with ``responses``;
the live tests at the bottom are marked ``live``.
"""

import warnings
from datetime import datetime, timezone

import pandas as pd
import pytest
import requests
import responses

from aeolus.sources.airgradient import (
    AIRGRADIENT_API_BASE,
    _basic_iso,
    _call_airgradient_api,
    _require_token,
    _safe_error,
    _timezone_country,
    fetch_airgradient_metadata,
)
from aeolus.types import AeolusDataWarning

WORLD_URL = f"{AIRGRADIENT_API_BASE}/world/locations/measures/current"
PLACE_CURRENT_URL = f"{AIRGRADIENT_API_BASE}/locations/measures/current"
LONDON_BBOX = (-0.5, 51.3, 0.3, 51.7)

UTC = timezone.utc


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


@pytest.fixture
def mock_place_current_response():
    common = {"no2": 14.2, "no2WorkingElectrode": 260.1, "no2AuxiliaryElectrode": 251.3,
              "o3WorkingElectrode": 310.0, "o3AuxiliaryElectrode": 296.0, "placeId": 33532}
    return [
        _world_record(216915, "SLS A", 51.47, -0.07, "Europe/London", "O-M-1PPSTON-CE", **common),
        _world_record(216916, "SLS B", 51.47, -0.07, "Europe/London", "O-M-1PPSTON-CE",
                      publicLocationName=None, **common),
    ]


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
        assert df.set_index("site_code").loc["216916", "site_name"] == "SLS B"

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
    def test_measurands_include_no2_only_for_verified_model(self, mock_world_response):
        responses.add(responses.GET, WORLD_URL, json=mock_world_response)

        with pytest.warns(AeolusDataWarning):
            df = fetch_airgradient_metadata().set_index("site_code")

        assert "NO2" in df.loc["216915", "measurands"]
        assert "NO2" not in df.loc["1001", "measurands"]
        assert {"PM1", "PM2.5", "PM10", "CO2", "Temperature", "Humidity"} <= set(
            df.loc["1001", "measurands"]
        )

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
