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
from .const import ENTITY_SIZE
from .entity import RotationEntity
from .runtime import NOT_LIVE, ItemInfo, Shoebox, rotations_of

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ShoeboxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    for rotation_id, subentry in rotations_of(entry).items():
        async_add_entities(
            [RotationImage(hass, entry.runtime_data, subentry)], config_subentry_id=rotation_id
        )


class RotationImage(RotationEntity, ImageEntity):
    _attr_name = None
    _attr_translation_key = "rotation"
    _attr_content_type = "image/jpeg"

    def __init__(self, hass: HomeAssistant, shoebox: Shoebox, subentry: ConfigSubentry) -> None:
        ImageEntity.__init__(self, hass)
        RotationEntity.__init__(self, shoebox, subentry)
        # What the current item offers beyond a still (a video's motion): the attributes are read
        # synchronously, and telling it needs the file. None: a video that is not read yet.
        self._item: ItemInfo | None = NOT_LIVE
        self._refresh: asyncio.Task[None] | None = None  # the in-flight read of the item, if any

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
            "live": self._item is None or self._item.live,
        }
        if self._item is not None and self._item.live:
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
            variant = await self.shoebox.video_poster(file, *ENTITY_SIZE, fit="contain")
        else:
            variant = await self.shoebox.picture(file, *ENTITY_SIZE, "contain")
        return variant.data

    @override
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._cancel_refresh)
        self._rotation_changed()

    @override
    @callback
    def _rotation_changed(self) -> None:
        # Write at once so the new picture propagates, never with what the item before it offered.
        # A picture offers nothing more; a video is read, and written again with what that yields.
        self._cancel_refresh()
        file = self.rotation.file
        video = file is not None and media.is_video(file)
        self._item = None if video else NOT_LIVE
        self.async_write_ha_state()
        if file is not None and video:
            self._refresh = self.hass.async_create_task(self._read_item(file))

    @callback
    def _cancel_refresh(self) -> None:
        """Drop a pending read of the item (a later step supersedes it, and removal ends it, so a
        late write never resurrects a removed entity's state)."""
        if self._refresh is not None and not self._refresh.done():
            self._refresh.cancel()

    async def _read_item(self, file: str) -> None:
        try:
            self._item = await self.shoebox.rotation_item(file)
        except HomeAssistantError:  # a vanished or unreadable file: not live
            self._item = NOT_LIVE
        self.async_write_ha_state()
