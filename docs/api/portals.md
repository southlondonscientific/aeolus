# aeolus.portals

Functions for working with global data portals (OpenAQ, PurpleAir, AirGradient).

## Functions

::: aeolus.portals.find_sites
    options:
      show_root_heading: false

::: aeolus.portals.download
    options:
      show_root_heading: false

::: aeolus.portals.list_portals
    options:
      show_root_heading: false

## Usage Examples

### Find Sites

```python
import aeolus

# Find OpenAQ sites in a country
uk_sites = aeolus.portals.find_sites("OPENAQ", country="GB")

# Find sites within a bounding box
# bbox format: (min_lon, min_lat, max_lon, max_lat) - same as GeoJSON/shapely
london_sites = aeolus.portals.find_sites(
    "OPENAQ",
    bbox=(-0.51, 51.28, 0.34, 51.69)
)

# Find PurpleAir sensors in an area (using standard bbox format)
purpleair_sites = aeolus.portals.find_sites(
    "PURPLEAIR",
    bbox=(-0.5, 51.3, 0.3, 51.7)
)

# Find public AirGradient monitors (no token needed)
airgradient_sites = aeolus.portals.find_sites(
    "AIRGRADIENT",
    bbox=(-0.5, 51.3, 0.3, 51.7)
)
```

### Download Portal Data

```python
import aeolus
from datetime import datetime

# First get site codes from find_sites
locations = aeolus.portals.find_sites("OPENAQ", country="GB")
site_codes = locations["site_code"].tolist()[:5]

# Download using sites parameter (consistent with networks API)
data = aeolus.portals.download(
    portal="OPENAQ",
    sites=site_codes,
    start_date=datetime(2024, 1, 1),
    end_date=datetime(2024, 1, 31)
)
```

### AirGradient: current readings and your own history

AirGradient serve history only to the place that owns a monitor. Any public monitor gives current
readings; `download` needs `AIRGRADIENT_TOKEN` and covers your own place's monitors.

```python
latest = aeolus.get_current("AIRGRADIENT", sites=airgradient_sites["site_code"].tolist())

mine = aeolus.portals.find_sites("AIRGRADIENT", country="GB").query("owned")
history = aeolus.portals.download(
    portal="AIRGRADIENT",
    sites=mine["site_code"].tolist(),
    start_date=datetime(2026, 12, 1),
    end_date=datetime(2026, 12, 8),
)
```

See [AirGradient](../sources/airgradient.md) for what each mode returns.

### List Available Portals

```python
portals = aeolus.portals.list_portals()
print(portals)
# ['AIRGRADIENT', 'OPENAQ', 'PURPLEAIR']
```

## Supported Portals

| Portal | Description | API Key |
|--------|-------------|---------|
| OPENAQ | Global air quality data platform | Yes (`OPENAQ_API_KEY`) |
| PURPLEAIR | Global low-cost sensor network (30,000+) | Yes (`PURPLEAIR_API_KEY`) |
| AIRGRADIENT | Global low-cost monitors (~3,000 public); history for your own place only | For history (`AIRGRADIENT_TOKEN`) |
