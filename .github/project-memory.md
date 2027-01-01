# Project memory

## The API (MVM Next for Android 5.4.1, read from the app on 2027-01-01)

- Login: Keycloak realm `https://belepes.mvmnext.hu/realms/mvm`, public client `mvm-omni-mobile`, redirect `omniapp://login`, authorization code flow with PKCE, scope `openid profile email offline_access`.
- `https://omniapi.mvmnext.hu/`: `meroora/v3/...` (meters and dictation, Moshi models), `api/v1/...` (older API: invoices, profiles; Gson models).
- Headers: `Authorization`, `Application-Platform: android`, `Application-Version`, `Language-Code`, `Application-User-Profile`.
- Dictation: `meroallas-validacio` (no side effect), `inditas` (returns a session and the expected bill), `befejezes` with `jovahagyas`.

## Not yet verified against the real server

The field names come from the app's data classes; the formats of amounts and dates, the code exchange and the dictation flow have not been seen live. The fixtures in `tests/conftest.py` are made up. After the first real login, check the diagnostics (`errors`, `without_amount`, `without_due_date`) and replace assumptions with findings here.

## Decisions

- Login (verified 2027-01-01): the Keycloak form has reCAPTCHA, so the user logs in in a browser and pastes the `omniapp://login?code=...` address; only the offline refresh token is stored. No headless login, no password grant: both would sidestep the bot protection.
- The API client becomes the package `aiomvm` (maintainer decision, 2027-01-01); until its repository and PyPI publishing exist, it lives in `custom_components/mvm/api/`.
- Only residential (`LAKOSSAGI`) profiles, and the active one.
