# AirGradient

[AirGradient](https://www.airgradient.com/) make open-source low-cost air quality monitors. About 3,000 of them
are public worldwide (around 110 in Great Britain). The Open Air Max model adds NO2 and O3 electrochemical cells.

!!! warning "Experimental"
    This source is marked experimental. History is available only for monitors in your own AirGradient place,
    and the gas-channel mapping has been checked on one model (`O-M-1PPSTON-CE`) only.

## Overview

- **Coverage**: Global (~3,000 public monitors)
- **Sensors**: PM, CO2, temperature/humidity and TVOC/NOx index sensors; Open Air Max adds NO2 and O3 cells
- **Data quality**: `qa_tier = lcs_factory_only` (manufacturer corrections only; no colocation calibration)
- **Token**: Not needed to find public monitors or read their current values; needed for history
- **Operator**: Monitor owners, via AirGradient's API

## What you can get, with and without a token

| | No token | With `AIRGRADIENT_TOKEN` |
|---|---|---|
| Find public monitors (`find_sites`) | Yes | Yes, plus your own (including private ones) |
| Current readings (`get_current`) | Public monitors | Public monitors, plus your own with NO2 |
| History (`download`) | No | Your own place's monitors only |

AirGradient does not serve history for monitors outside your own place. Asking for one gives an
`AeolusDataWarning` and that site is skipped.

## Getting a token

1. Sign in at [app.airgradient.com](https://app.airgradient.com/)
2. Open your place settings: [app.airgradient.com/settings/place](https://app.airgradient.com/settings/place)
3. Create an API token and set it:

```bash
export AIRGRADIENT_TOKEN=your_token_here
```

## Finding monitors

AirGradient is a portal: `find_sites` needs a spatial constraint or a filter.

```python
import aeolus

sites = aeolus.find_sites("AIRGRADIENT", near=(51.47, -0.07), radius_km=10)
sites = aeolus.find_sites("AIRGRADIENT", bbox=(-0.5, 51.3, 0.3, 51.7))
sites = aeolus.find_sites("AIRGRADIENT", country="GB")  # from each monitor's timezone

print(sites[["site_code", "site_name", "model", "owned", "measurands"]])
```

Extra columns: `model`, `firmware`, `timezone`, `country_code`, `place_id`, `owned` (in your token's place),
`offline`, `last_seen`. The standard `country` column reads `*`, as for other global portals; use `country_code`.

### Your own monitors

```python
mine = aeolus.find_sites("AIRGRADIENT", country="GB").query("owned")
```

AirGradient's place endpoint gives less than the public list:

- **No timezone, so no country.** A monitor of yours that is also public takes its timezone from the public
  list. One that isn't has `country_code` empty, and `country=` keeps it whatever country you ask for, rather
  than dropping it.
- **No public name.** `site_name` falls back to the location name, which is the serial number unless you
  renamed it in the AirGradient dashboard.
- **Coordinates only if you set a location.** A monitor with no location in the dashboard has empty
  `latitude`/`longitude`, so `bbox=` and `near=` never find it. Use `country=` and filter on `owned`, or
  pass its location id straight to `download`/`get_current`.

## Current readings

```python
latest = aeolus.get_current("AIRGRADIENT", sites=["89", "216915"])
```

`date_time` is the reading's own timestamp (monitors report every few minutes), not an hour bin.

Gas readings come only from AirGradient's per-monitor endpoint, so with a token `get_current` makes one
extra call for each of your own Open Air Max units. If that call fails you still get their PM and
meteorological readings, without NO2.

## History

```python
from datetime import datetime

data = aeolus.download(
    "AIRGRADIENT", ["216915"],
    start_date=datetime(2026, 12, 1), end_date=datetime(2026, 12, 8),
)
```

Data comes from AirGradient's ~3-minute records, fetched in 2-day chunks, and is averaged into hourly bins
(`date_time` marks the start of the hour). `end_date` is exclusive.

For the ~3-minute records with every field, including the raw electrode voltages, call the module function:

```python
from aeolus.sources.airgradient import fetch_airgradient_data

wide = fetch_airgradient_data(["216915"], datetime(2026, 12, 1), datetime(2026, 12, 8), raw=True)
long_3min = fetch_airgradient_data(["216915"], datetime(2026, 12, 1), datetime(2026, 12, 8), resolution="raw")
```

## Measurements

| Measurand | Units | From | `qa_code` |
|---|---|---|---|
| PM2.5 | ug/m3 | `pm02_corrected` (AirGradient's correction), else `pm02` | `corrected` / `uncorrected` |
| PM1 | ug/m3 | `pm01` | `uncorrected` |
| PM10 | ug/m3 | `pm10` | `uncorrected` |
| NO2 | ppb | AirGradient's conversion (`/raw` `measure6`, `/current` `no2`) | `manufacturer_conversion` |
| CO2 | ppm | `rco2` | – |
| Temperature | C | `atmp` | – |
| Humidity | % | `rhum` | – |

In an hour where some readings have `pm02_corrected`, the hourly PM2.5 averages only those and is `corrected`.

NO2 is reported in ppb, as AirGradient report it, and only for the `O-M-1PPSTON-CE` Open Air Max. Other Open
Air Max models give a warning and no gas measurands: their gas fields may be wired differently. They are still
available, unmapped, with `raw=True`.

Not emitted: O3 (AirGradient have no factory O3 calibration yet), TVOC and NOx indices (unitless), particle
counts, battery and panel voltages, Wi-Fi signal. All are in `raw=True` output.

## Links

- [API documentation](https://api.airgradient.com/public/docs/api/v1/)
