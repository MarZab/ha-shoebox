from __future__ import annotations

from pathlib import Path
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest
from pytest_homeassistant.common import MockConfigEntry, MockUser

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
