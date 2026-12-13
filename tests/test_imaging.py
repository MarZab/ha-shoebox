from __future__ import annotations

from collections.abc import Callable
import io
from pathlib import Path
import struct
import zlib

from PIL import Image, ImageOps
import pytest

from custom_components.shoebox import imaging
from custom_components.shoebox._kit.imaging import ImageError as PictureError, parse_crop, read_xmp
from custom_components.shoebox.errors import ImageError

from .images import colour_at, write_image

POINTS = [(0.2, 0.2), (0.8, 0.2), (0.2, 0.8), (0.8, 0.8)]
ORIENTATIONS = range(1, 9)


def shown(path: Path) -> Image.Image:
    """The picture as viewers show it, by Pillow's own reading of the EXIF orientation."""
    with Image.open(path) as im:
        return ImageOps.exif_transpose(im)


def colours(image: Image.Image | bytes | Path) -> list[str]:
    return [colour_at(image, x, y) for x, y in POINTS]


# ---------------------------------------------------------------- turning


@pytest.mark.parametrize("orientation", ORIENTATIONS)
@pytest.mark.parametrize("degrees", [90, 180, 270, -90])
def test_rotate_turns_the_shown_picture(tmp_path: Path, orientation: int, degrees: int) -> None:
    path = write_image(tmp_path / "a.jpg", orientation=orientation)
    expected = colours(shown(path).rotate(-degrees, expand=True))
    imaging.rotate(path, degrees)
    assert colours(shown(path)) == expected


@pytest.mark.parametrize("exif", [True, False])
def test_turning_keeps_the_image_data(tmp_path: Path, exif: bool) -> None:
    path = write_image(tmp_path / "a.jpg", orientation=3 if exif else 1)
    data = path.read_bytes()
    before = data[data.index(b"\xff\xda") :]
    imaging.set_orientation(path, 6)
    data = path.read_bytes()
    assert imaging.get_orientation(path) == 6
    assert data[data.index(b"\xff\xda") :] == before


# ---------------------------------------------------------------- cropping


@pytest.mark.parametrize("orientation", ORIENTATIONS)
def test_crop_is_kept_as_shown_whatever_the_orientation(tmp_path: Path, orientation: int) -> None:
    path = write_image(tmp_path / "a.jpg", orientation=orientation)
    imaging.crop_shown(path, (0.1, 0.2, 0.5, 0.9))
    assert imaging.crop_as_shown(path) == pytest.approx((0.1, 0.2, 0.5, 0.9))
    imaging.crop_shown(path, None)
    assert imaging.crop_as_shown(path) is None


def test_crop_keeps_other_xmp_fields(tmp_path: Path) -> None:
    path = tmp_path / "a.jpg"
    xmp = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" dc:format="image/jpeg"/></rdf:RDF></x:xmpmeta>'
    )
    Image.new("RGB", (20, 10)).save(path, "JPEG", xmp=xmp.encode())
    imaging.set_crop(path, (0.0, 0.0, 0.5, 0.5))
    imaging.set_crop(path, (0.5, 0.5, 1.0, 1.0))
    text = read_xmp(path) or ""
    assert text.count("CropLeft") == 1
    assert imaging.get_crop(path) == pytest.approx((0.5, 0.5, 1.0, 1.0))
    imaging.set_crop(path, None)
    assert 'dc:format="image/jpeg"' in (read_xmp(path) or "")
    assert imaging.get_crop(path) is None


@pytest.mark.parametrize(
    ("xmp", "expected"),
    [
        (  # as Lightroom writes it: elements instead of attributes
            "<c:HasCrop>True</c:HasCrop><c:CropLeft>0.1</c:CropLeft><c:CropTop>0.2</c:CropTop>"
            "<c:CropRight>0.7</c:CropRight><c:CropBottom>0.8</c:CropBottom>",
            (0.1, 0.2, 0.7, 0.8),
        ),
        (
            "<c:HasCrop> True </c:HasCrop><c:CropLeft>\n 0.1 </c:CropLeft>"
            "<c:CropTop>0.2</c:CropTop><c:CropRight>0.7</c:CropRight><c:CropBottom>0.8</c:CropBottom>",
            (0.1, 0.2, 0.7, 0.8),
        ),
        ("<c:HasCrop>False</c:HasCrop><c:CropLeft>0.1</c:CropLeft>", None),
        # a crafted file: once this took hours of backtracking with Home Assistant stalled
        ("<c:HasCrop>True</c:HasCrop><c:CropLeft>" + " " * 60_000, None),
        ("<c:HasCrop>True</c:HasCrop><c:CropLeft>x</c:CropLeft>", None),
        (  # right of left is not a crop
            "<c:HasCrop>True</c:HasCrop><c:CropLeft>0.5</c:CropLeft><c:CropTop>0</c:CropTop>"
            "<c:CropRight>0.2</c:CropRight><c:CropBottom>1</c:CropBottom>",
            None,
        ),
    ],
)
def test_reads_crops_written_by_other_apps(xmp: str, expected: tuple[float, ...] | None) -> None:
    crop = parse_crop(f'<d xmlns:c="{imaging.CRS_NS}">{xmp}</d>')
    assert crop == (pytest.approx(expected) if expected else None)


def test_crop_replaces_crafted_xmp_quickly(tmp_path: Path) -> None:
    path = tmp_path / "a.jpg"
    xmp = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF>'
        f'<rdf:Description xmlns:crs="{imaging.CRS_NS}"'
        + " " * 30_000
        + 'crs:HasCrop="True"><crs:CropLeft>'
        + " " * 30_000
        + "</rdf:Description></rdf:RDF></x:xmpmeta>"
    )
    Image.new("RGB", (20, 10)).save(path, "JPEG", xmp=xmp.encode())
    imaging.set_crop(path, (0.0, 0.0, 0.5, 0.5))
    assert imaging.get_crop(path) == pytest.approx((0.0, 0.0, 0.5, 0.5))


# ---------------------------------------------------------------- the editor


def test_info_reports_the_picture_as_shown(tmp_path: Path) -> None:
    path = write_image(tmp_path / "a.jpg", (80, 40), orientation=6, crop=(0.0, 0.0, 0.5, 0.5))
    info = imaging.info(path)
    assert (info["width"], info["height"], info["orientation"], info["editable"]) == (
        40,
        80,
        6,
        True,
    )
    assert info["crop"] == pytest.approx([0.5, 0.0, 1.0, 0.5])
    assert imaging.info(write_image(tmp_path / "a.png"))["editable"] is False


def test_edit_turns_then_crops_as_shown(tmp_path: Path) -> None:
    path = write_image(tmp_path / "a.jpg")
    assert imaging.edit(path, 90, (0.0, 0.0, 0.5, 0.5))["orientation"] == 6
    assert colours(imaging.render(path, 20, 20, "cover")) == ["blue"] * 4
    info = imaging.edit(path, 0, None, orientation=3)
    assert (info["orientation"], info["crop"]) == (3, None)


def test_a_failed_edit_leaves_the_file_as_it_was(tmp_path: Path) -> None:
    path = tmp_path / "a.jpg"
    Image.new("RGB", (20, 10)).save(path, "JPEG", xmp=b"<x:xmpmeta>no description</x:xmpmeta>")
    before = path.read_bytes()
    with pytest.raises(ImageError, match="no rdf:Description"):
        imaging.edit(path, 90, (0.0, 0.0, 0.5, 0.5))
    assert path.read_bytes() == before


@pytest.mark.parametrize("xmp", [True, False])  # with XMP, Pillow writes it after the MPF segment
def test_mpo_pictures_are_edited_and_keep_their_further_images(tmp_path: Path, xmp: bool) -> None:
    """iPhone photos are often MPO: a JPEG with a gain map or depth map appended."""
    path = tmp_path / "a.jpeg"
    packet = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF>'
        f'<rdf:Description xmlns:crs="{imaging.CRS_NS}"/></rdf:RDF></x:xmpmeta>'
    )
    extra = {"xmp": packet.encode()} if xmp else {}
    first = write_image(tmp_path / "first.jpg", (80, 40))
    with Image.open(first) as im:
        im.save(
            path, "MPO", save_all=True, append_images=[Image.new("RGB", (30, 30), "blue")], **extra
        )
    assert imaging.info(path)["editable"] is True
    imaging.edit(path, 90, (0.0, 0.0, 0.5, 0.5))
    assert colours(imaging.render(path, 20, 20, "cover")) == ["blue"] * 4  # turned, then cropped
    with Image.open(path) as im:
        assert (im.format, im.n_frames) == ("MPO", 2)
        im.seek(1)
        assert (im.size, colour_at(im.convert("RGB"), 0.5, 0.5)) == ((30, 30), "blue")


# ---------------------------------------------------------------- refusals


def _png(tmp_path: Path) -> Path:
    return write_image(tmp_path / "a.png")


def _damaged_exif(tmp_path: Path) -> Path:
    path = tmp_path / "a.jpg"
    Image.new("RGB", (8, 8)).save(path, "JPEG", exif=b"Exif\x00\x00II*\x00\xff\xff\x00\x00")
    return path


def _bytes(data: bytes) -> Callable[[Path], Path]:
    def make(tmp_path: Path) -> Path:
        path = tmp_path / "a.jpg"
        path.write_bytes(data)
        return path

    return make


def _truncated(tmp_path: Path) -> Path:
    path = write_image(tmp_path / "a.png")
    path.write_bytes(path.read_bytes()[:-40])  # the header reads, the data does not
    return path


def _jpeg(tmp_path: Path) -> Path:
    return write_image(tmp_path / "a.jpg")


# The editor's own refusals are errors.ImageError (with a message); the picture pipeline's come
# from _kit.imaging as a key-only ImageError. Both carry a translation key the runtime maps.
@pytest.mark.parametrize(
    ("make", "call", "key"),
    [
        (_jpeg, lambda p: imaging.rotate(p, 45), "rotate_by_90"),
        (_jpeg, lambda p: imaging.set_orientation(p, 9), "orientation_range"),
        (_jpeg, lambda p: imaging.set_crop(p, (0.5, 0, 0.4, 1)), "crop_range"),
        (_jpeg, lambda p: imaging.crop_shown(p, (0.5, 0.0, 0.2, 1.0)), "crop_range"),
        (_jpeg, lambda p: imaging.render(p, 10, 10, "stretch"), "picture_invalid_fit"),
        (_png, lambda p: imaging.set_orientation(p, 6), "jpeg_only"),
        (_png, lambda p: imaging.edit(p, 90, None), "jpeg_only"),
        (_damaged_exif, lambda p: imaging.set_orientation(p, 6), "damaged_exif"),
        (_bytes(b"\xff\xd8\x00\x00"), lambda p: imaging.set_orientation(p, 6), "damaged_jpeg"),
        (_bytes(b"\xff\xd8\xff"), lambda p: imaging.set_orientation(p, 6), "damaged_jpeg"),
        (_bytes(b"not a picture"), lambda p: imaging.render(p, 10, 10), "picture_unreadable"),
        (_truncated, lambda p: imaging.render(p, 10, 10), "picture_unreadable"),
    ],
)
def test_refusals(
    tmp_path: Path, make: Callable[[Path], Path], call: Callable[[Path], object], key: str
) -> None:
    with pytest.raises((ImageError, PictureError)) as err:
        call(make(tmp_path))
    assert err.value.key == key
    # users see names, not where files live
    assert str(tmp_path) not in " ".join(err.value.placeholders.values())


# ---------------------------------------------------------------- preparing


@pytest.mark.parametrize(
    ("fit", "size", "expected"),
    [
        ("cover", (30, 30), (30, 30)),
        ("contain", (30, 30), (30, 15)),
        ("contain", (10, 50), (10, 5)),
    ],
)
def test_render_size(
    tmp_path: Path, fit: imaging.Fit, size: tuple[int, int], expected: tuple[int, int]
) -> None:
    data = imaging.render(write_image(tmp_path / "a.jpg", (80, 40)), *size, fit)
    with Image.open(io.BytesIO(data)) as im:
        assert (im.size, im.format) == (expected, "JPEG")
        assert "progressive" not in im.info  # baseline: small displays decode only that


@pytest.mark.parametrize("orientation", ORIENTATIONS)
def test_render_applies_orientation(tmp_path: Path, orientation: int) -> None:
    path = write_image(tmp_path / "a.jpg", orientation=orientation)
    assert colours(imaging.render(path, 40, 40, "contain")) == colours(shown(path).resize((40, 40)))


def test_render_applies_crop_unless_told_not_to(tmp_path: Path) -> None:
    path = write_image(tmp_path / "a.jpg", crop=(0.5, 0.5, 1.0, 1.0))
    assert colours(imaging.render(path, 20, 20)) == ["white"] * 4
    assert colours(imaging.render(path, 20, 20, use_crop=False)) == [
        "red",
        "green",
        "blue",
        "white",
    ]


def test_render_refuses_huge_pictures_before_decoding(tmp_path: Path) -> None:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    # A tiny file that claims 8000 x 8000 pixels; its data is never decoded
    header = struct.pack(">IIBBBBB", 8000, 8000, 8, 6, 0, 0, 0)
    path = tmp_path / "bomb.png"
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b""))
        + chunk(b"IEND", b"")
    )
    with pytest.raises(PictureError) as err:
        imaging.render(path, 320, 320)
    assert err.value.key == "picture_too_large"


def test_render_png_with_transparency(tmp_path: Path) -> None:
    path = tmp_path / "a.png"
    Image.new("RGBA", (20, 20), (255, 0, 0, 255)).save(path)
    assert colours(imaging.render(path, 10, 10)) == ["red"] * 4


# ---------------------------------------------------------------- looks for displays


def used_colours(data: bytes) -> set[tuple[int, int, int]]:
    with Image.open(io.BytesIO(data)) as im:
        return {c for _, c in im.convert("RGB").getcolors(1 << 16)}


BW = {(0, 0, 0), (255, 255, 255)}
SPECTRA6 = BW | {(255, 0, 0), (255, 255, 0), (0, 0, 255), (0, 255, 0)}
RGB3 = {(255, 0, 0), (0, 255, 0), (0, 0, 255)}


@pytest.mark.parametrize(
    ("query", "fmt", "allowed"),
    [
        ({}, "JPEG", None),  # the plain picture, as before
        ({"colors": "bw"}, "PNG", BW),
        ({"colors": "spectra6", "dither": "none"}, "PNG", SPECTRA6),
        ({"colors": "ff0000,#00FF00, 0000ff", "format": "bmp"}, "BMP", RGB3),  # calibrated
        ({"format": "png", "saturation": "0"}, "PNG", None),
    ],
)
def test_looks_for_displays(
    tmp_path: Path, query: dict[str, str], fmt: str, allowed: set[tuple[int, int, int]] | None
) -> None:
    look = imaging.parse_look(query)
    data = imaging.render(write_image(tmp_path / "a.jpg", (80, 40)), 40, 20, "cover", look=look)
    with Image.open(io.BytesIO(data)) as im:
        assert (im.format, im.size) == (fmt, (40, 20))
        assert look.mime == Image.MIME[fmt]
    colours = used_colours(data)
    if allowed is not None:
        assert colours <= allowed
    if query.get("saturation") == "0":
        assert all(r == g == b for r, g, b in colours)  # no colour left


@pytest.mark.parametrize(
    "query",
    [
        {"colors": "rainbow"},
        {"colors": "ff0000"},  # one colour is no palette
        {"colors": ",".join(["000000"] * 257)},
        {"dither": "ordered"},
        {"format": "gif"},
        {"contrast": "4"},
        {"brightness": "nan"},
        {"saturation": "-1"},
    ],
)
def test_bad_looks_are_refused(query: dict[str, str]) -> None:
    with pytest.raises(ValueError, match=r"."):
        imaging.parse_look(query)


def test_the_plain_look_keeps_cache_keys() -> None:
    assert imaging.parse_look({}).key == ""
    assert imaging.parse_look({"colors": "bw"}).key != imaging.parse_look({"colors": "gray4"}).key
