from __future__ import annotations

from pathlib import Path
from typing import Any

from homeassistant.components import frontend
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.common import MockConfigEntry, MockUser

from custom_components.shoebox._kit.access import access_of
from custom_components.shoebox.const import DOMAIN, PANEL_URL_PATH


async def test_setup_unload_and_reload(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    assert loaded.state is ConfigEntryState.LOADED
    assert loaded.runtime_data.library.folders["local"].name == "media"
    assert await hass.config_entries.async_reload(loaded.entry_id)
    assert loaded.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert loaded.state is ConfigEntryState.NOT_LOADED


async def test_the_panel_is_for_admins_until_shared_with_someone_else(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    hass_admin_user: MockUser,
    hass_read_only_user: MockUser,
) -> None:
    """As before grants: only admins see Shoebox in the sidebar, until a folder is shared with
    someone who is not an admin."""

    def admins_only() -> bool:
        return bool(hass.data[frontend.DATA_PANELS][PANEL_URL_PATH].require_admin)

    access = access_of(hass, DOMAIN)
    assert [g.who for g in access.grants] == ["admins", "automations"]  # stored on install
    assert admins_only()
    await access.async_set("folder:local/Kids", [("person.admin", "edit")])
    await hass.async_block_till_done()
    assert admins_only()  # an admin's person: still only admins
    await hass.auth.async_update_user(hass_admin_user, group_ids=["system-users"])
    await hass.async_block_till_done()
    assert not admins_only()  # no longer an admin: the sidebar follows at once
    await hass.auth.async_update_user(hass_admin_user, group_ids=["system-admin"])
    await hass.async_block_till_done()
    assert admins_only()
    hass.states.async_set("person.kid", "home", {"user_id": hass_read_only_user.id})
    await access.async_set("folder:local/Kids", [("person.kid", "read")])
    await hass.async_block_till_done()
    assert not admins_only()
    await access.async_remove_resource("folder:local/Kids")
    await hass.async_block_till_done()
    assert admins_only()


async def test_first_grants_are_set_once(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """Set on install; removed, they stay removed (a reload or restart does not bring them back)."""
    access = access_of(hass, DOMAIN)
    assert [(g.who, g.level, g.resource) for g in access.grants] == [
        ("admins", "edit", "folder:*"),
        ("automations", "edit", "folder:*"),
    ]
    await access.async_set("folder:*", [])
    assert await hass.config_entries.async_reload(loaded.entry_id)
    assert access.grants == []


async def test_removing_keeps_media_and_drops_state_grants_and_cache(
    hass: HomeAssistant, loaded: MockConfigEntry, media_root: Path, hass_storage: dict[str, Any]
) -> None:
    (media_root / "a.jpg").write_bytes(b"jpeg")
    cache = Path(hass.config.path(".cache/shoebox"))
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{0:064x}.jpg").write_bytes(b"v")
    await loaded.runtime_data.rotations.async_save()
    access = access_of(hass, DOMAIN)
    await access.async_set("folder:local/Kids", [("person.admin", "read")])
    assert {"shoebox.rotations", "shoebox.access"} <= set(hass_storage)
    assert await hass.config_entries.async_remove(loaded.entry_id)
    await hass.async_block_till_done()
    assert not {"shoebox.rotations", "shoebox.access"} & set(hass_storage)
    assert not (cache / f"{0:064x}.jpg").exists()
    assert (access.stored, access.grants) == (False, [])  # added again: a new install
    assert (media_root / "a.jpg").exists()


@pytest.mark.parametrize(
    ("media_dirs", "chosen", "missing", "state"),
    [
        ({"local": "missing"}, ["local"], "local", ConfigEntryState.SETUP_RETRY),  # not mounted yet
        ({"local": ""}, ["local", "nas"], "nas", ConfigEntryState.SETUP_ERROR),  # not configured
    ],
)
async def test_setup_needs_its_media_folders(
    hass: HomeAssistant,
    media_root: Path,
    media_dirs: dict[str, str],
    chosen: list[str],
    missing: str,
    state: ConfigEntryState,
) -> None:
    hass.config.media_dirs = {name: str(media_root / sub) for name, sub in media_dirs.items()}
    entry = MockConfigEntry(domain=DOMAIN, data={}, options={"folders": chosen})
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is state
    assert f'"{missing}"' in (entry.reason or "")
