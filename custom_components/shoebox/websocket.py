"""WebSocket commands of the panel. Each checks the asker's grants (grants.py): seeing a folder
for listings and pictures, changing it for edits; listings show only what the asker may see.
Errors reach the panel translated.

Pictures for the panel's images come back as URLs to the render view, signed for the user's
connection, because an <img> cannot send the Authorization header.
"""

from __future__ import annotations

from datetime import timedelta
from functools import partial
import os
from typing import Any, Final

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
import probatio as vol
from yarl import URL

from . import imaging, media
from ._kit.access import LEVELS, Who, who_of_connection
from ._kit.http import signed_url
from ._kit.video import VideoError
from ._kit.websocket import async_register, command
from .const import (
    PANEL_URL_LIFETIME_S,
    PANEL_VIDEO_LIFETIME_S,
    RENDER_URL,
    VIDEO_FILMSTRIP_COUNT,
    VIDEO_FILMSTRIP_SIZE,
    VIDEO_PLAY_TIER,
    VIDEO_STILL_PREVIEW_SIZE,
    VIDEO_URL,
)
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


def picture_url(
    hass: HomeAssistant,
    path: str,
    size: tuple[int, int, str],
    *,
    crop: bool = True,
    version: float | None = None,
) -> str:
    """A render URL signed for the connection being answered (an <img> cannot send the
    Authorization header). The kit's `signed_url` gives the same URL to the same login until half
    its lifetime is over, so the browser's cache keeps working and it does not download every
    thumbnail again on each listing. With `version` (the file's mtime) an edit is a new URL."""
    width, height, fit = size
    query = {"path": path, "size": f"{width}x{height}", "fit": fit}
    if not crop:
        query["crop"] = "0"
    if version is not None:
        query["v"] = f"{version:.3f}"
    url = str(URL(RENDER_URL).with_query(query))
    return signed_url(hass, url, lifetime=timedelta(seconds=PANEL_URL_LIFETIME_S))


def video_url(
    hass: HomeAssistant,
    path: str,
    query: dict[str, str],
    *,
    version: float | None = None,
    lifetime_s: int = PANEL_URL_LIFETIME_S,
) -> str:
    """A video view URL (a poster or a play tier) signed for the connection being answered, as
    picture_url does. A ``<video>`` and an ``<img>`` cannot send the Authorization header. With
    `version` (the file's mtime) a re-encode of a changed file is a new URL. A play tier lives
    longer than a thumbnail: the browser reuses its URL for every Range request while it plays."""
    q = {"path": path, **query}
    if version is not None:
        q["v"] = f"{version:.3f}"
    url = str(URL(VIDEO_URL).with_query(q))
    return signed_url(hass, url, lifetime=timedelta(seconds=lifetime_s))


def _item(hass: HomeAssistant, entry: media.Entry, write: bool) -> dict[str, Any]:
    """An entry for the panel; `write`: the asker may rename, move, delete or edit it."""
    item: dict[str, Any] = dict(entry.as_dict()) | {"name": entry.name, "write": write}
    if entry.type == "image":
        item["thumb"] = picture_url(hass, entry.path, THUMB, version=entry.modified)
    elif entry.type == "video":
        item["thumb"] = video_url(hass, entry.path, {"poster": "1"}, version=entry.modified)
        item["video"] = video_url(
            hass,
            entry.path,
            {"tier": VIDEO_PLAY_TIER},
            version=entry.modified,
            lifetime_s=PANEL_VIDEO_LIFETIME_S,
        )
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


async def _modified(box: Shoebox, path: str) -> float:
    """The file's modification time (seconds), the version folded into its signed URLs."""
    real = await box.run(box.library.resolve_file, path)
    return await box.run(os.path.getmtime, real)


def _filmstrip(hass: HomeAssistant, path: str, version: float) -> list[str]:
    """The signed filmstrip-frame URLs (the kit's motion in count mode, served one frame each): the
    time axis of the editor. ``full=1`` spans the clip's full media length (ignoring the edit list),
    so a trimmed clip shows its whole range and the trim can be widened again. Geometry is not
    baked."""
    width, height = VIDEO_FILMSTRIP_SIZE
    return [
        video_url(
            hass,
            path,
            {
                "strip": "1",
                "full": "1",
                "count": str(VIDEO_FILMSTRIP_COUNT),
                "i": str(i),
                "size": f"{width}x{height}",
            },
            version=version,
        )
        for i in range(VIDEO_FILMSTRIP_COUNT)
    ]


async def _poster_url(hass: HomeAssistant, box: Shoebox, path: str, at: float) -> str:
    """A signed poster URL for the frame at ``at`` seconds, versioned by the file's current mtime so
    it refreshes after an edit."""
    width, height = VIDEO_STILL_PREVIEW_SIZE
    return video_url(
        hass,
        path,
        {"poster": "1", "at": f"{at:.3f}", "size": f"{width}x{height}"},
        version=await _modified(box, path),
    )


@command({vol.Required("type"): "shoebox/video-stills", vol.Required("path"): str})
async def ws_video_stills(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: _Message
) -> None:
    """What the video editor needs to open: the clip's played duration, its full media length and
    current trim window (so a trimmed clip can be widened again), its still-image time (or null),
    and the filmstrip of signed frame URLs across the full length. Needs see on the file."""
    box = loaded_shoebox(hass)
    path = await box.canonical(msg["path"])
    grants_of(hass).require(who_of_connection(connection), SEE, item_resource(path))
    duration, still = await box.video_meta(path)
    try:
        full, start, end = await box.media_window(path)
    except VideoError:  # no readable video track: fall back to the played duration, no window edit
        full, start, end = duration, 0.0, duration
    connection.send_result(
        msg["id"],
        {
            "duration": duration,
            "media_duration": full,
            "window": {"start": start, "end": end},
            "still": still,  # a media time (read with the edit list ignored), on the editor's axis
            "frames": _filmstrip(hass, path, await _modified(box, path)),
        },
    )


@command(
    {
        vol.Required("type"): "shoebox/video-poster",
        vol.Required("path"): str,
        vol.Required("at"): vol.All(vol.Coerce(float), vol.Range(min=0)),
    },
)
async def ws_video_poster(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: _Message
) -> None:
    """A signed poster URL for the frame at an exact time (seconds): the live single frame shown
    under the scrubber as the user drags. ``at`` is a media time and ``full=1`` grabs on the media
    timeline, matching the editor's full-length filmstrip. Needs see on the file."""
    box = loaded_shoebox(hass)
    path = await box.canonical(msg["path"])
    grants_of(hass).require(who_of_connection(connection), SEE, item_resource(path))
    width, height = VIDEO_STILL_PREVIEW_SIZE
    url = video_url(
        hass,
        path,
        {"poster": "1", "full": "1", "at": f"{msg['at']:.3f}", "size": f"{width}x{height}"},
        version=await _modified(box, path),
    )
    connection.send_result(msg["id"], {"url": url})


@command(
    {
        vol.Required("type"): "shoebox/video-edit",
        vol.Required("path"): str,
        vol.Required("seconds"): vol.All(vol.Coerce(float), vol.Range(min=0)),
    },
)
async def ws_video_edit(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: _Message
) -> None:
    """Set a Live Photo's hero frame to the chosen time (the editor's save). Needs change on the
    file, like the picture editor; the edit bumps the file's mtime so poster/thumb/play URLs
    refresh. Returns the time actually set (clamped to the clip), the duration, and a poster of the
    new still."""
    box = loaded_shoebox(hass)
    path = await box.canonical(msg["path"])
    grants_of(hass).require(who_of_connection(connection), CHANGE, item_resource(path))
    still = await box.set_still(path, msg["seconds"])  # media time on the editor's axis
    duration, _ = await box.video_meta(path)
    width, height = VIDEO_STILL_PREVIEW_SIZE
    poster = video_url(
        hass,
        path,
        {"poster": "1", "full": "1", "at": f"{still:.3f}", "size": f"{width}x{height}"},
        version=await _modified(box, path),
    )
    connection.send_result(msg["id"], {"still": still, "duration": duration, "poster": poster})


@command(
    {
        vol.Required("type"): "shoebox/video-rotate",
        vol.Required("path"): str,
        vol.Required("turns"): vol.All(vol.Coerce(int), vol.In([-3, -2, -1, 1, 2, 3])),
    },
)
async def ws_video_rotate(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: _Message
) -> None:
    """Rotate a video's display by the given quarter turns (clockwise, negative anticlockwise),
    losslessly. Needs change on the file; the edit bumps mtime so poster/thumb/play URLs refresh.
    Returns the new rotation in degrees, the duration, and a refreshed poster."""
    box = loaded_shoebox(hass)
    path = await box.canonical(msg["path"])
    grants_of(hass).require(who_of_connection(connection), CHANGE, item_resource(path))
    rotation = await box.rotate_video(path, msg["turns"])
    duration, still = await box.video_meta(path)
    at = min(still if still is not None else duration / 2, duration)
    poster = await _poster_url(hass, box, path, at)
    connection.send_result(
        msg["id"], {"rotation": rotation, "duration": duration, "poster": poster}
    )


@command(
    {
        vol.Required("type"): "shoebox/video-trim",
        vol.Required("path"): str,
        vol.Required("start"): vol.All(vol.Coerce(float), vol.Range(min=0)),
        vol.Required("end"): vol.All(vol.Coerce(float), vol.Range(min=0)),
    },
)
async def ws_video_trim(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: _Message
) -> None:
    """Trim a video's playable range to [start, end] seconds, losslessly (the window is clamped to
    the clip). Needs change on the file; the edit bumps mtime so URLs refresh. Returns the new
    playable duration and a refreshed poster."""
    box = loaded_shoebox(hass)
    path = await box.canonical(msg["path"])
    grants_of(hass).require(who_of_connection(connection), CHANGE, item_resource(path))
    duration = await box.trim_video(path, msg["start"], msg["end"])
    _duration, still = await box.video_meta(path)
    at = min(still if still is not None else duration / 2, duration)
    poster = await _poster_url(hass, box, path, at)
    connection.send_result(msg["id"], {"duration": duration, "poster": poster})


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
        hass,
        ws_browse,
        ws_search,
        ws_folders,
        ws_info,
        ws_edit,
        ws_video_stills,
        ws_video_poster,
        ws_video_edit,
        ws_video_rotate,
        ws_video_trim,
        ws_grants,
        ws_grants_set,
    )
