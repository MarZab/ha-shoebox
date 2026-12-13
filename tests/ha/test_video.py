"""The video view and the browse command's video items (the kit's video feature).

A real tiny H.264/MP4 clip is made with ffmpeg on the fly (lavfi testsrc), as the kit's own video
tests do, so the poster and tier run a genuine decode; the module is skipped when ffmpeg is not
installed (it is a manifest dependency, so normally present).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import io
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any

from homeassistant.components.image.const import DATA_COMPONENT as IMAGE_COMPONENT
from homeassistant.core import HomeAssistant
from PIL import Image
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import ClientSessionGenerator, WebSocketGenerator

from custom_components.shoebox.const import DOMAIN, TITLE, VIDEO_URL

from ..images import write_image
from .conftest import loaded, rotation  # noqa: F401  # loaded used as a fixture

type Ws = Callable[..., Awaitable[Any]]

PANEL = "image.panel"
PANEL_URL = f"/api/shoebox/image/{PANEL}"

ffmpeg = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(ffmpeg is None, reason="ffmpeg is not installed")


def _clip(path: Path) -> Path:
    """A tiny real H.264/MP4 test clip (ffmpeg's lavfi testsrc)."""
    subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=12",
            "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", str(path),
        ],
        check=True,
    )  # fmt: skip
    return path


LIVE_PHOTO = Path(__file__).parent.parent / "fixtures" / "live_photo.mov"


def _live_photo(path: Path) -> Path:
    """The committable Live Photo fixture: a real H.264 clip carrying still-image-time at 0.5 s (a
    synthetic metadata track spliced into an ffmpeg clip; see tests/fixtures/make_live_photo.py)."""
    shutil.copy(LIVE_PHOTO, path)
    return path


@pytest.fixture
async def ws(hass_ws_client: WebSocketGenerator, loaded: MockConfigEntry) -> Ws:  # noqa: F811
    client = await hass_ws_client()

    async def send(type_: str, **data: Any) -> Any:
        await client.send_json_auto_id({"type": f"shoebox/{type_}", **data})
        return await client.receive_json()

    return send


async def test_video_lists_with_a_poster_and_plays_at_a_tier(
    ws: Ws, media_root: Path, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """A /media video lists as type video with a signed poster thumbnail and a signed tier URL; the
    poster is a JPEG still and the tier is an H.264/MP4 served with Range (206), never the raw file
    (AC #1). Both URLs carry the file's mtime, so a re-encode of a changed file is a new URL."""
    _clip(media_root / "clip.mp4")
    items = (await ws("browse", path="local"))["result"]["items"]
    video = next(i for i in items if i["name"] == "clip.mp4")
    assert video["type"] == "video"
    assert "v=" in video["thumb"]  # the poster URL is versioned by the file's mtime
    assert "v=" in video["video"]  # and so is the tier URL

    anonymous = await hass_client_no_auth()  # a signed URL carries its own auth, as pictures do
    poster = await anonymous.get(video["thumb"])
    assert poster.status == 200
    assert poster.headers["Content-Type"] == "image/jpeg"

    played = await anonymous.get(video["video"])
    assert played.status == 200
    assert played.headers["Content-Type"] == "video/mp4"  # a bounded tier transcode, not the .mov
    ranged = await anonymous.get(video["video"], headers={"Range": "bytes=0-99"})
    assert ranged.status == 206  # aiohttp answers Range from the cached tier file


async def test_a_video_is_hidden_where_the_asker_may_not_see_it(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    hass_read_only_access_token: str,
    loaded: MockConfigEntry,  # noqa: F811
    media_root: Path,
) -> None:
    """Grants decide, exactly as for pictures: a logged-in user without the grant gets 403 (never
    a 401, which Home Assistant counts as a failed login) for the poster and the tier (AC #2)."""
    _clip(media_root / "clip.mp4")
    reader = await hass_client(hass_read_only_access_token)
    for params in ({"path": "local/clip.mp4", "poster": "1"}, {"path": "local/clip.mp4"}):
        response = await reader.get(VIDEO_URL, params=params)
        assert response.status == 403
        assert (await response.json())["message"]


async def test_video_rotate_turns_the_clip_and_refreshes_its_urls(ws: Ws, media_root: Path) -> None:
    """video-rotate turns the display losslessly and bumps the file's mtime, so the poster and thumb
    URLs (versioned by mtime) refresh. It returns the new rotation and a fresh poster."""
    clip = _clip(media_root / "clip.mp4")
    os.utime(clip, (1000, 1000))  # a known-old mtime, so the bump is unmistakable
    result = (await ws("video-rotate", path="local/clip.mp4", turns=1))["result"]
    assert result["rotation"] == 90
    assert "v=" in result["poster"]  # a signed poster URL, versioned by the new mtime
    assert os.path.getmtime(clip) > 1000  # the edit bumped mtime so cached URLs age out


async def test_video_trim_windows_the_clip_and_refreshes_its_urls(ws: Ws, media_root: Path) -> None:
    """video-trim windows the playable range losslessly (returning the new duration and a fresh
    poster) and bumps mtime; an empty range is refused with its translation key."""
    clip = _clip(media_root / "clip.mp4")  # a 1 s clip
    os.utime(clip, (1000, 1000))
    result = (await ws("video-trim", path="local/clip.mp4", start=0.25, end=0.75))["result"]
    assert result["duration"] == pytest.approx(0.5, abs=0.05)
    assert "v=" in result["poster"]
    assert os.path.getmtime(clip) > 1000

    empty = await ws("video-trim", path="local/clip.mp4", start=0.5, end=0.5)
    assert empty["error"]["translation_key"] == "video_trim_range"


async def test_video_stills_shows_the_full_length_and_window_after_a_trim(
    ws: Ws, media_root: Path, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """After a trim the editor still sees the full media length and the current window (so the clip
    can be widened again), and its filmstrip spans the full length: a frame past the window is a
    real JPEG, not empty (the strip ignores the edit list)."""
    _clip(media_root / "clip.mp4")  # a 1 s clip
    await ws("video-trim", path="local/clip.mp4", start=0.25, end=0.75)  # a ~0.5 s window
    stills = (await ws("video-stills", path="local/clip.mp4"))["result"]
    assert stills["media_duration"] == pytest.approx(1.0, abs=0.05)  # full length retained
    assert stills["duration"] == pytest.approx(0.5, abs=0.05)  # the played window
    assert stills["window"]["start"] == pytest.approx(0.25, abs=0.05)
    assert stills["window"]["end"] == pytest.approx(0.75, abs=0.05)

    anonymous = await hass_client_no_auth()  # the last frame sits near 1.0 s, past the 0.75 window
    last = await anonymous.get(stills["frames"][-1])
    assert last.status == 200
    assert last.headers["Content-Type"] == "image/jpeg"
    assert int(last.headers["Content-Length"]) > 0  # a real frame, reachable via ignore_editlist


async def test_a_live_photo_hero_survives_a_far_end_trim(
    ws: Ws, media_root: Path, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """The Live Photo hero is a media time: trimming to a window that excludes it (here the clip's
    far end) leaves still_image_time where it was, and the hero thumbnail is a real decoded frame —
    not the all-black an edit-list seek past the window would give (the regression this guards)."""
    _live_photo(media_root / "live.mov")  # a 2 s clip with the hero at 0.5 s
    await ws("video-trim", path="local/live.mov", start=1.9, end=2.0)  # a far-end window
    stills = (await ws("video-stills", path="local/live.mov"))["result"]
    assert stills["still"] == pytest.approx(0.5, abs=0.05)  # the hero, untouched by the window

    items = (await ws("browse", path="local"))["result"]["items"]
    video = next(i for i in items if i["name"] == "live.mov")
    anonymous = await hass_client_no_auth()
    poster = await anonymous.get(video["thumb"])  # the listing thumb is the hero frame
    assert poster.status == 200
    frame = Image.open(io.BytesIO(await poster.read())).convert("L")
    assert max(frame.getextrema()) > 20  # a real hero frame, not an all-black past-the-window seek


# ---------------------------------------------------------------- a video in the rotation


async def _panel(hass: HomeAssistant, media_root: Path) -> MockConfigEntry:
    """A rotation over a /media video (a clip) and a picture; "local/clip.mov" sorts first, so the
    first Next lands on the video and the second on the picture."""
    _clip(media_root / "clip.mov")
    write_image(media_root / "photo.jpg")
    entry = MockConfigEntry(
        domain=DOMAIN, title=TITLE, data={}, subentries_data=[rotation("Panel", "local/**")]
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    return entry


async def _next(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.panel_next"}, blocking=True
    )
    await hass.async_block_till_done()


async def test_rotation_image_advertises_a_video_item_and_falls_back_to_the_poster(
    hass: HomeAssistant, media_root: Path
) -> None:
    """A rotation whose current item is a video shows the poster as the image and advertises
    live + motion_frames + duration (AC #2); a plain picture item is not live, with no motion
    frame count."""
    await _panel(hass, media_root)
    await _next(hass)  # -> local/clip.mov (a video)
    state = hass.states.get(PANEL)
    assert state is not None
    assert state.attributes["file"] == "local/clip.mov"
    assert state.attributes["live"] is True
    assert state.attributes["motion_frames"] == 12  # ~1 s clip at shoebox's 12 fps
    assert abs(state.attributes["duration"] - 1.0) < 0.2

    await _next(hass)  # -> local/photo.jpg (a picture)
    plain = hass.states.get(PANEL)
    assert plain is not None
    assert plain.attributes["file"] == "local/photo.jpg"
    assert plain.attributes["live"] is False
    assert "motion_frames" not in plain.attributes


async def test_device_url_serves_the_video_poster_and_a_motion_frame(
    hass: HomeAssistant, media_root: Path, hass_client: ClientSessionGenerator
) -> None:
    """The rotation image device URL returns the poster by default and one baseline-JPEG motion
    frame via ?motion=<i>, both at the requested size, on the same endpoint and token as a picture
    (AC #1); an image item is unchanged by the motion option."""
    await _panel(hass, media_root)
    await _next(hass)  # the video
    client = await hass_client()

    poster = await client.get(PANEL_URL, params={"width": "80", "height": "80", "fit": "cover"})
    assert poster.status == 200
    assert poster.headers["Content-Type"] == "image/jpeg"
    with Image.open(io.BytesIO(await poster.read())) as im:
        assert im.size == (80, 80)
        assert "progressive" not in im.info  # baseline, as small displays decode

    frame = await client.get(PANEL_URL, params={"motion": "0", "width": "64", "height": "64"})
    assert frame.status == 200
    assert frame.headers["Content-Type"] == "image/jpeg"
    with Image.open(io.BytesIO(await frame.read())) as im:
        assert im.size == (64, 64)
    # a frame past the end clamps to the last one rather than failing
    last = await client.get(PANEL_URL, params={"motion": "999", "width": "64", "height": "64"})
    assert last.status == 200

    await _next(hass)  # the picture: the motion option does not apply, it is served as the picture
    still = await client.get(PANEL_URL, params={"motion": "0", "width": "64", "height": "64"})
    assert still.status == 200
    assert still.headers["Content-Type"] == "image/jpeg"


async def test_device_url_motion_needs_the_token(
    hass: HomeAssistant, media_root: Path, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """The motion option is gated exactly like the poster: the image entity's token or a login,
    never anonymous (a device reads the entity's token). A wrong/absent token is a 403, as the
    poster path already is."""
    await _panel(hass, media_root)
    await _next(hass)  # the video
    anonymous = await hass_client_no_auth()
    assert (await anonymous.get(PANEL_URL, params={"motion": "0"})).status == 403

    token = hass.data[IMAGE_COMPONENT].get_entity(PANEL).access_tokens[-1]
    ok = await anonymous.get(
        PANEL_URL, params={"token": token, "motion": "0", "width": "48", "height": "48"}
    )
    assert ok.status == 200
    assert ok.headers["Content-Type"] == "image/jpeg"
