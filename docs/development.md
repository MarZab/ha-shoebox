# Development

The integration is `custom_components/shoebox/`; everything else is tooling for building, testing and releasing it.

The tooling comes from [ha-integration-kit](https://github.com/MarZab/ha-integration-kit) (`.copier-answers.yml`): `tools/kit/`, `custom_components/shoebox/_kit/`, `tests/kit/`, `frontend/src/kit/`, `frontend/test/kit/` and the CI workflows are the kit's and are not edited here (`tests/kit/test_kit.py` fails when one is, or when a file is added to them); `mise run kit:status` shows the kit version, `mise run kit:update` pulls its changes. Shoebox's own tooling is in the rest of `tools/`.

## Setup

[mise](https://mise.jdx.dev) installs Python, uv and Node.js at the pinned versions; [uv](https://docs.astral.sh/uv/) installs the dev dependencies, npm the panel build's.

```bash
mise install        # Python 3.14, uv and Node.js
mise run setup      # the dev tools (ruff) into .venv; the test tools come with the first test
mise run check      # lint, types and tests: what CI runs
```

Without mise: `uv sync --group test`, then `uv run pytest`, `uv run ruff check .`, `uv run mypy` (with `DOMAIN=shoebox` set).

Home Assistant is pinned through `pytest-homeassistant-custom-component` in `pyproject.toml`: the tests and the Docker Home Assistant both use the version it brings. Raise both together by bumping that plugin, and bump `home-assistant-frontend` next to it to the version that Home Assistant release uses (the tests serve the panel with it).

## Tasks

Tasks are files in `tools/kit/` (the kit's) and `tools/tasks/` (Shoebox's own); `mise tasks` lists them. Arguments after `--` go to the task.

| Task | Does |
|------|------|
| `check` | ruff, ruff format check, mypy strict, the panel's types, build and tests, pytest with coverage |
| `test` | the panel build, then pytest (`mise run test -- -k rotation`) |
| `frontend:build` | the panel into `custom_components/shoebox/frontend/` (not in Git), built with Vite from `frontend/src/` |
| `frontend:test`, `frontend:type` | Vitest and TypeScript for `frontend/` |
| `dev:install` | the panel build, the local Home Assistant restarted with it, and Shoebox added there |
| `lint`, `format`, `type` | ruff check, ruff fix and format, mypy |
| `hassfest` | Home Assistant's own validation of the manifest, translations, services and icons, as CI runs it |
| `release` | the current version, or a release: see [release](release.md) |
| `clean` | removes caches and coverage files |
| `dev:up`, `dev:down`, `dev:restart`, `dev:logs`, `dev:pull` | the local Home Assistant |
| `dev:token` | an access token for scripted checks |
| `dev:panel` | the panel in a headless browser, with screenshots |
| `kit:status`, `kit:update` | the kit's version; its changes |
| `sandbox` | this project's sandbox (`sbxenv.yaml`): plan, create, run, rm |

`hassfest` runs Home Assistant's validation of the latest stable release, as CI runs a current one: the manifest may use keys newer than the version the tests are pinned to, such as `categories`. It keeps that release's source and an environment with it in `.cache/hassfest/`; `HASSFEST_VERSION=2026.11.2 mise run hassfest` picks a release.

## Local Home Assistant

```bash
mise run dev:up       # http://localhost:8123
```

- Docker runs the official Home Assistant image at the pinned version, with the configuration in `.dev/ha-config/`.
- The integration is mounted read-only; `mise run dev:install` builds the panel and loads your changes (`dev:restart` restarts without building), and adds Shoebox with the media folder `local` the first time.
- `tools/media/` is mounted as the media folder `local` (My media) (`tools/compose.yaml`, `tools/dev-configuration.yaml`). `tools/scripts/sample_media.py` fills it on the first start (`tools/dev-env`): JPEGs with EXIF orientations (one sideways, one upside down), a PNG, a HEIC, a text file and nested folders. Every picture shows its name and an arrow to its top. Delete the folder to get fresh samples.
- `mise run dev:token` onboards a fresh Home Assistant with the owner **dev** / **dev** and prints an access token, for `curl` and scripts.

## Checking the panel

`mise run dev:panel` logs in as dev, opens the panel in light and dark themes and at phone width, fails on a Home Assistant element the panel uses that is not loaded or a console error, and saves screenshots to `.dev/screenshots/`. Playwright runs in a throwaway environment; the first run downloads Chromium.

After changing the panel, also walk these by hand (or with Playwright):

- [ ] Browse into a folder and back; thumbnails show turned pictures upright
- [ ] Upload several files by the picker and by dropping; a duplicate name becomes `name-1`; a non-media file is refused with a message
- [ ] New folder, rename, move (with the folder search), delete with confirmation
- [ ] Open a picture; previous and next
- [ ] Edit: turn and crop with each aspect ratio; Cancel leaves the file as it was; Save writes both; Reset
- [ ] Open a text file; play a video (an `.mp4`, and one the browser cannot play); download a file
- [ ] Grid, list and auto views, remembered after a reload; search from a folder and from the top level, open a result
- [ ] The menu (⋮) opens the integration's page in Settings
- [ ] Keyboard only: Tab to a folder and open it, open a picture, crop with the arrow keys, Escape back
- [ ] Light and dark theme; phone width with the sidebar menu button
- [ ] Your profile language set to Slovenian switches the panel

## Screenshots

The panel screenshot in the README shows real photos: `uv run python tools/scripts/screenshot_photos.py tools/media` downloads them (Unsplash photos through picsum.photos, free to use) into *Photos/Summer 2025*. Take the panel and editor screenshots at 960 × 760 with the sidebar docked (871 to 975 px keeps it docked with three thumbnails a row) and twice the pixel density, and save them as JPEG. The quick start's two screenshots show the add-rotation dialog filled in (*Living room*, `local/Photos/**`) and a dashboard with a picture entity card and a tile for its Next button.

## Repository

| Path | |
|------|---|
| `custom_components/shoebox/` | the integration (see [architecture](architecture.md)) |
| `frontend/src/` | the panel (Lit, TypeScript): `shoebox-panel.ts` and its parts in `shoebox/`, built into the integration by `frontend:build` |
| `frontend/test/shoebox/` | the panel's tests (Vitest) |
| `frontend/src/kit/`, `frontend/test/kit/` | the kit's frontend code (`KitPanel`, texts, Home Assistant's elements) and its tests |
| `tests/` | pytest (see [testing](testing.md)) |
| `docs/` | user and developer documentation |
| `tools/kit/` | the kit's tasks, their scripts (dev token, install, panel check, release) and the local Home Assistant's compose file |
| `tools/` (the rest) | Shoebox's own: the sandbox task (`tools/tasks/`), the dev Home Assistant's media and configuration, sample media, screenshot photos and brand icon scripts (`tools/scripts/`) |
| `.dev/` | the local Home Assistant's configuration and screenshots (not in Git) |
| `tools/sandbox/` | the sandbox's kit (`sbxenv.yaml`) |
| `backlog/` | tasks and milestones ([Backlog.md](https://github.com/MrLesk/Backlog.md)) |
| `.github/workflows/` | CI, validation, releases |
