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
Data sources for Aeolus.

This package contains modules for fetching and normalising data from various
air quality monitoring networks. Each source module registers itself with the
global registry when imported.

Available sources are registered automatically when this package is imported.
"""

# Import source modules to trigger their registration
# As we add more sources, import them here
from . import (
    airgradient,  # noqa: F401
    airnow,  # noqa: F401
    airqo,  # noqa: F401
    breathe_london,  # noqa: F401
    eea,  # noqa: F401
    laqn,  # noqa: F401
    lmam,  # noqa: F401
    regulatory,  # noqa: F401
    sensor_community,  # noqa: F401
    sonitus,  # noqa: F401
    sos,  # noqa: F401
)

# Optional sources — SDK may not be installed (e.g. conda-forge)
try:
    from . import openaq  # noqa: F401
except ImportError:
    pass

try:
    from . import purpleair  # noqa: F401
except ImportError:
    pass

__all__ = [
    "airgradient",
    "airnow",
    "airqo",
    "breathe_london",
    "eea",
    "laqn",
    "lmam",
    "openaq",
    "purpleair",
    "regulatory",
    "sensor_community",
    "sonitus",
    "sos",
]
