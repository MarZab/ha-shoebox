"""The Live Photo hero-frame editor (custom_components.shoebox.video).

Synthetic ISO-BMFF / QuickTime Live Photo fixtures are built here (no committed binaries), the way
the kit's tests/kit/test_video.py builds them: a `mebx` sample description whose `keys` table
declares com.apple.quicktime.still-image-time, and a metadata sample carrying that key. The editor
rewrites only the moov timing and must keep the mdat (audio/video media data) byte-for-byte
identical, so these tests assert on the mdat bytes directly.
"""

from __future__ import annotations

from pathlib import Path
import struct

import pytest

from custom_components.shoebox import video
from custom_components.shoebox._kit.video import VideoError, inspect, still_image_time

# ---------------------------------------------------------------- box builders (as the kit's tests)


def _box(btype: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + btype + payload


def _full(btype: bytes, body: bytes) -> bytes:
    return _box(btype, b"\x00\x00\x00\x00" + body)


def _ftyp() -> bytes:
    return _box(b"ftyp", b"qt  " + b"\x00\x00\x00\x00" + b"qt  ")


def _mvhd() -> bytes:
    return _full(b"mvhd", struct.pack(">IIII", 0, 0, 600, 1200))


def _tkhd(width: int, height: int) -> bytes:
    return _box(b"tkhd", b"\x00" * 76 + struct.pack(">II", width << 16, height << 16))


def _hdlr(handler: bytes) -> bytes:
    return _box(b"hdlr", b"\x00" * 8 + handler + b"\x00" * 12)


def _mdhd(timescale: int) -> bytes:
    return _full(b"mdhd", struct.pack(">IIII", 0, 0, timescale, 1200))


def _stsd(entry: bytes) -> bytes:
    return _full(b"stsd", struct.pack(">I", 1) + entry)


def _video_trak() -> bytes:
    stbl = _box(b"stbl", _stsd(_box(b"avc1", b"\x00" * 8)) + _stts([(1, 1200)]))  # full 2.0 s
    mdia = _box(b"mdia", _mdhd(600) + _hdlr(b"vide") + _box(b"minf", stbl))
    return _box(b"trak", _tkhd(640, 480) + mdia)


def _keys(entries: dict[int, str]) -> bytes:
    boxes = b"".join(
        _box(struct.pack(">I", key_id), _box(b"keyd", b"mdta" + value.encode()))
        for key_id, value in entries.items()
    )
    return _box(b"keys", boxes)


def _mebx(entries: dict[int, str]) -> bytes:
    return _box(b"mebx", b"\x00" * 8 + _keys(entries))


def _stts(pairs: list[tuple[int, int]]) -> bytes:
    body = struct.pack(">I", len(pairs)) + b"".join(struct.pack(">II", c, d) for c, d in pairs)
    return _full(b"stts", body)


def _stsz(sizes: list[int]) -> bytes:
    return _full(
        b"stsz", struct.pack(">II", 0, len(sizes)) + b"".join(struct.pack(">I", s) for s in sizes)
    )


def _stsc(runs: list[tuple[int, int, int]]) -> bytes:
    return _full(
        b"stsc", struct.pack(">I", len(runs)) + b"".join(struct.pack(">III", *r) for r in runs)
    )


def _stco(offsets: list[int]) -> bytes:
    return _full(
        b"stco", struct.pack(">I", len(offsets)) + b"".join(struct.pack(">I", o) for o in offsets)
    )


def _item(key_id: int, value: bytes) -> bytes:
    return struct.pack(">II", 8 + len(value), key_id) + value


def _meta_trak(keys: dict[int, str], tables: bytes) -> bytes:
    stbl = _box(b"stbl", _stsd(_mebx(keys)) + tables)
    mdia = _box(b"mdia", _mdhd(600) + _hdlr(b"meta") + _box(b"minf", stbl))
    return _box(b"trak", _tkhd(0, 0) + mdia)


def _live_photo(
    tmp_path: Path,
    *,
    samples: int = 2,
    still_at_index: int = 1,
    stts: list[tuple[int, int]] | None = None,
    with_key: bool = True,
) -> Path:
    """A .mov with a video track and a metadata track; by default two samples with the
    still-image-time sample at index 1 (hero at 300/600 = 0.5 s), both single-sample stts runs."""
    ftyp = _ftyp()
    key_id = 1
    items = [_item(99, b"\x00") for _ in range(samples)]
    if with_key:
        items[still_at_index] = _item(key_id, b"\xff")
    mdat_payload = b"".join(items)
    mdat = _box(b"mdat", mdat_payload)
    chunk_offset = len(ftyp) + 8
    tables = (
        _stts(stts or [(1, 300)] * samples)
        + _stsz([len(s) for s in items])
        + _stsc([(1, samples, 1)])
        + _stco([chunk_offset])
    )
    keys = (
        {key_id: video._STILL_IMAGE_KEY}
        if with_key
        else {5: "com.apple.quicktime.location.ISO6709"}
    )
    moov = _box(b"moov", _mvhd() + _video_trak() + _meta_trak(keys, tables))
    return _write(tmp_path / "live.mov", ftyp + mdat + moov)


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def _mdat(data: bytes) -> bytes:
    """The mdat payload bytes of a top-level box tree (the audio/video media data)."""
    i, n = 0, len(data)
    while i + 8 <= n:
        size = int.from_bytes(data[i : i + 4], "big")
        btype = data[i + 4 : i + 8]
        if btype == b"mdat":
            return data[i + 8 : i + size]
        if size < 8:
            break
        i += size
    raise AssertionError("no mdat")


# ---------------------------------------------------------------- AC#1: lossless, moov-only


def test_set_still_time_rewrites_only_moov_and_reads_back(tmp_path: Path) -> None:
    """Setting a new hero time rewrites only moov: the mdat bytes are identical, the file re-parses,
    and still_image_time reads back the new value. (AC#1)"""
    src = _live_photo(tmp_path)
    before = src.read_bytes()
    assert still_image_time(src) == pytest.approx(0.5)

    got = video.set_still_image_time(src, src, 0.8)
    assert got == pytest.approx(0.8)
    after = src.read_bytes()

    assert len(after) == len(before)  # a pure in-place patch: nothing moved
    assert _mdat(after) == _mdat(before)  # audio/video media data byte-for-byte identical
    assert still_image_time(src) == pytest.approx(0.8)  # the kit reads the new hero time


# ---------------------------------------------------------------- AC#2: refuse, leave unmodified


@pytest.mark.parametrize(
    ("kwargs", "key"),
    [
        ({"with_key": False}, "video_no_still_time"),  # a metadata track that is not a Live Photo
        ({"still_at_index": 0}, "video_still_layout"),  # the first sample is always at time 0
        ({"stts": [(2, 300)]}, "video_still_layout"),  # the key sample shares a multi-sample run
    ],
)
def test_refuses_and_leaves_the_file_unmodified(
    tmp_path: Path, kwargs: dict[str, object], key: str
) -> None:
    """A file with no or an odd still-time track is refused with a clear VideoError and left
    byte-for-byte unmodified. (AC#2)"""
    src = _live_photo(tmp_path, **kwargs)  # type: ignore[arg-type]
    before = src.read_bytes()
    with pytest.raises(VideoError) as err:
        video.set_still_image_time(src, src, 0.8)
    assert err.value.key == key
    assert src.read_bytes() == before  # nothing was written


# ---------------------------------------------------------------- AC#3: reversible, atomic


def test_edit_is_reversible_and_atomic(tmp_path: Path) -> None:
    """The edit is re-settable (set A, then B reads back B), the A/V bytes stay identical, and it
    goes through an atomic write that leaves no temp file behind. (AC#3)"""
    src = _live_photo(tmp_path)
    mdat = _mdat(src.read_bytes())

    assert video.set_still_image_time(src, src, 0.8) == pytest.approx(0.8)
    assert still_image_time(src) == pytest.approx(0.8)
    assert video.set_still_image_time(src, src, 0.3) == pytest.approx(0.3)
    assert still_image_time(src) == pytest.approx(0.3)

    assert _mdat(src.read_bytes()) == mdat  # still byte-for-byte identical after two edits
    assert [p.name for p in tmp_path.iterdir()] == ["live.mov"]  # no leftover temp file


def test_time_is_clamped_to_the_metadata_window(tmp_path: Path) -> None:
    """A time past the two samples' span is clamped into it (the representable range), not refused;
    the editor returns the exact time set and the kit reads it back."""
    src = _live_photo(tmp_path)  # window is [0, 1.0] s (two 300-unit samples at timescale 600)
    got = video.set_still_image_time(src, src, 5.0)
    assert got == pytest.approx(1.0)
    assert still_image_time(src) == pytest.approx(1.0)


def test_predecessor_run_holds_several_samples(tmp_path: Path) -> None:
    """The predecessor's decode time weights earlier runs by their sample count: with two samples
    before it in one run (2 x 100 units), setting 1.0 s must read back 1.0 s, not drift."""
    # samples 0,1 in one run (delta 100), sample 2 and the key sample 3 each their own run
    src = _live_photo(tmp_path, samples=4, still_at_index=3, stts=[(2, 100), (1, 300), (1, 300)])
    mdat = _mdat(src.read_bytes())
    assert video.set_still_image_time(src, src, 1.0) == pytest.approx(1.0)
    assert still_image_time(src) == pytest.approx(1.0)  # 200 (two 100s) + 400 = 600 / 600
    assert _mdat(src.read_bytes()) == mdat  # mdat still identical


# ---------------------------------------------------------------- the real iPhone edit-list layout


def _live_photo_elst(
    tmp_path: Path, *, dwell: int = 340, empties: int = 1, samples: int = 1
) -> Path:
    """The real iPhone layout: a single metadata sample at media time 0, positioned on the movie
    timeline by a leading empty (dwell) edit. `empties`/`samples` build an unrecognised variant that
    must fall through to the stts path."""
    ftyp = _ftyp()
    key_id = 1
    items = [_item(99, b"\x00") for _ in range(samples)]
    items[0] = _item(key_id, b"\xff")
    mdat = _box(b"mdat", b"".join(items))
    chunk_offset = len(ftyp) + 8
    tables = (
        _stts([(1, 1)] * samples)
        + _stsz([len(s) for s in items])
        + _stsc([(1, samples, 1)])
        + _stco([chunk_offset])
    )
    entries = [(dwell, -1)] * empties + [(1, 0)]  # the empty dwell(s), then the one sample plays
    body = struct.pack(">I", len(entries)) + b"".join(
        struct.pack(">Iihh", d, mt, 1, 0) for d, mt in entries
    )
    edts = _box(b"edts", _full(b"elst", body))
    stbl = _box(b"stbl", _stsd(_mebx({key_id: video._STILL_IMAGE_KEY})) + tables)
    mdia = _box(b"mdia", _mdhd(600) + _hdlr(b"meta") + _box(b"minf", stbl))
    meta = _box(b"trak", _tkhd(0, 0) + edts + mdia)
    moov = _box(b"moov", _mvhd() + _video_trak() + meta)
    return _write(tmp_path / "live.mov", ftyp + mdat + moov)


def test_sets_the_hero_via_the_edit_list_dwell(tmp_path: Path) -> None:
    """The real iPhone layout: one metadata sample positioned by a leading empty (dwell) edit. The
    editor rewrites the dwell, the mdat stays byte-for-byte identical, the kit reads the new time
    back, and a time past the clip is clamped in-range (movie 1200 units, one 1-unit play edit)."""
    src = _live_photo_elst(tmp_path, dwell=340)
    mdat = _mdat(src.read_bytes())
    assert still_image_time(src) == pytest.approx(340 / 600)  # the dwell, on timescale 600

    assert video.set_still_image_time(src, src, 0.8) == pytest.approx(0.8)
    assert still_image_time(src) == pytest.approx(0.8)
    assert _mdat(src.read_bytes()) == mdat  # the dwell rewrite never touches the media data
    assert video.set_still_image_time(src, src, 5.0) == pytest.approx(1199 / 600)  # clamped in-clip


def test_unrecognised_edit_list_falls_back_and_is_refused(tmp_path: Path) -> None:
    """An edit list that is not the single-dwell layout (two empty edits) is not rewritten; the
    single-sample track then has no stts predecessor to move, so it is refused, file untouched."""
    src = _live_photo_elst(tmp_path, empties=2)
    before = src.read_bytes()
    with pytest.raises(VideoError) as err:
        video.set_still_image_time(src, src, 0.8)
    assert err.value.key == "video_still_layout"
    assert src.read_bytes() == before


# ---------------------------------------------------------------- lossless rotation


def _rotatable(tmp_path: Path, *, width: int = 1920, height: int = 1080, rotation: int = 0) -> Path:
    """A .mov with one video track whose track-header matrix encodes ``rotation`` degrees."""
    unit = 0x10000
    a, b, c, d, x, y = {
        0: (unit, 0, 0, unit, 0, 0),
        90: (0, unit, -unit, 0, height, 0),
        180: (-unit, 0, 0, -unit, width, height),
        270: (0, -unit, unit, 0, 0, width),
    }[rotation]
    matrix = struct.pack(">9i", a, b, 0, c, d, 0, x << 16, y << 16, 0x40000000)
    tkhd = _box(b"tkhd", b"\x00" * 40 + matrix + struct.pack(">II", width << 16, height << 16))
    mdia = _box(
        b"mdia",
        _mdhd(600)
        + _hdlr(b"vide")
        + _box(b"minf", _box(b"stbl", _stsd(_box(b"avc1", b"\x00" * 8)))),
    )
    moov = _box(b"moov", _mvhd() + _box(b"trak", tkhd + mdia))
    return _write(tmp_path / "rot.mov", _ftyp() + _box(b"mdat", b"\xde\xad\xbe\xef" * 4) + moov)


@pytest.mark.parametrize(
    ("start", "turns", "expect"),
    [(0, 1, 90), (90, 1, 180), (0, -1, 270), (90, 2, 270), (0, 4, 0)],
)
def test_rotate_rewrites_the_matrix_losslessly(
    tmp_path: Path, start: int, turns: int, expect: int
) -> None:
    """Rotating composes quarter-turns onto the current matrix, the kit reads the new rotation back,
    and the media data is byte-for-byte identical (only the display matrix changed)."""
    src = _rotatable(tmp_path, rotation=start)
    mdat = _mdat(src.read_bytes())
    assert video.rotate(src, src, turns) == expect
    assert inspect(src).rotation == expect
    assert _mdat(src.read_bytes()) == mdat


def test_rotate_refuses_an_unrecognised_matrix(tmp_path: Path) -> None:
    """A track-header matrix that is not a plain quarter-turn is refused and the file left untouched
    (not silently assumed to be 0 degrees)."""
    odd = _live_photo(tmp_path)  # the fixture's tkhd carries an all-zero (non-quarter-turn) matrix
    before = odd.read_bytes()
    with pytest.raises(VideoError) as err:
        video.rotate(odd, odd, 1)
    assert err.value.key == "video_rotate_layout"
    assert odd.read_bytes() == before


# ---------------------------------------------------------------- lossless trim


def _trimmable(tmp_path: Path, *, entries: int = 1) -> Path:
    """A .mov with one video track that carries an ``entries``-entry edit list (the last a full
    normal edit), a 2.0 s clip (movie/media timescale 600, duration 1200)."""
    runs = [(0, -1)] * (entries - 1) + [(1200, 0)]
    body = struct.pack(">I", len(runs)) + b"".join(
        struct.pack(">Iihh", d, mt, 1, 0) for d, mt in runs
    )
    edts = _box(b"edts", _full(b"elst", body))
    stbl = _box(b"stbl", _stsd(_box(b"avc1", b"\x00" * 8)) + _stts([(1, 1200)]))  # full 2.0 s
    mdia = _box(b"mdia", _mdhd(600) + _hdlr(b"vide") + _box(b"minf", stbl))
    moov = _box(b"moov", _mvhd() + _box(b"trak", _tkhd(640, 480) + edts + mdia))
    return _write(tmp_path / "trim.mov", _ftyp() + _box(b"mdat", b"\x00" * 32) + moov)


@pytest.mark.parametrize("entries", [1, 2])
def test_trim_windows_the_edit_list_losslessly(tmp_path: Path, entries: int) -> None:
    """Trimming rewrites the track's edit list to the window and updates the durations; the media
    data is byte-for-byte identical and the kit reads back the trimmed duration."""
    src = _trimmable(tmp_path, entries=entries)  # a 2.0 s clip
    mdat = _mdat(src.read_bytes())
    assert video.trim(src, src, 0.5, 1.5) == pytest.approx(1.0)
    assert inspect(src).duration == pytest.approx(1.0)
    assert _mdat(src.read_bytes()) == mdat


def test_trim_clamps_the_end_to_the_clip(tmp_path: Path) -> None:
    """An end past the clip is clamped to it, not refused."""
    src = _trimmable(tmp_path)
    assert video.trim(src, src, 1.0, 99.0) == pytest.approx(1.0)  # 2.0 s clip, from 1.0 s
    assert inspect(src).duration == pytest.approx(1.0)


def test_trim_rejects_an_empty_range_and_a_track_without_an_edit_list(tmp_path: Path) -> None:
    """``end <= start`` is a range error; a track with no edit list to window in place is refused
    and the file left untouched."""
    src = _trimmable(tmp_path)
    with pytest.raises(VideoError) as e1:
        video.trim(src, src, 1.5, 1.5)
    assert e1.value.key == "video_trim_range"

    no_elst = _live_photo(tmp_path)  # the fixture's tracks carry no edit list
    before = no_elst.read_bytes()
    with pytest.raises(VideoError) as e2:
        video.trim(no_elst, no_elst, 0.0, 0.5)
    assert e2.value.key == "video_trim_layout"
    assert no_elst.read_bytes() == before


def _video_trak_elst() -> bytes:
    """A video track carrying a full-length edit list, so a trim can window it in place."""
    body = struct.pack(">I", 1) + struct.pack(">Iihh", 1200, 0, 1, 0)  # one full normal edit
    edts = _box(b"edts", _full(b"elst", body))
    stbl = _box(b"stbl", _stsd(_box(b"avc1", b"\x00" * 8)) + _stts([(1, 1200)]))  # full 2.0 s
    mdia = _box(b"mdia", _mdhd(600) + _hdlr(b"vide") + _box(b"minf", stbl))
    return _box(b"trak", _tkhd(640, 480) + edts + mdia)


def _live_photo_trimmable(tmp_path: Path, *, dwell: int = 340) -> Path:
    """A clip with a windowable video track and the iPhone hero metadata track, to check a trim
    leaves the hero intact."""
    ftyp = _ftyp()
    item = _item(1, b"\xff")
    tables = _stts([(1, 1)]) + _stsz([len(item)]) + _stsc([(1, 1, 1)]) + _stco([len(ftyp) + 8])
    body = (
        struct.pack(">I", 2)
        + struct.pack(">Iihh", dwell, -1, 1, 0)
        + struct.pack(">Iihh", 1, 0, 1, 0)
    )
    stbl = _box(b"stbl", _stsd(_mebx({1: video._STILL_IMAGE_KEY})) + tables)
    meta = _box(
        b"trak",
        _tkhd(0, 0)
        + _box(b"edts", _full(b"elst", body))
        + _box(b"mdia", _mdhd(600) + _hdlr(b"meta") + _box(b"minf", stbl)),
    )
    moov = _box(b"moov", _mvhd() + _video_trak_elst() + meta)
    return _write(tmp_path / "lptrim.mov", ftyp + _box(b"mdat", item) + moov)


def test_media_window_reports_the_full_length_and_the_trim_is_reversible(tmp_path: Path) -> None:
    """The full media length comes from the sample table, so it survives a trim; the window reads
    from the edit list and can be widened back out to the whole clip, the media never changing."""
    src = _trimmable(tmp_path)  # a 2.0 s clip
    mdat = _mdat(src.read_bytes())
    assert video.media_window(src) == pytest.approx((2.0, 0.0, 2.0))
    assert video.trim(src, src, 0.5, 1.5) == pytest.approx(1.0)
    assert video.media_window(src) == pytest.approx((2.0, 0.5, 1.5))  # full length retained
    assert video.trim(src, src, 0.0, 2.0) == pytest.approx(2.0)  # widen back to the whole clip
    assert video.media_window(src) == pytest.approx((2.0, 0.0, 2.0))
    assert _mdat(src.read_bytes()) == mdat  # the media is untouched through both edits


def test_trim_leaves_the_live_photo_hero_untouched(tmp_path: Path) -> None:
    """A trim never touches the hero: its still-image-time is treated as a media time (read with the
    edit list ignored), so windowing the video cannot move or reset the frame it marks. The value is
    byte-for-byte the same across trims and a widen back out."""
    src = _live_photo_trimmable(tmp_path)
    assert still_image_time(src) == pytest.approx(340 / 600)
    video.trim(src, src, 0.5, 1.5)
    assert still_image_time(src) == pytest.approx(340 / 600)  # unchanged by the window
    video.trim(src, src, 0.0, 0.5)  # a window that excludes the hero frame: still untouched
    assert still_image_time(src) == pytest.approx(340 / 600)
