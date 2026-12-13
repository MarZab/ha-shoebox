#!/usr/bin/env python3
"""Regenerate ``tests/fixtures/live_photo.mov``, a tiny committable Live Photo test clip.

A real iPhone Live Photo is personal media and cannot be committed, yet the video editor's trickiest
behaviour (the Live Photo hero frame across a trim, and its poster at the clip's far ends) needs a
*decodable* clip that also carries the ``com.apple.quicktime.still-image-time`` metadata. ffmpeg can
make the first but not the second, so this script makes a tiny real H.264 clip with ffmpeg and then
splices in a synthetic metadata track whose single sample is positioned by a leading empty (dwell)
edit — the exact layout ``still_image_time`` reads (see ``tests/test_video.py`` for the box builders
this mirrors). The result decodes in ffmpeg (poster, trim, tiers) and reports a hero at 0.5 s.

Run from the repo root: ``python tests/fixtures/make_live_photo.py`` (needs ffmpeg on PATH).
"""

from __future__ import annotations

from pathlib import Path
import struct
import subprocess
import tempfile

STILL_KEY = "com.apple.quicktime.still-image-time"
HERO_SECONDS = 0.5
ITEM = struct.pack(">II", 8 + 1, 1) + b"\xff"  # one metadata sample: box(size, key_id=1) + 0xFF


def _box(btype: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + btype + payload


def _full(btype: bytes, body: bytes) -> bytes:
    return _box(btype, b"\x00\x00\x00\x00" + body)


def _top_boxes(data: bytes) -> list[tuple[bytes, int, int]]:
    out, offset = [], 0
    while offset + 8 <= len(data):
        size = struct.unpack_from(">I", data, offset)[0]
        out.append((data[offset + 4 : offset + 8], offset, offset + size))
        offset += size
    return out


def _mebx(key_id: int) -> bytes:
    keyd = _box(b"keyd", b"mdta" + STILL_KEY.encode())
    keys = _box(b"keys", _box(struct.pack(">I", key_id), keyd))
    return _box(b"mebx", b"\x00" * 8 + keys)


def _meta_trak(track_id: int, timescale: int, dwell_units: int, sample_offset: int) -> bytes:
    tables = (
        _full(b"stts", struct.pack(">III", 1, 1, 1))
        + _full(b"stsz", struct.pack(">III", 0, 1, len(ITEM)))
        + _full(b"stsc", struct.pack(">IIII", 1, 1, 1, 1))
        + _full(b"stco", struct.pack(">II", 1, sample_offset))
    )
    entries = [(dwell_units, -1), (1, 0)]  # the empty dwell, then the one sample plays
    elst = _full(
        b"elst",
        struct.pack(">I", len(entries))
        + b"".join(struct.pack(">Iihh", d, mt, 1, 0) for d, mt in entries),
    )
    stbl = _box(b"stbl", _full(b"stsd", struct.pack(">I", 1) + _mebx(1)) + tables)
    dref = _full(b"dref", struct.pack(">I", 1) + _box(b"url ", struct.pack(">I", 1)))
    minf = _box(b"minf", _box(b"nmhd", b"\x00" * 4) + _box(b"dinf", dref) + stbl)
    mdhd = _full(b"mdhd", struct.pack(">IIII", 0, 0, timescale, 1))
    hdlr = _box(b"hdlr", b"\x00" * 8 + b"meta" + b"\x00" * 13)
    mdia = _box(b"mdia", mdhd + hdlr + minf)
    unit = 0x10000
    matrix = struct.pack(">9i", unit, 0, 0, 0, unit, 0, 0, 0, 0x40000000)
    tkhd = _full(
        b"tkhd",
        struct.pack(">IIIIII", 0, 0, track_id, 0, 0, 1)
        + b"\x00" * 8
        + struct.pack(">hh", 0, 0)
        + matrix
        + struct.pack(">II", 0, 0),
    )
    return _box(b"trak", tkhd + _box(b"edts", elst) + mdia)


def build(ffmpeg: str, out: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "base.mov"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "testsrc=duration=2:size=160x120:rate=12",
             "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-g", "6",
             "-f", "mov", str(base)],
            check=True,
        )  # fmt: skip
        data = base.read_bytes()
    boxes = _top_boxes(data)
    assert boxes[-1][0] == b"moov", "expected moov last (ffmpeg non-faststart)"
    moov_start, moov_end = boxes[-1][1], boxes[-1][2]
    moov = data[moov_start:moov_end]
    mvhd = next(moov[8 + s : 8 + e] for t, s, e in _top_boxes(moov[8:]) if t == b"mvhd")
    # mvhd payload: hdr(8) + version/flags(4) + ctime(4) + mtime(4), then the movie timescale
    timescale = struct.unpack_from(">I", mvhd, 8 + 4 + 8)[0]
    next_track_id = struct.unpack_from(">I", mvhd, len(mvhd) - 4)[0]
    dwell = round(HERO_SECONDS * timescale)

    def moov_with(sample_offset: int) -> bytes:
        grown = bytearray(moov + _meta_trak(next_track_id, timescale, dwell, sample_offset))
        struct.pack_into(">I", grown, 0, len(grown))  # moov box size
        struct.pack_into(">I", grown, 8 + len(mvhd) - 4, next_track_id + 1)  # bump next_track_id
        return bytes(grown)

    # The hero sample goes in a new mdat appended after the grown moov; the video track's own mdat
    # sits before moov and never moves, so its sample offsets stay valid. moov is a fixed length, so
    # one pass sizes it and then the sample's absolute offset is known.
    sized = moov_with(0)
    sample_offset = moov_start + len(sized) + 8  # inside the trailing mdat box
    out.write_bytes(data[:moov_start] + moov_with(sample_offset) + _box(b"mdat", ITEM))


if __name__ == "__main__":
    import shutil

    found = shutil.which("ffmpeg")
    if not found:
        raise SystemExit("ffmpeg is required to regenerate the fixture")
    target = Path(__file__).with_name("live_photo.mov")
    build(found, target)
    print(f"wrote {target} ({target.stat().st_size} bytes)")  # noqa: T201  # a hand-run CLI script
