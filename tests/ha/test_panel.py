from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

from aiohttp import FormData
from aiohttp.test_utils import TestClient
from homeassistant.components.frontend import DATA_PANELS, EVENT_PANELS_UPDATED
from homeassistant.components.http import ban
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.common import MockConfigEntry, MockUser, async_capture_events
from pytest_homeassistant.typing import ClientSessionGenerator, WebSocketGenerator

from custom_components.shoebox import websocket
from custom_components.shoebox._kit.access import Grant, access_of
from custom_components.shoebox.const import (
    CONF_CACHE_SIZE,
    CONF_CLEAR_CACHE,
    CONF_SHOW_IN_SIDEBAR,
    DOMAIN,
    DOWNLOAD_URL,
    RENDER_URL,
    UPLOAD_URL,
)
from custom_components.shoebox.grants import CHANGE, grants_of, who_of_user

from ..conftest import Tree
from ..images import colour_at, write_image

type Ws = Callable[..., Awaitable[Any]]


@pytest.fixture
async def ws(hass_ws_client: WebSocketGenerator, loaded: MockConfigEntry) -> Ws:
    client = await hass_ws_client()

    async def send(type_: str, **data: Any) -> Any:
        await client.send_json_auto_id({"type": f"shoebox/{type_}", **data})
        return await client.receive_json()

    return send


@pytest.fixture
async def client(hass_client: ClientSessionGenerator, loaded: MockConfigEntry) -> TestClient:
    return await hass_client()


# ---------------------------------------------------------------- the panel


async def test_panel_follows_show_in_sidebar(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    panel = hass.data[DATA_PANELS]["shoebox"]
    assert (panel.sidebar_title, panel.require_admin) == ("Shoebox", True)  # until shared
    for show in (False, True):
        flow = await hass.config_entries.options.async_init(loaded.entry_id)
        await hass.config_entries.options.async_configure(
            flow["flow_id"],
            {CONF_CACHE_SIZE: 512, CONF_CLEAR_CACHE: False, CONF_SHOW_IN_SIDEBAR: show},
        )
        await hass.async_block_till_done()
        assert ("shoebox" in hass.data[DATA_PANELS]) is show
    # a reload (options, rotations) keeps it: an open panel fails while it is gone
    updates = async_capture_events(hass, EVENT_PANELS_UPDATED)
    assert await hass.config_entries.async_reload(loaded.entry_id)
    assert "shoebox" in hass.data[DATA_PANELS]
    assert updates == []
    # disabling takes it away, enabling brings it back, removing takes it away
    for disabled_by, shown in ((ConfigEntryDisabler.USER, False), (None, True)):
        await hass.config_entries.async_set_disabled_by(loaded.entry_id, disabled_by)
        await hass.async_block_till_done()
        assert ("shoebox" in hass.data[DATA_PANELS]) is shown
    assert await hass.config_entries.async_remove(loaded.entry_id)
    assert "shoebox" not in hass.data[DATA_PANELS]


async def test_panel_files_are_served(hass: HomeAssistant, client: TestClient) -> None:
    url = hass.data[DATA_PANELS]["shoebox"].config["_panel_custom"]["module_url"]
    response = await client.get(url)
    assert response.status == 200
    assert "customElements.define" in await response.text()


# ---------------------------------------------------------------- render view


async def test_render(client: TestClient, media_root: Path, loaded: MockConfigEntry) -> None:
    write_image(media_root / "a.jpg", (80, 40), crop=(0.5, 0.5, 1.0, 1.0))
    response = await client.get(
        RENDER_URL, params={"path": "local/a.jpg", "size": "30x30", "fit": "cover"}
    )
    assert response.status == 200
    assert response.headers["Content-Type"] == "image/jpeg"
    assert response.headers["ETag"]
    data = await response.read()
    assert colour_at(data, 0.5, 0.5) == "white"
    whole = await client.get(
        RENDER_URL, params={"path": "local/a.jpg", "size": "30x30", "crop": "0"}
    )
    assert colour_at(await whole.read(), 0.2, 0.2) == "red"
    # the display preview: the device URL's options, prepared without filling the cache
    stored = loaded.runtime_data.cache.usage()
    epaper = await client.get(
        RENDER_URL, params={"path": "local/a.jpg", "size": "30x30", "colors": "bw", "cache": "0"}
    )
    assert (epaper.status, epaper.headers["Content-Type"]) == (200, "image/png")
    assert loaded.runtime_data.cache.usage() == stored


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({"path": "a.jpg", "size": "0x10"}, 400),
        ({"path": "a.jpg", "size": "5000x10"}, 400),
        ({"path": "a.jpg", "size": "10"}, 400),
        ({"path": "a.jpg", "size": "10x10", "fit": "stretch"}, 400),
        ({"path": "local/a.jpg", "size": "10x10", "colors": "rainbow"}, 400),
        ({"path": "../etc/passwd", "size": "10x10"}, 400),  # Home Assistant's security filter
        ({"path": "/etc/passwd", "size": "10x10"}, 404),
        ({"path": "missing.jpg", "size": "10x10"}, 404),
    ],
)
async def test_render_refuses(
    client: TestClient, tree: Tree, params: dict[str, str], status: int
) -> None:
    tree("a.jpg")
    assert (await client.get(RENDER_URL, params=params)).status == status


# ---------------------------------------------------------------- upload view


def form(name: str = "a.jpg", content_type: str = "image/jpeg", data: bytes = b"jpeg") -> FormData:
    body = FormData()
    body.add_field("file", data, filename=name, content_type=content_type)
    return body


async def test_upload_never_overwrites(client: TestClient, tree: Tree) -> None:
    root = tree("x/a.jpg")
    response = await client.post(UPLOAD_URL, params={"folder": "local/x"}, data=form())
    assert (response.status, await response.json()) == (200, {"path": "local/x/a-1.jpg"})
    assert (root / "x/a-1.jpg").read_bytes() == b"jpeg"
    assert [p.name for p in (root / "x").iterdir() if p.name.startswith(".")] == []


def without_file() -> FormData:
    body = FormData()
    body.add_field("other", b"x", filename="x.jpg", content_type="image/jpeg")  # multipart
    return body


@pytest.mark.parametrize(
    ("folder", "body", "message"),
    [
        ("local", form(content_type="text/html"), "only pictures, videos and audio"),
        ("local", form(name=".."), "not a valid file name"),
        ("local", without_file(), "file"),
        ("local", FormData({"file": "x"}), "multipart"),
        ("", form(), "Choose a media folder first"),
        ("missing", form(), "not a media folder"),
    ],
)
async def test_upload_refuses(
    client: TestClient, media_root: Path, folder: str, body: FormData, message: str
) -> None:
    response = await client.post(UPLOAD_URL, params={"folder": folder}, data=body)
    assert response.status == 400
    assert message in (await response.json())["message"]
    assert list(media_root.iterdir()) == []


# ---------------------------------------------------------------- WebSocket commands


async def test_browse_and_signed_thumbnails(
    ws: Ws, tree: Tree, hass_client_no_auth: ClientSessionGenerator
) -> None:
    tree("x/b.jpg", "x/a.txt", "x/sub/")
    top = (await ws("browse"))["result"]
    # shown by the directory's name, as Home Assistant's media browser does; the path keeps the ID
    assert [(i["name"], i["path"]) for i in top["items"]] == [("media", "local")]
    assert top["titles"] == {"local": "media"}
    msg = await ws("browse", path="local/x")
    assert msg["success"]
    assert msg["result"]["path"] == "local/x"
    items = msg["result"]["items"]
    assert [(i["name"], i["type"]) for i in items] == [
        ("sub", "folder"),
        ("a.txt", "file"),
        ("b.jpg", "image"),
    ]
    assert "thumb" not in items[1]
    anonymous = await hass_client_no_auth()
    assert (await anonymous.get(items[2]["thumb"])).status == 200
    assert (await anonymous.get(items[2]["thumb"].split("&authSig")[0])).status == 401


async def test_folders(ws: Ws, tree: Tree) -> None:
    tree("a/b/", "c/")
    assert (await ws("folders"))["result"] == {
        "folders": ["local", "local/a", "local/a/b", "local/c"]
    }


async def test_info_and_edit(ws: Ws, media_root: Path) -> None:
    write_image(media_root / "a.jpg", (80, 40))
    info = (await ws("info", path="local/a.jpg"))["result"]
    assert (info["width"], info["height"], info["editable"], info["path"]) == (
        80,
        40,
        True,
        "local/a.jpg",
    )
    assert info["view"].startswith(RENDER_URL)
    assert "crop=0" in info["base"]
    edited = (await ws("edit", path="local/a.jpg", rotate=90, crop=[0, 0, 0.5, 1]))["result"]
    assert (edited["width"], edited["height"], edited["orientation"]) == (40, 80, 6)
    assert edited["crop"] == pytest.approx([0, 0, 0.5, 1])


@pytest.mark.parametrize(
    ("path", "query", "found", "more"),
    [
        (
            "local/x",
            "BEACH",
            ["local/x/beach.jpg", "local/x/sub/Beach 2/"],
            False,
        ),
        ("", "beach.jpg", ["local/x/beach.jpg"], False),  # every media folder
        ("local/x/sub", "beach", ["local/x/sub/Beach 2/"], False),
        ("local", "a", None, True),  # more than the limit
    ],
)
async def test_search_below_a_folder(
    ws: Ws,
    tree: Tree,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    query: str,
    found: list[str] | None,
    more: bool,
) -> None:
    monkeypatch.setattr(websocket, "SEARCH_LIMIT", 3)
    tree(
        "x/beach.jpg",
        "x/.beach-hidden.jpg",
        "x/sub/Beach 2/c.jpg",
        "x/a1.txt",
        "x/a2.txt",
        "x/a3.txt",
    )
    msg = await ws("search", path=path, query=query)
    assert msg["success"], msg
    result = msg["result"]
    paths = [i["path"] + ("/" if i["type"] == "folder" else "") for i in result["items"]]
    if found is not None:
        assert paths == found
    else:
        assert len(paths) == 3
    assert result["more"] is more
    assert all("thumb" in i for i in result["items"] if i["type"] == "image")


@pytest.mark.parametrize(
    ("type_", "data"),
    [
        ("browse", {"path": "../x"}),
        ("info", {"path": "missing.jpg"}),
        ("edit", {"path": "local/a.png", "crop": None}),
    ],
)
async def test_refusals_come_back_as_errors(
    ws: Ws, tree: Tree, type_: str, data: dict[str, Any]
) -> None:
    tree("a.png")
    msg = await ws(type_, **data)
    assert not msg["success"]
    assert msg["error"]["code"] == "home_assistant_error"
    assert msg["error"]["message"]
    assert msg["error"]["translation_domain"] == "shoebox"  # the panel could translate it


# ---------------------------------------------------------------- grants


async def test_first_grants_keep_it_admin_only(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hass_admin_user: MockUser,
    hass_read_only_access_token: str,
    hass_read_only_user: MockUser,
    loaded: MockConfigEntry,
    tree: Tree,
) -> None:
    """Before grants, Shoebox was for admins (and automations): a new install's grants give
    that, to every admin, with a person or without."""
    assert [(g.who, g.level) for g in access_of(hass, DOMAIN).grants_of("folder:*")] == [
        ("admins", "edit"),
        ("automations", "edit"),
    ]
    hass.states.async_remove("person.admin")
    assert grants_of(hass).can(who_of_user(hass_admin_user), CHANGE, "folder:local/Kids")
    hass.states.async_set("person.user", "home", {"user_id": hass_read_only_user.id})
    tree("a.jpg")
    ws = await hass_ws_client(access_token=hass_read_only_access_token)
    await ws.send_json_auto_id({"type": "shoebox/browse"})
    top = (await ws.receive_json())["result"]
    assert (top["items"], top["titles"], top["sharing"]) == ([], {}, [])
    await ws.send_json_auto_id({"type": "shoebox/browse", "path": "local"})
    assert (await ws.receive_json())["error"]["translation_key"] == "not_allowed"


async def test_refusals_are_403_not_a_failed_login(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    hass_read_only_access_token: str,
    loaded: MockConfigEntry,
    tree: Tree,
) -> None:
    """A logged-in user without the grant gets 403: Home Assistant counts a 401 as a failed
    login (a notification, and towards an IP ban)."""
    tree("a.jpg")
    with patch.object(ban, "process_wrong_login", wraps=ban.process_wrong_login) as wrong_login:
        client = await hass_client(hass_read_only_access_token)
        requests = [
            client.get(RENDER_URL, params={"path": "local/a.jpg", "size": "10x10"}),
            client.post(UPLOAD_URL, params={"folder": "local"}, data=form()),
            client.get(DOWNLOAD_URL, params={"path": "local/a.jpg"}),
        ]
        for request in requests:
            response = await request
            assert response.status == 403
            assert (await response.json())["message"]
        assert wrong_login.call_count == 0
        bad = await hass_client("not-a-token")  # the check above would see a failed login
        assert (await bad.get(DOWNLOAD_URL, params={"path": "local/a.jpg"})).status == 401
        assert wrong_login.call_count == 1


@pytest.fixture
async def kid(
    hass: HomeAssistant,
    hass_read_only_user: MockUser,
    loaded: MockConfigEntry,
    tree: Tree,
) -> MockUser:
    """A non-admin who changes local/Kids and sees local/Family; local/Secret and the files
    directly in My media are not theirs."""
    tree("a.jpg", "Kids/k.jpg", "Kids/sub/", "Family/f.jpg", "Secret/s.jpg")
    hass.states.async_set("person.kid", "home", {"user_id": hass_read_only_user.id})
    access = access_of(hass, DOMAIN)
    await access.async_set("folder:local/Kids", [("person.kid", "edit")])
    await access.async_set("folder:local/Family", [("person.kid", "read")])
    return hass_read_only_user


@pytest.mark.usefixtures("kid")
async def test_grants_in_the_panel(
    hass_ws_client: WebSocketGenerator, hass_read_only_access_token: str
) -> None:
    client = await hass_ws_client(access_token=hass_read_only_access_token)

    async def ws(type_: str, **data: Any) -> Any:
        await client.send_json_auto_id({"type": f"shoebox/{type_}", **data})
        msg = await client.receive_json()
        return msg["result"] if msg["success"] else msg["error"]["translation_key"]

    top = await ws("browse")
    assert ([i["path"] for i in top["items"]], top["write"]) == (["local"], False)
    local = await ws("browse", path="local")
    # only their folders; the media folder's own files and its folders' names are not theirs
    assert [(i["path"], i["write"]) for i in local["items"]] == [
        ("local/Family", False),
        ("local/Kids", False),  # the folder itself is the media folder's to rename or delete
    ]
    assert (local["write"], local["sharing"]) == (False, [])
    kids = await ws("browse", path="local/Kids")
    assert (kids["write"], kids["sharing"]) == (True, ["folder:local/Kids"])
    assert all(i["write"] for i in kids["items"])
    family = await ws("browse", path="local/Family/")
    assert (family["write"], [i["write"] for i in family["items"]]) == (False, [False])
    assert await ws("browse", path="local/Secret") == "not_allowed"
    assert await ws("info", path="local/Secret/s.jpg") == "not_allowed"
    assert (await ws("info", path="local/Family/f.jpg"))["path"] == "local/Family/f.jpg"
    assert await ws("edit", path="local/Family/f.jpg", crop=None) == "not_allowed"
    assert (await ws("edit", path="local/Kids/k.jpg", crop=None))["path"] == "local/Kids/k.jpg"
    # the video editors need change too: refused on a read-only folder before the file is touched
    assert await ws("video-rotate", path="local/Family/f.jpg", turns=1) == "not_allowed"
    assert await ws("video-trim", path="local/Family/f.jpg", start=0, end=1) == "not_allowed"
    assert (await ws("folders"))["folders"] == ["local/Kids", "local/Kids/sub"]
    found = await ws("search", path="", query="jpg")
    assert [i["path"] for i in found["items"]] == ["local/Family/f.jpg", "local/Kids/k.jpg"]
    assert await ws("search", path="local/Secret", query="s") == "not_allowed"


async def test_search_limit_counts_only_what_the_asker_sees(
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
    kid: MockUser,
    tree: Tree,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree("Albums/1.jpg", "Albums/2.jpg")  # found first, not theirs
    monkeypatch.setattr(websocket, "SEARCH_LIMIT", 1)
    client = await hass_ws_client(access_token=hass_read_only_access_token)
    await client.send_json_auto_id({"type": "shoebox/search", "query": "jpg"})
    found = (await client.receive_json())["result"]
    assert ([i["path"] for i in found["items"]], found["more"]) == (["local/Family/f.jpg"], True)


async def test_a_grant_far_down_opens_only_the_way_to_it(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
    hass_read_only_user: MockUser,
    loaded: MockConfigEntry,
    tree: Tree,
) -> None:
    tree(
        "a.jpg",
        "Family/f.jpg",
        "Family/Other/o.jpg",
        "Family/2025/Trips/t.jpg",
        "Family/2025/y.jpg",
    )
    hass.states.async_set("person.kid", "home", {"user_id": hass_read_only_user.id})
    await access_of(hass, DOMAIN).async_set(
        "folder:local/Family/2025/Trips", [("person.kid", "edit")]
    )
    client = await hass_ws_client(access_token=hass_read_only_access_token)

    async def ws(type_: str, **data: Any) -> Any:
        await client.send_json_auto_id({"type": f"shoebox/{type_}", **data})
        msg = await client.receive_json()
        return msg["result"] if msg["success"] else msg["error"]["translation_key"]

    async def paths(folder: str) -> list[str]:
        return [i["path"] for i in (await ws("browse", path=folder))["items"]]

    # the way down shows only the next folder towards the grant, none of the files beside it
    assert await paths("local") == ["local/Family"]
    assert await paths("local/Family") == ["local/Family/2025"]
    assert await paths("local/Family/2025") == ["local/Family/2025/Trips"]
    trips = await ws("browse", path="local/Family/2025/Trips")
    assert ([i["path"] for i in trips["items"]], trips["write"]) == (
        ["local/Family/2025/Trips/t.jpg"],
        True,
    )
    assert trips["sharing"] == ["folder:local/Family/2025/Trips"]
    assert await ws("browse", path="local/Family/Other") == "not_allowed"
    assert await ws("info", path="local/Family/2025/y.jpg") == "not_allowed"
    found = await ws("search", path="", query="jpg")
    assert [i["path"] for i in found["items"]] == ["local/Family/2025/Trips/t.jpg"]


async def test_the_grant_list(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
    kid: MockUser,
) -> None:
    """One list of who, what and where: admins get every grant, someone who may change a folder
    the grants of that folder and below; saving replaces those, and only those."""
    access = access_of(hass, DOMAIN)
    await access.async_set("folder:local/Kids/sub", [("person.kid", "read")])
    admin, kid_ws = (
        await hass_ws_client(),
        await hass_ws_client(access_token=hass_read_only_access_token),
    )

    async def ws(client: Any, type_: str, **data: Any) -> Any:
        await client.send_json_auto_id({"type": f"shoebox/{type_}", **data})
        msg = await client.receive_json()
        return msg["result"] if msg["success"] else msg["error"]["translation_key"]

    def rows(*triples: tuple[str, str, str]) -> list[dict[str, str]]:
        return [{"who": w, "level": lv, "where": wh} for w, lv, wh in triples]

    everything = (await ws(admin, "grants"))["grants"]
    assert {(g["who"], g["where"]) for g in everything} >= {
        ("admins", "*"),
        ("person.kid", "local/Kids"),
        ("person.kid", "local/Family"),
    }
    assert (await ws(kid_ws, "grants"))["grants"] == rows(
        ("person.kid", "edit", "local/Kids"), ("person.kid", "read", "local/Kids/sub")
    )
    # the kid shares Kids/sub with everyone and drops their own grant there
    mine = rows(("person.kid", "edit", "local/Kids"), ("everyone", "read", "local/Kids/sub/"))
    assert await ws(kid_ws, "grants/set", grants=mine) is None
    assert [(g.who, g.level) for g in access.grants_of("folder:local/Kids/sub")] == [
        ("everyone", "read")
    ]
    assert access.grants_of("folder:local/Family")  # not theirs to change: untouched
    outside = [*mine, *rows(("everyone", "read", "local/Family"))]
    assert await ws(kid_ws, "grants/set", grants=outside) == "not_allowed"
    assert (
        await ws(kid_ws, "grants/set", grants=rows(("everyone", "read", "local/Kids/k.jpg")))
        == "not_a_folder"
    )
    assert await ws(kid_ws, "grants/set", grants=rows(("everyone", "read", "*"))) == "not_allowed"
    assert access.grants_of("folder:local/Kids/sub") == [
        Grant("everyone", "read", "folder:local/Kids/sub")
    ]


async def test_grants_in_the_views(
    hass_client: ClientSessionGenerator, hass_read_only_access_token: str, kid: MockUser
) -> None:
    client = await hass_client(hass_read_only_access_token)
    size = {"size": "10x10"}
    assert (
        await client.get(RENDER_URL, params={"path": "local/Family/f.jpg", **size})
    ).status == 200
    assert (
        await client.get(RENDER_URL, params={"path": "local/Secret/s.jpg", **size})
    ).status == 403
    assert (await client.get(DOWNLOAD_URL, params={"path": "local/a.jpg"})).status == 403
    upload = {"local/Kids/sub": 200, "local/Family": 403, "local": 403}
    for folder, status in upload.items():
        response = await client.post(UPLOAD_URL, params={"folder": folder}, data=form())
        assert response.status == status, folder


async def test_download_gives_the_original_file(client: TestClient, media_root: Path) -> None:
    (media_root / "Notes").mkdir()
    (media_root / "Notes/a b.txt").write_bytes(b"original")
    response = await client.get(DOWNLOAD_URL, params={"path": "local/Notes/a b.txt"})
    assert response.status == 200
    assert await response.read() == b"original"
    assert response.headers["Content-Disposition"] == "attachment; filename*=UTF-8''a%20b.txt"
    start = await client.get(  # how the panel reads the start of a text file
        DOWNLOAD_URL, params={"path": "local/Notes/a b.txt"}, headers={"Range": "bytes=0-3"}
    )
    assert (start.status, await start.read()) == (206, b"orig")
    assert start.headers["Content-Range"] == "bytes 0-3/8"
    assert (await client.get(DOWNLOAD_URL, params={"path": "local/missing.txt"})).status == 404


async def test_not_loaded_is_not_a_missing_file(
    hass: HomeAssistant, client: TestClient, loaded: MockConfigEntry, tree: Tree
) -> None:
    tree("a.jpg")
    assert await hass.config_entries.async_unload(loaded.entry_id)
    size = {"path": "local/a.jpg", "size": "10x10"}
    assert (await client.get(RENDER_URL, params=size)).status == 503
    upload = await client.post(UPLOAD_URL, params={"folder": "local"}, data=form())
    assert upload.status == 503
