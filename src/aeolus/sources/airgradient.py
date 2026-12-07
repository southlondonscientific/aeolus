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

import os
from datetime import datetime
from logging import getLogger

import requests

from .._dates import to_utc
from ..decorators import retry_on_network_error

logger = getLogger(__name__)

AIRGRADIENT_API_BASE = "https://api.airgradient.com/public/api/v1"
TOKEN_ENV = "AIRGRADIENT_TOKEN"
TOKEN_URL = "https://app.airgradient.com/settings/place"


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
