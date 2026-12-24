# Agent instructions

## What this project is

**Shoebox**, a Home Assistant custom integration distributed through HACS. It is a media organizer first: it fills the gaps of Home Assistant's media browser for the chosen media folders (My media and any `media_dirs`) with folders, move, rename, safe uploads, thumbnails, and rotate and crop. Extras build on it: rotations (pictures that change, each a device with an image and a Next button), a sized picture URL for devices such as ESPHome, and a media source.

The shipped product is `custom_components/shoebox/`. Everything else is developer tooling.

## Read first

| Doc | For |
|-----|-----|
| [docs/architecture.md](docs/architecture.md) | Modules, data flow, storage, and the reasons behind the design. Read before changing behaviour. |
| [docs/development.md](docs/development.md) | Setup, tasks, the Docker Home Assistant, checking the panel |
| [docs/testing.md](docs/testing.md) | Test layout and fixtures |
| [docs/security.md](docs/security.md) | Path confinement, who may do what |
| [docs/release.md](docs/release.md) | Versions and releases |
| [docs/README.md](docs/README.md) | User documentation index |
| [tools/kit/AGENTS.md](tools/kit/AGENTS.md) | ha-integration-kit's tooling, shared code and its files |

## Tooling

The tasks, the shared code, the dev Home Assistant and which files belong to ha-integration-kit are in [tools/kit/AGENTS.md](tools/kit/AGENTS.md), the kit's instructions; this file wins where they disagree. Shoebox's own: `mise run sandbox` (`tools/tasks/`), the sample media (`tools/dev_env.py`), and the release process in [docs/release.md](docs/release.md).

The panel is Lit + TypeScript on the kit's `KitPanel`: the entry `frontend/src/shoebox-panel.ts` (the element `shoebox-panel`), its dialogs and helpers in `frontend/src/shoebox/`, its tests in `frontend/test/shoebox/`; `mise run frontend:build` builds it into `custom_components/shoebox/frontend/`.

## Home Assistant conventions

Follow what core integrations do. When unsure, look at a current core integration of the same shape, the [developer docs](https://developers.home-assistant.io) and the [integration quality scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/); keep `quality_scale.yaml` current.

- **Manifest**: `domain` and `name` first, then keys alphabetical. Keep `requirements` minimal; Pillow comes with Home Assistant.
- **Config entries**: typed `ShoeboxConfigEntry`, state on `entry.runtime_data`. `async_setup_entry` and `async_unload_entry` return a bool: Home Assistant 2026.10 requires it. Find the loaded entry with `hass.config_entries.async_loaded_entries`. One update listener reloads the entry on option and subentry changes.
- **No YAML**: `cv.config_entry_only_config_schema`.
- **Actions**: registered in `async_setup`, checked against the grants (`grants.py`). Schema in `services.yaml`, names and descriptions in the translations, icons in `icons.json`.
- **Errors**: the modules without Home Assistant raise `errors.ShoeboxError` subclasses with a key from `errors.MESSAGES`; `Shoebox.run` turns them into `ServiceValidationError` with that translation key. Every key is in `translations/en.json` and `sl.json`.
- **Entities**: `has_entity_name`, a device per rotation (`DeviceEntryType.SERVICE`), unique ids from the subentry id, translation keys.
- **I/O**: nothing blocking in the event loop; file and picture work runs in the executor through `Shoebox.run`.
- **HTTP views**: `requires_auth = True`; they check grants themselves and refuse with 403 (never `require_admin`: its 401 counts as a failed login). Picture URLs for `<img>` are signed with `async_sign_path`.
- **Frontend**: `panel_custom` and static paths; the kit's Home Assistant elements (`ha-button`, `ha-dropdown`, ...) and Web Awesome's (`wa-input`, `wa-dialog`, `wa-callout`, ...), as `tools/kit/AGENTS.md` says, and Home Assistant's theme variables; every visible text through `frontend/src/shoebox/i18n.ts` in English and Slovenian. `mise run frontend:build` builds the panel into `custom_components/shoebox/frontend/` (not in Git).
- **Logging**: `_LOGGER = logging.getLogger(__name__)`, no f-strings in log calls; INFO only for user actions such as uploads.

## Python

- Python 3.14. Modern syntax (`type X = …`, `X | None`, `@override`).
- Every signature typed; `mypy --strict` passes. A `# type: ignore[code]` needs the code and a reason.
- `ruff format` is canonical; `ruff check` is clean.
- Docstrings only where they add something the name doesn't. Comments explain *why*.
- One concept per module.

## Tests

Testing policy:

- Test behaviour at public boundaries (actions, views, WebSocket commands, entities, flows, and the exported functions of the modules without Home Assistant), not internals.
- No tests for: trivial getters/setters, type-only code, constants, simple pass-through wrappers, framework behaviour (what Home Assistant itself guarantees).
- Prefer one table-driven test (`pytest.mark.parametrize`) over N near-identical tests.
- Max ~3-5 new test cases per feature unless the human asks for more. Happy path + the edge cases that actually bite.
- Extend existing test files; don't create new ones per function.
- Don't mock what you own. Mock only external I/O (network, clock); files are real, on `tmp_path`.
- Never add tests just to raise coverage.
- If unsure whether a test is worth it, leave it out and mention it in the summary.

Also: no network and no sleeping; a bug fix starts with a failing test. The panel's pure helpers, its main view, the upload queue, the picture viewer with its crop, the video editor and the grant editor have Vitest tests in `frontend/test/shoebox/` (`mise run frontend:test`); the rest is checked with `mise run dev:panel` and the checklist in docs/development.md.

## Backlog

Work is tracked with the `backlog` CLI in `backlog/`; edit tasks through the CLI.

```bash
backlog task list --plain
backlog task <id> --plain
backlog task edit <id> -s "In Progress" -a @agent
backlog task edit <id> --check-ac 1 --notes "…"
backlog task edit <id> -s Done
backlog task create "Title" -d "…" --ac "…" -l <label> -m <milestone>
```

- One task at a time; one commit per task.
- Done means every acceptance criterion checked and `mise run check` passing. A closed task is removed once its work is merged; Git keeps it.
- Something new turns up: create a task instead of widening the current one.
- A design choice goes in docs/architecture.md with its reason. A change users can see updates README.md or docs/ in the same task.

## Hard rules

1. **Everything stays in the chosen media folders.** Outside paths start with a folder's name (`local/…`) and go through `Library`, which uses `media.resolve` per folder.
2. **Never overwrite a user file by accident.** Uploads claim a free name; edits replace atomically.
3. **The cache deletes only its own files.**
4. **Grants decide**: every action, WebSocket command and view on media files checks the asker's grants on the resolved path (`grants.py`): *see* to read, *change* to write, every folder a request touches; listings leave out what the asker may not see. Settings stay admin-only. The device and media source views serve only rotation pictures.
5. **Modules without Home Assistant stay without it.**
6. **Version**: `manifest.json` is the single source and follows Home Assistant: `2026.12.3` is the first release built and tested with Home Assistant 2026.12.3, `2026.12.3.1` the next one before the move to a newer one. It changes only in a release's last commit.
7. **Releases**: one branch `release-<version>` off `main`, its last commit `Release v<version>`, merged into `main` with a merge commit: never fast-forwarded, squashed or rebased. The human pushes, merges and releases. See [docs/release.md](docs/release.md).

## Ask the human before

- Adding a runtime requirement to `manifest.json`.
- Changing an action's name, fields or response, the storage format, the cache key, or a URL devices use.
- Removing a feature or an option.
