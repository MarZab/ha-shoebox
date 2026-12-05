"""Diagnostics on the kit's helpers: the entry (folder names and rotation patterns redacted), cache
usage and each rotation's state as counts. Folder and file names under /media are the person's:
never in the download."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import ShoeboxConfigEntry
from ._kit.diagnostics import entry_diagnostics
from .const import (
    CONF_CACHE_SIZE,
    CONF_FOLDERS,
    CONF_ORDER,
    CONF_PATTERNS,
    CONF_SHOW_IN_SIDEBAR,
    ORDER_PATH,
    SUBENTRY_ROTATION,
)

TO_REDACT = {CONF_FOLDERS, CONF_PATTERNS, "file", "entity_picture"}
"""Media folder names, rotation patterns (which name folders) and the picture a rotation's image
entity shows (its file, and its picture address with an access token): the person's, on top of
the kit's REDACT (which covers the rotations' titles). Redacted at any depth: `_data` counts them
under other keys."""


async def _data(hass: HomeAssistant, entry: ShoeboxConfigEntry) -> dict[str, Any]:
    shoebox = entry.runtime_data
    files, size = await hass.async_add_executor_job(shoebox.cache.usage)
    rotations = []
    for sub in entry.subentries.values():
        if sub.subentry_type == SUBENTRY_ROTATION:
            state = shoebox.rotations.state(sub.subentry_id)
            rotations.append(
                {
                    "subentry_id": sub.subentry_id,
                    "pattern_count": len(sub.data.get(CONF_PATTERNS, [])),
                    "order": sub.data.get(CONF_ORDER, ORDER_PATH),
                    "position": state.position,
                    "count": state.count,
                    "shown_count": len(state.shown),
                    "updated": state.updated,
                }
            )
    options = entry.options
    return {
        "options": {
            "folder_count": len(options.get(CONF_FOLDERS, [])),
            CONF_CACHE_SIZE: options.get(CONF_CACHE_SIZE),
            CONF_SHOW_IN_SIDEBAR: options.get(CONF_SHOW_IN_SIDEBAR),
        },
        "media_folder_count": len(shoebox.library.folders),
        "cache": {"files": files, "bytes": size, "limit_bytes": shoebox.cache.limit_bytes},
        "rotations": rotations,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ShoeboxConfigEntry
) -> dict[str, Any]:
    return entry_diagnostics(hass, entry, to_redact=TO_REDACT, data=await _data(hass, entry))
