"""
Tests for the AirGradient data source.

Public monitors (world endpoints) need no token; history and own-place
current readings need AIRGRADIENT_TOKEN. HTTP is mocked with ``responses``;
the live tests at the bottom are marked ``live``.
"""

from datetime import datetime, timezone

import pytest
import requests
import responses

from aeolus.sources.airgradient import (
    AIRGRADIENT_API_BASE,
    _basic_iso,
    _call_airgradient_api,
    _require_token,
    _safe_error,
)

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
