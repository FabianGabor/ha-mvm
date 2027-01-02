# Project memory

## The API (MVM Next for Android 5.4.1, read from the app on 2027-01-01)

- Login: Keycloak realm `https://belepes.mvmnext.hu/realms/mvm`, public client `mvm-omni-mobile`, redirect `omniapp://login`, authorization code flow with PKCE, scope `openid profile email offline_access`.
- `https://omniapi.mvmnext.hu/`: `meroora/v3/...` (meters and dictation, Moshi models), `api/v1/...` (older API: invoices, profiles; Gson models).
- Headers: `Authorization`, `Application-Platform: android`, `Application-Version`, `Language-Code`, `Application-User-Profile`.
- Dictation: `meroallas-validacio` (no side effect), `inditas` (returns a session and the expected bill), `befejezes` with `jovahagyas`.

## Not yet verified against the real server

The field names come from the app's data classes; the formats of amounts and dates, the code exchange and the dictation flow have not been seen live. The fixtures in `tests/conftest.py` are made up. After the first real login, check the diagnostics (`errors`, `without_amount`, `without_due_date`) and replace assumptions with findings here.

## Decisions

- Dictation is offered by beta releases only (`dictation_offered`, maintainer decision, 2027-01-02): it was never tried with a real account, and stable releases must not offer it. The installed version decides, so a promotion to `main` cannot release it by accident. Offering it in stable needs a new decision.
- Login (verified 2027-01-01): the Keycloak form has reCAPTCHA, so the user logs in in a browser and pastes the `omniapp://login?code=...` address; only the offline refresh token is stored. No headless login, no password grant: both would sidestep the bot protection.
- Desktop Chrome does not print the redirect address: the console only says `Failed to launch 'omniapp:'` (first real login, 2027-01-01, Windows). The address is in the `Location` header of the 302 response on the Network tab. Verified in Chrome, Edge and Firefox (there the list says `NS_ERROR_UNKNOWN_PROTOCOL`, the 302 is in the details): the request is the `authenticate?` POST.
- The API client becomes the package `aiomvm` (maintainer decision, 2027-01-01); since 2027-01-01 the integration depends on an exact version of it from PyPI.
- Only residential (`LAKOSSAGI`) profiles, and the active one.
- MVM lists one place several times when it has meters with different tariffs (same place ID, own dictation periods). Read them with `MvmData.meters_of`; never assume one `Meter` per place.
- Reading names (`names.py`) come from the register type; the tariff (A1, H, ...) only from the explanation of an electricity invoice (`tariffs.py`, once per invoice while loaded, at most 6 requests and 30 s per update; results are stored, and a change reloads the entry because names are set when entities are created). Meter data carries no tariff. The response format is taken from the app, check it on a real account.
