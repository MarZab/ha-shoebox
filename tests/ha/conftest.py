from __future__ import annotations

from pathlib import Path

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.common import MockConfigEntry, MockUser

from custom_components.shoebox.const import DOMAIN, SUBENTRY_ROTATION, TITLE


@pytest.fixture(autouse=True)
def folders(
    hass: HomeAssistant, enable_custom_integrations: None, tmp_path: Path, media_root: Path
) -> None:
    """Each test gets its own config folder (for the cache) and media folder."""
    config = tmp_path / "config"
    config.mkdir()
    hass.config.config_dir = str(config)
    hass.config.media_dirs = {"local": str(media_root)}


@pytest.fixture(autouse=True)
def admin_person(hass: HomeAssistant, hass_admin_user: MockUser) -> str:
    """The admin the tests log in as is a person (grants name people; admins change everything
    through Shoebox's default grants, grants.py)."""
    hass.states.async_set("person.admin", "home", {"user_id": hass_admin_user.id})
    return "person.admin"


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title=TITLE, data={})
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def loaded(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def rotation(title: str = "Evening", *patterns: str) -> ConfigSubentryData:
    return ConfigSubentryData(
        data={"patterns": list(patterns or ("local/evening/*",))},
        subentry_type=SUBENTRY_ROTATION,
        title=title,
        unique_id=None,
    )


@pytest.fixture
async def with_rotation(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title=TITLE, data={}, subentries_data=[rotation()])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def rotation_id(entry: MockConfigEntry) -> str:
    return next(iter(entry.subentries))
