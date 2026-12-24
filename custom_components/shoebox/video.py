"""The lossless video metadata editor: the hero-frame time, the display rotation and the trim.

``_kit.video`` reads these from a file's boxes; this module adds the write side, the mirror of how
``imaging`` writes the crop and orientation the kit only reads. Every edit patches a few bytes in
place inside ``moov``: no box grows and no chunk offset moves, so the audio/video media data
(``mdat``) stays where it is, byte for byte.

``set_still_image_time`` moves a Live Photo's hero frame, which is marked by a sample's
**position** on the metadata track's timeline. Two layouts place it there:

- A real iPhone Live Photo has one metadata sample behind a leading empty (dwell) edit in the
  track's edit list (``edts``/``elst``); the dwell's duration is rewritten. This is the common case.
- A multi-sample track positions it by the key sample's decode time in the ``stts``
  (time-to-sample) table; it moves there, keeping it and its predecessor's combined duration.

``rotate`` turns the display matrix; ``trim`` windows the playable range in the edit lists.

Nothing in a file is trusted: every read and write is checked against the box it is in, counts
included, and a layout that is not fully recognised is refused with a ``VideoError``. ``_commit``
writes a temporary copy, proves it differs from the original only inside ``moov``, reads the result
back with the kit, and only then replaces the file atomically. This module does not import Home
Assistant.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
import math
import os
from pathlib import Path
import struct
import tempfile
from typing import Any, BinaryIO, Final, NamedTuple

from ._kit.video import MAX_BYTES, VideoError, inspect, still_image_time

# The timed-metadata key whose sample position marks the hero frame (same value the kit reads).
_STILL_IMAGE_KEY: Final = "com.apple.quicktime.still-image-time"
# A moov larger than this is not read, nor are metadata samples adding up to more (both are small);
# guards a crafted header. The kit's reader has the same limit for moov.
_MAX_METADATA: Final = 64 * 1024 * 1024
_CHUNK: Final = 1024 * 1024
_U32_MAX: Final = 0xFFFFFFFF


class _Malformed(Exception):
    """A box, count or value that does not fit where the file says it is. Never leaves this module:
    ``_refused_as`` turns it into the ``VideoError`` of the edit at hand."""


@contextmanager
def _refused_as(key: str, **placeholders: object) -> Iterator[None]:
    try:
        yield
    except _Malformed as err:
        raise VideoError(key, **placeholders, error=err) from err


# ---------------------------------------------------------------- boxes


def _box_header(head: bytes | bytearray, room: int) -> tuple[bytes, int, int]:
    """(type, header size, whole size) of the box starting with ``head`` (its first 16 bytes, or
    fewer at the end), which has ``room`` bytes to be in."""
    if len(head) < 8:
        raise _Malformed("truncated box header")
    size, btype = int.from_bytes(head[:4], "big"), bytes(head[4:8])
    header = 8
    if size == 1:  # 64-bit size follows the type
        header = 16
        size = int.from_bytes(head[8:16], "big") if len(head) >= 16 else 0
    elif size == 0:  # to the end of the enclosing range
        size = room
    if not header <= size <= room:
        raise _Malformed(f"box {btype!r} does not fit")
    return btype, header, size


@dataclass(frozen=True, eq=False)
class _Box:
    """A box inside ``moov``: its type and the range of its payload in ``data``, the whole moov
    payload. Every offset taken by its methods is relative to the box's own payload, and nothing is
    read or written outside it."""

    data: bytearray
    type: bytes
    start: int
    end: int

    @property
    def size(self) -> int:
        return self.end - self.start

    @property
    def version(self) -> int:
        """The version of a full box; every one used here is known in versions 0 and 1."""
        version = int(self.unpack(">B", 0)[0])
        if version > 1:
            raise _Malformed(f"{self.type!r} version {version}")
        return version

    def _at(self, offset: int, length: int) -> int:
        if offset < 0 or offset + length > self.size:
            raise _Malformed(f"{self.type!r} is too short")
        return self.start + offset

    def unpack(self, fmt: str, offset: int) -> tuple[Any, ...]:
        return struct.unpack_from(fmt, self.data, self._at(offset, struct.calcsize(fmt)))

    def pack(self, fmt: str, offset: int, *values: int) -> None:
        at = self._at(offset, struct.calcsize(fmt))
        try:
            struct.pack_into(fmt, self.data, at, *values)
        except struct.error as err:  # a value too large for its field
            raise _Malformed(f"{self.type!r}: {err}") from err

    def records(self, fmt: str, count_at: int = 4) -> Iterator[tuple[Any, ...]]:
        """The table of ``fmt`` records whose 32-bit count is at ``count_at``, right before it."""
        length = self.unpack(">I", count_at)[0] * struct.calcsize(fmt)
        at = self._at(count_at + 4, length)
        return struct.iter_unpack(fmt, memoryview(self.data)[at : at + length])

    def children(self, skip: int = 0) -> list[_Box]:
        """The boxes in this one, after ``skip`` bytes of fields. A tail too short to be a box is
        left out: QuickTime ends some lists with a 32-bit zero."""
        found = []
        at = self._at(skip, 0)
        while at + 8 <= self.end:
            btype, header, size = _box_header(self.data[at : at + 16], self.end - at)
            found.append(_Box(self.data, btype, at + header, at + size))
            at += size
        return found

    def child(self, want: bytes, skip: int = 0) -> _Box | None:
        return next((box for box in self.children(skip) if box.type == want), None)

    def descend(self, *types: bytes) -> _Box | None:
        box: _Box | None = self
        for want in types:
            if box is None:
                return None
            box = box.child(want)
        return box


# ---------------------------------------------------------------- the movie and its tracks


class _Edit(NamedTuple):
    """An edit-list entry: ``duration`` in movie units, ``media_time`` in media units (negative for
    an empty edit, which plays nothing for its duration)."""

    duration: int
    media_time: int
    rate: int
    rate_fraction: int


@dataclass(frozen=True, eq=False)
class _EditList:
    """A track's edit list, the one place that knows its layout."""

    box: _Box
    entries: list[_Edit]

    @classmethod
    def of(cls, trak: _Box) -> _EditList | None:
        box = trak.descend(b"edts", b"elst")
        if box is None:
            return None
        return cls(box, [_Edit(*entry) for entry in box.records(cls._format(box))])

    @staticmethod
    def _format(box: _Box) -> str:
        return ">Qqhh" if box.version == 1 else ">Iihh"

    def write(self, index: int, entry: _Edit) -> None:
        fmt = self._format(self.box)
        self.box.pack(fmt, 8 + index * struct.calcsize(fmt), *entry)

    @property
    def window(self) -> _Edit | None:
        """The one segment this list plays, when it is a plain window on the media: any empty edits
        first, then a single segment at normal speed. None for anything else."""
        if not self.entries or any(entry.media_time >= 0 for entry in self.entries[:-1]):
            return None
        last = self.entries[-1]
        plain = last.media_time >= 0 and (last.rate, last.rate_fraction) == (1, 0)
        return last if plain else None

    @property
    def delay(self) -> int:
        """How long a window's empty edits hold it back, in movie units."""
        return sum(entry.duration for entry in self.entries[:-1])

    def set_window(self, delay: int, media_time: int, duration: int) -> None:
        """Play only this window, after ``delay``. The entry count stays, so the box keeps its size:
        empty edits that are not needed get no duration, and then do nothing."""
        for index in range(len(self.entries) - 1):
            self.write(index, _Edit(0 if index else delay, -1, 1, 0))
        self.write(len(self.entries) - 1, _Edit(duration, media_time, 1, 0))


@dataclass(frozen=True, eq=False)
class _Track:
    box: _Box
    handler: bytes | None  # vide, soun, meta, ...
    timescale: int  # media units per second; 0 when the track does not say
    stbl: _Box | None
    edits: _EditList | None

    @classmethod
    def of(cls, trak: _Box) -> _Track:
        hdlr = trak.descend(b"mdia", b"hdlr")
        mdhd = trak.descend(b"mdia", b"mdhd")
        return cls(
            box=trak,
            handler=hdlr.unpack(">4s", 8)[0] if hdlr is not None else None,
            # after the creation and modification times
            timescale=mdhd.unpack(">I", 20 if mdhd.version == 1 else 12)[0]
            if mdhd is not None
            else 0,
            stbl=trak.descend(b"mdia", b"minf", b"stbl"),
            edits=_EditList.of(trak),
        )

    def first_frame(self) -> int:
        """When the first sample is shown, in media units: with B-frames that is later than its
        decode time, which is 0, by its composition offset."""
        ctts = self.stbl.child(b"ctts") if self.stbl is not None else None
        # signed in version 1; QuickTime files have signed offsets in version 0 too
        offsets = ctts.records(">Ii") if ctts is not None else iter(())
        return max(0, next((offset for _count, offset in offsets), 0))

    def media_end(self) -> Fraction | None:
        """When the track's media ends, in seconds, from its sample tables, which a trim never
        changes. None when the track has no such table."""
        stts = self.stbl.child(b"stts") if self.stbl is not None else None
        if stts is None or not self.timescale:
            return None
        length = sum(count * delta for count, delta in stts.records(">II"))
        return Fraction(self.first_frame() + length if length else 0, self.timescale)


@dataclass(frozen=True, eq=False)
class _Movie:
    """A file's ``moov``, read into memory to be patched in place; the rest stays on disk."""

    path: Path
    file_size: int
    start: int  # where the moov payload is in the file
    moov: _Box
    mvhd: _Box
    timescale: int  # movie units per second, which edit durations and headers use
    duration: int
    tracks: list[_Track]

    @property
    def video(self) -> _Track | None:
        """The first video track, which inspect() measures and the editor scrubs."""
        return next((track for track in self.tracks if track.handler == b"vide"), None)


def _read_movie(path: Path) -> _Movie:
    """Find and read ``moov``, seeking over the other top-level boxes."""
    with path.open("rb") as f:
        file_size = os.fstat(f.fileno()).st_size
        if file_size > MAX_BYTES:
            raise VideoError("video_too_large", name=path.name, limit=MAX_BYTES // 1024**2)
        found: list[tuple[int, int]] = []
        at = 0
        while at < file_size:
            f.seek(at)
            try:
                btype, header, size = _box_header(f.read(16), file_size - at)
            except _Malformed:
                break  # trailing data some cameras append, or a cut-off mdat: it is never touched
            if btype == b"moov":
                found.append((at + header, size - header))
            at += size
        if len(found) != 1:
            raise _Malformed(f"{len(found)} moov boxes")
        start, length = found[0]
        if length > _MAX_METADATA:
            raise _Malformed("moov is too large")
        f.seek(start)
        data = bytearray(f.read(length))
    moov = _Box(data, b"moov", 0, len(data))
    mvhd = moov.child(b"mvhd")
    if mvhd is None:
        raise _Malformed("no mvhd")
    timescale, duration = mvhd.unpack(*((">IQ", 20) if mvhd.version == 1 else (">II", 12)))
    tracks = [_Track.of(box) for box in moov.children() if box.type == b"trak"]
    return _Movie(path, file_size, start, moov, mvhd, timescale, duration, tracks)


# ---------------------------------------------------------------- writing


def _chunks(f: BinaryIO, start: int, end: int) -> Iterator[bytes]:
    f.seek(start)
    while start < end:
        chunk = f.read(min(_CHUNK, end - start))
        if not chunk:
            raise _Malformed("the file was cut short while reading")
        yield chunk
        start += len(chunk)


def _same_outside_moov(movie: _Movie, source: BinaryIO, copy: BinaryIO) -> bool:
    """Whether both files have the size that was read and equal bytes around the moov payload."""
    sizes = {os.fstat(f.fileno()).st_size for f in (source, copy)}
    return sizes == {movie.file_size} and all(
        a == b
        for start, end in ((0, movie.start), (movie.start + movie.moov.size, movie.file_size))
        for a, b in zip(_chunks(source, start, end), _chunks(copy, start, end), strict=False)
    )


def _commit(movie: _Movie, dst: Path, key: str, verified: Callable[[Path], bool]) -> None:
    """Write the file with its patched ``moov`` to a temp file beside ``dst``, require it to be the
    same as the original outside moov, to re-parse as a video and to pass ``verified``, preserve
    ``dst``'s mode, then replace ``dst`` atomically. Any failure (``VideoError(key)`` for a copy
    that is not as expected) removes the temp file and leaves ``dst`` untouched."""
    inspect(movie.path)  # refuse a file the kit cannot read under its own name, not the temp file's
    try:
        mode: int | None = os.stat(dst).st_mode & 0o7777
    except FileNotFoundError:
        mode = None
    fd, tmp_name = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=dst.parent)
    tmp = Path(tmp_name)
    try:
        with _refused_as(key), os.fdopen(fd, "w+b") as copy, movie.path.open("rb") as source:
            copy.writelines(_chunks(source, 0, movie.start))
            copy.write(movie.moov.data)
            copy.writelines(_chunks(source, movie.start + movie.moov.size, movie.file_size))
            copy.flush()
            os.fsync(copy.fileno())
            if not _same_outside_moov(movie, source, copy):
                raise VideoError(key)
        inspect(tmp)  # the output must still be a readable video (raises VideoError otherwise)
        if not verified(tmp):
            raise VideoError(key)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------- the Live Photo hero frame


def _still_key_id(track: _Track) -> int | None:
    """The local key id of still-image-time declared in a metadata track's ``mebx`` sample entry,
    or None when the track does not declare it."""
    name = b"mdta" + _STILL_IMAGE_KEY.encode()  # namespace, then the key
    stsd = track.stbl.child(b"stsd") if track.stbl is not None else None
    mebx = stsd.child(b"mebx", skip=8) if stsd is not None else None  # version/flags + count
    keys = mebx.child(b"keys", skip=8) if mebx is not None else None  # reserved + data reference
    for entry in keys.children() if keys is not None else ():
        keyd = entry.child(b"keyd")
        if keyd is not None and keyd.data[keyd.start : keyd.end] == name:
            return int.from_bytes(entry.type, "big")  # an entry's type is its key id
    return None


def _still_track(movie: _Movie) -> tuple[_Track, int]:
    """The single still-image-time metadata track and its key id. The kit's reader takes the first;
    a second is a layout the editor will not touch."""
    found = [
        (track, key_id)
        for track in movie.tracks
        if track.handler == b"meta" and track.timescale
        if (key_id := _still_key_id(track)) is not None
    ]
    if not found:
        raise VideoError("video_no_still_time")
    if len(found) > 1:
        raise _Malformed("several still-image-time tracks")
    return found[0]


def _table(track: _Track, want: bytes) -> _Box:
    box = track.stbl.child(want) if track.stbl is not None else None
    if box is None:
        raise _Malformed(f"no {want!r}")
    return box


def _sample_sizes(track: _Track) -> list[int]:
    stsz = _table(track, b"stsz")
    size, count = stsz.unpack(">II", 4)
    if size:  # one size for all: the count has no table to be checked against
        if max(size, 8) * count > _MAX_METADATA:  # an item, so a useful sample, takes 8 bytes
            raise _Malformed("too many metadata samples")
        return [size] * count
    sizes = [size for (size,) in stsz.records(">I", count_at=8)]
    if sum(sizes) > _MAX_METADATA:
        raise _Malformed("metadata samples are too large")
    return sizes


def _sample_offsets(track: _Track, sizes: list[int]) -> list[int]:
    """The file offset of each sample, from the sample-to-chunk and chunk-offset tables (the same
    computation the kit's reader does, which trusts what is checked here)."""
    stco = track.stbl.child(b"stco") if track.stbl is not None else None
    table = stco.records(">I") if stco is not None else _table(track, b"co64").records(">Q")
    chunks = [offset for (offset,) in table]
    runs = list(_table(track, b"stsc").records(">III"))
    firsts = [first for first, _count, _description in runs]
    if not runs or firsts[0] != 1 or firsts[-1] > len(chunks) or firsts != sorted(set(firsts)):
        raise _Malformed("stsc runs do not match the chunks")
    offsets: list[int] = []
    run = 0
    for number, position in enumerate(chunks, 1):
        if run + 1 < len(runs) and runs[run + 1][0] == number:
            run += 1
        for size in sizes[len(offsets) : len(offsets) + runs[run][1]]:
            offsets.append(position)
            position += size
    if len(offsets) != len(sizes):
        raise _Malformed("samples without a chunk")
    return offsets


def _sample_has_key(sample: bytes, key_id: int) -> bool:
    """Whether a metadata sample's items include ``key_id`` (items are size, key id, value)."""
    at = 0
    while at + 8 <= len(sample):
        size, key = struct.unpack_from(">II", sample, at)
        if key == key_id:
            return True
        if size < 8:
            return False
        at += size
    return False


def _key_sample(movie: _Movie, track: _Track, key_id: int, sizes: list[int]) -> int:
    """The index of the one sample carrying the still-image-time key."""
    carrying = []
    with movie.path.open("rb") as f:
        for index, (offset, size) in enumerate(
            zip(_sample_offsets(track, sizes), sizes, strict=True)
        ):
            if offset + size > movie.file_size:
                raise _Malformed("a sample past the end of the file")
            f.seek(offset)
            if _sample_has_key(f.read(size), key_id):
                carrying.append(index)
    if len(carrying) != 1:
        raise _Malformed(f"{len(carrying)} still-image-time samples")
    return carrying[0]


def _move_dwell(movie: _Movie, edits: _EditList, seconds: float) -> float:
    """Land the hero on ``seconds`` with the empty (dwell) edit before its sample. The hero is a
    media time, so it may be anywhere in the full media length; the movie duration only stands in
    for a file without a sample table, since a trim shortens it to the window."""
    video = movie.video
    full = video.media_end() if video is not None else None
    length = round(full * movie.timescale) if full else movie.duration
    ceiling = min(max(0, length - 1), _U32_MAX) if length else _U32_MAX  # inside the last unit
    target = round(min(seconds * movie.timescale, ceiling))
    edits.write(0, edits.entries[0]._replace(duration=target))
    return target / movie.timescale


def _move_decode_time(track: _Track, key_sample: int, seconds: float) -> float:
    """Land the hero on ``seconds`` with the key sample's decode time in the ``stts`` table, within
    its own and its predecessor's combined duration so everything around them stays put."""
    stts = _table(track, b"stts")
    entries = list(stts.records(">II"))
    first = 0  # the first sample of the run
    prefix = 0  # its decode time
    for index, (count, delta) in enumerate(entries):
        if first == key_sample and index and count == entries[index - 1][0] == 1:
            before = entries[index - 1][1]
            prefix -= before
            break
        first += count
        prefix += count * delta
    else:  # the first sample, or a run of several samples the editor will not split
        raise _Malformed("the still-image-time sample cannot be moved")
    combined = before + delta
    target = max(prefix, round(min(seconds * track.timescale, prefix + combined)))
    # after version/flags and the count, each entry is a sample count and the delta to patch
    stts.pack(">I", 8 + 8 * (index - 1) + 4, target - prefix)
    stts.pack(">I", 8 + 8 * index + 4, prefix + combined - target)
    return float(target / track.timescale)


def set_still_image_time(src: Path, dst: Path, seconds: float) -> float:
    """Set a Live Photo's hero-frame time to ``seconds`` and return the exact time set: a media
    time, clamped to the full media length (never to a trim's window) or, for a multi-sample
    metadata track, to the samples it can move between.

    Lossless: only the edit-list dwell, or the two ``stts`` deltas of the sample and its
    predecessor, change. A file with no still-image-time track raises
    ``VideoError("video_no_still_time")``, a malformed or unrecognised layout
    ``video_still_layout`` and a result that does not read back as set ``video_still_verify``;
    ``dst`` is then left untouched."""
    src, dst = Path(src), Path(dst)
    if not seconds >= 0:  # also refuses NaN
        raise VideoError("video_still_layout")
    with _refused_as("video_still_layout"):
        movie = _read_movie(src)
        track, key_id = _still_track(movie)
        sizes = _sample_sizes(track)
        key_sample = _key_sample(movie, track, key_id, sizes)
        edits = track.edits
        times = [entry.media_time for entry in edits.entries] if edits is not None else []
        dwells = len(times) > 1 and times[0] < 0 and min(times[1:]) >= 0
        if edits is not None and dwells and len(sizes) == 1 and movie.timescale:
            _table(track, b"stts").records(">II")  # the kit reads it back: check its count too
            moved = _move_dwell(movie, edits, seconds)
        else:
            moved = _move_decode_time(track, key_sample, seconds)

    def verified(tmp: Path) -> bool:
        read_back = still_image_time(tmp)
        return read_back is not None and abs(read_back - moved) <= 1e-6

    _commit(movie, dst, "video_still_verify", verified)
    return moved


# ---------------------------------------------------------------- lossless rotation (matrix)

_UNIT: Final = 0x10000  # 1.0 in 16.16 fixed point
_QUARTER_TURNS: Final = {  # the display matrix's a, b, c, d for each rotation
    0: (_UNIT, 0, 0, _UNIT),
    90: (0, _UNIT, -_UNIT, 0),
    180: (-_UNIT, 0, 0, -_UNIT),
    270: (0, -_UNIT, _UNIT, 0),
}


def _turn(tkhd: _Box, quarter_turns: int) -> int:
    """Turn a track header's display matrix and return its new rotation in degrees. The 36-byte
    matrix is right before the width and height words that end the box. The translation keeps the
    turned image in the display box (Apple's and ffmpeg's convention)."""
    matrix_at = tkhd.size - 44
    a, b, _u, c, d = tkhd.unpack(">5i", matrix_at)
    current = next((deg for deg, turn in _QUARTER_TURNS.items() if turn == (a, b, c, d)), None)
    if current is None:  # a skew or a scale: do not guess
        raise _Malformed("the display matrix is not a quarter turn")
    width, height = (side >> 16 for side in tkhd.unpack(">II", tkhd.size - 8))
    target = (current + quarter_turns * 90) % 360
    a, b, c, d = _QUARTER_TURNS[target]
    x = {90: height, 180: width}.get(target, 0)
    y = {180: height, 270: width}.get(target, 0)
    tkhd.pack(">9i", matrix_at, a, b, 0, c, d, 0, x << 16, y << 16, 0x40000000)
    return target


def _tkhd(track: _Track) -> _Box:
    tkhd = track.box.child(b"tkhd")
    if tkhd is None:
        raise _Malformed("no tkhd")
    return tkhd


def rotate(src: Path, dst: Path, quarter_turns: int) -> int:
    """Rotate a video's display by ``quarter_turns`` x 90 degrees clockwise (negative for
    anticlockwise) and return the new absolute rotation in degrees. Lossless: only each video
    track's track-header matrix is rewritten.

    A malformed file, or a video track whose matrix is not already a plain quarter-turn, is refused
    (``VideoError("video_rotate_layout")``), as is a file without a video track
    (``video_no_video``) or a result that does not read back (``video_rotate_verify``); ``dst`` is
    then left untouched."""
    src, dst = Path(src), Path(dst)
    with _refused_as("video_rotate_layout"):
        movie = _read_movie(src)
        turned = [
            _turn(_tkhd(track), quarter_turns) for track in movie.tracks if track.handler == b"vide"
        ]
    if not turned:
        raise VideoError("video_no_video")
    rotation = turned[0]  # inspect() reads the first video track
    _commit(movie, dst, "video_rotate_verify", lambda tmp: inspect(tmp).rotation == rotation)
    return rotation


# ---------------------------------------------------------------- lossless trim (edit list)


def media_window(path: Path) -> tuple[float, float, float]:
    """A video's full media length and current trim window, in seconds: ``(full, start, end)``. The
    full length is where the video track's last sample ends, which no trim changes, so a trimmed
    clip can be widened again; the window is read from that track's edit list (the whole clip when
    there is none, or one that is not a single window, which ``trim`` refuses).

    Reads the box headers and ``moov`` only. A malformed file raises
    ``VideoError("video_unreadable")``, one with no readable video track ``video_no_video``."""
    path = Path(path)
    with _refused_as("video_unreadable", name=path.name):
        movie = _read_movie(path)
        track = movie.video
        media_end = track.media_end() if track is not None else None
    if track is None or media_end is None or not movie.timescale:
        raise VideoError("video_no_video")
    full = float(media_end)
    window = track.edits.window if track.edits is not None else None
    if window is None or not window.duration:
        return (full, 0.0, full)
    start = window.media_time / track.timescale
    end = start + window.duration / movie.timescale
    return (full, min(start, full), min(end, full))


def _set_duration(header: _Box, v0_at: int, v1_at: int, duration: int) -> None:
    """Patch a movie or track header's duration, 64-bit in version 1."""
    if header.version == 1:
        header.pack(">Q", v1_at, duration)
    else:
        header.pack(">I", v0_at, duration)


class _Played(NamedTuple):
    """A video, sound or auxiliary track whose edit list ``trim`` can rewrite."""

    track: _Track
    edits: _EditList
    start: Fraction  # the media time (seconds) at the movie's start: negative when it starts later


def _played(movie: _Movie) -> Iterator[_Played]:
    for track in movie.tracks:
        if track.handler in (b"vide", b"soun", b"auxv"):
            edits = track.edits
            if edits is None or (window := edits.window) is None or not track.timescale:
                raise _Malformed("a track without an edit list that is a single window")
            start = Fraction(window.media_time, track.timescale)
            yield _Played(track, edits, start - Fraction(edits.delay, movie.timescale))


def _present(movie: _Movie, played: _Played, start: Fraction, window: int) -> None:
    """Rewrite one track to have media time ``start`` at the movie's start, for ``window`` movie
    units or as long as its media lasts. The rounding is within one media unit: a delay is in the
    coarser movie units, so it is rounded up and the media starts that bit later."""
    track, edits, _start = played
    delay = max(0, math.ceil(-start * movie.timescale))
    media_time = round((start + Fraction(delay, movie.timescale)) * track.timescale)
    duration = window - delay
    media_end = track.media_end()
    if media_end is not None:
        left = media_end - Fraction(media_time, track.timescale)
        duration = min(duration, round(left * movie.timescale))
    if duration <= 0:  # no edit says "nothing" and still keeps where the track belongs
        raise _Malformed("a track that has nothing in the window")
    edits.set_window(delay, media_time, duration)


def trim(src: Path, dst: Path, start: float, end: float) -> float:
    """Trim a video's playable range to ``[start, end]`` seconds and return the new playable
    duration. Lossless and reversible: the sample tables are untouched — only the video and audio
    tracks' edit lists and the movie/track durations are rewritten in place — so the player presents
    just the window, and the full clip can be restored by widening it again. The Live Photo hero is
    a media time (read with the edit list ignored) in a metadata track, whose edit list is left
    alone, so a trim never moves it.

    The times are media times of the first video track (``media_window``). The other tracks move by
    as much as it does, so what played together still does. The window is clamped to the media, not
    to an earlier trim, so a narrowed clip can be widened back out: to the first frame, or as early
    as every track can follow. An empty range is ``VideoError("video_trim_range")``.

    ``video_trim_layout`` refuses a malformed file and what one window per track would lose: a
    track without an edit list or with one that plays several segments or at another speed, a video
    track that starts late, or a window in which another track has nothing to play. A new duration
    that does not read back is ``video_trim_verify``. ``dst`` is then left untouched."""
    src, dst = Path(src), Path(dst)
    with _refused_as("video_trim_layout"):
        movie = _read_movie(src)
        full = movie.video.media_end() if movie.video is not None else None
        if full is None:
            raise VideoError("video_no_video")
        if not movie.timescale:
            raise _Malformed("no movie timescale")
        tracks = list(_played(movie))
        video = next(played for played in tracks if played.track is movie.video)
        if video.edits.delay:  # the time before the first frame is not on the video's timeline
            raise _Malformed("the video starts late")
        # A track without an empty edit has nowhere to put a delay: it cannot start before its media
        fits = [video.start - other.start for other in tracks if len(other.edits.entries) == 1]
        first_frame = Fraction(video.track.first_frame(), video.track.timescale)
        earliest = max(min(first_frame, video.start), *fits, Fraction(0))
        units = video.track.timescale
        # float bounds first: they also take care of infinity and NaN
        media_start = max(
            round(max(0.0, min(start, float(full))) * units), math.ceil(earliest * units)
        )
        new_start = Fraction(media_start, units)
        new_end = min(Fraction(max(0.0, min(end, float(full)))), full)
        window = round((new_end - new_start) * movie.timescale)
        if window <= 0:
            raise VideoError("video_trim_range")
        for track in movie.tracks:  # every track's duration follows, so the container's matches
            _set_duration(_tkhd(track), 20, 28, window)
        _set_duration(movie.mvhd, 16, 24, window)
        for played in tracks:
            _present(movie, played, played.start + new_start - video.start, window)

    duration = window / movie.timescale
    _commit(
        movie,
        dst,
        "video_trim_verify",
        lambda tmp: abs(inspect(tmp).duration - duration) <= 1e-3,
    )
    return duration
