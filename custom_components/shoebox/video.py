"""The lossless video metadata editor: the hero-frame time, the display rotation and the trim.

``_kit.video`` reads these from a file's boxes (the still-image-time sample's presentation time, the
track-header rotation and duration); this module adds the write side, the mirror of how ``imaging``
writes the crop and orientation the kit only reads. Every edit here is lossless and metadata-only —
the audio/video media data (``mdat``) is copied byte for byte and only a few ``moov`` bytes change,
through the shared ``_commit`` (temp file, re-parse, read-back verify, atomic replace). ``rotate``
turns the display matrix; ``trim`` windows the playable range by rewriting each track's edit list.

``set_still_image_time`` moves a Live Photo's hero frame. The edit is lossless and metadata-only,
like the JPEG editor: the audio/video media data
(``mdat``) is copied byte for byte and only a few ``moov`` timing bytes change. The hero frame is
marked by the sample's **position** on the metadata track's presentation timeline, and two layouts
place it there:

- A real iPhone Live Photo has one metadata sample whose presentation time comes from a leading
  empty (dwell) edit in the track's edit list (``edts``/``elst``); we rewrite that dwell's duration
  (on the movie timescale). This is the common case.
- The synthetic fixtures position a multi-sample track by the key sample's decode time in the
  ``stts`` (time-to-sample) table; we move it there, keeping it and its predecessor's combined
  duration so every header and chunk offset stay put.

Either way the output differs from the input by a handful of bytes inside ``moov``, so ``mdat`` is
bitwise identical. Only a layout we fully recognise is rewritten; anything else is refused with a
``VideoError`` and the file is left untouched. The result is verified by re-parsing the temporary
output and reading the time back with the kit before the atomic replace — a failed verification
leaves the original in place. This module does not import Home Assistant.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
import os
from pathlib import Path
import struct
import tempfile
from typing import Final

from ._kit.video import VideoError, inspect, still_image_time

# The timed-metadata key whose sample position marks the hero frame (same value the kit reads).
_STILL_IMAGE_KEY: Final = "com.apple.quicktime.still-image-time"
# A moov larger than this is not parsed (metadata boxes are small); guards a crafted header.
_MAX_MOOV: Final = 64 * 1024 * 1024


# ---------------------------------------------------------------- offset-aware box walk


@dataclass(frozen=True)
class _Box:
    """A box located in the file: its type and the absolute byte range of its payload."""

    type: bytes
    start: int  # payload start (absolute file offset)
    end: int  # payload end (absolute file offset, exclusive)


def _boxes(data: bytes, start: int, end: int) -> Iterator[_Box]:
    """Yield each box between ``start`` and ``end`` with absolute payload offsets. Stops at the
    first malformed header rather than guessing."""
    i = start
    while i + 8 <= end:
        size = int.from_bytes(data[i : i + 4], "big")
        btype = data[i + 4 : i + 8]
        header = 8
        if size == 1:  # 64-bit size follows the type
            if i + 16 > end:
                return
            size = int.from_bytes(data[i + 8 : i + 16], "big")
            header = 16
        elif size == 0:  # to the end of the enclosing range
            size = end - i
        if size < header or i + size > end:
            return
        yield _Box(btype, i + header, i + size)
        i += size


def _child(data: bytes, box: _Box, want: bytes) -> _Box | None:
    for child in _boxes(data, box.start, box.end):
        if child.type == want:
            return child
    return None


def _descend(data: bytes, box: _Box, *types: bytes) -> _Box | None:
    cur: _Box | None = box
    for want in types:
        if cur is None:
            return None
        cur = _child(data, cur, want)
    return cur


# ---------------------------------------------------------------- sample tables


def _u32s(payload: bytes, offset: int, count: int) -> list[int]:
    return [struct.unpack_from(">I", payload, offset + 4 * i)[0] for i in range(count)]


def _parse_stts(payload: bytes) -> list[tuple[int, int]]:
    count = struct.unpack_from(">I", payload, 4)[0]
    return [struct.unpack_from(">II", payload, 8 + 8 * i) for i in range(count)]


def _parse_stsz(payload: bytes) -> list[int]:
    sample_size, sample_count = struct.unpack_from(">II", payload, 4)
    if sample_size:
        return [sample_size] * sample_count
    return _u32s(payload, 12, sample_count)


def _parse_stsc(payload: bytes) -> list[tuple[int, int, int]]:
    count = struct.unpack_from(">I", payload, 4)[0]
    return [struct.unpack_from(">III", payload, 8 + 12 * i) for i in range(count)]


def _chunk_offsets(data: bytes, stbl: _Box) -> list[int]:
    if (stco := _child(data, stbl, b"stco")) is not None:
        payload = data[stco.start : stco.end]
        return _u32s(payload, 8, struct.unpack_from(">I", payload, 4)[0])
    if (co64 := _child(data, stbl, b"co64")) is not None:
        payload = data[co64.start : co64.end]
        count = struct.unpack_from(">I", payload, 4)[0]
        return [struct.unpack_from(">Q", payload, 8 + 8 * i)[0] for i in range(count)]
    return []


def _sample_offsets(
    sizes: list[int], stsc: list[tuple[int, int, int]], chunks: list[int]
) -> list[int]:
    """The absolute file offset of each sample, from the sample-to-chunk and chunk-offset tables
    (the same computation the kit reader uses)."""
    if not sizes or not stsc or not chunks:
        return []
    per_chunk: list[int] = []
    for run, (first, spc, _desc) in enumerate(stsc):
        last = stsc[run + 1][0] - 1 if run + 1 < len(stsc) else len(chunks)
        per_chunk += [spc] * max(0, last - first + 1)
    offsets: list[int] = []
    sample = 0
    for index, chunk_offset in enumerate(chunks):
        spc = per_chunk[index] if index < len(per_chunk) else (per_chunk[-1] if per_chunk else 0)
        pos = chunk_offset
        for _ in range(spc):
            if sample >= len(sizes):
                return offsets
            offsets.append(pos)
            pos += sizes[sample]
            sample += 1
    return offsets


def _sample_has_key(sample: bytes, key_id: int) -> bool:
    """Whether a metadata sample's items include ``key_id`` (items are size, key id, value)."""
    i, n = 0, len(sample)
    while i + 8 <= n:
        size = int.from_bytes(sample[i : i + 4], "big")
        if int.from_bytes(sample[i + 4 : i + 8], "big") == key_id:
            return True
        if size < 8:
            return False
        i += size
    return False


# ---------------------------------------------------------------- the metadata track


def _still_key_id(data: bytes, stbl: _Box) -> int | None:
    """The local key id of still-image-time declared in the track's ``mebx`` sample entry, or
    None when the track does not declare it."""
    stsd = _child(data, stbl, b"stsd")
    if stsd is None or stsd.end - stsd.start < 8:
        return None
    mebx = _child(data, _Box(b"stsd", stsd.start + 8, stsd.end), b"mebx")  # version/flags + count
    if mebx is None or mebx.end - mebx.start < 8:
        return None
    keys = _child(data, _Box(b"mebx", mebx.start + 8, mebx.end), b"keys")  # 8 reserved bytes
    if keys is None:
        return None
    for entry in _boxes(data, keys.start, keys.end):  # entry.type is the 4-byte local key id
        keyd = _child(data, entry, b"keyd")
        if keyd is None or keyd.end - keyd.start < 4:
            continue
        namespace = data[keyd.start : keyd.start + 4]
        value = data[keyd.start + 4 : keyd.end].decode("latin-1", "replace")
        if namespace == b"mdta" and value == _STILL_IMAGE_KEY:
            return int.from_bytes(entry.type, "big")
    return None


def _media_timescale(data: bytes, mdia: _Box) -> int | None:
    mdhd = _child(data, mdia, b"mdhd")
    if mdhd is None or mdhd.end - mdhd.start < 4:
        return None
    payload = data[mdhd.start : mdhd.end]
    if payload[0] == 1:  # version 1: 8-byte creation + modification, then timescale
        return int(struct.unpack_from(">I", payload, 4 + 16)[0])
    return int(struct.unpack_from(">I", payload, 4 + 8)[0])


def _handler(data: bytes, mdia: _Box) -> bytes | None:
    hdlr = _child(data, mdia, b"hdlr")
    if hdlr is None or hdlr.end - hdlr.start < 12:
        return None
    return data[hdlr.start + 8 : hdlr.start + 12]


@dataclass(frozen=True)
class _StillTrack:
    """The located still-image-time metadata track: everything the surgery needs."""

    timescale: int
    stts: _Box  # the time-to-sample box (its deltas are what we patch)
    entries: list[tuple[int, int]]  # the stts (count, delta) runs
    key_sample: int  # the index of the one sample carrying the still-image-time key


def _mvhd(data: bytes, moov: _Box) -> tuple[int, int] | None:
    """(timescale, duration) from the movie header, or None. Edit-list segment durations are on
    this timeline, so the elst rewrite needs it."""
    mvhd = _child(data, moov, b"mvhd")
    if mvhd is None or mvhd.end - mvhd.start < 4:
        return None
    payload = data[mvhd.start : mvhd.end]
    try:
        if payload[0] == 1:  # version 1: 8-byte creation + modification, timescale, 8-byte duration
            _c, _m, timescale, duration = struct.unpack_from(">QQIQ", payload, 4)
        else:
            _c, _m, timescale, duration = struct.unpack_from(">IIII", payload, 4)
    except struct.error:
        return None
    return timescale, duration


def _still_trak(data: bytes, moov: _Box) -> _Box:
    """The single still-image-time metadata track's ``trak`` box, or raise ``VideoError``. Mirrors
    the kit reader's choice (the first ``meta`` track declaring the key); a second is refused."""
    found: _Box | None = None
    for trak in _boxes(data, moov.start, moov.end):
        if trak.type != b"trak":
            continue
        mdia = _child(data, trak, b"mdia")
        if mdia is None or _handler(data, mdia) != b"meta":
            continue
        stbl = _descend(data, mdia, b"minf", b"stbl")
        if stbl is None or not _media_timescale(data, mdia):
            continue
        if _still_key_id(data, stbl) is None:  # a metadata track that is not still-image-time
            continue
        if found is not None:  # the reader takes the first; a second is a layout we will not touch
            raise VideoError("video_still_layout")
        found = trak
    if found is None:
        raise VideoError("video_no_still_time")
    return found


def _build_from_trak(data: bytes, trak: _Box) -> _StillTrack:
    """The sample-table view of the still track, for the ``stts`` rewrite path."""
    mdia = _child(data, trak, b"mdia")
    stbl = _descend(data, mdia, b"minf", b"stbl") if mdia is not None else None
    timescale = _media_timescale(data, mdia) if mdia is not None else None
    if stbl is None or not timescale:
        raise VideoError("video_still_layout")
    key_id = _still_key_id(data, stbl)
    if key_id is None:
        raise VideoError("video_still_layout")
    return _build_track(data, stbl, timescale, key_id)


def _build_track(data: bytes, stbl: _Box, timescale: int, key_id: int) -> _StillTrack:
    stts = _child(data, stbl, b"stts")
    stsz = _child(data, stbl, b"stsz")
    stsc = _child(data, stbl, b"stsc")
    if stts is None or stsz is None or stsc is None:
        raise VideoError("video_still_layout")
    try:
        entries = _parse_stts(data[stts.start : stts.end])
        sizes = _parse_stsz(data[stsz.start : stsz.end])
        offsets = _sample_offsets(
            sizes, _parse_stsc(data[stsc.start : stsc.end]), _chunk_offsets(data, stbl)
        )
    except struct.error as err:
        raise VideoError("video_still_layout") from err
    if len(offsets) != len(sizes) or not offsets:
        raise VideoError("video_still_layout")
    carrying = [
        i
        for i, (offset, size) in enumerate(zip(offsets, sizes, strict=False))
        if _sample_has_key(data[offset : offset + size], key_id)
    ]
    if len(carrying) != 1:  # exactly one sample must carry the key, as the fixtures build it
        raise VideoError("video_still_layout")
    return _StillTrack(timescale, stts, entries, carrying[0])


# ---------------------------------------------------------------- the rewrite


@dataclass(frozen=True)
class _Edit:
    """The in-place edit: a list of ``(file offset, byte width, new value)`` writes inside ``moov``,
    and the exact seconds the hero frame lands on (what verification must read back). The media data
    is never touched, so ``mdat`` stays byte-for-byte identical."""

    writes: list[tuple[int, int, int]]
    seconds: float


def _singleton_entry(track: _StillTrack, sample: int) -> int:
    """The stts entry index that holds ``sample``, required to be a single-sample run; raises when
    the sample falls inside a multi-sample run (a layout the editor will not split)."""
    start = 0
    for index, (count, _delta) in enumerate(track.entries):
        if start <= sample < start + count:
            if count != 1:
                raise VideoError("video_still_layout")
            return index
        start += count
    raise VideoError("video_still_layout")


def _delta_offset(track: _StillTrack, entry_index: int) -> int:
    # stts payload: version/flags(4) + entry_count(4), then (count u32, delta u32) per entry
    return track.stts.start + 8 + 8 * entry_index + 4


def _plan(data: bytes, seconds: float) -> _Edit:
    """What to patch to set the hero frame to ``seconds``, or raise ``VideoError`` for a layout the
    editor does not recognise. Two layouts are handled: a real iPhone Live Photo, whose single
    metadata sample is positioned by a leading empty (dwell) edit in the track's edit list (the
    dwell's duration is rewritten); and the synthetic multi-sample layout, whose key sample's decode
    time is moved in the ``stts`` table."""
    moovs = [b for b in _boxes(data, 0, len(data)) if b.type == b"moov"]
    if len(moovs) != 1 or moovs[0].end - moovs[0].start > _MAX_MOOV:
        raise VideoError("video_still_layout")
    moov = moovs[0]
    trak = _still_trak(data, moov)
    elst_edit = _plan_elst(data, moov, trak, seconds)
    if elst_edit is not None:
        return elst_edit
    return _plan_stts(data, trak, seconds)


def _plan_elst(data: bytes, moov: _Box, trak: _Box, seconds: float) -> _Edit | None:
    """Rewrite the leading empty (dwell) edit's duration to land the hero on ``seconds`` — the real
    iPhone layout, one metadata sample positioned by the edit list. ``None`` when the track is not
    that layout, so the caller falls back to the ``stts`` path."""
    header = _mvhd(data, moov)
    if header is None or not header[0]:
        return None
    movie_ts, movie_dur = header
    edts = _child(data, trak, b"edts")
    elst = _child(data, edts, b"elst") if edts is not None else None
    if elst is None or elst.end - elst.start < 8:
        return None
    payload = data[elst.start : elst.end]
    version = payload[0]
    entries: list[tuple[int, int, int]] = []  # (segment_duration, media_time, duration file offset)
    width = 8 if version == 1 else 4
    off = 8
    try:
        count = struct.unpack_from(">I", payload, 4)[0]
        for _ in range(count):
            if version == 1:
                dur, media_time = struct.unpack_from(">Qq", payload, off)
            else:
                dur, media_time = struct.unpack_from(">Ii", payload, off)
            entries.append((dur, media_time, elst.start + off))
            off += 20 if version == 1 else 12
    except struct.error:
        return None
    empties = [e for e in entries if e[1] < 0]
    normals = [e for e in entries if e[1] >= 0]
    if len(empties) != 1 or not normals:  # not the single-dwell Live Photo layout
        return None
    mdia = _child(data, trak, b"mdia")
    stbl = _descend(data, mdia, b"minf", b"stbl") if mdia is not None else None
    stsz = _child(data, stbl, b"stsz") if stbl is not None else None
    if stsz is None:
        return None
    try:  # the dwell alone must position the hero: exactly one metadata sample
        if len(_parse_stsz(data[stsz.start : stsz.end])) != 1:
            return None
    except struct.error:
        return None
    _dur, _media_time, dur_offset = empties[0]
    normal_dur = sum(dur for dur, _mt, _o in normals)
    target = round(seconds * movie_ts)
    ceiling = max(0, movie_dur - normal_dur) if movie_dur else target  # keep the play edit in-clip
    target = max(0, min(ceiling, target))
    return _Edit(writes=[(dur_offset, width, target)], seconds=target / movie_ts)


def _plan_stts(data: bytes, trak: _Box, seconds: float) -> _Edit:
    """Move the key sample's decode time in the ``stts`` table (the synthetic multi-sample layout),
    keeping its and its predecessor's combined duration so headers and chunk offsets stay put."""
    track = _build_from_trak(data, trak)
    key = track.key_sample
    if key < 1:  # the first sample is always at time 0: no position to move it to
        raise VideoError("video_still_layout")
    prev_entry = _singleton_entry(track, key - 1)
    key_entry = _singleton_entry(track, key)
    # the decode time of the predecessor sample: every earlier run weighted by its sample count
    prefix = sum(count * delta for count, delta in track.entries[:prev_entry])
    combined = track.entries[prev_entry][1] + track.entries[key_entry][1]
    target = round(seconds * track.timescale)
    target = max(prefix, min(prefix + combined, target))  # stay within the two samples' window
    delta_prev = target - prefix
    return _Edit(
        writes=[
            (_delta_offset(track, prev_entry), 4, delta_prev),
            (_delta_offset(track, key_entry), 4, combined - delta_prev),
        ],
        seconds=target / track.timescale,
    )


def _commit(out: bytearray, dst: Path, verify: Callable[[Path], None]) -> None:
    """Write ``out`` to a temp file beside ``dst``, require it to re-parse as a video and pass
    ``verify`` (which raises ``VideoError`` on a bad read-back), preserve ``dst``'s mode, then
    replace ``dst`` atomically. Any failure removes the temp file and leaves ``dst`` untouched."""
    try:
        mode: int | None = os.stat(dst).st_mode & 0o7777
    except FileNotFoundError:
        mode = None
    fd, tmp_name = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=dst.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(out)
            f.flush()
            os.fsync(f.fileno())
        inspect(tmp)  # the output must still be a readable video (raises VideoError otherwise)
        verify(tmp)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def set_still_image_time(src: Path, dst: Path, seconds: float) -> float:
    """Set a Live Photo's hero-frame time to ``seconds`` and return the exact time set (which may be
    clamped to the metadata track's window).

    Reads ``src``, patches only a few bytes inside ``moov`` (the edit-list dwell duration, or the
    two ``stts`` deltas of the sample and its predecessor) so the hero frame lands on ``seconds``
    while ``mdat`` stays byte-for-byte identical, writes the result to a temporary file, verifies it
    re-parses and reads back the new time, and only then replaces ``dst`` atomically. A file with no
    still-image-time track raises ``VideoError("video_no_still_time")``; an unrecognised/odd layout
    raises ``VideoError("video_still_layout")``; in both cases ``dst`` is left untouched. A
    read-back that mismatches raises ``VideoError("video_still_verify")`` without replacing ``dst``.
    """
    src, dst = Path(src), Path(dst)
    if seconds < 0:
        raise VideoError("video_still_layout")
    data = src.read_bytes()
    edit = _plan(data, seconds)  # raises before anything is written when the layout is odd
    out = bytearray(data)
    for offset, size, value in edit.writes:
        struct.pack_into(">Q" if size == 8 else ">I", out, offset, value)

    def verify(tmp: Path) -> None:
        read_back = still_image_time(tmp)
        if read_back is None or abs(read_back - edit.seconds) > 1e-6:
            raise VideoError("video_still_verify")

    _commit(out, dst, verify)
    return edit.seconds


# ---------------------------------------------------------------- lossless rotation (matrix)

_UNIT: Final = 0x10000  # 1.0 in 16.16 fixed point


def _matrix_rotation(tkhd: bytes) -> int | None:
    """The quarter-turn (0/90/180/270) encoded in the track-header matrix, or None for a matrix the
    editor will not touch (a skew or non-unit scale). The matrix precedes the width/height words."""
    if len(tkhd) < 44:
        return None
    a, b, _u, c, d = struct.unpack_from(">iiiii", tkhd, len(tkhd) - 44)
    if a == _UNIT and b == 0 and c == 0 and d == _UNIT:
        return 0
    if a == 0 and b == _UNIT and c == -_UNIT and d == 0:
        return 90
    if a == -_UNIT and b == 0 and c == 0 and d == -_UNIT:
        return 180
    if a == 0 and b == -_UNIT and c == _UNIT and d == 0:
        return 270
    return None


def _rotation_matrix(degrees: int, width: int, height: int) -> bytes:
    """The 36-byte display matrix for a quarter-turn of a ``width`` x ``height`` (encoded) track.
    The translation keeps the turned image in the display box (Apple's and ffmpeg's convention)."""
    a, b, c, d, x, y = {
        0: (_UNIT, 0, 0, _UNIT, 0, 0),
        90: (0, _UNIT, -_UNIT, 0, height, 0),
        180: (-_UNIT, 0, 0, -_UNIT, width, height),
        270: (0, -_UNIT, _UNIT, 0, 0, width),
    }[degrees]
    return struct.pack(">9i", a, b, 0, c, d, 0, x << 16, y << 16, 0x40000000)


def rotate(src: Path, dst: Path, quarter_turns: int) -> int:
    """Rotate a video's display by ``quarter_turns`` x 90 degrees clockwise (negative for
    anticlockwise) and return the new absolute rotation in degrees. Lossless: only each video
    track's track-header matrix is rewritten, so ``mdat`` stays byte-for-byte identical.

    The new matrix is the current rotation plus the turns, canonicalised; a video track whose matrix
    is not already a plain quarter-turn, or a file without a video track, is refused
    (``VideoError("video_rotate_layout")`` / ``video_no_video``) and ``dst`` is left untouched. The
    result is verified by re-reading the rotation before the atomic replace (video_rotate_verify).
    """
    src, dst = Path(src), Path(dst)
    data = src.read_bytes()
    moovs = [b for b in _boxes(data, 0, len(data)) if b.type == b"moov"]
    if len(moovs) != 1 or moovs[0].end - moovs[0].start > _MAX_MOOV:
        raise VideoError("video_rotate_layout")
    out = bytearray(data)
    first_target: int | None = None
    for trak in _boxes(data, moovs[0].start, moovs[0].end):
        if trak.type != b"trak":
            continue
        mdia = _child(data, trak, b"mdia")
        if mdia is None or _handler(data, mdia) != b"vide":
            continue
        tkhd = _child(data, trak, b"tkhd")
        if tkhd is None:
            raise VideoError("video_rotate_layout")
        payload = data[tkhd.start : tkhd.end]
        current = _matrix_rotation(payload)
        if current is None:  # a matrix the editor does not recognise: do not guess
            raise VideoError("video_rotate_layout")
        width, height = struct.unpack_from(">II", payload, len(payload) - 8)
        target = (current + quarter_turns * 90) % 360
        base = tkhd.start + (len(payload) - 44)
        out[base : base + 36] = _rotation_matrix(target, width >> 16, height >> 16)
        if first_target is None:  # inspect() reads the first video track; verify against it
            first_target = target
    if first_target is None:
        raise VideoError("video_no_video")

    def verify(tmp: Path) -> None:
        if inspect(tmp).rotation != first_target:
            raise VideoError("video_rotate_verify")

    _commit(out, dst, verify)
    return first_target


# ---------------------------------------------------------------- lossless trim (edit list)


def _patch_duration(
    out: bytearray, data: bytes, box: _Box | None, off0: int, off1: int, value: int
) -> None:
    """Patch a movie/track header's duration field in place (``off0`` for version 0, ``off1`` for
    version 1); the field is in movie timescale, as the edit-list segment durations are."""
    if box is None or box.end - box.start < 4:
        raise VideoError("video_trim_layout")
    if data[box.start] == 1:
        struct.pack_into(">Q", out, box.start + off1, value)
    else:
        struct.pack_into(">I", out, box.start + off0, value)


def _rewrite_elst_window(
    out: bytearray, data: bytes, elst: _Box, start_media: int, window: int
) -> None:
    """Rewrite an edit list in place to present only [start, start+window): the last entry becomes
    one normal edit (media_time ``start_media``, duration ``window`` movie units, rate 1.0) and any
    earlier entries become zero-duration empty edits (no-ops). The entry count stays the same, so no
    box grows and every chunk offset is unchanged, keeping the media byte-identical."""
    payload = data[elst.start : elst.end]
    version = payload[0]
    count = struct.unpack_from(">I", payload, 4)[0]
    if count < 1:
        raise VideoError("video_trim_layout")
    step = 20 if version == 1 else 12
    off = elst.start + 8
    for i in range(count):
        dur, media_time = (window, start_media) if i == count - 1 else (0, -1)
        if version == 1:
            struct.pack_into(">Qq", out, off, dur, media_time)
            struct.pack_into(">hh", out, off + 16, 1, 0)  # rate 1.0
        else:
            struct.pack_into(">Ii", out, off, dur, media_time)
            struct.pack_into(">hh", out, off + 8, 1, 0)
        off += step


def _video_trak(data: bytes, moov: _Box) -> _Box | None:
    """The first video (``vide``) track box, which inspect() measures and the editor scrubs."""
    for trak in _boxes(data, moov.start, moov.end):
        if trak.type != b"trak":
            continue
        mdia = _child(data, trak, b"mdia")
        if mdia is not None and _handler(data, mdia) == b"vide":
            return trak
    return None


def _media_extent(data: bytes, mdia: _Box) -> float | None:
    """A track's full length in seconds from its time-to-sample table — the extent of its samples,
    which a trim never shrinks (only the edit list and durations do). None if it cannot be read."""
    timescale = _media_timescale(data, mdia)
    minf = _child(data, mdia, b"minf")
    stbl = _child(data, minf, b"stbl") if minf is not None else None
    stts = _child(data, stbl, b"stts") if stbl is not None else None
    if not timescale or stts is None:
        return None
    total = sum(count * delta for count, delta in _parse_stts(data[stts.start : stts.end]))
    return total / timescale


def _elst_window(
    data: bytes, trak: _Box, movie_ts: int, media_ts: int
) -> tuple[float, float] | None:
    """The track's current trim window in seconds from its edit list: (start, end), start from the
    normal edit's media time, the length from the segment durations. None when there is no edit list
    or only dwell (empty) edits, so the caller falls back to the whole clip."""
    edts = _child(data, trak, b"edts")
    elst = _child(data, edts, b"elst") if edts is not None else None
    if elst is None:
        return None
    payload = data[elst.start : elst.end]
    version = payload[0]
    count = struct.unpack_from(">I", payload, 4)[0]
    step = 20 if version == 1 else 12
    start_media = 0
    segments = 0
    for i in range(count):
        off = 8 + i * step
        if version == 1:
            dur, media_time = struct.unpack_from(">Qq", payload, off)
        else:
            dur, media_time = struct.unpack_from(">Ii", payload, off)
        if media_time >= 0:  # a normal (non-dwell) edit: it presents real media
            start_media = media_time
            segments += dur
    if segments == 0:
        return None
    start = start_media / media_ts
    return (start, start + segments / movie_ts)


def media_window(path: Path) -> tuple[float, float, float]:
    """A video's full media length and current trim window, in seconds: ``(full, start, end)``. The
    full length is the video track's sample extent — never shrunk by a trim — so a trimmed clip can
    be widened again; the window is read from that track's edit list (the whole clip when none).
    A file with no readable video track raises ``VideoError("video_no_video")``."""
    data = Path(path).read_bytes()
    moovs = [b for b in _boxes(data, 0, len(data)) if b.type == b"moov"]
    if len(moovs) != 1:
        raise VideoError("video_no_video")
    moov = moovs[0]
    header = _mvhd(data, moov)
    trak = _video_trak(data, moov)
    mdia = _child(data, trak, b"mdia") if trak is not None else None
    media_ts = _media_timescale(data, mdia) if mdia is not None else None
    full = _media_extent(data, mdia) if mdia is not None else None
    if header is None or not header[0] or not media_ts or full is None:
        raise VideoError("video_no_video")
    window = _elst_window(data, trak, header[0], media_ts) if trak is not None else None
    start, end = window if window is not None else (0.0, full)
    start = max(0.0, min(start, full))
    end = max(start, min(end, full))
    return (full, start, end)


def trim(src: Path, dst: Path, start: float, end: float) -> float:
    """Trim a video's playable range to ``[start, end]`` seconds and return the new playable
    duration. Lossless and reversible: the media (``mdat``) and the sample tables are untouched and
    no sample moves — only the video and audio tracks' edit lists and the movie/track durations in
    ``moov`` are rewritten in place, so the player presents just the window while every byte of
    audio/video stays put and the full clip can be restored by widening the window again. The
    Live Photo hero and other metadata tracks are left alone, so the hero survives a trim.

    The window is clamped to the clip's full length (``media_window``), not to any earlier trim, so
    a narrowed clip can be widened back out. ``end <= start`` is ``VideoError("video_trim_range")``.
    A video track without an edit list to window in place is ``VideoError("video_trim_layout")`` and
    ``dst`` is left untouched. The new duration is verified before the atomic replace
    (``video_trim_verify``)."""
    src, dst = Path(src), Path(dst)
    data = src.read_bytes()
    moovs = [b for b in _boxes(data, 0, len(data)) if b.type == b"moov"]
    if len(moovs) != 1 or moovs[0].end - moovs[0].start > _MAX_MOOV:
        raise VideoError("video_trim_layout")
    moov = moovs[0]
    header = _mvhd(data, moov)
    if header is None or not header[0]:
        raise VideoError("video_trim_layout")
    movie_ts = header[0]
    full = media_window(src)[0]  # clamp to the full extent, never to an earlier trim's window
    start = max(0.0, min(start, full))
    end = max(0.0, min(end, full))
    if end - start <= 0:
        raise VideoError("video_trim_range")
    window = round(
        (end - start) * movie_ts
    )  # movie-timescale units, as the edit list and durations
    out = bytearray(data)
    _patch_duration(out, data, _child(data, moov, b"mvhd"), 16, 24, window)
    found = False
    for trak in _boxes(data, moov.start, moov.end):
        if trak.type != b"trak":
            continue
        mdia = _child(data, trak, b"mdia")
        handler = _handler(data, mdia) if mdia is not None else None
        # Window the time-aligned media tracks' edit lists; the still-image (hero) and other
        # metadata tracks keep theirs, so the hero survives. The video track must be windowable.
        if mdia is not None and handler in (b"vide", b"soun", b"auxv"):
            media_ts = _media_timescale(data, mdia)
            edts = _child(data, trak, b"edts")
            elst = _child(data, edts, b"elst") if edts is not None else None
            if elst is not None and media_ts:
                _rewrite_elst_window(out, data, elst, round(start * media_ts), window)
                if handler == b"vide":
                    found = True
            elif handler == b"vide":
                raise VideoError("video_trim_layout")
        # every track's presentation duration follows the window, so the container length matches
        _patch_duration(out, data, _child(data, trak, b"tkhd"), 20, 28, window)
    if not found:
        raise VideoError("video_trim_layout")

    # The Live Photo hero is left untouched: its still-image-time value is treated as a media time
    # (editor and posters read it with the edit list ignored), so windowing the video never moves
    # the frame it marks. See `media_window` and the ``ignore_editlist`` posters.

    def verify(tmp: Path) -> None:
        if abs(inspect(tmp).duration - window / movie_ts) > 1e-3:
            raise VideoError("video_trim_verify")

    _commit(out, dst, verify)
    return window / movie_ts
