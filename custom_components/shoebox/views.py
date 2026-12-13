"""HTTP views: for the panel (pictures at a size, uploads, downloads), for devices (a rotation's
current picture) and for the media browser (a rotation's pictures).

The views are the kit's `http` feature (`_kit/http.py`): each subclasses `View`, each method goes
through `@handler`, and files, caching and uploads use `file_response`, `cached` and `receive_file`.
Path safety and the grant checks stay here: a resource's canonical path needs an async call, so the
checks run in the handler (`_allowed`) rather than through `@handler(access=...)`.
"""

from __future__ import annotations

from functools import partial
import hashlib
import logging
from pathlib import Path
from typing import Any

from aiohttp import hdrs, web
from homeassistant.components.http import KEY_HASS, KEY_HASS_USER
from homeassistant.components.image.const import DATA_COMPONENT as IMAGE_COMPONENT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
import probatio

from . import imaging, media, upload
from ._kit.access import NotAllowed
from ._kit.http import (
    HttpError,
    NotFound,
    View,
    cached,
    file_response,
    handler,
    receive_file,
)
from .const import (
    CONF_PATTERNS,
    DEVICE_IMAGE_URL,
    DOMAIN,
    DOWNLOAD_URL,
    ENTITY_SIZE,
    MAX_SIDE,
    MAX_UPLOAD_BYTES,
    MEDIA_SIZE,
    MEDIA_URL,
    RENDER_URL,
    UPLOAD_URL,
    VIDEO_PLAY_TIER,
    VIDEO_POSTER_SIZE,
    VIDEO_URL,
)
from .grants import CHANGE, SEE, folder_resource, grants_of, item_resource, who_of_user
from .runtime import Shoebox, loaded_entry, loaded_shoebox, rotations_of

_LOGGER = logging.getLogger(__name__)

# The views validate their query themselves (parse_size combines "WxH" with the fit, parse_look the
# display options); the schema only gates the request and keeps ignoring query keys a view does not
# read, as before (the signature and any device token are stripped by @handler).
ANY_QUERY = probatio.Schema({}, extra=probatio.ALLOW_EXTRA)


LOOK_HELP = (
    "colors: a palette (" + ", ".join(imaging.PALETTES) + ") or 2 to 256 hex colours;"
    " dither floyd or none; format jpeg, png or bmp;"
    f" contrast, saturation, brightness 0..{imaging.MAX_ENHANCE:g}"
)


def parse_size(size: str, fit: str) -> tuple[int, int, imaging.Fit]:
    """Width and height from "WxH", and the fit; ValueError when out of range."""
    width, height = (int(v) for v in size.split("x"))
    if not (0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE):
        raise ValueError(size)
    if fit == "cover":
        return width, height, "cover"
    if fit == "contain":
        return width, height, "contain"
    raise ValueError(fit)


def _last_modified(updated: str | None) -> str | None:
    """A rotation's last-step time as an HTTP Last-Modified value, or None."""
    when = dt_util.parse_datetime(updated or "")
    return when.strftime("%a, %d %b %Y %H:%M:%S GMT") if when else None


async def _allowed(request: web.Request, path: str, level: str, *, folder: bool = False) -> str:
    """The canonical path, when the request's user may `level` it (`folder`: what is in that
    folder, as uploads; otherwise the folder the file is in). Raises NotAllowed, which @handler
    answers with 403: Home Assistant counts a 401 as a failed login (a notification, and towards
    an IP ban), and this user did log in."""
    hass = request.app[KEY_HASS]
    shoebox = loaded_shoebox(hass)
    rel = await shoebox.canonical(path, allow_folder=folder)
    resource = folder_resource(rel) if folder else item_resource(rel)
    grants_of(hass).require(who_of_user(request[KEY_HASS_USER]), level, resource)
    return rel


class RenderView(View):
    """A picture in the chosen media folders, prepared at a size, for the panel's images.

    The panel reaches it with signed URLs (an <img> cannot send the Authorization header).
    Query: path, size=WxH, fit=cover|contain, crop=0 to ignore the crop, and the display options
    of the device URL (colors, dither, format, contrast, saturation, brightness), which the
    panel's display preview tries out. cache=0 prepares the picture without keeping it.
    """

    url = RENDER_URL
    name = "api:shoebox:render"

    @handler(ANY_QUERY)
    async def get(self, request: web.Request, data: dict[str, Any]) -> web.StreamResponse:
        hass = request.app[KEY_HASS]
        try:
            width, height, fit = parse_size(data.get("size", ""), data.get("fit", "contain"))
        except ValueError:
            raise HttpError(400, f"size is WxH (1..{MAX_SIDE}), fit cover or contain") from None
        try:
            look = imaging.parse_look(data)
        except ValueError:
            raise HttpError(400, LOOK_HELP) from None
        try:
            path = await _allowed(request, data.get("path", ""), SEE)
            variant = await loaded_shoebox(hass).picture(
                path,
                width,
                height,
                fit,
                use_crop=data.get("crop") != "0",
                look=look,
                store=data.get("cache") != "0",
            )
        except NotAllowed:
            raise
        except HomeAssistantError as err:
            raise NotFound(str(err)) from err
        headers = cached(request, variant.key, max_age=3600)
        return web.Response(body=variant.data, content_type=look.mime, headers=headers)


def _image_entity(request: web.Request, entity_id: str) -> Any:
    """The image entity the URL names, when it is one of ours; otherwise None (not there, or not
    a Shoebox image), so a device learns nothing about other entities."""
    component = request.app[KEY_HASS].data.get(IMAGE_COMPONENT)
    image = component.get_entity(entity_id) if component else None
    entry = image.registry_entry if image else None
    if image is None or entry is None or entry.platform != DOMAIN or not entry.config_subentry_id:
        return None
    return image


def _image_tokens(request: web.Request) -> Any:
    """The image entity's current access tokens (the kit's tokens= for @handler): the request may
    pass ?token= one of them, or be logged in. None when the entity is not one of ours: a 404 for
    a logged-in caller, a 403 otherwise (never a 401, so a device asking for a removed entity is
    no failed login)."""
    image = _image_entity(request, request.match_info["entity_id"])
    return image.access_tokens if image is not None else None


class DeviceImageView(View):
    """The current picture of a rotation, for devices outside Home Assistant.

    The URL stays the same while the rotation advances. Query: width, height (default the entity
    size), fit=cover|contain (default contain). ETag and Last-Modified let a device skip a picture
    it already has.

    A device authenticates through the kit's @handler(tokens=...): any logged-in user or long-lived
    token, or ?token= with the image entity's current access token (the one in its entity_picture,
    which Home Assistant changes every 5 minutes and keeps the last two of). A device that talks to
    Home Assistant, such as ESPHome, reads that token and needs no long-lived token of its own. The
    token opens only its own entity. The request URL holds the token: this view logs no URLs.

    When the current item is a /media video (a Live Photo or any clip), the same endpoint and token
    serve its extra representations, as extra query options on the poster: by default the poster
    still (so an image-only consumer is unchanged), and with ``motion=<i>`` one baseline-JPEG motion
    frame ``i`` at the requested size. The frame sequence is the kit's one-pass ``motion()`` cache;
    its length defaults to the item's advertised ``motion_frames`` and may be overridden with
    ``count=<n>`` (evenly spaced) or ``fps=<f>`` (real-time). The consumer passes its own geometry
    (e.g. the fz18 panel's 240x240) in ``width``/``height``; nothing is baked here.
    """

    url = DEVICE_IMAGE_URL
    name = "api:shoebox:image"
    requires_auth = False  # @handler authenticates (tokens=...), as the kit's http feature does

    @handler(ANY_QUERY, tokens=_image_tokens)
    async def get(
        self, request: web.Request, data: dict[str, Any], entity_id: str
    ) -> web.StreamResponse:
        hass = request.app[KEY_HASS]
        image = _image_entity(request, entity_id)  # ours: @handler let the request through
        rotation_id = image.registry_entry.config_subentry_id
        # query is validated before the item is looked at, so a bad request is a 400 whether or not
        # the rotation shows anything yet (the look applies to a picture item; a video ignores it)
        try:
            size = f"{data.get('width', ENTITY_SIZE[0])}x{data.get('height', ENTITY_SIZE[1])}"
            width, height, fit = parse_size(size, data.get("fit", "contain"))
        except ValueError:
            raise HttpError(400, f"width and height 1..{MAX_SIDE}, fit cover or contain") from None
        try:
            look = imaging.parse_look(data)
        except ValueError:
            raise HttpError(400, LOOK_HELP) from None
        try:
            shoebox = loaded_shoebox(hass)
            state = shoebox.rotations.state(rotation_id)
            if state.file is None:
                raise NotFound("the rotation shows no picture yet")
            last_modified = _last_modified(state.updated)
            if media.is_video(state.file):
                return await self._video(
                    request, shoebox, state.file, data, width, height, last_modified
                )
            return await self._picture(
                request, shoebox, state.file, width, height, fit, look, last_modified
            )
        except NotFound:
            raise
        except HomeAssistantError as err:
            raise NotFound(str(err)) from err

    async def _picture(
        self,
        request: web.Request,
        shoebox: Shoebox,
        file: str,
        width: int,
        height: int,
        fit: imaging.Fit,
        look: imaging.Look,
        last_modified: str | None,
    ) -> web.StreamResponse:
        # a device that has the picture already gets 304 before anything is prepared
        etag = f'"{await shoebox.picture_key(file, width, height, fit, look)}"'
        headers = {hdrs.ETAG: etag, hdrs.CACHE_CONTROL: "no-cache"}
        if last_modified:
            headers[hdrs.LAST_MODIFIED] = last_modified
        if etag in request.headers.get(hdrs.IF_NONE_MATCH, ""):
            return web.Response(status=304, headers=headers)
        variant = await shoebox.picture(file, width, height, fit, look=look)
        headers[hdrs.ETAG] = f'"{variant.key}"'
        return web.Response(body=variant.data, content_type=look.mime, headers=headers)

    async def _video(
        self,
        request: web.Request,
        shoebox: Shoebox,
        file: str,
        data: dict[str, Any],
        width: int,
        height: int,
        last_modified: str | None,
    ) -> web.StreamResponse:
        """A video rotation item: its poster still by default, or a baseline-JPEG motion frame with
        ``motion=<i>``. Display options (colors, format) do not apply: a video serves baseline JPEG,
        which small displays decode."""
        if "motion" in data:
            return await self._motion(request, shoebox, file, data, width, height, last_modified)
        variant = await shoebox.video_poster(file, width, height)
        etag = f'"{variant.key}"'
        headers = {hdrs.ETAG: etag, hdrs.CACHE_CONTROL: "no-cache"}
        if last_modified:
            headers[hdrs.LAST_MODIFIED] = last_modified
        if etag in request.headers.get(hdrs.IF_NONE_MATCH, ""):
            return web.Response(status=304, headers=headers)
        return web.Response(body=variant.data, content_type="image/jpeg", headers=headers)

    async def _motion(
        self,
        request: web.Request,
        shoebox: Shoebox,
        file: str,
        data: dict[str, Any],
        width: int,
        height: int,
        last_modified: str | None,
    ) -> web.StreamResponse:
        try:
            index = int(data["motion"])
            count = int(data["count"]) if data.get("count") is not None else None
            fps = float(data["fps"]) if data.get("fps") is not None else None
            if index < 0 or (count is not None and fps is not None):
                raise ValueError(data)
        except ValueError, KeyError:
            raise HttpError(
                400, "motion is the frame index (>= 0); give at most one of count, fps"
            ) from None
        if count is None and fps is None:  # the item's own advertised sequence length
            count = (await shoebox.rotation_item(file)).motion_frames
        motion = await shoebox.video_motion(file, width, height, count=count, fps=fps)
        frame = motion.frame(index if index < motion.count else motion.count - 1)
        etag = hashlib.sha1(frame, usedforsecurity=False).hexdigest()
        headers = {hdrs.ETAG: f'"{etag}"', hdrs.CACHE_CONTROL: "no-cache"}
        if last_modified:
            headers[hdrs.LAST_MODIFIED] = last_modified
        if f'"{etag}"' in request.headers.get(hdrs.IF_NONE_MATCH, ""):
            return web.Response(status=304, headers=headers)
        return web.Response(body=frame, content_type="image/jpeg", headers=headers)


class MediaView(View):
    """A picture of a rotation, for the media browser and media players.

    Media players fetch it with a URL that Home Assistant signs for its content user, so any user
    may fetch it; only pictures the rotation selects are served.
    """

    url = MEDIA_URL
    name = "api:shoebox:media"

    @handler(ANY_QUERY)
    async def get(
        self, request: web.Request, data: dict[str, Any], rotation_id: str, path: str
    ) -> web.StreamResponse:
        hass = request.app[KEY_HASS]
        thumb = data.get("thumb") == "1"
        try:
            shoebox = loaded_shoebox(hass)
            entry = loaded_entry(hass)
            rotation = rotations_of(entry).get(rotation_id) if entry else None
            if rotation is None:
                raise NotFound("no such rotation")
            patterns = rotation.data.get(CONF_PATTERNS, [])
            if not await shoebox.run(shoebox.library.selects, path, patterns):
                raise NotFound("not a picture of this rotation")
            if media.is_video(path):  # a video rotation item serves its poster still, as a JPEG
                variant = await shoebox.video_poster(
                    path, *(VIDEO_POSTER_SIZE if thumb else MEDIA_SIZE)
                )
            elif thumb:
                variant = await shoebox.picture(path, 320, 320, "cover")
            else:
                variant = await shoebox.picture(path, *MEDIA_SIZE, "contain")
        except NotFound:
            raise
        except HomeAssistantError as err:
            raise NotFound(str(err)) from err
        headers = cached(request, variant.key, max_age=3600)
        return web.Response(body=variant.data, content_type="image/jpeg", headers=headers)


class VideoView(View):
    """A video in the chosen media folders, for the panel: a poster still, or a transcoded tier to
    play. The kit's video feature derives them (``runtime`` -> ``_kit.video``, ffmpeg) through the
    shared cache.

    The panel reaches it with signed URLs (a ``<video>`` and an ``<img>`` cannot send the
    Authorization header). Query: path, and one of poster=1 (a JPEG still, size=WxH optional) or
    tier=preview|full (an H.264/MP4 at that tier, served from disk so aiohttp answers Range with
    206). Without one, the play tier. Grants are checked here exactly as for pictures: a video the
    asker may not see is a 403.
    """

    url = VIDEO_URL
    name = "api:shoebox:video"

    @handler(ANY_QUERY)
    async def get(self, request: web.Request, data: dict[str, Any]) -> web.StreamResponse:
        hass = request.app[KEY_HASS]
        try:
            path = await _allowed(request, data.get("path", ""), SEE)
            shoebox = loaded_shoebox(hass)
            if data.get("strip") == "1":
                return await self._strip(request, shoebox, path, data)
            if data.get("poster") == "1":
                return await self._poster(request, shoebox, path, data)
            return await self._play(shoebox, path, data.get("tier", VIDEO_PLAY_TIER))
        except NotAllowed:
            raise
        except NotFound:
            raise
        except HomeAssistantError as err:
            raise NotFound(str(err)) from err

    async def _poster(
        self, request: web.Request, shoebox: Shoebox, path: str, data: dict[str, Any]
    ) -> web.StreamResponse:
        try:
            width, height = (
                parse_size(data["size"], "cover")[:2] if data.get("size") else VIDEO_POSTER_SIZE
            )
            at = float(data["at"]) if data.get("at") is not None else None
        except ValueError:
            raise HttpError(400, f"size is WxH (1..{MAX_SIDE}), at is seconds") from None
        # the editor (full=1) grabs on the media timeline, so a trimmed clip's full range shows
        variant = await shoebox.video_poster(
            path, width, height, at=at, ignore_editlist=data.get("full") == "1"
        )
        headers = cached(request, variant.key, max_age=3600)
        return web.Response(body=variant.data, content_type="image/jpeg", headers=headers)

    async def _strip(
        self, request: web.Request, shoebox: Shoebox, path: str, data: dict[str, Any]
    ) -> web.StreamResponse:
        """One frame of the video editor's filmstrip: the kit's motion(count=N) run (one ffmpeg
        pass, cached as a unit) sliced to frame ``i``. count, i and the size come from the request;
        with full=1 the strip spans the clip's full media length (ignoring the edit list), so a
        trimmed clip's whole range shows and the trim can be widened again."""
        try:
            width, height = parse_size(data["size"], "cover")[:2]
            count = int(data["count"])
            index = int(data["i"])
            if not (count > 0 and 0 <= index < count):
                raise ValueError(data)
        except ValueError, KeyError:
            raise HttpError(
                400, f"size is WxH (1..{MAX_SIDE}), count > 0, 0 <= i < count"
            ) from None
        if data.get("full") == "1":
            full = (await shoebox.media_window(path))[0]
            motion = await shoebox.video_motion(
                path, width, height, count=count, start=0.0, duration=full, ignore_editlist=True
            )
        else:
            motion = await shoebox.video_motion(path, width, height, count=count)
        frame = motion.frame(index if index < motion.count else motion.count - 1)
        etag = hashlib.sha1(frame, usedforsecurity=False).hexdigest()
        headers = cached(request, etag, max_age=3600)
        return web.Response(body=frame, content_type="image/jpeg", headers=headers)

    async def _play(self, shoebox: Shoebox, path: str, tier: str) -> web.StreamResponse:
        variant = await shoebox.video_transcode(path, tier)
        real = shoebox.cache_file(variant.key)
        name = f"{Path(path).name.rpartition('.')[0] or Path(path).name}.mp4"
        # the MP4 bytes live in the cache file; aiohttp answers Range requests (206) from it, and
        # the explicit content type overrides its guess from the cache's .jpg name
        return file_response(
            real, name=name, download=False, headers={hdrs.CONTENT_TYPE: "video/mp4"}
        )


class DownloadView(View):
    """A file from the chosen media folders, as it is: ?path=<path>, for whoever may see it.

    The panel saves files through a signed URL, and reads the start of text files with a Range
    request through fetchWithAuth.
    """

    url = DOWNLOAD_URL
    name = "api:shoebox:download"

    @handler(ANY_QUERY)
    async def get(self, request: web.Request, data: dict[str, Any]) -> web.StreamResponse:
        hass = request.app[KEY_HASS]
        try:
            path = await _allowed(request, data.get("path", ""), SEE)
            shoebox = loaded_shoebox(hass)
            real = await shoebox.run(shoebox.library.resolve_file, path)
        except NotAllowed:
            raise
        except HomeAssistantError as err:
            raise NotFound(str(err)) from err
        return file_response(real)


class UploadView(View):
    """POST multipart/form-data with a part named "file" to ?folder=<folder>, such as local/Family.

    Needs change on that folder. The declared type must be a picture, video or audio. The body
    streams into a hidden temporary file in the folder, which then moves to a free name: an
    existing file is never replaced.
    """

    url = UPLOAD_URL
    name = "api:shoebox:upload"

    @handler(ANY_QUERY)
    async def post(self, request: web.Request, data: dict[str, Any]) -> web.StreamResponse:
        hass = request.app[KEY_HASS]
        try:
            shoebox = loaded_shoebox(hass)
            target = data.get("folder", "")
            if target.strip().strip("/"):  # "" is refused below, as before
                target = await _allowed(request, target, CHANGE, folder=True)
            folder = await shoebox.run(shoebox.library.upload_folder, target)
            got = await receive_file(request, "file", folder, max_bytes=MAX_UPLOAD_BYTES)
            try:
                name = await shoebox.run(upload.safe_name, got.filename)
                await shoebox.run(upload.check_type, name, got.content_type)
                rel = await shoebox.run(shoebox.library.finish_upload, folder, got.path, name)
            except BaseException:
                await hass.async_add_executor_job(partial(got.path.unlink, missing_ok=True))
                raise
        except NotAllowed:
            raise
        except HomeAssistantError as err:
            raise HttpError(400, str(err)) from err
        _LOGGER.info("%s uploaded %s", request[KEY_HASS_USER].name, rel)
        return self.json({"path": rel})
