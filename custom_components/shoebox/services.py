"""The file actions, on paths in the chosen media folders. Each checks the caller's grants
(grants.py): list shows what the caller may see, the others need change on the folders they
touch. Automations (no user) are the grants' "automations"."""

from __future__ import annotations

from functools import partial
from typing import Final

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
import probatio as vol

from . import imaging, media
from ._kit.access import Who, async_who_of_context
from ._kit.services import Service, async_register, service
from .const import DOMAIN
from .grants import CHANGE, grants_of, parent
from .runtime import Shoebox, loaded_shoebox

FRACTION: Final = vol.All(vol.Coerce(float), vol.Range(min=0, max=1))
_PATH: Final = {vol.Required("path"): cv.string}

LIST_SCHEMA: Final = vol.Schema(
    {
        vol.Optional("pattern", default="**"): cv.string,
        vol.Optional("type", default="all"): vol.In(media.TYPES),
    }
)
PATH_SCHEMA: Final = vol.Schema(_PATH)
MOVE_SCHEMA: Final = vol.Schema({**_PATH, vol.Required("to"): cv.string})
RENAME_SCHEMA: Final = vol.Schema({**_PATH, vol.Required("name"): cv.string})
ROTATE_SCHEMA: Final = vol.All(
    vol.Schema(
        {
            **_PATH,
            vol.Exclusive("by", "rotate"): vol.All(
                vol.Coerce(int), vol.In([-270, -180, -90, 90, 180, 270])
            ),
            vol.Exclusive("orientation", "rotate"): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=8)
            ),
        }
    ),
    cv.has_at_least_one_key("by", "orientation"),
)
CROP_SCHEMA: Final = vol.Schema(
    {
        **_PATH,
        vol.Optional("left"): FRACTION,
        vol.Optional("top"): FRACTION,
        vol.Optional("right"): FRACTION,
        vol.Optional("bottom"): FRACTION,
        vol.Optional("clear", default=False): cv.boolean,
    }
)
_SIDES: Final = ("left", "top", "right", "bottom")


def _shoebox(call: ServiceCall) -> Shoebox:
    return loaded_shoebox(call.hass)


async def _who(call: ServiceCall) -> Who:
    return await async_who_of_context(call.hass, call.context)


async def _changeable(call: ServiceCall, box: Shoebox) -> tuple[Who, str]:
    """The caller, and the canonical path of what they ask to change and may."""
    who = await _who(call)
    return who, await box.allowed(who, CHANGE, call.data["path"])


async def _list(call: ServiceCall) -> ServiceResponse:
    box = _shoebox(call)
    entries = await box.run(box.library.walk)
    entries = grants_of(call.hass).visible(await _who(call), entries)
    items = await box.run(media.select, entries, call.data["pattern"], call.data["type"])
    return {"count": len(items), "items": [dict(e.as_dict()) for e in items]}


async def _create_folder(call: ServiceCall) -> ServiceResponse:
    box = _shoebox(call)
    await _changeable(call, box)
    return {"path": await box.run(box.library.create_folder, call.data["path"])}


async def _move(call: ServiceCall) -> ServiceResponse:
    """Needs change where it comes from and where it goes (also in another media folder)."""
    box = _shoebox(call)
    who, old = await _changeable(call, box)
    into = await box.allowed(who, CHANGE, call.data["to"], folder=True)
    move, to = partial(box.library.move, old, into), f"{into}/{old.rpartition('/')[2]}"
    return {"path": await box.relocate(who, old, move, to=to, into=into)}


async def _rename(call: ServiceCall) -> ServiceResponse:
    box = _shoebox(call)
    who, old = await _changeable(call, box)
    name = call.data["name"]
    rename = partial(box.library.rename, old, name)
    return {"path": await box.relocate(who, old, rename, to=f"{parent(old)}/{name}")}


async def _delete(call: ServiceCall) -> ServiceResponse:
    box = _shoebox(call)
    who, path = await _changeable(call, box)
    return {"deleted": await box.relocate(who, path, partial(box.library.delete, path))}


async def _rotate(call: ServiceCall) -> ServiceResponse:
    box = _shoebox(call)
    who, path = await _changeable(call, box)
    if "orientation" in call.data:
        orientation: int = call.data["orientation"]
        await box.edit(who, path, lambda file: imaging.set_orientation(file, orientation))
    else:
        orientation = await box.edit(who, path, lambda file: imaging.rotate(file, call.data["by"]))
    return {"path": path, "orientation": orientation}


async def _crop(call: ServiceCall) -> ServiceResponse:
    box = _shoebox(call)
    who, path = await _changeable(call, box)
    crop: imaging.Box | None = None
    if not call.data["clear"]:
        if not all(side in call.data for side in _SIDES):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="crop_sides")
        crop = (call.data["left"], call.data["top"], call.data["right"], call.data["bottom"])
    stored = await box.edit(who, path, lambda file: imaging.crop_shown(file, crop))
    return {"path": path, "crop": list(stored) if stored else None}


SERVICES: Final[tuple[Service, ...]] = (
    service("list", LIST_SCHEMA, response=SupportsResponse.ONLY)(_list),
    service("create_folder", PATH_SCHEMA, response=SupportsResponse.OPTIONAL)(_create_folder),
    service("move", MOVE_SCHEMA, response=SupportsResponse.OPTIONAL)(_move),
    service("rename", RENAME_SCHEMA, response=SupportsResponse.OPTIONAL)(_rename),
    service("delete", PATH_SCHEMA, response=SupportsResponse.OPTIONAL)(_delete),
    service("rotate", ROTATE_SCHEMA, response=SupportsResponse.OPTIONAL)(_rotate),
    service("crop", CROP_SCHEMA, response=SupportsResponse.OPTIONAL)(_crop),
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    async_register(hass, DOMAIN, *SERVICES)
