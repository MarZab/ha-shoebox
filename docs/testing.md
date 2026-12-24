# Testing

```bash
mise run test                 # everything
mise run test -- tests/ha     # Home Assistant tests only
mise run check                # with lint, types and coverage
```

## Layout

| Path | Tests |
|------|-------|
| `tests/test_media.py`, `test_library.py`, `test_imaging.py`, `test_video.py`, `test_upload.py` | The modules that do not import Home Assistant, directly, on `tmp_path` |
| `tests/test_definitions.py` | `services.yaml`, `icons.json`, translations, error messages and panel texts (`frontend/src/shoebox/i18n.ts`) agree; English and Slovenian match |
| `tests/test_docs.py` | Every relative link and heading anchor in the docs resolves |
| `tests/ha/` | The integration in Home Assistant, with `pytest-homeassistant-custom-component` |
| `frontend/test/shoebox/` | The panel (Vitest, `mise run frontend:test`): paths, crop maths, Preview's knobs and texts; the main view against a fake Home Assistant (listing, the address, search, the delete confirmation, reconnecting); the upload queue; saving and cancelling in the picture viewer, its crop and the video editor; the grant editor. Only what happy-dom lacks (requests, loaded pictures) is replaced |
| `tests/kit/`, `frontend/test/kit/` | ha-integration-kit's files (its shared code, unchanged from the kit: `test_kit.py` fails when a template file was edited here) |

`tests/ha/` covers setup and removal, the config, options and rotation flows, several media folders (in `test_library.py` and `test_rotations.py`), every action, the entities, the views, the WebSocket commands, the media source and diagnostics.

## Fixtures

| | Gives |
|---|---|
| `media_root` | an empty media folder on `tmp_path` |
| `tree("a/", "b/c.jpg", "d.txt")` | lays out folders, quadrant pictures and text files below it |
| `tests/images.py` | `write_image` (quadrant pictures with EXIF orientation and XMP crop), `colour_at` (which quadrant colour is at a point) |
| `tests/ha/conftest.py` | each test's own config and media folder; `entry`, `loaded`, `with_rotation` (an entry with the rotation *Evening*), `rotation_id` |

Quadrant pictures are red, green, blue and white in their four corners, so a test reads orientation and crop back by colour instead of comparing pixels. Pictures are generated in memory; there are no binary test files.

## Writing tests

Follow the [testing policy](../AGENTS.md#tests): behaviour at public boundaries, table-driven, a few cases per feature, no mocks of our own code, no tests only for coverage.
