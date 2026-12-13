"""The running integration: the chosen media folders, the cache of prepared pictures, rotations."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
import os
from pathlib import Path
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from . import imaging, media
from ._kit import video
from ._kit.variants import ImageError as PictureError, Variant, VariantCache
from ._kit.video import VideoError
from .const import (
    CACHE_FOLDER,
    CONCURRENT_RENDERS,
    CONF_CACHE_SIZE,
    CONF_FOLDERS,
    CONF_SHOW_IN_SIDEBAR,
    DEFAULT_CACHE_SIZE_MB,
    DEFAULT_FOLDERS,
    DOMAIN,
    ROTATION_MOTION_DEFAULT_FRAMES,
    ROTATION_MOTION_FPS,
    ROTATION_MOTION_MAX_FRAMES,
    SUBENTRY_ROTATION,
)
from .errors import MediaError, ShoeboxError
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


def chosen_folders(options: Mapping[str, Any]) -> list[str]:
    return list(options.get(CONF_FOLDERS, DEFAULT_FOLDERS))


def media_folders(hass: HomeAssistant, options: Mapping[str, Any]) -> dict[str, Path]:
    """The chosen media folders that Home Assistant knows, by name ("local" is My media)."""
    known = hass.config.media_dirs
    return {name: Path(known[name]) for name in chosen_folders(options) if name in known}


def variant_cache(hass: HomeAssistant, options: Mapping[str, Any]) -> VariantCache:
    size_mb = int(options.get(CONF_CACHE_SIZE, DEFAULT_CACHE_SIZE_MB))
    return VariantCache(Path(hass.config.path(CACHE_FOLDER)), size_mb * MB)


class Shoebox:
    def __init__(self, hass: HomeAssistant, options: Mapping[str, Any]) -> None:
        self.hass = hass
        self.library = Library(media_folders(hass, options))
        self.cache = variant_cache(hass, options)
        self.show_in_sidebar = bool(options.get(CONF_SHOW_IN_SIDEBAR, True))
        self._renders = asyncio.Semaphore(CONCURRENT_RENDERS)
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

    def cache_file(self, key: str) -> Path:
        """The on-disk path of a cached variant. The shared cache names every variant ``<key>.jpg``
        whatever its bytes, so a transcode's MP4 lives there too; the video view serves it from
        disk (aiohttp answers Range requests with 206) with the right content type."""
        return self.cache.directory / f"{key}.jpg"

    async def video_poster(
        self,
        path: str,
        width: int,
        height: int,
        *,
        at: float | None = None,
        ignore_editlist: bool = False,
    ) -> Variant:
        """A still JPEG from a video at a size (the kit poster; the Live Photo hero frame, else the
        clip midpoint), through the cache. Runs ffmpeg in the executor, bounded like renders.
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
            return video.poster(
                self.cache, source, ffmpeg, width, height, at=moment, ignore_editlist=ignore
            )

        async with self._renders:
            return await self.run(make)

    async def media_window(self, path: str) -> tuple[float, float, float]:
        """A video's full media length and current trim window in seconds (``full, start, end``),
        from the file's boxes only. The full length survives a trim, so the editor can widen a
        trimmed clip back out (see ``video.media_window``)."""
        source = await self.run(self.library.resolve_file, path)
        return await self.run(media_window, source)

    async def video_meta(self, path: str) -> tuple[float, float | None]:
        """A video's duration (seconds) and its Live Photo hero-frame time (seconds, or None),
        read from the file's boxes only (no ffmpeg)."""
        source = await self.run(self.library.resolve_file, path)

        def read() -> tuple[float, float | None]:
            return video.inspect(source).duration, video.still_image_time(source)

        return await self.run(read)

    async def video_motion(
        self,
        path: str,
        width: int,
        height: int,
        *,
        count: int | None = None,
        fps: float | None = None,
        start: float = 0.0,
        duration: float | None = None,
        ignore_editlist: bool = False,
    ) -> video.Motion:
        """A run of baseline-JPEG frames sampled from the clip (the kit's motion), through the
        cache. Give exactly one of ``count`` (evenly-spaced across the clip — a filmstrip) or
        ``fps`` (real-time sampling); the kit clamps both and refuses neither/both. One ffmpeg pass,
        cached as a unit, bounded like renders; the hero-frame scrubber and the panel's Live-Photo
        animation read these frames. ``start``/``duration`` bound the window and ``ignore_editlist``
        samples the media timeline (a trimmed clip's full range, for the editor)."""
        source = await self.run(self.library.resolve_file, path)
        make = partial(
            video.motion,
            self.cache,
            source,
            video.ffmpeg_binary(self.hass),
            width=width,
            height=height,
            count=count,
            fps=fps,
            start=start,
            duration=duration,
            ignore_editlist=ignore_editlist,
        )
        async with self._renders:
            return await self.run(make)

    async def rotation_item(self, path: str) -> ItemInfo:
        """Whether a rotation's current item is a live (video/Live Photo) item and, if so, its
        duration and the number of motion frames shoebox serves by default. A plain picture is not
        live (no ffmpeg, no file read beyond the extension). A video whose duration cannot be read
        (a container the stdlib inspector does not parse) still serves motion, at a default
        count."""
        if not media.is_video(path):
            return ItemInfo(live=False, duration=None, motion_frames=0)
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

    async def set_still(self, path: str, seconds: float) -> float:
        """Set a Live Photo's hero-frame time (a media time) and bump the file's mtime so the signed
        poster/thumb URLs (versioned by mtime) refresh. Returns the exact time set. The hero is a
        media time throughout (read back with the edit list ignored), so a trim never moves it. The
        write is lossless, metadata-only and atomic (see ``video.set_still_image_time``)."""
        source = await self.run(self.library.resolve_file, path)

        def write() -> float:
            set_to = set_still_image_time(source, source, seconds)
            os.utime(source)  # a strictly newer mtime, so cached variants age out and URLs refresh
            return set_to

        return await self.run(write)

    async def rotate_video(self, path: str, quarter_turns: int) -> int:
        """Rotate a video's display by ``quarter_turns`` x 90 degrees (lossless, metadata-only) and
        bump the file's mtime so the signed poster/thumb/play URLs refresh. Returns the new absolute
        rotation in degrees (see ``video.rotate``)."""
        source = await self.run(self.library.resolve_file, path)

        def write() -> int:
            result = rotate(source, source, quarter_turns)
            os.utime(source)
            return result

        return await self.run(write)

    async def trim_video(self, path: str, start: float, end: float) -> float:
        """Trim a video's playable range to ``[start, end]`` seconds (lossless, metadata-only) and
        bump the file's mtime so the signed URLs refresh. Returns the new playable duration (see
        ``video.trim``)."""
        source = await self.run(self.library.resolve_file, path)

        def write() -> float:
            result = trim(source, source, start, end)
            os.utime(source)
            return result

        return await self.run(write)

    async def video_transcode(self, path: str, tier: str) -> Variant:
        """A browser H.264/MP4 of a video at a shared tier preset (``preview``/``full``, faststart),
        through the cache. The bytes land in the cache file (cache_file), which the view serves with
        Range."""
        source = await self.run(self.library.resolve_file, path)
        make = partial(
            video.transcode_tier, self.cache, source, video.ffmpeg_binary(self.hass), tier
        )
        async with self._renders:
            return await self.run(make)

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

    async def canonical(self, path: str, *, allow_folder: bool = False) -> str:
        """The path as rotations store it and grants are checked on (grants.py), whatever form
        the caller used (absolute, through a link); it need not exist."""
        real = await self.run(partial(self.library.resolve, path, allow_folder=allow_folder))
        return self.library.relative(real)

    async def run[T](self, func: Callable[..., T], *args: Any) -> T:
        """Run file or picture work in the executor; its errors become translated HA errors."""
        try:
            return await self.hass.async_add_executor_job(func, *args)
        except (ShoeboxError, PictureError, VideoError) as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=_PICTURE_KEYS.get(err.key, err.key),
                translation_placeholders=err.placeholders,
            ) from err
        except OSError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="file_error",
                translation_placeholders={
                    "error": err.strerror or str(err),
                    "path": self._shown(err.filename),
                },
            ) from err


def loaded_entry(hass: HomeAssistant) -> ConfigEntry[Shoebox] | None:
    """Shoebox's config entry while it is loaded (there is at most one)."""
    entries: list[ConfigEntry[Shoebox]] = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0] if entries else None


def loaded_shoebox(hass: HomeAssistant) -> Shoebox:
    if entry := loaded_entry(hass):
        return entry.runtime_data
    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")


def rotations_of(entry: ConfigEntry[Shoebox]) -> dict[str, ConfigSubentry]:
    """The entry's rotations by subentry id."""
    return {
        sub.subentry_id: sub
        for sub in entry.subentries.values()
        if sub.subentry_type == SUBENTRY_ROTATION
    }
