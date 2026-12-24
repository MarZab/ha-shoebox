"""Constants for Shoebox."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "shoebox"
TITLE: Final = "Shoebox"
PANEL_ICON: Final = "mdi:image-album"

CONF_FOLDERS: Final = "folders"
DEFAULT_FOLDERS: Final = ("local",)
CONF_CACHE_SIZE: Final = "cache_size"
CONF_CLEAR_CACHE: Final = "clear_cache"
CONF_SHOW_IN_SIDEBAR: Final = "show_in_sidebar"
DEFAULT_CACHE_SIZE_MB: Final = 512
MIN_CACHE_SIZE_MB: Final = 0

# Prepared pictures; Home Assistant backups leave out ".cache"
CACHE_FOLDER: Final = ".cache/" + DOMAIN

PANEL_URL_PATH: Final = "shoebox"
PANEL_ELEMENT: Final = "shoebox-panel"
RENDER_URL: Final = "/api/shoebox/render"
UPLOAD_URL: Final = "/api/shoebox/upload"
DOWNLOAD_URL: Final = "/api/shoebox/download"
VIDEO_URL: Final = "/api/shoebox/video"
# How long the panel's picture URLs work; it asks for new ones whenever it lists a folder again
PANEL_URL_LIFETIME_S: Final = 3600
# A video playback URL lives longer: the browser reuses it for every Range request while it plays
# and seeks, which can outlast a thumbnail's hour.
PANEL_VIDEO_LIFETIME_S: Final = 6 * 3600
# A video's poster thumbnail in a listing (cover), as pictures use THUMB
VIDEO_POSTER_SIZE: Final = (320, 320)
# The hero-frame editor's filmstrip: how many evenly-spaced frames, and their size (a small,
# ~16:9 cover tile each, one ffmpeg pass through the kit's motion(count=))
VIDEO_FILMSTRIP_COUNT: Final = 24
VIDEO_FILMSTRIP_SIZE: Final = (128, 72)
# The larger live frame shown under the scrubber as the user drags (poster at the chosen time)
VIDEO_STILL_PREVIEW_SIZE: Final = (640, 360)
# The transcode tier the panel plays: a bounded H.264/MP4 (long edge <= 1080p), never the raw file
VIDEO_PLAY_TIER: Final = "full"
MAX_SIDE: Final = 4096
# Uploads larger than this are refused; phone photos and short videos fit well within it
MAX_UPLOAD_BYTES: Final = 200 * 1024 * 1024
# Pictures prepared at the same time; more requests wait, so thumbnails cannot exhaust a small host
CONCURRENT_RENDERS: Final = 2
# Videos transcoded for playing at the same time. A limit of their own: one can take minutes, and
# pictures must not wait for it
CONCURRENT_TRANSCODES: Final = 2
# A video being played is kept as a file of its own, so the many Range requests of a player need one
# transcode whatever the cache keeps: for this long after the last request, at most this many
PLAYING_LIFETIME_S: Final = 10 * 60
MAX_PLAYING: Final = 4
# The largest motion frame the kit's video feature makes
MAX_MOTION_SIDE: Final = 1280

SUBENTRY_ROTATION: Final = "rotation"
CONF_PATTERNS: Final = "patterns"
CONF_ORDER: Final = "order"
ORDER_PATH: Final = "path"
ORDER_SHUFFLE: Final = "shuffle"
STORAGE_KEY: Final = DOMAIN + ".rotations"
# Dispatcher signal sent when a rotation changes; format with the subentry id
SIGNAL_ROTATION: Final = DOMAIN + "_rotation_{}"
# The image entities serve the current picture fitted inside this box
ENTITY_SIZE: Final = (1280, 1280)
# A rotation item that is a /media video (a Live Photo or any clip) rides the rotation as a still
# (its poster) with a motion option on the same image endpoint. These size shoebox's own default
# motion sequence: its length scales with the clip so a short Live Photo animates smoothly without
# over-sampling a long one. It is advertised as the image entity's motion_frames and used by the
# device image URL's motion option when the consumer names no count/fps. The display geometry and
# rate (e.g. the fz18 panel's 240x240@12fps) live at the consumer, carried in its request, never
# baked here.
ROTATION_MOTION_FPS: Final = 12.0
ROTATION_MOTION_MAX_FRAMES: Final = 48
# When the clip's duration cannot be read (a container the stdlib inspector does not parse)
ROTATION_MOTION_DEFAULT_FRAMES: Final = 24
DEVICE_IMAGE_URL: Final = "/api/shoebox/image/{entity_id}"
MEDIA_URL: Final = "/api/shoebox/media/{rotation_id}/{path:.*}"
# Pictures served to the media browser and media players
MEDIA_SIZE: Final = (1920, 1080)
