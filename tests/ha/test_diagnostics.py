from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant.typing import ClientSessionGenerator

from ..conftest import Tree


async def test_diagnostics(
    hass: HomeAssistant,
    with_rotation: MockConfigEntry,
    tree: Tree,
    hass_client: ClientSessionGenerator,
) -> None:
    tree("evening/secret-name.jpg")
    assert await async_setup_component(hass, "diagnostics", {})
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.evening_next"}, blocking=True
    )
    result = await get_diagnostics_for_config_entry(hass, hass_client, with_rotation)
    data = result["data"]
    assert data["options"] == {"folder_count": 0, "cache_size": None, "show_in_sidebar": None}
    assert data["media_folder_count"] == 1
    assert data["cache"]["files"] == 0
    assert data["cache"]["limit_bytes"] == 512 * 1024 * 1024
    rotation = data["rotations"][0]
    assert (rotation["pattern_count"], rotation["position"], rotation["count"]) == (1, 1, 1)
    (subentry,) = result["entry"]["subentries"]
    assert subentry["data"]["patterns"] == "**REDACTED**"
    assert subentry["title"] == "**REDACTED**"
    # no folder, pattern or file of the person's (entity ids come from the rotation's title)
    for name in ("secret-name", "local/evening", "token="):
        assert name not in str(result)


async def test_diagnostics_hide_the_chosen_folders(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    hass_client: ClientSessionGenerator,
) -> None:
    hass.config_entries.async_update_entry(loaded, options={"folders": ["local"]})
    await hass.async_block_till_done()
    assert await async_setup_component(hass, "diagnostics", {})
    result = await get_diagnostics_for_config_entry(hass, hass_client, loaded)
    assert result["entry"]["options"]["folders"] == "**REDACTED**"
    assert result["data"]["options"]["folder_count"] == 1
