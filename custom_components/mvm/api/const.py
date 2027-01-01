"""Addresses and identifiers that the Android app uses (version 5.4.1)."""

from typing import Final

REALM_URL: Final = "https://belepes.mvmnext.hu/realms/mvm"
AUTHORIZATION_URL: Final = f"{REALM_URL}/protocol/openid-connect/auth"
TOKEN_URL: Final = f"{REALM_URL}/protocol/openid-connect/token"

CLIENT_ID: Final = "mvm-omni-mobile"
REDIRECT_URI: Final = "omniapp://login"
SCOPE: Final = "openid profile email offline_access"

API_URL: Final = "https://omniapi.mvmnext.hu/"
APPLICATION_VERSION: Final = "5.4.1"
APPLICATION_PLATFORM: Final = "android"

TIMEOUT_SECONDS: Final = 30
