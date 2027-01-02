# AGENTS.md

MVM integration for Home Assistant (HACS custom integration, domain `mvm`): invoices, debts, meters, dictation periods and meter reading of an MVM Next account, through the JSON API of MVM's Android app. Decisions and findings are in [.github/project-memory.md](.github/project-memory.md); read it before non-trivial changes.

## Layout

- The API client is the PyPI package [aiomvm](https://github.com/FabianGabor/aiomvm). Change the API there and release it first, then raise the exact version in `manifest.json` and `pyproject.toml` together.
- `coordinator.py` downloads every 6 hours, `entity.py` holds the entity bases, `sensor.py`, `binary_sensor.py` and `calendar.py` the platforms, `services.py` the dictation action (offered by beta releases only, `dictation_offered`), `diagnostics.py` an explicit allowlist.

## Checks before committing

```sh
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy custom_components/mvm --strict --ignore-missing-imports
uv run --locked python -m pytest --cov=custom_components.mvm
```

Coverage must stay at 95 % or more. Tests never use the network. Every change needs tests with edge cases.

## Safety rules

- Never log, store in fixtures, commit or put into diagnostics: passwords, tokens, names, addresses, IDs, serial numbers or amounts of a real account. Never commit the app package or decompiled code.
- The user logs in in a browser (MVM has reCAPTCHA on the login; never automate or bypass it, and don't use the password grant). Only the refresh token is stored. Tokens go only to `omniapi.mvmnext.hu` and `belepes.mvmnext.hu`; requests follow no redirects.
- Dictation records data at MVM and can affect a bill: never call it from tests or on your own against a real account, never retry `befejezes`, and keep the explicit `confirm` and `allow_unusual` gates.
- A missing or implausible value is `None`, never a guess. The API is unofficial: don't poll more often.

## Language

- User-facing text (UI, translations, README, workflow step names) is Hungarian, with English fallback in `translations/en.json` (same keys).
- Code, comments, docstrings and logs are English.
- Commit messages and PR titles are **Hungarian after an English Conventional Commits prefix**, e.g. `fix: a lejárt számlák dátuma`. Run `git config core.hooksPath .githooks` once per clone.

## Branches and releases

- Every feature and fix has its own branch from `dev` and goes through a PR into `dev` (rebase, then squash-merge; the title plus ` (#<number>)`).
- `beta` takes PRs only from `dev`, `main` only from `beta`, both as merge commits, never squash.
- Merging `dev` into `beta` publishes a beta. The maintainer's Home Assistant runs the latest beta, or the latest stable if there is no newer beta.
- Merging `beta` into `main` publishes a stable release: only with the maintainer's explicit approval of that release.
- Versions are `year.month.patch` (`scripts/next_version.py`), betas `-beta.N`. Never edit the manifest `version` by hand.
- User-visible changes add a Hungarian `Changelog:` line to the commit body.

## Working rules

- Every new feature and bug gets a new GitHub issue, and its pull request is linked to it: `Closes #N` in the pull request body and in the squash commit body (GitHub closes the issue when that commit reaches `main`). Write issue and pull request descriptions in Hungarian where possible.
- Every feature and bug fix is tested thoroughly, edge cases included; the goal is coverage close to 100 %.
- Every review finding that holds gets a regression test, or a ruff or other linter rule that catches it; if neither makes sense, say why in the reply to the finding.
- Branch names describe the work: `feat/…`, `fix/…` or `chore/…` with a short Hungarian name without accents, e.g. `fix/diktalas-biztonsag`. Don't use generated session names.
- Use GitHub stacked pull requests when pull requests of this repository depend on each other.
- Don't merge into `beta` while a stable release is running.

## Quality scale

- The integration meets the rules of Home Assistant's Integration Quality Scale up to platinum; `custom_components/mvm/quality_scale.yaml` records them, and CI checks it against the rules and validators of the Home Assistant release pinned in `ci.yml` (`scripts/check_quality_scale.py <core checkout>`). Update both with every change that touches a rule, and the pin with new Home Assistant releases.
- Every module keeps more than 95 % coverage and the config flow 100 % (`scripts/check_module_coverage.py`).
- `brand/` holds the icon of the MVM Next app (maintainer decision, 2027-01-01); the README says it is MVM's trademark.
