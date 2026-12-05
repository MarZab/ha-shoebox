"""WebSocket commands of the panel. Each checks the asker's grants (grants.py): seeing a folder
for listings and pictures, changing it for edits; listings show only what the asker may see.
Errors reach the panel translated.

Pictures for the panel's images come back as URLs to the render view, signed for the user's
connection, because an <img> cannot send the Authorization header.
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import timedelta
from functools import partial
import time
from typing import Any, Final

from homeassistant.components import websocket_api
from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import HomeAssistant, callback
from homeassistant.util.hass_dict import HassKey
import probatio as vol
from yarl import URL

from . import imaging, media
from ._kit.access import LEVELS, Who, who_of_connection
from ._kit.websocket import async_register, command
from .const import PANEL_URL_LIFETIME_S, RENDER_URL
from .errors import ShoeboxError
from .grants import (
    CHANGE,
    EVERY_FOLDER,
    SEE,
    Grants,
    folder_resource,
    grants_of,
    item_resource,
    where,
)
from .runtime import Shoebox, loaded_shoebox
from .services import FRACTION

THUMB: Final = (320, 320, "cover")
VIEW: Final = (2048, 2048, "contain")
BASE: Final = (1600, 1600, "contain")  # the editor draws a new crop on the whole picture
SEARCH_LIMIT: Final = 100  # as in Home Assistant's media search


type _Message = dict[str, Any]


# Signed thumbnail URLs per user, reused for half their lifetime: a new signature is a new URL,
# and the browser would download every thumbnail again on each listing. The panel lists again
# before they expire.
_SIGNED: Final[HassKey[OrderedDict[tuple[str, str], tuple[str, float]]]] = HassKey("shoebox_signed")
_SIGNED_MAX: Final = 20_000


def picture_url(
    hass: HomeAssistant,
    path: str,
    size: tuple[int, int, str],
    *,
    crop: bool = True,
    version: float | None = None,
) -> str:
    """A signed render URL. With `version` (the file's mtime, so an edit changes the URL) it is
    the same URL for the same user until half its lifetime is over."""
    width, height, fit = size
    query = {"path": path, "size": f"{width}x{height}", "fit": fit}
    if not crop:
        query["crop"] = "0"
    if version is not None:
        query["v"] = f"{version:.3f}"
    url = str(URL(RENDER_URL).with_query(query))
    lifetime = timedelta(seconds=PANEL_URL_LIFETIME_S)
    connection = websocket_api.current_connection.get()
    user = connection.refresh_token_id if connection else None
    if version is None or not user:
        return async_sign_path(hass, url, lifetime)
    signed = hass.data.setdefault(_SIGNED, OrderedDict())
    now = time.monotonic()
    hit = signed.get((user, url))
    if hit and now - hit[1] < PANEL_URL_LIFETIME_S / 2:
        signed.move_to_end((user, url))
        return hit[0]
    signed[(user, url)] = (async_sign_path(hass, url, lifetime), now)
    signed.move_to_end((user, url))
    while len(signed) > _SIGNED_MAX:
        signed.popitem(last=False)
    return signed[(user, url)][0]


def _item(hass: HomeAssistant, entry: media.Entry, write: bool) -> dict[str, Any]:
    """An entry for the panel; `write`: the asker may rename, move, delete or edit it."""
    item: dict[str, Any] = dict(entry.as_dict()) | {"name": entry.name, "write": write}
    if entry.type == "image":
        item["thumb"] = picture_url(hass, entry.path, THUMB, version=entry.modified)
    return item


def _items(
    hass: HomeAssistant, grants: Grants, who: Who, entries: list[media.Entry]
) -> list[dict[str, Any]]:
    """The entries the asker may see. A media folder itself is never changed."""
    return [
        _item(hass, e, "/" in e.path and grants.can(who, CHANGE, item_resource(e.path)))
        for e in grants.visible(who, entries)
    ]


def _titles(box: Shoebox, grants: Grants, who: Who) -> dict[str, str]:
    """The media folders the asker may open, by the name Home Assistant's media browser shows."""
    return {k: v for k, v in box.library.titles.items() if grants.sees_into(who, k)}


@command(
    {
        vol.Required("type"): "shoebox/search",
        vol.Optional("path", default=""): str,
        vol.Required("query"): vol.All(str, vol.Length(min=1, max=200)),
    },
)
async def ws_search(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: _Message
) -> None:
    """Names containing the query in a folder and every folder below it, as Home Assistant's
    media search: at most SEARCH_LIMIT, and whether there were more."""
    box = loaded_shoebox(hass)
    grants, who = grants_of(hass), who_of_connection(connection)
    if msg["path"].strip().strip("/"):
        grants.require_into(who, await box.canonical(msg["path"], allow_folder=True))
    # only what the asker may see counts towards the limit
    found, more = await box.run(
        box.library.search, msg["path"], msg["query"], SEARCH_LIMIT, grants.visibility(who)
    )
    items = _items(hass, grants, who, found)
    titles = _titles(box, grants, who)
    connection.send_result(msg["id"], {"items": items, "more": more, "titles": titles})


@command({vol.Required("type"): "shoebox/browse", vol.Optional("path", default=""): str})
async def ws_browse(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: _Message
) -> None:
    """A folder's files and folders that the asker may see; `write`: they may upload and make
    folders in it; `sharing`: the resources whose grants they may change, narrowest first."""
    box = loaded_shoebox(hass)
    grants, who = grants_of(hass), who_of_connection(connection)
    if msg["path"].strip().strip("/"):
        grants.require_into(who, await box.canonical(msg["path"], allow_folder=True))
    rel, entries = await box.run(box.library.list_folder, msg["path"])
    titles = _titles(box, grants, who)
    items = _items(hass, grants, who, entries)
    if not rel:
        for item in items:
            item["name"] = titles[item["path"]]
    connection.send_result(
        msg["id"],
        {
            "path": rel,
            "items": items,
            "titles": titles,
            "write": bool(rel) and grants.can(who, CHANGE, folder_resource(rel)),
            "sharing": grants.sharing(who, rel),
        },
    )


@command({vol.Required("type"): "shoebox/folders"})
async def ws_folders(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: _Message
) -> None:
    """The folders the asker may change: where they may move things."""
    box = loaded_shoebox(hass)
    grants, who = grants_of(hass), who_of_connection(connection)
    entries = await box.run(box.library.walk)
    folders = sorted(box.library.folders) + [e.path for e in entries if e.type == "folder"]
    allowed = [f for f in folders if grants.can(who, CHANGE, folder_resource(f))]
    connection.send_result(msg["id"], {"folders": allowed})


async def _info(hass: HomeAssistant, box: Shoebox, path: str) -> dict[str, Any]:
    real = await box.run(box.library.resolve_file, path)
    rel = box.library.relative(real)
    info = await box.run(imaging.info, real)
    return dict(info) | {
        "path": rel,
        "view": picture_url(hass, rel, VIEW),
        "base": picture_url(hass, rel, BASE, crop=False),
    }


@command({vol.Required("type"): "shoebox/info", vol.Required("path"): str})
async def ws_info(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: _Message
) -> None:
    box = loaded_shoebox(hass)
    path = await box.canonical(msg["path"])
    grants_of(hass).require(who_of_connection(connection), SEE, item_resource(path))
    connection.send_result(msg["id"], await _info(hass, box, path))


@command(
    {
        vol.Required("type"): "shoebox/edit",
        vol.Required("path"): str,
        vol.Optional("rotate", default=0): vol.All(
            vol.Coerce(int), vol.In([-270, -180, -90, 0, 90, 180, 270])
        ),
        vol.Optional("orientation"): vol.All(vol.Coerce(int), vol.Range(min=1, max=8)),
        vol.Required("crop"): vol.Any(None, vol.All([FRACTION], vol.Length(min=4, max=4))),
    },
)
async def ws_edit(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: _Message
) -> None:
    """Save the editor: turn (or set the orientation), then crop as shown, or remove the crop."""
    box = loaded_shoebox(hass)
    path = await box.canonical(msg["path"])
    grants_of(hass).require(who_of_connection(connection), CHANGE, item_resource(path))
    real = await box.run(box.library.resolve_file, path)
    crop = tuple(msg["crop"]) if msg["crop"] is not None else None
    await box.run(
        partial(imaging.edit, real, msg["rotate"], crop, orientation=msg.get("orientation"))
    )
    box.rotations.async_file_changed(box.library.relative(real))
    connection.send_result(msg["id"], await _info(hass, box, path))


@callback
@command({vol.Required("type"): "shoebox/grants"})
async def ws_grants(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: _Message
) -> None:
    """The grants the user may change (admins: all of them), each with where: a folder's path,
    or "*" for every media folder."""
    grants = grants_of(hass).changeable(who_of_connection(connection))
    rows = [{"who": g.who, "level": g.level, "where": where(g.resource)} for g in grants]
    connection.send_result(msg["id"], {"grants": rows})


@command(
    {
        vol.Required("type"): "shoebox/grants/set",
        vol.Required("grants"): [
            {
                vol.Required("who"): vol.Match(
                    r"^(everyone|admins|automations|person\.[a-z0-9_]+|device:[A-Za-z0-9_-]+)$"
                ),
                vol.Required("level"): vol.In(LEVELS),
                vol.Required("where"): vol.All(str, vol.Length(min=1, max=1000)),
            }
        ],
    },
)
async def ws_grants_set(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: _Message
) -> None:
    """The grant editor's list replaces the grants the user may change. Each where is a folder
    that is there (checked as every path is: resolved, inside the media folders), or "*"."""
    box = loaded_shoebox(hass)
    rows = []
    for row in msg["grants"]:
        resource = EVERY_FOLDER if row["where"].strip() == "*" else await _folder(box, row["where"])
        rows.append((row["who"], row["level"], resource))
    await grants_of(hass).async_replace(who_of_connection(connection), rows)
    connection.send_result(msg["id"])


async def _folder(box: Shoebox, path: str) -> str:
    rel = await box.canonical(path, allow_folder=True)

    def check() -> None:
        if not box.library.resolve(rel, allow_folder=True).is_dir():
            raise ShoeboxError("not_a_folder", path=path)

    await box.run(check)
    return folder_resource(rel)


def async_setup_websocket(hass: HomeAssistant) -> None:
    async_register(
        hass, ws_browse, ws_search, ws_folders, ws_info, ws_edit, ws_grants, ws_grants_set
    )
