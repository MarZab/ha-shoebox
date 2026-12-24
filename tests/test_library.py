from __future__ import annotations

import errno
import os
from pathlib import Path
import re

import pytest

from custom_components.shoebox.errors import MediaError
from custom_components.shoebox.library import Library

from .images import write_image


@pytest.fixture
def library(tmp_path: Path) -> Library:
    for name in ("local", "nas"):
        (tmp_path / name).mkdir()
    (tmp_path / "other").mkdir()
    write_image(tmp_path / "local/Family/a.jpg")
    write_image(tmp_path / "nas/Family/b.jpg")
    (tmp_path / "other/secret.txt").write_text("x")
    return Library({"local": tmp_path / "local", "nas": tmp_path / "nas"})


def test_paths_start_with_the_folder(library: Library, tmp_path: Path) -> None:
    real = library.resolve("local/Family/a.jpg")
    assert real == Path(os.path.realpath(tmp_path / "local/Family/a.jpg"))
    assert library.relative(real) == "local/Family/a.jpg"
    assert library.resolve_file("nas/Family/b.jpg").name == "b.jpg"


def test_absolute_paths_below_a_folder(library: Library, tmp_path: Path) -> None:
    assert library.locate(str(tmp_path / "nas/Family/b.jpg")) == (
        "nas",
        tmp_path / "nas",
        "Family/b.jpg",
    )


@pytest.mark.parametrize(
    ("path", "key"),
    [
        ("", "top_level"),
        ("/", "outside_media"),
        ("other/secret.txt", "unknown_folder"),
        ("local/../other/secret.txt", "parent_not_allowed"),
        ("a\0b", "invalid_path"),
        (" local/Family/a.jpg", "unknown_folder"),  # a name is never trimmed to one that exists
        ("local/ ", "not_found"),
    ],
)
def test_refusals(library: Library, path: str, key: str) -> None:
    with pytest.raises(MediaError) as err:
        library.delete(path)
    assert err.value.key == key


def test_errors_name_prefixed_paths(library: Library) -> None:
    with pytest.raises(MediaError, match=re.escape('"local/Family/missing.jpg" does not exist')):
        library.delete("local/Family/missing.jpg")


def test_walk_covers_every_folder(library: Library) -> None:
    assert [e.path for e in library.walk() if e.type == "image"] == [
        "local/Family/a.jpg",
        "nas/Family/b.jpg",
    ]


def test_top_level_lists_the_folders(library: Library) -> None:
    rel, entries = library.list_folder("")
    assert (rel, [(e.path, e.type) for e in entries]) == (
        "",
        [("local", "folder"), ("nas", "folder")],
    )
    rel, entries = library.list_folder("nas/Family")
    assert (rel, [e.path for e in entries]) == ("nas/Family", ["nas/Family/b.jpg"])
    assert library.list_folder("nas")[0] == "nas"


def test_file_operations_keep_prefixes(library: Library) -> None:
    assert library.create_folder("nas/Album") == "nas/Album"
    assert library.rename("nas/Family/b.jpg", "c.jpg") == "nas/Family/c.jpg"
    assert library.move("local/Family/a.jpg", "nas/Album") == "nas/Album/a.jpg"
    assert library.move("nas/Album/a.jpg", "local") == "local/a.jpg"
    assert library.delete("nas/Album") == "nas/Album"


def test_names_with_edge_spaces_are_other_files(library: Library, tmp_path: Path) -> None:
    folder = tmp_path / "local/Odd "
    for name in ("a.jpg", "a.jpg ", " a.jpg"):
        write_image(folder / "x.jpg").rename(folder / name)
    write_image(tmp_path / "local/Odd/a.jpg")  # the folder without the space
    assert library.list_folder("local/Odd ")[0] == "local/Odd "
    assert library.delete("local/Odd /a.jpg ") == "local/Odd /a.jpg "
    assert library.rename(f"{folder}/ a.jpg", "b.jpg") == "local/Odd /b.jpg"
    assert library.move("local/Odd /b.jpg", "local/Odd") == "local/Odd/b.jpg"
    assert library.upload_folder("local/Odd ").name == "Odd "
    assert [e.path for e in library.walk() if e.path.startswith("local/Odd")] == [
        "local/Odd",
        "local/Odd ",
        "local/Odd /a.jpg",
        "local/Odd/a.jpg",
        "local/Odd/b.jpg",
    ]


@pytest.fixture
def two_disks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The media folders are on two file systems: a rename from one to the other fails."""
    rename = os.rename
    nas = os.path.realpath(tmp_path / "nas")

    def on_one_disk(src: Path, dst: Path) -> None:
        if str(src).startswith(nas) != str(dst).startswith(nas):
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV), src)
        rename(src, dst)

    monkeypatch.setattr(os, "rename", on_one_disk)


@pytest.mark.usefixtures("two_disks")
@pytest.mark.parametrize(("path", "bad"), [("pipe", "pipe"), ("Trip", "Trip/z/pipe")])
def test_a_failed_move_to_another_disk_leaves_nothing_there(
    library: Library, tmp_path: Path, path: str, bad: str
) -> None:
    write_image(tmp_path / "local/Trip/a.jpg")
    (tmp_path / "local/Trip/z").mkdir()
    os.mkfifo(tmp_path / "local" / bad)  # copying a pipe fails
    with pytest.raises(OSError, match="is a named pipe"):
        library.move(f"local/{path}", "nas")
    assert os.listdir(tmp_path / "nas") == ["Family"]
    assert (tmp_path / "local" / bad).exists()
    assert (tmp_path / "local/Trip/a.jpg").exists()
    (tmp_path / "local" / bad).unlink()
    (tmp_path / "local" / bad).write_text("x")
    assert library.move(f"local/{path}", "nas") == f"nas/{path}"
    assert (tmp_path / "nas" / bad).read_text() == "x"
    assert not (tmp_path / "local" / path).exists()
    assert sorted(os.listdir(tmp_path / "nas")) == ["Family", path]


@pytest.mark.usefixtures("two_disks")
def test_a_complete_copy_stays_when_the_original_cannot_be_removed(
    library: Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_image(tmp_path / "local/Trip/a.jpg")
    write_image(tmp_path / "local/Trip/b.jpg")
    unlink = os.unlink

    def stops_half_way(path: Path, **kwargs: int) -> None:
        if str(path).endswith("local/Trip/a.jpg"):
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        unlink(path, **kwargs)

    monkeypatch.setattr(os, "unlink", stops_half_way)
    with pytest.raises(PermissionError):
        library.move("local/Trip", "nas")
    assert sorted(os.listdir(tmp_path / "nas/Trip")) == ["a.jpg", "b.jpg"]
    assert sorted(os.listdir(tmp_path / "nas")) == ["Family", "Trip"]


@pytest.mark.usefixtures("two_disks")
@pytest.mark.parametrize("path", ["Trip", "Trip/a.jpg"])
def test_a_move_to_another_disk_is_on_it_before_the_original_goes(
    library: Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    write_image(tmp_path / "local/Trip/a.jpg")
    synced, at_first_removal = set(), []
    fsync, unlink = os.fsync, os.unlink

    def refuses_folders(fd: int) -> None:
        place = Path(os.readlink(f"/proc/self/fd/{fd}"))
        synced.add(place.name)
        if place.is_dir():
            raise OSError(errno.EINVAL, os.strerror(errno.EINVAL))
        fsync(fd)

    def removed(place: Path, **kwargs: int) -> None:
        if "local/Trip" in str(place):
            at_first_removal.append(set(synced))
        unlink(place, **kwargs)

    monkeypatch.setattr(os, "fsync", refuses_folders)
    monkeypatch.setattr(os, "unlink", removed)
    library.move(f"local/{path}", "nas")
    assert at_first_removal[0] >= {"a.jpg", "nas"} | ({"Trip"} if path == "Trip" else set())
    assert not (tmp_path / "local" / path).exists()


@pytest.mark.usefixtures("two_disks")
def test_what_arrives_during_a_move_to_another_disk_stays(
    library: Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trip = tmp_path / "local/Trip"
    for name in ("a.jpg", "day/b.jpg", "day/c.jpg", "gone/d.jpg"):
        write_image(trip / name)
    (trip / ".upload-x.tmp").write_text("part")
    rename = os.rename

    def after_the_copy(src: Path, dst: Path) -> None:
        rename(src, dst)  # raises for the first try, between the disks
        (trip / "day/new.txt").write_text("new")
        (trip / "day/c.jpg").write_text("changed")
        if (trip / ".upload-x.tmp").exists():  # the upload under way ends
            rename(trip / ".upload-x.tmp", trip / "up.jpg")

    monkeypatch.setattr(os, "rename", after_the_copy)
    assert library.move("local/Trip", "nas") == "nas/Trip"
    moved = [e.path for e in library.walk() if e.path.startswith("nas/Trip/")]
    assert moved == [
        f"nas/Trip/{p}" for p in ("a.jpg", "day", "day/b.jpg", "day/c.jpg", "gone", "gone/d.jpg")
    ]
    assert not (tmp_path / "nas/Trip/.upload-x.tmp").exists()
    assert sorted(p.name for p in trip.rglob("*")) == ["c.jpg", "day", "new.txt", "up.jpg"]
    assert (trip / "day/c.jpg").read_text() == "changed"


@pytest.mark.parametrize("call", ["create_folder", "delete"])
def test_a_media_folder_itself_cannot_change(library: Library, call: str) -> None:
    with pytest.raises(MediaError, match="media folder itself"):
        getattr(library, call)("nas")


def test_uploads_land_in_a_chosen_folder(library: Library, tmp_path: Path) -> None:
    folder = library.upload_folder("nas/Family")
    tmp = folder / ".upload-x.tmp"
    tmp.write_bytes(b"jpeg")
    assert library.finish_upload(folder, tmp, "b.jpg") == "nas/Family/b-1.jpg"
    with pytest.raises(MediaError):
        library.upload_folder("")


def test_a_missing_folder_is_skipped_when_listing(tmp_path: Path) -> None:
    library = Library({"local": tmp_path / "missing"})
    assert library.walk() == []
    assert library.list_folder("") == ("", [])
