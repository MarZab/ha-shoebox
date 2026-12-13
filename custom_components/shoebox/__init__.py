"""Shoebox: media manager and picture organizer for Home Assistant."""

from __future__ import annotations

from dataclasses import replace

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.util.hass_dict import HassKey

from ._kit.access import access_of
from ._kit.panel import Panel, async_register_panel, async_remove_panel, async_serve_frontend
from ._kit.remove import async_remove_data
from .const import (
    DOMAIN,
    PANEL_ELEMENT,
    PANEL_ICON,
    PANEL_URL_PATH,
    STORAGE_KEY,
    SUBENTRY_ROTATION,
    TITLE,
)
from .grants import async_first_grants, async_setup_grants, async_shared_beyond_admins
from .runtime import Shoebox, chosen_folders
from .services import async_setup_services
from .views import DeviceImageView, DownloadView, MediaView, RenderView, UploadView, VideoView
from .websocket import async_setup_websocket

DATA_FRONTEND_VERSION: HassKey[str] = HassKey(f"{DOMAIN}_frontend_version")
# The sidebar panel, shown while Show in sidebar is on. It stays registered across a reload of the
# entry (options and rotations reload it); it goes when Show in sidebar is turned off, the entry
# is disabled, or Shoebox is removed. Admins get it, as before grants; once a folder is shared with
# someone who is not an admin, every user gets it, and sees in it what their grants give them
# (grants.py).
PANEL = Panel(
    domain=DOMAIN,
    element=PANEL_ELEMENT,
    title=TITLE,
    icon=PANEL_ICON,
    url_path=PANEL_URL_PATH,
    require_admin=True,
)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.BUTTON, Platform.IMAGE]

type ShoeboxConfigEntry = ConfigEntry[Shoebox]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    await async_setup_grants(hass)
    async_setup_services(hass)
    async_setup_websocket(hass)
    hass.http.register_view(RenderView())
    hass.http.register_view(VideoView())
    hass.http.register_view(UploadView())
    hass.http.register_view(DeviceImageView())
    hass.http.register_view(MediaView())
    hass.http.register_view(DownloadView())
    hass.data[DATA_FRONTEND_VERSION] = await async_serve_frontend(hass, PANEL)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ShoeboxConfigEntry) -> bool:
    shoebox = Shoebox(hass, entry.options)
    for name in chosen_folders(entry.options):
        folder = shoebox.library.folders.get(name)
        if folder is None:  # only a change to the configuration and a restart bring it back
            raise ConfigEntryError(
                translation_domain=DOMAIN,
                translation_key="media_folder_unconfigured",
                translation_placeholders={"folder": name},
            )
        if not await hass.async_add_executor_job(folder.is_dir):  # e.g. a share not mounted yet
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="media_folder_missing",
                translation_placeholders={"folder": name},
            )
    await hass.async_add_executor_job(shoebox.cache.evict)
    await shoebox.rotations.async_load(
        sub.subentry_id
        for sub in entry.subentries.values()
        if sub.subentry_type == SUBENTRY_ROTATION
    )
    entry.runtime_data = shoebox
    await async_first_grants(hass)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if shoebox.show_in_sidebar:
        await _async_show_panel(hass)

        @callback
        def grants_changed() -> None:
            hass.async_create_task(_async_show_panel(hass))

        entry.async_on_unload(access_of(hass, DOMAIN).async_listen(grants_changed))
    else:
        async_remove_panel(hass, PANEL)
    return True


async def _async_show_panel(hass: HomeAssistant) -> None:
    """The panel, for admins only until something is shared with someone else."""
    shared = await async_shared_beyond_admins(hass)
    panel = replace(PANEL, require_admin=not shared)
    await async_register_panel(hass, panel, hass.data[DATA_FRONTEND_VERSION])


async def async_unload_entry(hass: HomeAssistant, entry: ShoeboxConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    await entry.runtime_data.rotations.async_close()
    # A reload keeps the panel (see PANEL); disabling the entry takes it away. Home Assistant sets
    # disabled_by before it unloads the entry.
    if entry.disabled_by:
        async_remove_panel(hass, PANEL)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ShoeboxConfigEntry) -> None:
    """Deleting the integration removes its panel, rotation state, grants and cache; the media
    files are the person's and stay."""
    async_remove_panel(hass, PANEL)
    await async_remove_data(hass, entry, stores=[STORAGE_KEY])


async def _async_reload(hass: HomeAssistant, entry: ShoeboxConfigEntry) -> None:
    """Options or rotations changed."""
    await hass.config_entries.async_reload(entry.entry_id)
