"""Tests for the SOS (Sensor Observation Service) data source.

Tests the SOS module's station mapping, data fetching, EIONET parsing,
and get_current() routing. Uses the ``responses`` library to mock SOS API
calls, consistent with other test files in this project.
"""

import importlib
import json
import tempfile
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
import requests
import responses

from aeolus import api
from aeolus.registry import clear_registry, get_source, register_source
from aeolus.sources import sos
from aeolus.schema import DATA_COLUMNS as PUBLIC_DATA_COLUMNS
from aeolus.types import ADAPTER_DATA_COLUMNS, ADAPTER_DATA_COLUMNS_QA


# ============================================================================
# Fixtures
# ============================================================================


@pytest.fixture(autouse=True)
def reset_registry_and_caches():
    """Clear registry and SOS caches before and after each test."""
    clear_registry()
    sos._network_mappings.clear()
    sos._get_all_timeseries_cached.cache_clear()
    yield
    clear_registry()
    sos._network_mappings.clear()
    sos._get_all_timeseries_cached.cache_clear()
    from aeolus.sources import (
        airgradient,
        airnow,
        airqo,
        breathe_london,
        eea,
        laqn,
        lmam,
        openaq,
        purpleair,
        regulatory,
        sensor_community,
        sonitus,
    )

    for module in [
        airgradient,
        airnow,
        airqo,
        breathe_london,
        eea,
        laqn,
        lmam,
        openaq,
        purpleair,
        regulatory,
        sensor_community,
        sonitus,
        sos,
    ]:
        importlib.reload(module)


# --- Mock metadata for coordinate matching ---

MOCK_AURN_METADATA = pd.DataFrame(
    [
        {
            "site_code": "CLL2",
            "site_name": "Camden Kerbside",
            "latitude": 51.5442,
            "longitude": -0.1752,
            "source_network": "AURN",
        },
        {
            "site_code": "MY1",
            "site_name": "Marylebone Road",
            "latitude": 51.5225,
            "longitude": -0.1546,
            "source_network": "AURN",
        },
    ]
)


# --- Mock SOS timeseries response ---

MOCK_TIMESERIES = [
    {
        "id": "3",
        "label": "http://dd.eionet.europa.eu/vocabulary/aq/pollutant/8 804 - Camden Kerbside-Nitrogen dioxide (air)",
        "uom": "ug.m-3",
        "station": {
            "properties": {"id": 804, "label": "Camden Kerbside-Nitrogen dioxide (air)"},
            "geometry": {
                "coordinates": [51.5442, -0.17523, "NaN"],
                "type": "Point",
            },
            "type": "Feature",
        },
        "parameters": {
            "phenomenon": {
                "id": "8",
                "label": "http://dd.eionet.europa.eu/vocabulary/aq/pollutant/8",
            },
            "category": {"id": "8", "label": "http://dd.eionet.europa.eu/vocabulary/aq/pollutant/8"},
            "service": {"id": "1", "label": "My Timeseries Service."},
            "offering": {"id": "804", "label": "804 - Camden Kerbside"},
            "feature": {"id": "804", "label": "Camden Kerbside"},
            "procedure": {"id": "804", "label": "804 - Camden Kerbside"},
        },
        "firstValue": {"timestamp": 1672531200000, "value": 22.0},
        "lastValue": {"timestamp": 1773914400000, "value": 44.37},
    },
    {
        "id": "5",
        "label": "http://dd.eionet.europa.eu/vocabulary/aq/pollutant/6001 806 - Camden Kerbside-PM2.5",
        "uom": "ug.m-3",
        "station": {
            "properties": {"id": 806, "label": "Camden Kerbside-PM2.5"},
            "geometry": {
                "coordinates": [51.5442, -0.17523, "NaN"],
                "type": "Point",
            },
            "type": "Feature",
        },
        "parameters": {
            "phenomenon": {
                "id": "6001",
                "label": "http://dd.eionet.europa.eu/vocabulary/aq/pollutant/6001",
            },
            "category": {"id": "6001", "label": "..."},
            "service": {"id": "1", "label": "My Timeseries Service."},
            "offering": {"id": "806", "label": "806"},
            "feature": {"id": "806", "label": "Camden Kerbside-PM2.5"},
            "procedure": {"id": "806", "label": "806"},
        },
        "firstValue": {"timestamp": 1672531200000, "value": 10.0},
        "lastValue": {"timestamp": 1773914400000, "value": 8.0},
    },
    {
        "id": "100",
        "label": "http://dd.eionet.europa.eu/vocabulary/aq/pollutant/8 900 - Marylebone Road-NO2",
        "uom": "ug.m-3",
        "station": {
            "properties": {"id": 900, "label": "Marylebone Road-NO2"},
            "geometry": {
                "coordinates": [51.5225, -0.1546, "NaN"],
                "type": "Point",
            },
            "type": "Feature",
        },
        "parameters": {
            "phenomenon": {
                "id": "8",
                "label": "http://dd.eionet.europa.eu/vocabulary/aq/pollutant/8",
            },
            "category": {"id": "8", "label": "..."},
            "service": {"id": "1", "label": "My Timeseries Service."},
            "offering": {"id": "900", "label": "900"},
            "feature": {"id": "900", "label": "Marylebone Road-NO2"},
            "procedure": {"id": "900", "label": "900"},
        },
        "firstValue": {"timestamp": 1672531200000, "value": 50.0},
        "lastValue": {"timestamp": 1773914400000, "value": 60.0},
    },
]


MOCK_GETDATA_RESPONSE = {
    "values": [
        {"timestamp": 1773792000000, "value": 59.096},
        {"timestamp": 1773795600000, "value": 55.271},
        {"timestamp": 1773799200000, "value": -99.0},  # missing sentinel
        {"timestamp": 1773802800000, "value": 50.299},
    ]
}


def _register_mock_aurn_and_sos():
    """Register a mock AURN source and SOS source with mocked metadata."""
    # Register the primary AURN source
    register_source(
        "AURN",
        {
            "type": "network",
            "name": "AURN",
            "fetch_metadata": lambda **kw: MOCK_AURN_METADATA.copy(),
            "fetch_data": lambda sites, s, e: pd.DataFrame(),
            "normalise": lambda df: df,
            "requires_api_key": False,
            "sos_backend": "AURN-SOS",
        },
    )

    # Register the SOS variant with mocked metadata fetcher
    register_source(
        "AURN-SOS",
        {
            "type": "network",
            "name": "AURN (SOS)",
            "primary": False,
            "fetch_metadata": lambda **kw: MOCK_AURN_METADATA.copy(),
            "fetch_data": sos.make_sos_data_fetcher("aurn"),
            "normalise": lambda df: df,
            "requires_api_key": False,
            "fetch_latest": sos.make_sos_latest_fetcher("aurn"),
        },
    )


# ============================================================================
# EIONET pollutant parsing
# ============================================================================


class TestEionetParsing:
    def test_parse_uri(self):
        result = sos._parse_eionet_id(
            "http://dd.eionet.europa.eu/vocabulary/aq/pollutant/8"
        )
        assert result == 8

    def test_parse_plain_id(self):
        assert sos._parse_eionet_id("6001") == 6001

    def test_parse_id_with_whitespace(self):
        assert sos._parse_eionet_id("  5  ") == 5

    def test_parse_invalid(self):
        assert sos._parse_eionet_id("no-number-here") is None

    def test_pollutant_map_coverage(self):
        """All expected pollutants are in the map."""
        assert sos.EIONET_POLLUTANT_MAP[8] == "NO2"
        assert sos.EIONET_POLLUTANT_MAP[5] == "PM10"
        assert sos.EIONET_POLLUTANT_MAP[6001] == "PM2.5"
        assert sos.EIONET_POLLUTANT_MAP[7] == "O3"
        assert sos.EIONET_POLLUTANT_MAP[1] == "SO2"
        assert sos.EIONET_POLLUTANT_MAP[10] == "CO"
        assert sos.EIONET_POLLUTANT_MAP[38] == "NO"
        assert sos.EIONET_POLLUTANT_MAP[9] == "NOXasNO2"


# ============================================================================
# Site name extraction
# ============================================================================


class TestSiteNameExtraction:
    def test_strip_no2_suffix(self):
        assert sos._extract_site_name("Camden Kerbside-Nitrogen dioxide (air)") == "Camden Kerbside"

    def test_strip_pm10_suffix(self):
        assert (
            sos._extract_site_name(
                "Camden Kerbside-Particulate matter less than 10 micro m (aerosol)"
            )
            == "Camden Kerbside"
        )

    def test_plain_name(self):
        assert sos._extract_site_name("Just A Name") == "Just A Name"


# ============================================================================
# Station mapping (coordinate matching)
# ============================================================================


class TestStationMapping:
    @responses.activate
    def test_mapping_matches_by_coordinates(self, monkeypatch):
        """SOS timeseries matched to AURN sites by coordinate proximity."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries",
            json=MOCK_TIMESERIES,
            status=200,
        )

        _register_mock_aurn_and_sos()

        # Patch make_metadata_fetcher to return our mock metadata
        monkeypatch.setattr(
            "aeolus.sources.regulatory.make_metadata_fetcher",
            lambda net: (lambda **kw: MOCK_AURN_METADATA.copy()),
        )

        sos._network_mappings.clear()
        mapping = sos._build_station_mapping("aurn")

        assert "CLL2" in mapping
        measurands = {ts["measurand"] for ts in mapping["CLL2"]}
        assert "NO2" in measurands
        assert "PM2.5" in measurands

    @responses.activate
    def test_mapping_excludes_distant_stations(self, monkeypatch):
        """SOS stations >200m from any AURN site are not mapped."""
        monkeypatch.setattr(
            "aeolus.sources.regulatory.make_metadata_fetcher",
            lambda net: (lambda **kw: MOCK_AURN_METADATA.copy()),
        )
        far_away_ts = [
            {
                "id": "999",
                "label": "pollutant/8 999 - Far Away",
                "uom": "ug.m-3",
                "station": {
                    "properties": {"id": 999, "label": "Far Away-NO2"},
                    "geometry": {
                        "coordinates": [55.0, -3.0, "NaN"],
                        "type": "Point",
                    },
                    "type": "Feature",
                },
                "parameters": {
                    "phenomenon": {"id": "8", "label": "..."},
                    "category": {"id": "8", "label": "..."},
                    "service": {"id": "1", "label": "..."},
                    "offering": {"id": "999", "label": "..."},
                    "feature": {"id": "999", "label": "..."},
                    "procedure": {"id": "999", "label": "..."},
                },
                "firstValue": {"timestamp": 1672531200000, "value": 10.0},
                "lastValue": {"timestamp": 1773914400000, "value": 20.0},
            }
        ]
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries",
            json=far_away_ts,
            status=200,
        )

        _register_mock_aurn_and_sos()
        mapping = sos._build_station_mapping("aurn")

        # No sites should be matched — the far away station is nowhere
        # near CLL2 or MY1
        for ts_list in mapping.values():
            ts_ids = {ts["ts_id"] for ts in ts_list}
            assert "999" not in ts_ids

    @responses.activate
    def test_timeseries_without_location_are_reported(self, monkeypatch, caplog):
        """Defra serves some live series with no station location; they cannot
        be matched, so the rebuild says which ones it skipped."""
        monkeypatch.setattr(
            "aeolus.sources.regulatory.make_metadata_fetcher",
            lambda net: (lambda **kw: MOCK_AURN_METADATA.copy()),
        )
        no_foi = {
            "id": "2362",
            "label": "pollutant/5 2362 - GB_SamplingFeature_missingFOI",
            "uom": "ug.m-3",
            "station": {"properties": {"id": 0, "label": "missingFOI"}},
            "parameters": {"phenomenon": {"id": "5", "label": "..."}},
        }
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries",
            json=MOCK_TIMESERIES + [no_foi],
            status=200,
        )

        _register_mock_aurn_and_sos()
        with caplog.at_level("WARNING", logger="aeolus.sources.sos"):
            mapping = sos._build_station_mapping("aurn")

        assert "CLL2" in mapping
        assert "no station location" in caplog.text
        assert "2362" in caplog.text


# ============================================================================
# Data fetching
# ============================================================================


class TestDataFetching:
    @responses.activate
    def test_fetch_data_returns_standard_schema(self):
        """SOS data fetcher returns the 8-column standard schema."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries",
            json=MOCK_TIMESERIES,
            status=200,
        )
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries/3/getData",
            json=MOCK_GETDATA_RESPONSE,
            status=200,
        )

        _register_mock_aurn_and_sos()
        # Pre-populate mapping to avoid extra API calls
        sos._network_mappings["aurn"] = {
            "CLL2": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}],
        }

        fetcher = sos.make_sos_data_fetcher("aurn")
        df = fetcher(
            ["CLL2"],
            datetime(2026, 3, 18, tzinfo=timezone.utc),
            datetime(2026, 3, 19, tzinfo=timezone.utc),
        )

        assert not df.empty
        assert list(df.columns) == ADAPTER_DATA_COLUMNS_QA
        assert all(df["site_code"] == "CLL2")
        assert all(df["measurand"] == "NO2")
        assert all(df["source_network"] == "AURN")
        # NO2 is reported in ug/m3 — the units must reflect the timeseries uom.
        assert all(df["units"] == "ug/m3")

    @responses.activate
    def test_units_use_timeseries_uom_not_hardcoded(self):
        """SOS must emit the per-timeseries uom (e.g. CO in mg/m3), not a flat
        hardcoded 'ug/m3'. _build_station_mapping already derives ts_info['uom'];
        the data fetcher previously ignored it and mislabelled CO ~1000x."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries/3/getData",
            json=MOCK_GETDATA_RESPONSE,
            status=200,
        )
        _register_mock_aurn_and_sos()
        sos._network_mappings["aurn"] = {
            "CLL2": [{"ts_id": "3", "measurand": "CO", "uom": "mg/m3"}],
        }

        fetcher = sos.make_sos_data_fetcher("aurn")
        df = fetcher(
            ["CLL2"],
            datetime(2026, 3, 18, tzinfo=timezone.utc),
            datetime(2026, 3, 19, tzinfo=timezone.utc),
        )

        assert not df.empty
        assert all(df["measurand"] == "CO")
        assert all(df["units"] == "mg/m3")

    @responses.activate
    @pytest.mark.parametrize("shipped, expected", [("ug/m-3", "ug/m3"), ("mg/m-3", "mg/m3")])
    def test_units_are_canonical_for_the_shipped_mapping_spelling(self, shipped, expected):
        """_sos_mapping.json holds 'ug/m-3' / 'mg/m-3' (a half-done replace)."""
        responses.add(
            responses.GET, f"{sos.SOS_BASE_URL}/timeseries/3/getData",
            json=MOCK_GETDATA_RESPONSE, status=200,
        )
        _register_mock_aurn_and_sos()
        sos._network_mappings["aurn"] = {"CLL2": [{"ts_id": "3", "measurand": "CO", "uom": shipped}]}
        df = sos.make_sos_data_fetcher("aurn")(
            ["CLL2"], datetime(2026, 3, 18, tzinfo=timezone.utc), datetime(2026, 3, 19, tzinfo=timezone.utc)
        )
        assert set(df["units"]) == {expected}

    @responses.activate
    def test_sos_rows_carry_the_networks_unratified_token(self):
        responses.add(responses.GET, f"{sos.SOS_BASE_URL}/timeseries/3/getData", json=MOCK_GETDATA_RESPONSE, status=200)
        _register_mock_aurn_and_sos()
        sos._network_mappings["aurn"] = {"CLL2": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}]}
        df = sos.make_sos_data_fetcher("aurn")(["CLL2"], datetime(2026, 3, 18, tzinfo=timezone.utc), datetime(2026, 3, 19, tzinfo=timezone.utc))
        assert set(df["qa_code"]) == {"unverified"}

    @responses.activate
    def test_null_value_dropped_not_crash(self):
        """A JSON null value must be dropped, not crash the whole timeseries
        fetch — float(None) previously raised TypeError and aborted everything."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries/3/getData",
            json={
                "values": [
                    {"timestamp": 1773792000000, "value": 59.096},
                    {"timestamp": 1773795600000, "value": None},  # JSON null
                    {"timestamp": 1773799200000, "value": 50.299},
                ]
            },
            status=200,
        )
        sos._network_mappings["aurn"] = {
            "CLL2": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}],
        }

        fetcher = sos.make_sos_data_fetcher("aurn")
        df = fetcher(
            ["CLL2"],
            datetime(2026, 3, 18, tzinfo=timezone.utc),
            datetime(2026, 3, 19, tzinfo=timezone.utc),
        )

        assert len(df) == 2
        assert sorted(df["value"].tolist()) == [50.299, 59.096]

    @responses.activate
    def test_missing_sentinel_filtered(self):
        """Values of -99.0 are filtered out."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries/3/getData",
            json=MOCK_GETDATA_RESPONSE,
            status=200,
        )

        sos._network_mappings["aurn"] = {
            "CLL2": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}],
        }

        fetcher = sos.make_sos_data_fetcher("aurn")
        df = fetcher(
            ["CLL2"],
            datetime(2026, 3, 18, tzinfo=timezone.utc),
            datetime(2026, 3, 19, tzinfo=timezone.utc),
        )

        # The mock has 4 values, one is -99.0
        assert len(df) == 3
        assert -99.0 not in df["value"].values

    @responses.activate
    def test_no_data_returns_empty_frame(self):
        """When no data is returned, empty frame with standard schema."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries/3/getData",
            json={"values": []},
            status=200,
        )

        sos._network_mappings["aurn"] = {
            "CLL2": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}],
        }

        fetcher = sos.make_sos_data_fetcher("aurn")
        df = fetcher(
            ["CLL2"],
            datetime(2026, 3, 18, tzinfo=timezone.utc),
            datetime(2026, 3, 19, tzinfo=timezone.utc),
        )

        assert df.empty
        assert list(df.columns) == ADAPTER_DATA_COLUMNS_QA

    def test_unmapped_site_returns_empty(self):
        """Requesting a site with no SOS mapping returns empty frame."""
        sos._network_mappings["aurn"] = {}

        fetcher = sos.make_sos_data_fetcher("aurn")
        df = fetcher(
            ["NONEXISTENT"],
            datetime(2026, 3, 18, tzinfo=timezone.utc),
            datetime(2026, 3, 19, tzinfo=timezone.utc),
        )

        assert df.empty

    @responses.activate
    def test_naive_dates_converted_to_utc(self):
        """Naive datetime inputs are treated as UTC."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries/3/getData",
            json=MOCK_GETDATA_RESPONSE,
            status=200,
        )

        sos._network_mappings["aurn"] = {
            "CLL2": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}],
        }

        fetcher = sos.make_sos_data_fetcher("aurn")
        # Pass naive datetimes — should not raise
        df = fetcher(
            ["CLL2"],
            datetime(2026, 3, 18),
            datetime(2026, 3, 19),
        )

        assert not df.empty
        assert df["date_time"].dt.tz is not None


# ============================================================================
# Latest fetcher
# ============================================================================


class TestCircuitBreaker:
    """The SOS circuit-breaker fails fast when the upstream is unhealthy.

    Defra's SOS endpoint goes down for hours unannounced; without the
    breaker, every ``getData`` call burns a 7-second retry budget before
    raising, and the per-timeseries 502 is caught and logged so the
    overall call returns an empty frame rather than raising. The breaker
    short-circuits subsequent calls so a single outage doesn't cost
    minutes of wall-clock time per consumer call.
    """

    @pytest.fixture(autouse=True)
    def _clean_breaker(self, monkeypatch):
        # Neutralise tenacity's exponential backoff between retries so the
        # tests don't wait the full 1+2+4s budget per failing call.
        monkeypatch.setattr("time.sleep", lambda *_a, **_kw: None)
        # Lower threshold for cheap test runs; matches the env-overridable
        # behaviour we ship.
        monkeypatch.setattr(sos, "_BREAKER_FAILURES_THRESHOLD", 2)
        sos.reset_sos_circuit()
        yield
        sos.reset_sos_circuit()

    @responses.activate
    def test_below_threshold_does_not_open_breaker(self):
        """Failures below the threshold should not open the breaker."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/services",
            status=502,
        )

        for _ in range(sos._BREAKER_FAILURES_THRESHOLD - 1):
            with pytest.raises(requests.exceptions.RequestException):
                sos._fetch_sos_json("services")

        # Breaker still closed: counter is below threshold.
        assert sos._breaker_opened_until is None

    @responses.activate
    def test_threshold_failures_open_breaker(self):
        """Once threshold failures hit, subsequent calls fail fast."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/services",
            status=502,
        )

        for _ in range(sos._BREAKER_FAILURES_THRESHOLD):
            with pytest.raises(requests.exceptions.RequestException):
                sos._fetch_sos_json("services")

        assert sos._breaker_opened_until is not None
        responses.reset()
        # Next call must raise without hitting the network at all.
        with pytest.raises(
            requests.exceptions.RequestException, match="circuit-breaker open"
        ):
            sos._fetch_sos_json("services")
        assert len(responses.calls) == 0

    @responses.activate
    def test_success_resets_failure_counter(self):
        """A successful call clears the consecutive-failure counter."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/services",
            status=502,
        )
        with pytest.raises(requests.exceptions.RequestException):
            sos._fetch_sos_json("services")
        assert sos._breaker_failure_count == 1

        # Swap to a healthy response for the recovery probe.
        responses.reset()
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/services",
            json={"ok": True},
            status=200,
        )
        sos._fetch_sos_json("services")
        assert sos._breaker_failure_count == 0

    def test_open_breaker_recovers_after_cooldown(self):
        """An open breaker re-probes once the cooldown elapses."""
        # Force the breaker open by hand, with the cooldown already in the past.
        sos._breaker_failure_count = sos._BREAKER_FAILURES_THRESHOLD
        sos._breaker_opened_until = datetime.now(tz=timezone.utc) - timedelta(
            seconds=1
        )

        # _check_sos_breaker should transition back to closed and not raise.
        sos._check_sos_breaker()
        assert sos._breaker_opened_until is None
        assert sos._breaker_failure_count == 0

    @responses.activate
    def test_open_breaker_blocks_make_sos_data_fetcher(self):
        """Once open, the data fetcher returns empty without hitting SOS again."""
        # Trip the breaker manually.
        sos._breaker_failure_count = sos._BREAKER_FAILURES_THRESHOLD
        sos._breaker_opened_until = datetime.now(tz=timezone.utc) + timedelta(
            seconds=60
        )
        sos._network_mappings["aurn"] = {
            "CLL2": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}],
        }

        fetcher = sos.make_sos_data_fetcher("aurn")
        df = fetcher(
            ["CLL2"],
            datetime(2026, 3, 18, tzinfo=timezone.utc),
            datetime(2026, 3, 19, tzinfo=timezone.utc),
        )

        # Empty frame returned; not a single HTTP call was made.
        assert df.empty
        assert len(responses.calls) == 0

    @responses.activate
    def test_404s_do_not_open_breaker(self):
        """A 404 is one missing timeseries, not an unhealthy host."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries/999/getData",
            status=404,
        )

        for _ in range(sos._BREAKER_FAILURES_THRESHOLD + 3):
            with pytest.raises(requests.exceptions.HTTPError):
                sos._fetch_sos_json("timeseries/999/getData")

        assert sos._breaker_opened_until is None
        assert sos._breaker_failure_count == 0

    @pytest.mark.parametrize("status", [408, 429])
    @responses.activate
    def test_rate_limit_and_timeout_replies_still_open_breaker(self, status):
        """408/429 are the host pushing back, not a missing resource."""
        responses.add(responses.GET, f"{sos.SOS_BASE_URL}/services", status=status)

        for _ in range(sos._BREAKER_FAILURES_THRESHOLD):
            with pytest.raises(requests.exceptions.RequestException):
                sos._fetch_sos_json("services")

        assert sos._breaker_opened_until is not None

    @responses.activate
    def test_4xx_counts_as_the_host_answering(self):
        """A 4xx between 5xx failures breaks the consecutive run, as for RData."""
        responses.add(responses.GET, f"{sos.SOS_BASE_URL}/services", status=502)
        with pytest.raises(requests.exceptions.RequestException):
            sos._fetch_sos_json("services")
        assert sos._breaker_failure_count == 1

        responses.add(
            responses.GET, f"{sos.SOS_BASE_URL}/timeseries/999/getData", status=404
        )
        with pytest.raises(requests.exceptions.HTTPError):
            sos._fetch_sos_json("timeseries/999/getData")
        assert sos._breaker_failure_count == 0

    @responses.activate
    def test_retired_timeseries_do_not_starve_later_sites(self):
        """Regression (Argus, 2026-10-02 on): AQE's retired timeseries IDs 404'd,
        opened the process-wide breaker, and every SAQN fetch polled inside the
        60 s cooldown came back empty."""
        n_gone = sos._BREAKER_FAILURES_THRESHOLD + 2
        sos._network_mappings["aqe"] = {
            f"GONE{i}": [{"ts_id": f"9{i}", "measurand": "NO2", "uom": "ug/m3"}]
            for i in range(n_gone)
        }
        sos._network_mappings["saqn"] = {
            "ED3": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}],
        }
        for i in range(n_gone):
            responses.add(
                responses.GET,
                f"{sos.SOS_BASE_URL}/timeseries/9{i}/getData",
                status=404,
            )
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries/3/getData",
            json=MOCK_GETDATA_RESPONSE,
            status=200,
        )
        start = datetime(2026, 3, 18, tzinfo=timezone.utc)
        end = datetime(2026, 3, 19, tzinfo=timezone.utc)

        aqe = sos.make_sos_data_fetcher("aqe")(list(sos._network_mappings["aqe"]), start, end)
        saqn = sos.make_sos_data_fetcher("saqn")(["ED3"], start, end)

        assert aqe.empty
        assert not saqn.empty


class TestLatestFetcher:
    @responses.activate
    def test_fetch_latest_keeps_most_recent(self):
        """fetch_latest keeps only the most recent reading per site+measurand."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries/3/getData",
            json=MOCK_GETDATA_RESPONSE,
            status=200,
        )

        sos._network_mappings["aurn"] = {
            "CLL2": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}],
        }

        fetcher = sos.make_sos_latest_fetcher("aurn")
        df = fetcher(["CLL2"])

        # Should have exactly 1 row — the latest reading for CLL2/NO2
        assert len(df) == 1
        assert df["site_code"].iloc[0] == "CLL2"
        assert df["measurand"].iloc[0] == "NO2"


# ============================================================================
# Registration
# ============================================================================


class TestRegistration:
    def test_sos_sources_registered(self):
        """All SOS network sources are registered after module import."""
        importlib.reload(sos)
        for net in ["AURN", "SAQN", "WAQN", "NI", "AQE"]:
            spec = get_source(f"{net}-SOS")
            assert spec is not None, f"{net}-SOS not registered"

    def test_sos_sources_are_not_primary(self):
        """All SOS sources have primary=False."""
        importlib.reload(sos)
        for net in ["AURN", "SAQN", "WAQN", "NI", "AQE"]:
            spec = get_source(f"{net}-SOS")
            assert spec.get("primary") is False, f"{net}-SOS should not be primary"

    def test_sos_sources_no_api_key(self):
        """SOS sources do not require an API key."""
        importlib.reload(sos)
        for net in ["AURN", "SAQN", "WAQN", "NI", "AQE"]:
            spec = get_source(f"{net}-SOS")
            assert spec["requires_api_key"] is False

    def test_sos_sources_have_fetch_latest(self):
        """SOS sources have a fetch_latest function."""
        importlib.reload(sos)
        for net in ["AURN", "SAQN", "WAQN", "NI", "AQE"]:
            spec = get_source(f"{net}-SOS")
            assert "fetch_latest" in spec
            assert callable(spec["fetch_latest"])


# ============================================================================
# get_current() routing
# ============================================================================


class TestGetCurrent:
    @responses.activate
    def test_routes_aurn_to_sos(self):
        """get_current('AURN', ...) routes to AURN-SOS."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries/3/getData",
            json=MOCK_GETDATA_RESPONSE,
            status=200,
        )

        _register_mock_aurn_and_sos()
        sos._network_mappings["aurn"] = {
            "CLL2": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}],
        }

        df = api.get_current("AURN", sites=["CLL2"])
        assert not df.empty
        assert len(df) == 1
        assert df["site_code"].iloc[0] == "CLL2"

    @responses.activate
    def test_direct_sos_name(self):
        """get_current('AURN-SOS', ...) works directly."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries/3/getData",
            json=MOCK_GETDATA_RESPONSE,
            status=200,
        )

        _register_mock_aurn_and_sos()
        sos._network_mappings["aurn"] = {
            "CLL2": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}],
        }

        df = api.get_current("AURN-SOS", sites=["CLL2"])
        assert not df.empty

    def test_unknown_source_raises(self):
        """get_current with unknown source raises ValueError."""
        with pytest.raises(ValueError, match="Unknown source"):
            api.get_current("NONEXISTENT", sites=["X"])

    @responses.activate
    def test_returns_standard_schema(self):
        """get_current returns the 8-column standard schema."""
        responses.add(
            responses.GET,
            f"{sos.SOS_BASE_URL}/timeseries/3/getData",
            json=MOCK_GETDATA_RESPONSE,
            status=200,
        )

        _register_mock_aurn_and_sos()
        sos._network_mappings["aurn"] = {
            "CLL2": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}],
        }

        df = api.get_current("AURN", sites=["CLL2"])
        assert list(df.columns) == PUBLIC_DATA_COLUMNS

    def test_fallback_skips_nan_value_latest_row(self):
        """The fetch_data fallback must return the latest VALID reading, not a
        freshly-published NaN-value hour that masks an older measurement."""
        now = datetime.now(tz=timezone.utc)

        def fake_fetch_data(sites, start, end):
            return pd.DataFrame({
                "site_code": ["S1", "S1"],
                "date_time": [now - timedelta(hours=2), now - timedelta(hours=1)],
                "measurand": ["NO2", "NO2"],
                "value": [42.0, float("nan")],  # latest hour is NaN
                "units": ["ug/m3", "ug/m3"],
                "source_network": ["FAKE", "FAKE"],
                "ratification": ["Unvalidated", "Unvalidated"],
                "created_at": [now, now],
            })

        register_source("FAKE", {
            "name": "FAKE",
            "fetch_metadata": lambda *a, **k: pd.DataFrame(),
            "fetch_data": fake_fetch_data,
            "normalise": lambda df: df,
            "requires_api_key": False,
        })

        df = api.get_current("FAKE", sites=["S1"])
        assert len(df) == 1
        assert df.iloc[0]["value"] == 42.0
        assert df.iloc[0]["date_time"] == now - timedelta(hours=2)

    def test_fallback_all_nan_group_yields_no_row(self):
        """A group whose values are all NaN produces no current reading."""
        now = datetime.now(tz=timezone.utc)

        def fake_fetch_data(sites, start, end):
            return pd.DataFrame({
                "site_code": ["S1", "S1"],
                "date_time": [now - timedelta(hours=2), now - timedelta(hours=1)],
                "measurand": ["NO2", "NO2"],
                "value": [float("nan"), float("nan")],
                "units": ["ug/m3", "ug/m3"],
                "source_network": ["FAKE", "FAKE"],
                "ratification": ["Unvalidated", "Unvalidated"],
                "created_at": [now, now],
            })

        register_source("FAKE", {
            "name": "FAKE",
            "fetch_metadata": lambda *a, **k: pd.DataFrame(),
            "fetch_data": fake_fetch_data,
            "normalise": lambda df: df,
            "requires_api_key": False,
        })

        df = api.get_current("FAKE", sites=["S1"])
        assert df.empty
        assert list(df.columns) == PUBLIC_DATA_COLUMNS


# ============================================================================
# Static mapping
# ============================================================================


MOCK_STATIC_MAPPING = {
    "_generated": datetime.now(tz=timezone.utc).isoformat(),
    "aurn": {
        "MY1": [{"ts_id": "100", "measurand": "NO2", "uom": "ug/m3"}],
        "CLL2": [{"ts_id": "3", "measurand": "NO2", "uom": "ug/m3"}],
    },
    "saqn": {},
}


class TestStaticMapping:
    def test_load_static_mapping(self, tmp_path, monkeypatch):
        """_load_static_mapping reads JSON file correctly."""
        mapping_file = tmp_path / "_sos_mapping.json"
        mapping_file.write_text(json.dumps(MOCK_STATIC_MAPPING))
        monkeypatch.setattr(sos, "_MAPPING_FILE", mapping_file)

        result = sos._load_static_mapping()
        assert result is not None
        assert "aurn" in result
        assert "MY1" in result["aurn"]

    def test_load_returns_none_when_missing(self, tmp_path, monkeypatch):
        """_load_static_mapping returns None when file doesn't exist."""
        monkeypatch.setattr(sos, "_MAPPING_FILE", tmp_path / "nonexistent.json")
        assert sos._load_static_mapping() is None

    def test_load_returns_none_on_corrupt_json(self, tmp_path, monkeypatch):
        """_load_static_mapping returns None on invalid JSON."""
        bad_file = tmp_path / "_sos_mapping.json"
        bad_file.write_text("not valid json {{{")
        monkeypatch.setattr(sos, "_MAPPING_FILE", bad_file)
        assert sos._load_static_mapping() is None

    def test_staleness_warning(self, tmp_path, monkeypatch):
        """Warns when static mapping is older than 90 days."""
        old_date = (datetime.now(tz=timezone.utc) - timedelta(days=100)).isoformat()
        old_mapping = dict(MOCK_STATIC_MAPPING)
        old_mapping["_generated"] = old_date

        mapping_file = tmp_path / "_sos_mapping.json"
        mapping_file.write_text(json.dumps(old_mapping))
        monkeypatch.setattr(sos, "_MAPPING_FILE", mapping_file)

        with pytest.warns(sos.AeolusDataWarning, match="days old"):
            sos._load_static_mapping()

    def test_no_warning_when_fresh(self, tmp_path, monkeypatch):
        """No warning when mapping is recent."""
        mapping_file = tmp_path / "_sos_mapping.json"
        mapping_file.write_text(json.dumps(MOCK_STATIC_MAPPING))
        monkeypatch.setattr(sos, "_MAPPING_FILE", mapping_file)

        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("error")
            result = sos._load_static_mapping()

        assert result is not None

    def test_get_network_mapping_uses_static(self, tmp_path, monkeypatch):
        """_get_network_mapping uses static file when available."""
        mapping_file = tmp_path / "_sos_mapping.json"
        mapping_file.write_text(json.dumps(MOCK_STATIC_MAPPING))
        monkeypatch.setattr(sos, "_MAPPING_FILE", mapping_file)

        result = sos._get_network_mapping("aurn")
        assert "MY1" in result
        assert result["MY1"][0]["ts_id"] == "100"

    def test_get_network_mapping_falls_back_to_live(self, tmp_path, monkeypatch):
        """_get_network_mapping falls back when network not in static file."""
        # Static mapping only has aurn and saqn
        mapping_file = tmp_path / "_sos_mapping.json"
        mapping_file.write_text(json.dumps(MOCK_STATIC_MAPPING))
        monkeypatch.setattr(sos, "_MAPPING_FILE", mapping_file)

        # Mock _build_station_mapping for the fallback
        monkeypatch.setattr(
            sos,
            "_build_station_mapping",
            lambda net: {"LIVE1": [{"ts_id": "999", "measurand": "O3", "uom": "ug/m3"}]},
        )

        result = sos._get_network_mapping("waqn")
        assert "LIVE1" in result

    @responses.activate
    def test_rebuild_sos_mapping(self, tmp_path, monkeypatch):
        """rebuild_sos_mapping writes valid JSON with expected structure."""
        mapping_file = tmp_path / "_sos_mapping.json"
        monkeypatch.setattr(sos, "_MAPPING_FILE", mapping_file)

        # Mock _build_station_mapping to avoid real API calls
        monkeypatch.setattr(
            sos,
            "_build_station_mapping",
            lambda net: {"SITE1": [{"ts_id": "1", "measurand": "NO2", "uom": "ug/m3"}]},
        )

        path = sos.rebuild_sos_mapping()
        assert path == mapping_file
        assert mapping_file.exists()

        with open(mapping_file) as f:
            data = json.load(f)

        assert "_generated" in data
        for net in ["aurn", "saqn", "waqn", "ni", "aqe"]:
            assert net in data
            assert "SITE1" in data[net]
