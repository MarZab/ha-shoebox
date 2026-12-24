from __future__ import annotations

import asyncio
import errno
import os
from pathlib import Path
import threading
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest
from pytest_homeassistant.common import MockConfigEntry, MockUser
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.shoebox import imaging
from custom_components.shoebox._kit.access import NotAllowed, access_of
from custom_components.shoebox.const import DOMAIN

from ..conftest import Tree
from ..images import write_image


async def call(hass: HomeAssistant, service: str, **data: Any) -> Any:
    return await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=True
    )


async def refused(hass: HomeAssistant, service: str, **data: Any) -> str | None:
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, service, **data)
    return err.value.translation_key


@pytest.mark.usefixtures("loaded")
async def test_list(hass: HomeAssistant, tree: Tree) -> None:
    tree("Family/a.jpg", "Family/b.txt", "Other/")
    result = await call(hass, "list", pattern="local/Family/*", type="image")
    assert result["count"] == 1
    assert {k: v for k, v in result["items"][0].items() if k != "modified"} == {
        "path": "local/Family/a.jpg",
        "type": "image",
        "size": (tree() / "Family/a.jpg").stat().st_size,
    }
    assert (await call(hass, "list"))["count"] == 4
    assert await refused(hass, "list", pattern="re:(") == "invalid_pattern"
    tree("a" * 60 + ".jpg")
    assert await refused(hass, "list", pattern="re:(a+)+$") == "slow_pattern"


@pytest.mark.usefixtures("loaded")
async def test_folder_actions(hass: HomeAssistant, tree: Tree) -> None:
    root = tree("a.jpg", "b.jpg")
    assert await call(hass, "create_folder", path="local/Family/2025") == {
        "path": "local/Family/2025"
    }
    assert await call(hass, "move", path="local/a.jpg", to="local/Family") == {
        "path": "local/Family/a.jpg"
    }
    assert await call(hass, "rename", path="local/Family/a.jpg", name="c.jpg") == {
        "path": "local/Family/c.jpg"
    }
    assert await call(hass, "delete", path="local/Family") == {"deleted": "local/Family"}
    assert sorted(p.name for p in root.iterdir()) == ["b.jpg"]


@pytest.mark.usefixtures("loaded")
@pytest.mark.parametrize(
    ("service", "data", "key"),
    [
        ("create_folder", {"path": "local/../x"}, "parent_not_allowed"),
        ("create_folder", {"path": ""}, "top_level"),
        ("delete", {"path": "local"}, "media_folder_itself"),
        ("delete", {"path": "nas/a.jpg"}, "unknown_folder"),
        ("move", {"path": "local/a.jpg", "to": ""}, "top_level"),
        ("move", {"path": "local/a.jpg", "to": "local/missing"}, "not_a_folder"),
        ("rename", {"path": "local/a.jpg", "name": "b.jpg"}, "already_exists"),
        ("rename", {"path": "local/a.jpg", "name": ".a.jpg"}, "hidden_name"),
        ("delete", {"path": "local/a.jpg "}, "not_found"),
        ("delete", {"path": "local/missing.jpg"}, "not_found"),
        ("rotate", {"path": "local/folder", "by": 90}, "not_a_file"),
        ("rotate", {"path": "local/a.png", "by": 90}, "jpeg_only"),
        ("crop", {"path": "local/a.jpg", "left": 0.1}, "crop_sides"),
        (
            "crop",
            {"path": "local/a.jpg", "left": 0.5, "top": 0, "right": 0.2, "bottom": 1},
            "crop_range",
        ),
    ],
)
async def test_refusals_carry_translation_keys(
    hass: HomeAssistant, tree: Tree, service: str, data: dict[str, Any], key: str
) -> None:
    tree("a.jpg", "b.jpg", "a.png", "folder/")
    assert await refused(hass, service, **data) == key


@pytest.mark.usefixtures("loaded")
async def test_rotate(hass: HomeAssistant, media_root: Path) -> None:
    path = write_image(media_root / "a.jpg")
    assert await call(hass, "rotate", path="local/a.jpg", by=90) == {
        "path": "local/a.jpg",
        "orientation": 6,
    }
    assert await call(hass, "rotate", path="local/a.jpg", orientation=3) == {
        "path": "local/a.jpg",
        "orientation": 3,
    }
    assert imaging.get_orientation(path) == 3


@pytest.mark.usefixtures("loaded")
async def test_crop(hass: HomeAssistant, media_root: Path) -> None:
    path = write_image(media_root / "a.jpg")
    box = {"left": 0.1, "top": 0.2, "right": 0.6, "bottom": 0.9}
    result = await call(hass, "crop", path="local/a.jpg", **box)
    assert result["path"] == "local/a.jpg"
    assert result["crop"] == pytest.approx([0.1, 0.2, 0.6, 0.9])
    assert await call(hass, "crop", path="local/a.jpg", clear=True) == {
        "path": "local/a.jpg",
        "crop": None,
    }
    assert imaging.get_crop(path) is None


class SlowDisk:
    """The first file written waits until `go_on`."""

    def __init__(self) -> None:
        self._writing, self.go_on = threading.Event(), threading.Event()
        self._fsync = os.fsync

    def fsync(self, fd: int) -> None:
        if not self._writing.is_set():
            self._writing.set()
            self.go_on.wait(10)
        self._fsync(fd)

    async def writing(self, hass: HomeAssistant) -> None:
        assert await hass.async_add_executor_job(self._writing.wait, 10)


@pytest.fixture
def slow_disk(monkeypatch: pytest.MonkeyPatch) -> SlowDisk:
    disk = SlowDisk()
    monkeypatch.setattr(os, "fsync", disk.fsync)
    return disk


@pytest.mark.parametrize(
    ("service", "data", "cancelled", "left"),
    [
        ("rotate", {"path": "local/a/b.jpg", "by": 90}, False, {"a/b.jpg": 3}),
        # the request goes away, but its write goes on
        ("rotate", {"path": "local/a/b.jpg", "by": 90}, True, {"a/b.jpg": 3}),
        ("rename", {"path": "local/a/b.jpg", "name": "c.jpg"}, False, {"a/c.jpg": 6}),
        ("move", {"path": "local/a", "to": "local/dest"}, False, {"dest/a/b.jpg": 6}),
        ("delete", {"path": "local/a/b.jpg"}, False, {}),
    ],
)
@pytest.mark.usefixtures("loaded")
async def test_a_change_waits_for_the_edit_before_it(
    hass: HomeAssistant,
    tree: Tree,
    slow_disk: SlowDisk,
    service: str,
    data: dict[str, Any],
    cancelled: bool,
    left: dict[str, int],
) -> None:
    root = tree("a/b.jpg", "other.jpg", "dest/")
    first = asyncio.ensure_future(call(hass, "rotate", path="local/a/b.jpg", by=90))
    await slow_disk.writing(hass)
    if cancelled:
        first.cancel()
    second = asyncio.ensure_future(call(hass, service, **data))
    try:
        await call(hass, "rotate", path="local/other.jpg", by=90)  # another file does not wait
        done, _ = await asyncio.wait({second}, timeout=0.1)
        assert not done
    finally:
        slow_disk.go_on.set()
        await asyncio.gather(first, second, return_exceptions=True)
    assert second.exception() is None
    (root / "other.jpg").unlink()
    files = [p for p in root.rglob("*") if p.is_file()]
    assert {str(p.relative_to(root)): imaging.get_orientation(p) for p in files} == left


@pytest.mark.parametrize(
    ("command", "data"),
    [
        ("delete", {"path": "local/Kids/a.jpg"}),
        ("rename", {"path": "local/Kids/a.jpg", "name": "b.jpg"}),
        ("rotate", {"path": "local/Kids/a.jpg", "by": 90}),
        ("move", {"path": "local/Mine/m.jpg", "to": "local/Kids"}),
        ("shoebox/edit", {"path": "local/Kids/a.jpg", "rotate": 90, "crop": None}),
        ("shoebox/video-rotate", {"path": "local/Kids/v.mov", "turns": 1}),
    ],
)
@pytest.mark.parametrize("asker", ["person.kid", "automations"])
@pytest.mark.usefixtures("loaded")
async def test_a_change_that_waited_checks_the_grants_again(
    hass: HomeAssistant,
    hass_read_only_user: MockUser,
    hass_read_only_access_token: str,
    hass_admin_user: MockUser,
    hass_ws_client: WebSocketGenerator,
    tree: Tree,
    slow_disk: SlowDisk,
    asker: str,
    command: str,
    data: dict[str, Any],
) -> None:
    """While it waits, another folder takes the place of the one they may change."""
    if asker == "automations" and command.startswith("shoebox/"):
        pytest.skip("only users have a connection")
    root = tree("Kids/a.jpg", "Private/a.jpg", "Private/v.mov", "Mine/m.jpg")
    hass.states.async_set("person.kid", "home", {"user_id": hass_read_only_user.id})
    access = access_of(hass, DOMAIN)
    await access.async_set("folder:*", [("admins", "edit")])
    for folder in ("Kids", "Mine"):
        await access.async_set(f"folder:local/{folder}", [(asker, "edit")])
    client = await hass_ws_client(hass, hass_read_only_access_token)
    admin = Context(user_id=hass_admin_user.id)

    async def ask() -> str | None:
        if command.startswith("shoebox/"):
            await client.send_json_auto_id({"type": command, **data})
            answer = await client.receive_json()
            return answer.get("error", {}).get("translation_key")
        user = hass_read_only_user.id if asker == "person.kid" else None
        try:
            await hass.services.async_call(
                DOMAIN, command, data, blocking=True, context=Context(user_id=user)
            )
        except HomeAssistantError as err:
            return err.translation_key
        return None

    def rename(path: str, name: str) -> Any:
        renamed = {"path": path, "name": name}
        return hass.services.async_call(DOMAIN, "rename", renamed, blocking=True, context=admin)

    write = {"path": "local/Kids/a.jpg", "by": 180}
    queue = [
        asyncio.ensure_future(
            hass.services.async_call(DOMAIN, "rotate", write, blocking=True, context=admin)
        )
    ]
    await slow_disk.writing(hass)
    for change in (rename("local/Kids", "Old"), rename("local/Private", "Kids"), ask()):
        queue.append(asyncio.ensure_future(change))
        await asyncio.wait({queue[-1]}, timeout=0.1)  # it is waiting now
    slow_disk.go_on.set()
    assert (await asyncio.gather(*queue))[-1] == "not_allowed"
    assert sorted(str(p.relative_to(root)) for p in root.rglob("*.*")) == [
        "Kids/a.jpg",
        "Kids/v.mov",
        "Mine/m.jpg",
        "Old/a.jpg",
    ]
    assert imaging.get_orientation(root / "Kids/a.jpg") == 1


async def test_unloading_waits_for_the_edit_under_way(
    hass: HomeAssistant, loaded: MockConfigEntry, tree: Tree, slow_disk: SlowDisk
) -> None:
    root = tree("a.jpg", "b.jpg")
    edit = asyncio.ensure_future(call(hass, "rotate", path="local/a.jpg", by=90))
    await slow_disk.writing(hass)
    unload = asyncio.ensure_future(hass.config_entries.async_unload(loaded.entry_id))
    try:
        done, _ = await asyncio.wait({unload}, timeout=0.1)
        assert not done
        assert await refused(hass, "rotate", path="local/b.jpg", by=90) == "not_loaded"
    finally:
        slow_disk.go_on.set()
        await asyncio.gather(edit, unload)
    assert imaging.get_orientation(root / "a.jpg") == 6


@pytest.mark.usefixtures("loaded")
async def test_paths_are_resolved_off_the_event_loop(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    tree: Tree,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tree("a.jpg", "dest/")
    realpath, threads = os.path.realpath, set()

    def recorded(path: Any, **kwargs: Any) -> Any:
        if str(path).startswith(str(root)):
            threads.add(threading.get_ident())
        return realpath(path, **kwargs)

    monkeypatch.setattr(os.path, "realpath", recorded)
    await call(hass, "rotate", path="local/a.jpg", by=90)
    await call(hass, "crop", path="local/a.jpg", clear=True)
    client = await hass_ws_client()
    for message in ({"type": "shoebox/info"}, {"type": "shoebox/edit", "crop": None}):
        await client.send_json_auto_id({**message, "path": "local/a.jpg"})
        assert (await client.receive_json())["success"]
    with pytest.raises(HomeAssistantError):  # the error names a path too
        await call(hass, "create_folder", path="local/a.jpg/x")
    await call(hass, "move", path="local/a.jpg", to="local/dest")
    assert threads
    assert threading.get_ident() not in threads


@pytest.mark.usefixtures("loaded")
async def test_grants(hass: HomeAssistant, hass_read_only_user: MockUser, tree: Tree) -> None:
    """A non-admin who changes local/Kids and sees local/Family: a move checks both ends, and a
    top-level folder itself (renamed with its grants) is the media folder's."""
    root = tree("a.jpg", "Kids/k.jpg", "Family/f.jpg", "Secret/s.jpg")
    hass.states.async_set("person.kid", "home", {"user_id": hass_read_only_user.id})
    access = access_of(hass, DOMAIN)
    await access.async_set("folder:local/Kids", [("person.kid", "edit")])
    await access.async_set("folder:local/Family", [("person.kid", "read")])
    context = Context(user_id=hass_read_only_user.id)

    async def as_kid(service: str, **data: Any) -> Any:
        try:
            return await hass.services.async_call(
                DOMAIN, service, data, blocking=True, return_response=True, context=context
            )
        except NotAllowed as err:
            return err.translation_key

    assert [i["path"] for i in (await as_kid("list", type="image"))["items"]] == [
        "local/Family/f.jpg",
        "local/Kids/k.jpg",
    ]
    table: list[tuple[str, dict[str, Any], Any]] = [
        ("create_folder", {"path": "local/Kids/2025"}, {"path": "local/Kids/2025"}),
        ("create_folder", {"path": "local/Family/2025"}, "not_allowed"),
        ("create_folder", {"path": "local/New"}, "not_allowed"),
        ("move", {"path": "local/Kids/k.jpg", "to": "local/Family"}, "not_allowed"),
        ("move", {"path": "local/Family/f.jpg", "to": "local/Kids"}, "not_allowed"),
        (
            "move",
            {"path": "local/Kids/k.jpg", "to": "local/Kids/2025"},
            {"path": "local/Kids/2025/k.jpg"},
        ),
        ("rename", {"path": "local/Kids", "name": "Mine"}, "not_allowed"),
        ("delete", {"path": "local/Secret/s.jpg"}, "not_allowed"),
        ("rotate", {"path": "local/Family/f.jpg", "by": 90}, "not_allowed"),
        (
            "crop",
            {"path": "local/Kids/2025/k.jpg", "clear": True},
            {"path": "local/Kids/2025/k.jpg", "crop": None},
        ),
    ]
    for service, data, result in table:
        assert await as_kid(service, **data) == result, (service, data)
    assert (root / "Secret/s.jpg").exists()
    # an admin's rename of a top-level folder keeps who may do what with it
    await call(hass, "rename", path="local/Kids", name="Mine")
    assert access.grants_of("folder:local/Kids") == []
    assert [(g.who, g.level) for g in access.grants_of("folder:local/Mine")] == [
        ("person.kid", "edit")
    ]
    await call(hass, "delete", path="local/Mine")
    assert access.grants_of("folder:local/Mine") == []


@pytest.mark.usefixtures("loaded")
async def test_grants_below_a_folder_follow_it(hass: HomeAssistant, tree: Tree) -> None:
    """A grant at any depth: renaming or moving a folder above it takes it along, deleting the
    folder removes it."""
    tree("Family/2025/Trips/t.jpg", "Archive/")
    access = access_of(hass, DOMAIN)
    await access.async_set("folder:local/Family/2025/Trips", [("person.kid", "read")])
    await access.async_set("folder:local/Family/2025", [("person.mum", "edit")])

    def where() -> list[tuple[str, str]]:
        return sorted((g.resource, g.who) for g in access.grants if g.who.startswith("person."))

    await call(hass, "rename", path="local/Family/2025", name="Year")
    assert where() == [
        ("folder:local/Family/Year", "person.mum"),
        ("folder:local/Family/Year/Trips", "person.kid"),
    ]
    await call(hass, "move", path="local/Family", to="local/Archive")
    assert where() == [
        ("folder:local/Archive/Family/Year", "person.mum"),
        ("folder:local/Archive/Family/Year/Trips", "person.kid"),
    ]
    await call(hass, "delete", path="local/Archive/Family/Year/Trips")
    assert where() == [("folder:local/Archive/Family/Year", "person.mum")]


async def test_not_set_up(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await refused(hass, "delete", path="local/a.jpg") == "not_loaded"


@pytest.mark.usefixtures("loaded")
async def test_file_system_errors(hass: HomeAssistant, tree: Tree) -> None:
    tree("a.jpg")
    with pytest.raises(HomeAssistantError) as err:  # a folder inside a file: also as root
        await call(hass, "create_folder", path="local/a.jpg/x")
    assert err.value.translation_key == "file_error"
    # named as in the media folders, not by where they are on the host
    assert err.value.translation_placeholders == {
        "error": "Not a directory",
        "path": "local/a.jpg/x",
    }


async def test_a_failed_copy_names_no_host_path(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    tree: Tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Moving a folder to another disk fails with shutil's error, which lists paths."""
    root = tree("Trip/a.jpg", "dest/")
    os.mkfifo(root / "Trip/pipe")
    assert await hass.config_entries.async_setup(entry.entry_id)

    def another_disk(src: Any, dst: Any) -> None:
        raise OSError(errno.EXDEV, os.strerror(errno.EXDEV), src)

    monkeypatch.setattr(os, "rename", another_disk)
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "move", path="local/Trip", to="local/dest")
    assert err.value.translation_placeholders == {
        "error": "`local/Trip/pipe` is a named pipe",
        "path": "local/Trip/pipe",
    }
