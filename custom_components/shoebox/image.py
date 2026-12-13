"""One image entity per rotation, showing its current picture."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, override

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import ShoeboxConfigEntry, media
from .const import ENTITY_SIZE, SUBENTRY_ROTATION
from .entity import RotationEntity
from .runtime import ItemInfo, Shoebox

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ShoeboxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    for subentry in entry.subentries.values():
        if subentry.subentry_type == SUBENTRY_ROTATION:
            async_add_entities(
                [RotationImage(hass, entry.runtime_data, subentry)],
                config_subentry_id=subentry.subentry_id,
            )


class RotationImage(RotationEntity, ImageEntity):
    _attr_name = None
    _attr_translation_key = "rotation"
    _attr_content_type = "image/jpeg"

    def __init__(self, hass: HomeAssistant, shoebox: Shoebox, subentry: ConfigSubentry) -> None:
        ImageEntity.__init__(self, hass)
        RotationEntity.__init__(self, shoebox, subentry)
        # What the current item offers beyond a still (a video/Live Photo's motion). The attributes
        # are read synchronously, so this is refreshed on every rotation change (reading it needs
        # the file) and in async_added_to_hass; a plain picture is not live.
        self._item = ItemInfo(live=False, duration=None, motion_frames=0)
        self._refresh: asyncio.Task[None] | None = None  # the in-flight metadata refresh, if any

    @property
    @override
    def image_last_updated(self) -> datetime | None:
        updated = self.rotation.updated
        return dt_util.parse_datetime(updated) if updated else None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        state = self.rotation
        attrs: dict[str, Any] = {
            "patterns": self.patterns,
            "order": self.order,
            "file": state.file,
            "position": state.position,
            "count": state.count,
            # A video/Live Photo item advertises its motion so a consumer knows to request the
            # motion frames (device image URL, ?motion=<i>); a plain picture is not live.
            "live": self._item.live,
        }
        if self._item.live:
            attrs["motion_frames"] = self._item.motion_frames
            if self._item.duration is not None:
                attrs["duration"] = round(self._item.duration, 3)
        return attrs

    @override
    async def async_image(self) -> bytes | None:
        if not (file := self.rotation.file):
            return None
        if media.is_video(file):
            # a video item rides the rotation as its poster (the still), so an image-only consumer
            # and the existing panel code work unchanged
            variant = await self.shoebox.video_poster(file, *ENTITY_SIZE)
        else:
            variant = await self.shoebox.picture(file, *ENTITY_SIZE, "contain")
        return variant.data

    @override
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._cancel_refresh)
        await self._refresh_item()

    @override
    @callback
    def _rotation_changed(self) -> None:
        # write at once so the new picture propagates, then refresh the item's motion metadata (a
        # file read) and write again with the attributes it yields
        self.async_write_ha_state()
        self._cancel_refresh()
        self._refresh = self.hass.async_create_task(self._refresh_item())

    @callback
    def _cancel_refresh(self) -> None:
        """Drop a pending metadata refresh (a later step supersedes it, and removal ends it, so a
        late write never resurrects a removed entity's state)."""
        if self._refresh is not None and not self._refresh.done():
            self._refresh.cancel()

    async def _refresh_item(self) -> None:
        file = self.rotation.file
        try:
            self._item = (
                await self.shoebox.rotation_item(file)
                if file
                else ItemInfo(live=False, duration=None, motion_frames=0)
            )
        except HomeAssistantError:  # a vanished or unreadable file: not live
            self._item = ItemInfo(live=False, duration=None, motion_frames=0)
        self.async_write_ha_state()
