"""Constants of the MVM integration."""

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

# Dictation has not been tried with a real account yet, so the action is not
# offered. The tests of the action switch this on.
DICTATION_ENABLED = False
