"""Constants of the MVM integration."""

import re
from datetime import timedelta
from logging import getLogger
from typing import Final

DOMAIN: Final = "mvm"
LOGGER = getLogger(__package__)

# The data changes a few times a month, and the API belongs to an app.
UPDATE_INTERVAL: Final = timedelta(hours=6)

CONF_REFRESH_TOKEN: Final = "refresh_token"  # noqa: S105 - the key, not a value
CURRENCY: Final = "HUF"
MANUFACTURER: Final = "MVM"

# The tariffs chosen by hand, by meter serial; an empty text shows none.
CONF_TARIFFS = "tariffs"


# Dictation has not been tried with a real account yet, so only beta releases
# offer the action. The release workflow writes the version into the manifest.
_BETA_VERSION: Final = re.compile(r"-beta\.\d+$")


def dictation_offered(version: str | None) -> bool:
    """Tell whether this version of the integration offers dictation."""
    return version is not None and _BETA_VERSION.search(version) is not None
