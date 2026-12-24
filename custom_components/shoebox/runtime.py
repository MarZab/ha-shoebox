"""The running integration: the chosen media folders, the cache of prepared pictures, rotations."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Mapping
import contextlib
from dataclasses import dataclass, replace
from functools import lru_cache, partial
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
from typing import Any, Final
import uuid

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import async_call_later
from PIL import Image

from . import imaging, media
from ._kit import video
from ._kit.access import Who
from ._kit.imaging import JPEG_QUALITY
from ._kit.variants import ImageError as PictureError, Variant, VariantCache
from ._kit.video import VideoError
from .changes import Changes
from .const import (
    CACHE_FOLDER,
    CONCURRENT_RENDERS,
    CONCURRENT_TRANSCODES,
    CONF_CACHE_SIZE,
    CONF_FOLDERS,
    CONF_SHOW_IN_SIDEBAR,
    DEFAULT_CACHE_SIZE_MB,
    DEFAULT_FOLDERS,
    DOMAIN,
    MAX_MOTION_SIDE,
    MAX_PLAYING,
    MAX_SIDE,
    PLAYING_LIFETIME_S,
    ROTATION_MOTION_DEFAULT_FRAMES,
    ROTATION_MOTION_FPS,
    ROTATION_MOTION_MAX_FRAMES,
    SUBENTRY_ROTATION,
)
from .errors import MediaError, ShoeboxError
from .grants import CHANGE, folder_resource, grants_of, item_resource
from .library import Library
from .rotations import Rotations
from .video import media_window, rotate, set_still_image_time, trim

MB = 1024 * 1024

# _kit.imaging names its picture errors picture_*; the integration's translations use these shorter
# keys. Its other keys (not_jpeg, damaged_jpeg, rotate_by_90) are already the integration's own.
_PICTURE_KEYS: Final = {
    "picture_unreadable": "unreadable",
    "picture_too_large": "too_large",
    "picture_invalid_fit": "invalid_fit",
}
# The folders of an absolute path in a message ("/config/.cache/" of "/config/.cache/a.tmp")
_HOST_FOLDERS: Final = re.compile(r"(?<![^\s'\"`(=:])/(?:[^/\s'\"`]+/)+")
_MAX_SECONDS: Final = 1e9


def seconds(value: str | float) -> float:
    """A number a request gives (seconds, or frames in one); ValueError for nan, inf and what no
    video reaches."""
    number = float(value)
    if not abs(number) <= _MAX_SECONDS:  # also refuses nan
        raise ValueError(value)
    return number


@dataclass(frozen=True)
class ItemInfo:
    """What a rotation's current item offers a consumer beyond a still image. A plain picture is not
    live; a /media video (a Live Photo or any clip) is, with its duration and the number of motion
    frames shoebox serves by default. The image entity advertises these as its live/motion_frames/
    duration attributes, and the device image URL's motion option uses motion_frames as its default
    sequence length."""

    live: bool
    duration: float | None
    motion_frames: int


NOT_LIVE: Final = ItemInfo(live=False, duration=None, motion_frames=0)


@dataclass(frozen=True)
class Clip:
    """A video as its editor shows it, in seconds. All but ``duration`` are media times: on the
    full length, which a trim does not shrink, so the window can be widened again."""

    duration: float  # as played
    still: float | None  # a Live Photo's hero frame
    full: float
    start: float
    end: float
    modified: float  # the file's mtime, the version in its URLs

    @property
    def poster(self) -> float:
        """The moment that stands for the clip: the hero frame, else the middle of the window."""
        return self.still if self.still is not None else (self.start + self.end) / 2


def chosen_folders(options: Mapping[str, Any]) -> list[str]:
    return list(options.get(CONF_FOLDERS, DEFAULT_FOLDERS))


def media_folders(hass: HomeAssistant, options: Mapping[str, Any]) -> dict[str, Path]:
    """The chosen media folders that Home Assistant knows, by name ("local" is My media)."""
    known = hass.config.media_dirs
    return {name: Path(known[name]) for name in chosen_folders(options) if name in known}


def variant_cache(hass: HomeAssistant, options: Mapping[str, Any]) -> VariantCache:
    size_mb = int(options.get(CONF_CACHE_SIZE, DEFAULT_CACHE_SIZE_MB))
    return VariantCache(Path(hass.config.path(CACHE_FOLDER)), size_mb * MB)


def _displayed(
    source: Path, width: int, height: int, fit: imaging.Fit, limit: int
) -> tuple[int, int]:
    """The size of a video's still in a box (at most `limit` a side): the box itself for cover, and
    for contain the video's shape as shown fitted inside it, as a picture's. The box too when the
    file does not tell its shape."""
    width, height = min(width, limit), min(height, limit)
    if fit == "cover":
        return width, height
    try:
        info = video.inspect(source)
    except VideoError:
        return width, height
    if not (info.width and info.height):
        return width, height
    scale = min(width / info.width, height / info.height)
    return max(1, round(info.width * scale)), max(1, round(info.height * scale))


def _even(side: int) -> int:
    """ffmpeg's crop rounds an odd side down: ask for one pixel more, and cut it (_cut)."""
    return side + side % 2


def _cut(jpeg: bytes, width: int, height: int) -> bytes:
    """A still without the pixels it has more than width x height."""
    with Image.open(io.BytesIO(jpeg)) as im:
        if im.width <= width and im.height <= height:
            return jpeg
        out = io.BytesIO()
        im.crop((0, 0, min(width, im.width), min(height, im.height))).save(
            out, "JPEG", quality=JPEG_QUALITY
        )
    return out.getvalue()


def _window(source: Path) -> tuple[float, float, float]:
    """``video.media_window``, or the whole played duration for a clip whose boxes do not tell it
    (which trimming then refuses)."""
    try:
        return media_window(source)
    except VideoError:
        duration = video.inspect(source).duration
        return duration, 0.0, duration


@lru_cache(maxsize=32)
def _media_length(source: Path, _size: int, _mtime_ns: int) -> float:
    """A video's full length, read once per version of the file: a filmstrip asks per frame."""
    return _window(source)[0]


def _version(source: Path) -> tuple[int, int]:
    stat = source.stat()
    return stat.st_size, stat.st_mtime_ns


def _unlink(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


type _Play = tuple[Path, tuple[int, int], str]  # a file, its version, and the tier it plays at


class Playing:
    """The transcodes being played, each in a hidden file of its own in the cache folder.

    A player sends many Range requests, and the cache may keep nothing (size 0), or evict the entry
    between two of them. The file is a hard link to the cache's own where there is one, so it costs
    no space and the MP4 is not read again for each request. It goes some minutes after the last
    request, when newer ones need its place, and when Shoebox unloads or Home Assistant stops; what
    a crash left goes before the next video plays. A player reading it then reads on: the open file
    stays until closed.
    """

    def __init__(self, hass: HomeAssistant, cache: VariantCache) -> None:
        self._hass = hass
        self._cache = cache
        self._limit = asyncio.Semaphore(CONCURRENT_TRANSCODES)
        self._files: dict[_Play, tuple[Path, CALLBACK_TYPE]] = {}  # least recently used first
        self._making: dict[_Play, asyncio.Task[Path]] = {}
        self._prefix = f".playing-{uuid.uuid4().hex}-"
        self._open = False
        self._closed = False

    async def async_file(self, shoebox: Shoebox, source: Path, tier: str) -> Path:
        """The MP4 of a video at a tier, transcoded now when it is not there."""
        if not self._open:
            self._until_unload(shoebox)
        play = (source, await shoebox.run(_version, source), tier)
        if play in self._files:
            path = self._files[play][0]
            there = await shoebox.run(os.path.exists, path)  # clearing the cache takes it
            # its time may have ended while that was looked up
            if there and play in self._files and self._files[play][0] == path:
                self._keep(play, path)
                return path
        if (task := self._making.get(play)) is None:
            task = self._hass.async_create_background_task(
                self._async_make(shoebox, play), "shoebox transcode"
            )
            self._making[play] = task
            task.add_done_callback(partial(self._made, play))
        # Home Assistant cancels a request its client dropped, as players do when they seek; the
        # transcode goes on, for the next request
        return await asyncio.shield(task)

    def _until_unload(self, shoebox: Shoebox) -> None:
        entry = loaded_entry(self._hass)
        if entry is None or entry.runtime_data is not shoebox:
            raise _not_loaded()
        self._open = True
        entry.async_on_unload(self._close)
        entry.async_on_unload(
            self._hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._close)
        )

    async def _async_make(self, shoebox: Shoebox, play: _Play) -> Path:
        async with self._limit:
            path = await shoebox.run(self._make, play[0], play[2])
        if self._closed:
            await self._hass.async_add_executor_job(_unlink, path)
            raise _not_loaded()
        self._keep(play, path)
        return path

    def _make(self, source: Path, tier: str) -> Path:
        variant = video.transcode_tier(self._cache, source, video.ffmpeg_binary(self._hass), tier)
        folder = self._cache.directory
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob(".playing-*.tmp"):
            if not old.name.startswith(self._prefix):
                _unlink(old)
        # hidden and .tmp, so that clearing the cache takes it as one of its own temporary files
        path = folder / f"{self._prefix}{uuid.uuid4().hex}.tmp"
        try:
            os.link(folder / f"{variant.key}.jpg", path)  # the cache names every variant .jpg
        except OSError:  # not kept, evicted already, or a file system without hard links
            try:
                path.write_bytes(variant.data)
            except BaseException:
                _unlink(path)
                raise
        return path

    @callback
    def _made(self, play: _Play, task: asyncio.Task[Path]) -> None:
        self._making.pop(play, None)
        if not task.cancelled():
            task.exception()  # seen, also when every request that waited for it is gone

    @callback
    def _keep(self, play: _Play, path: Path) -> None:
        """Keep the file from now on for its lifetime, as the most recently used one."""
        if (known := self._files.pop(play, None)) is not None:
            known[1]()
            if known[0] != path:
                self._hass.async_add_executor_job(_unlink, known[0])
        job = HassJob(partial(self._drop, play), cancel_on_shutdown=True)
        self._files[play] = (path, async_call_later(self._hass, PLAYING_LIFETIME_S, job))
        while len(self._files) > MAX_PLAYING:
            self._drop(next(iter(self._files)))

    @callback
    def _drop(self, play: _Play, _now: object = None) -> None:
        if (known := self._files.pop(play, None)) is not None:
            known[1]()
            self._hass.async_add_executor_job(_unlink, known[0])

    async def _close(self, _event: object = None) -> None:
        self._closed = True
        files = list(self._files.values())
        self._files.clear()
        for path, cancel in files:
            cancel()
            await self._hass.async_add_executor_job(_unlink, path)


class Shoebox:
    def __init__(self, hass: HomeAssistant, options: Mapping[str, Any]) -> None:
        self.hass = hass
        self.library = Library(media_folders(hass, options))
        self.cache = variant_cache(hass, options)
        self.show_in_sidebar = bool(options.get(CONF_SHOW_IN_SIDEBAR, True))
        self._renders = asyncio.Semaphore(CONCURRENT_RENDERS)
        self._playing = Playing(hass, self.cache)
        self._changes = Changes()
        self._closed = False
        self.rotations = Rotations(hass, self.library, self.run)

    async def picture_key(
        self,
        path: str,
        width: int,
        height: int,
        fit: imaging.Fit,
        look: imaging.Look = imaging.Look(),  # noqa: B008  # frozen
    ) -> str:
        """The key picture() would give, from the file's metadata only: no preparing."""
        source = await self.run(self.library.resolve_file, path)
        return await self.run(self.cache.key, source, width, height, fit, look.key)

    async def picture(
        self,
        path: str,
        width: int,
        height: int,
        fit: imaging.Fit,
        *,
        use_crop: bool = True,
        look: imaging.Look = imaging.Look(),  # noqa: B008  # frozen
        store: bool = True,
    ) -> Variant:
        """A picture in a media folder prepared at a size and look, through the cache; with
        store=False it is prepared the same way but not kept."""
        source = await self.run(self.library.resolve_file, path)
        make = partial(imaging.render, source, width, height, fit, use_crop, look)
        extra = ("" if use_crop else "nocrop") + look.key
        get = partial(self.cache.get, store=store)
        async with self._renders:
            return await self.run(get, source, width, height, fit, make, extra)

    async def video_poster(
        self,
        path: str,
        width: int,
        height: int,
        *,
        fit: imaging.Fit = "cover",
        at: float | None = None,
        ignore_editlist: bool = False,
    ) -> Variant:
        """A still JPEG from a video at a size (the kit poster; the Live Photo hero frame, else the
        clip midpoint), through the cache. Runs ffmpeg in the executor, bounded like renders. The
        kit only covers; ``contain`` asks it for the size of the video's shape inside the box.
        ``ignore_editlist`` grabs on the media timeline, so a trimmed clip's full range is reachable
        (the editor's scrubber). With no explicit time, a Live Photo's hero is rendered as a media
        time with the edit list ignored, so a trim never moves or blacks out the hero thumbnail."""
        source = await self.run(self.library.resolve_file, path)
        ffmpeg = video.ffmpeg_binary(self.hass)

        def make() -> Variant:
            moment, ignore = at, ignore_editlist
            if moment is None and not ignore:
                hero = video.still_image_time(source)  # the hero is a media time
                if hero is not None:
                    moment, ignore = hero, True
            w, h = _displayed(source, width, height, fit, MAX_SIDE)
            grab = partial(video.poster, self.cache, source, ffmpeg, at=moment)
            if fit == "cover" or (w % 2 == 0 and h % 2 == 0):
                return grab(width=w, height=h, ignore_editlist=ignore)
            still = grab(width=_even(w), height=_even(h), ignore_editlist=ignore)
            return replace(still, data=_cut(still.data, w, h), key=f"{still.key}-{w}x{h}")

        async with self._renders:
            return await self.run(make)

    async def clip(self, path: str) -> Clip:
        """What the video editor shows of a video, from the file's boxes only (no ffmpeg)."""

        def read() -> Clip:
            source = self.library.resolve_file(path)
            full, start, end = _window(source)
            return Clip(
                duration=video.inspect(source).duration,
                still=video.still_image_time(source),
                full=full,
                start=start,
                end=end,
                modified=source.stat().st_mtime,
            )

        return await self.run(read)

    async def video_frame(
        self,
        path: str,
        index: int,
        width: int,
        height: int,
        *,
        fit: imaging.Fit = "cover",
        count: int | None = None,
        fps: float | None = None,
        full: bool = False,
    ) -> tuple[bytes, str]:
        """Frame ``index`` (the last one when past the end) of a run of baseline JPEGs sampled from
        the clip (the kit's motion), and its ETag. Give exactly one of ``count`` (evenly spaced
        across the clip: a filmstrip) or ``fps`` (real-time sampling); the kit clamps both and
        refuses neither/both. The run is one ffmpeg pass, cached as a unit, bounded like renders.
        ``full`` samples the clip's full media length ignoring the edit list, so a trimmed clip's
        whole range shows and the trim can be widened again."""
        source = await self.run(self.library.resolve_file, path)
        ffmpeg = video.ffmpeg_binary(self.hass)

        def make() -> tuple[bytes, str]:
            w, h = _displayed(source, width, height, fit, MAX_MOTION_SIDE)
            contain = fit == "contain"
            motion = video.motion(
                self.cache,
                source,
                ffmpeg,
                width=_even(w) if contain else w,
                height=_even(h) if contain else h,
                count=count,
                fps=fps,
                duration=_media_length(source, *_version(source)) if full else None,
                ignore_editlist=full,
            )
            frame = motion.frame(min(index, motion.count - 1))
            if contain:
                frame = _cut(frame, w, h)
            return frame, hashlib.sha1(frame, usedforsecurity=False).hexdigest()

        async with self._renders:
            return await self.run(make)

    async def rotation_item(self, path: str) -> ItemInfo:
        """Whether a rotation's current item is a live (video/Live Photo) item and, if so, its
        duration and the number of motion frames shoebox serves by default. A plain picture is not
        live (no ffmpeg, no file read beyond the extension). A video whose duration cannot be read
        (a container the stdlib inspector does not parse) still serves motion, at a default
        count."""
        if not media.is_video(path):
            return NOT_LIVE
        source = await self.run(self.library.resolve_file, path)

        def read() -> ItemInfo:
            try:
                duration: float | None = video.inspect(source).duration
            except VideoError:
                duration = None
            if duration and duration > 0:
                frames = min(
                    ROTATION_MOTION_MAX_FRAMES, max(1, round(duration * ROTATION_MOTION_FPS))
                )
            else:
                frames = ROTATION_MOTION_DEFAULT_FRAMES
            return ItemInfo(live=True, duration=duration, motion_frames=frames)

        return await self.run(read)

    async def edit[T](self, who: Who, path: str, change: Callable[[Path], T]) -> T:
        """Every edit of a file goes through here: ``change`` gets the real path of the file at the
        canonical ``path`` (from ``allowed``) and replaces it atomically, in the executor, after
        every earlier change to it. One that was moved away or deleted meanwhile is refused, not
        written again. Rotations showing the file count as updated."""

        async def work() -> T:
            result = await self.run(lambda: change(self.library.resolve_file(path)))
            self.rotations.async_file_changed(path)
            return result

        return await self._change(who, path, work)

    async def relocate(
        self,
        who: Who,
        path: str,
        operation: Callable[[], str],
        *,
        to: str | None = None,
        into: str | None = None,
    ) -> str:
        """Move or rename the canonical ``path`` to ``to``, or delete it (None): ``operation`` does
        it and returns the path to answer with. ``into`` is the canonical folder a move goes to,
        which `who` must be allowed to change too. Rotations and grants follow."""

        async def work() -> str:
            result = await self.run(operation)
            new = None if to is None else result
            self.rotations.async_paths_moved(path, new)
            await grants_of(self.hass).async_paths_moved(path, new)
            return result

        return await self._change(who, path, work, to=to, into=into)

    async def _change[T](
        self,
        who: Who,
        path: str,
        work: Callable[[], Coroutine[Any, Any, T]],
        *,
        to: str | None = None,
        into: str | None = None,
    ) -> T:
        """Run a change while nothing else changes ``path`` (and ``to``). A request that goes away
        while it waits changes nothing; once started, the change ends (an executor job cannot be
        stopped) and keeps its paths until then.

        The changes it waited for may have put something else at its paths, or moved the grants: it
        is checked again when it is its turn, and until it ends nothing changes them."""

        async def checked() -> T:
            await self._still_allowed(who, path)
            if into is not None:
                await self._still_allowed(who, into, folder=True)
            return await work()

        if self._closed:
            raise _not_loaded()
        end = await self._changes.start(path, *([] if to is None else [to]))
        task = self.hass.async_create_task(checked(), "shoebox change")
        task.add_done_callback(lambda _: end())
        return await asyncio.shield(task)

    async def _still_allowed(self, who: Who, path: str, *, folder: bool = False) -> None:
        if await self.allowed(who, CHANGE, path, folder=folder) != path:  # now leads elsewhere
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="not_found",
                translation_placeholders={"path": path},
            )

    async def async_close(self) -> None:
        """Refuse new changes and wait for those under way, so none is running next to those of the
        instance a reload makes."""
        self._closed = True
        await self._changes.wait()

    # Each video edit is lossless and metadata-only (video.py). The file is replaced by a new one,
    # so its modification time, which versions the signed URLs, moves on by itself.

    async def set_still(self, who: Who, path: str, seconds: float) -> float:
        """Set a Live Photo's hero-frame time (a media time); returns the exact time set."""
        return await self.edit(who, path, lambda file: set_still_image_time(file, file, seconds))

    async def rotate_video(self, who: Who, path: str, quarter_turns: int) -> int:
        """Turn a video's display clockwise; returns the new absolute rotation in degrees."""
        return await self.edit(who, path, lambda file: rotate(file, file, quarter_turns))

    async def trim_video(self, who: Who, path: str, start: float, end: float) -> float:
        """Trim what a video plays to a window (media times); returns the new played duration."""
        return await self.edit(who, path, lambda file: trim(file, file, start, end))

    async def video_transcode(self, path: str, tier: str) -> Path:
        """A file with a browser H.264/MP4 of a video at a shared tier preset (``preview``/``full``,
        faststart), to serve with Range: made through the cache, and there while it is played
        whatever the cache keeps (``Playing``)."""
        source = await self.run(self.library.resolve_file, path)
        return await self._playing.async_file(self, source, tier)

    def _shown(self, filename: object) -> str:
        """A path for messages: prefixed below a media folder, else only its name; never the
        host's layout, which non-admin users of the device and media views would see."""
        if not filename:
            return ""
        path = Path(os.fsdecode(filename))  # type: ignore[arg-type]  # str, bytes or PathLike
        try:
            return self.library.relative(path)
        except MediaError:
            return path.name

    def _masked(self, text: str) -> str:
        """Another program's or module's message with the paths in it as _shown shows them."""
        roots = {
            base: name
            for name, folder in self.library.folders.items()
            for base in (str(folder), os.path.realpath(folder))
        }
        if roots:
            longest_first = sorted(map(re.escape, roots), key=len, reverse=True)
            root = re.compile(rf"(?<![\w.-])({'|'.join(longest_first)})(?![\w.-])")
            text = root.sub(lambda found: roots[found[1]], text)
        return _HOST_FOLDERS.sub("", text)

    async def canonical(self, path: str, *, allow_folder: bool = False) -> str:
        """The path as rotations store it and grants are checked on (grants.py), whatever form
        the caller used (absolute, through a link); it need not exist."""

        def locate() -> str:  # both steps look at the disk
            return self.library.relative(self.library.resolve(path, allow_folder=allow_folder))

        return await self.run(locate)

    async def allowed(self, who: Who, level: str, path: str, *, folder: bool = False) -> str:
        """The canonical path, when `who` may `level` it: the one check of every action, command
        and view that names a file. `folder`: what is in that folder (uploads, a move's target);
        otherwise the folder the file or folder is in. Raises NotAllowed."""
        rel = await self.canonical(path, allow_folder=folder)
        resource = folder_resource(rel) if folder else item_resource(rel)
        grants_of(self.hass).require(who, level, resource)
        return rel

    def _translated(self, err: Exception) -> HomeAssistantError:
        if isinstance(err, (ShoeboxError, PictureError, VideoError)):
            placeholders = dict(err.placeholders)
            if not isinstance(err, ShoeboxError) and "error" in placeholders:
                placeholders["error"] = self._masked(placeholders["error"])
            return ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=_PICTURE_KEYS.get(err.key, err.key),
                translation_placeholders=placeholders,
            )
        filename: object = getattr(err, "filename", None)
        error = getattr(err, "strerror", None) or str(err)
        if isinstance(err, shutil.Error) and err.args and isinstance(err.args[0], list):
            filename, _target, error = err.args[0][0]  # copying a folder: its first failure
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="file_error",
            translation_placeholders={
                "error": self._masked(str(error)),
                "path": self._shown(filename),
            },
        )

    async def run[T](self, func: Callable[..., T], *args: Any) -> T:
        """Run file or picture work in the executor; its errors become translated HA errors."""

        def call() -> T:
            try:
                return func(*args)
            except (ShoeboxError, PictureError, VideoError, OSError) as err:
                raise self._translated(err) from err  # here: naming a path looks at the disk

        return await self.hass.async_add_executor_job(call)


def loaded_entry(hass: HomeAssistant) -> ConfigEntry[Shoebox] | None:
    """Shoebox's config entry while it is loaded (there is at most one)."""
    entries: list[ConfigEntry[Shoebox]] = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0] if entries else None


def _not_loaded() -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")


def loaded_shoebox(hass: HomeAssistant) -> Shoebox:
    if entry := loaded_entry(hass):
        return entry.runtime_data
    raise _not_loaded()


def rotations_of(entry: ConfigEntry[Shoebox]) -> dict[str, ConfigSubentry]:
    """The entry's rotations by subentry id."""
    return {
        sub.subentry_id: sub
        for sub in entry.subentries.values()
        if sub.subentry_type == SUBENTRY_ROTATION
    }
