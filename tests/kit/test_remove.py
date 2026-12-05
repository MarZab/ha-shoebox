"""Tests of what a deleted integration leaves behind (_kit/remove.py), from ha-integration-kit.

Do not edit: `mise run kit:update` replaces this folder.
"""

from __future__ import annotations

import importlib
import logging
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
import pytest
from pytest_homeassistant.common import MockConfigEntry

from .plugin import component_domain

# a domain without an integration: Home Assistant calls no async_remove_entry of its own for it
DOMAIN = "kit_remove_test"


def _remove_module():  # type: ignore[no-untyped-def]
    return importlib.import_module(f"custom_components.{component_domain()}._kit.remove")


async def _store(hass: HomeAssistant, key: str) -> Store[dict[str, Any]]:
    store: Store[dict[str, Any]] = Store(hass, 1, key)
    await store.async_save({"a": 1})
    return store


async def test_an_entry_takes_its_own_the_last_one_everything_but_the_records(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    kit, domain = _remove_module(), DOMAIN
    hass.config.config_dir = str(tmp_path)
    first, second = (MockConfigEntry(domain=domain) for _ in range(2))
    first.add_to_hass(hass)
    second.add_to_hass(hass)
    stores = {k: await _store(hass, f"{domain}.{k}") for k in ("first", "second", "shared")}
    cache = kit.cache_folder(hass, domain)
    (cache / "frontend" / "1").mkdir(parents=True)
    (cache / "frontend" / "2").mkdir(parents=True)
    (cache / "first").mkdir()
    (cache / "frontend" / "2" / "app.js").write_text("served")
    kit.in_use(hass, cache / "frontend" / "2")
    records = Path(hass.config.path(domain, "records.db"))
    records.parent.mkdir()
    records.write_text("years of them")
    other = Path(hass.config.path(".cache", "other"))
    other.mkdir(parents=True)
    cleaned: list[str] = []

    async def cleanup() -> None:
        cleaned.append("grants")

    kit.on_last_removal(hass, domain, cleanup)

    async def delete(entry: MockConfigEntry, name: str) -> None:
        # Home Assistant takes the entry out of its list before async_remove_entry
        await hass.config_entries.async_remove(entry.entry_id)
        await kit.async_remove_data(
            hass,
            entry,
            entry_stores=[f"{domain}.{name}"],
            entry_folders=[cache / name] if name == "first" else [],
            stores=[f"{domain}.shared"],
            kept=[records],
        )

    await delete(second, "second")  # the first one is still there
    assert await stores["second"].async_load() is None
    assert await stores["shared"].async_load() == {"a": 1}
    assert (cache / "frontend" / "1").is_dir()
    assert not cleaned

    await delete(first, "first")
    assert await stores["shared"].async_load() is None
    assert await stores["first"].async_load() is None
    assert cleaned == ["grants"]
    # the cache went, but not the version a page still uses, nor another domain's
    assert sorted(p.relative_to(cache).as_posix() for p in cache.rglob("*")) == [
        "frontend",
        "frontend/2",
        "frontend/2/app.js",
    ]
    assert other.is_dir()
    assert records.read_text() == "years of them"
    assert caplog.text.count(f"its data stays in {records}") == 2  # after each


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"entry_stores": ["core.config"]}, "not a store of"),
        ({"stores": ["other.x"]}, "not a store of"),
        ({"entry_folders": ["/config/x"]}, "not a folder inside"),
        ({"entry_folders": [".."]}, "not a folder inside"),
    ],
)
async def test_nothing_outside_its_own_places_is_removed(
    hass: HomeAssistant, arguments: dict[str, Any], message: str
) -> None:
    kit, domain = _remove_module(), DOMAIN
    entry = MockConfigEntry(domain=domain)
    if "entry_folders" in arguments:
        cache = kit.cache_folder(hass, domain)
        arguments = {"entry_folders": [cache / f for f in arguments["entry_folders"]]}
    with pytest.raises(ValueError, match=message):
        await kit.async_remove_data(hass, entry, **arguments)


@pytest.fixture(autouse=True)
def _info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
