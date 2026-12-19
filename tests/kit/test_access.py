"""Tests of the grants kit (_kit/access.py), from ha-integration-kit.

Do not edit: `mise run kit:update` replaces this folder.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
from typing import Any

from homeassistant.auth.models import User
from homeassistant.components import websocket_api
from homeassistant.core import Context, HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er, llm
from homeassistant.setup import async_setup_component
import probatio
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import WebSocketGenerator

from .plugin import component_domain

DOMAIN = "kit_access_test"


def _kit(name: str) -> Any:
    return importlib.import_module(f"custom_components.{component_domain()}._kit.{name}")


def _feature(name: str) -> Any:
    """A kit module another feature brings (websocket, services, llm): without it the test is
    skipped."""
    if importlib.util.find_spec(f"custom_components.{component_domain()}._kit.{name}") is None:
        pytest.skip(f"the component has no _kit/{name}.py")
    return _kit(name)


@pytest.fixture
async def access(hass: HomeAssistant) -> Any:
    assert await async_setup_component(hass, "websocket_api", {})
    return await _kit("access").async_setup_access(hass, DOMAIN, kinds=["inbox"])


def _person(hass: HomeAssistant, entity_id: str, user: User | None) -> None:
    hass.states.async_set(entity_id, "home", {"user_id": user.id if user else None})


def _user(user: User) -> Any:
    return _kit("access").Who("user", user_id=user.id, admin=user.is_admin)


async def test_who_may_do_what(
    hass: HomeAssistant, access: Any, hass_admin_user: User, hass_read_only_user: User
) -> None:
    kit = _kit("access")
    _person(hass, "person.ana", hass_read_only_user)
    _person(hass, "person.bor", None)  # no login: gives nobody anything
    await access.async_set("inbox:family", [("person.ana", kit.CONTROL), ("person.bor", kit.EDIT)])
    await access.async_set("inbox:*", [(kit.AUTOMATIONS, kit.READ)])
    await access.async_set("inbox:kitchen", [("device:sat1", kit.READ)])
    ana, admin = _user(hass_read_only_user), _user(hass_admin_user)

    table = [
        (ana, kit.READ, "inbox:family", True),  # a higher level includes the lower
        (ana, kit.CONTROL, "inbox:family", True),
        (ana, kit.EDIT, "inbox:family", False),
        (ana, kit.READ, "inbox:other", False),
        (admin, kit.READ, "inbox:family", False),  # admins get nothing they were not granted
        (kit.AUTOMATION, kit.READ, "inbox:family", True),  # inbox:* is every inbox
        (kit.AUTOMATION, kit.CONTROL, "inbox:family", False),
        (kit.Who("device", device_id="sat1"), kit.READ, "inbox:kitchen", True),
        (kit.Who("device", device_id="sat2"), kit.READ, "inbox:kitchen", False),
        (kit.NOBODY, kit.READ, "inbox:kitchen", False),
    ]
    for who, level, resource, allowed in table:
        assert access.can(who, level, resource) is allowed, (who, level, resource)
    assert access.visible(ana, kit.READ, ["inbox:family", "inbox:other"]) == ["inbox:family"]

    await access.async_set("inbox:family", [(kit.EVERYONE, kit.READ)])
    assert access.can(admin, kit.READ, "inbox:family")
    with pytest.raises(kit.NotAllowed):
        access.require(admin, kit.CONTROL, "inbox:family")
    with pytest.raises(ValueError, match="not a resource"):
        await access.async_set("list:x", [(kit.EVERYONE, kit.READ)])


async def test_admins_are_every_admin_when_asking(
    hass: HomeAssistant, access: Any, hass_admin_user: User, hass_read_only_user: User
) -> None:
    """ADMINS follows the user's admin flag at each request: no person needed, and someone who
    stops being an admin loses it at once."""
    kit = _kit("access")
    await access.async_set("inbox:family", [(kit.ADMINS, kit.EDIT)])
    admin, user = _user(hass_admin_user), _user(hass_read_only_user)
    assert access.can(admin, kit.EDIT, "inbox:family")
    assert not access.can(user, kit.READ, "inbox:family")
    assert not access.can(kit.AUTOMATION, kit.READ, "inbox:family")
    no_longer = kit.Who("user", user_id=hass_admin_user.id, admin=False)
    assert not access.can(no_longer, kit.READ, "inbox:family")
    assert access.visible(admin, kit.READ, ["inbox:family", "inbox:x"]) == ["inbox:family"]


async def test_grants_are_kept_and_follow_renamed_people(
    hass: HomeAssistant, access: Any, hass_read_only_user: User
) -> None:
    kit = _kit("access")
    registry = er.async_get(hass)
    registry.async_get_or_create("person", "person", "ana", suggested_object_id="ana")
    await access.async_set("inbox:family", [("person.ana", kit.READ)])
    await access.async_remove_resource("inbox:gone")

    registry.async_update_entity("person.ana", new_entity_id="person.anna")
    await hass.async_block_till_done()
    assert access.grants == [kit.Grant("person.anna", kit.READ, "inbox:family")]
    _person(hass, "person.anna", hass_read_only_user)
    assert access.can(_user(hass_read_only_user), kit.READ, "inbox:family")

    again = kit.Access(hass, DOMAIN, ["inbox"])  # as after a restart
    await again.async_load()
    assert again.grants == access.grants
    await access.async_remove_resource("inbox:family")
    assert access.grants == []


async def test_a_removed_persons_grants_go_with_it(
    hass: HomeAssistant, access: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """Home Assistant gives a removed person's entity id to the next person of that name: the
    new person.ana must not get the removed one's grants."""
    caplog.set_level(logging.INFO)
    kit = _kit("access")
    registry = er.async_get(hass)
    registry.async_get_or_create("person", "person", "ana", suggested_object_id="ana")
    registry.async_get_or_create("person", "person", "bor", suggested_object_id="bor")
    await access.async_set("inbox:family", [("person.ana", kit.EDIT), ("person.bor", kit.READ)])
    registry.async_remove("person.ana")
    await hass.async_block_till_done()
    assert access.grants == [kit.Grant("person.bor", kit.READ, "inbox:family")]
    assert "grants of person.ana removed" in caplog.text
    entry = registry.async_get_or_create("person", "person", "ana2", suggested_object_id="ana")
    assert entry.entity_id == "person.ana"  # the same id again: no grants
    assert access.grants == [kit.Grant("person.bor", kit.READ, "inbox:family")]


async def test_stored_tells_a_new_install_and_removed_grants_stay_removed(
    hass: HomeAssistant,
) -> None:
    kit = _kit("access")

    async def load() -> Any:  # as after a restart
        access = kit.Access(hass, DOMAIN, ["inbox"])
        await access.async_load()
        return access

    access = await load()
    assert (access.stored, access.grants) == (False, [])  # a new install: nothing set yet
    heard: list[list[Any]] = []
    stop = access.async_listen(lambda: heard.append(access.grants))
    await access.async_set("inbox:*", [(kit.ADMINS, kit.EDIT)])  # the integration's first grants
    await access.async_set("inbox:*", [])  # every grant removed: stays so
    again = await load()
    assert (again.stored, again.grants) == (True, [])
    await access.async_remove()  # the integration was deleted
    assert (access.stored, access.grants) == (False, [])
    assert (await load()).stored is False  # added again: a new install
    assert heard == [[kit.Grant(kit.ADMINS, kit.EDIT, "inbox:*")], [], []]  # after every change
    stop()
    await access.async_set("inbox:*", [])
    assert len(heard) == 3


async def test_deleted_and_added_again_in_one_run_gets_first_grants_again(
    hass: HomeAssistant, access: Any
) -> None:
    """async_setup runs once per run: the first grants are set in async_setup_entry, which sees
    `stored` False again after the last entry was deleted (remove.py drops the grants)."""
    kit, remove = _kit("access"), _kit("remove")

    async def setup_entry() -> None:  # the integration's async_setup_entry
        if not kit.access_of(hass, DOMAIN).stored:
            await kit.access_of(hass, DOMAIN).async_set("inbox:*", [(kit.ADMINS, kit.EDIT)])

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    await setup_entry()
    await access.async_set("inbox:*", [(kit.EVERYONE, kit.READ)])  # changed by an admin
    await hass.config_entries.async_remove(entry.entry_id)
    await remove.async_remove_data(hass, entry)  # the last entry: the grants go
    assert (access.stored, access.grants) == (False, [])

    MockConfigEntry(domain=DOMAIN).add_to_hass(hass)  # added again, no restart
    await setup_entry()
    assert access.grants == [kit.Grant(kit.ADMINS, kit.EDIT, "inbox:*")]


async def test_listeners_hear_who_the_grants_reach_change(
    hass: HomeAssistant, access: Any, hass_read_only_user: User
) -> None:
    """A user made an admin (or no longer one), added or removed, and a person linked to another
    user change who the grants reach; a person moving about does not."""
    heard: list[str] = []
    access.async_listen(lambda: heard.append("x"))
    _person(hass, "person.ana", None)
    await hass.async_block_till_done()
    hass.states.async_set("person.ana", "away", {"user_id": None})  # moved: same user
    await hass.async_block_till_done()
    assert heard == []
    _person(hass, "person.ana", hass_read_only_user)  # linked to a user
    await hass.async_block_till_done()
    assert len(heard) == 1
    await hass.auth.async_update_user(hass_read_only_user, group_ids=["system-admin"])
    await hass.async_block_till_done()
    assert len(heard) == 2


async def test_commands_check_grants(
    hass: HomeAssistant,
    access: Any,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_user: User,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    kit, ws = _kit("access"), _feature("websocket")
    _person(hass, "person.ana", hass_read_only_user)
    await access.async_set("inbox:family", [("person.ana", kit.READ), ("device:sat1", kit.READ)])
    need = kit.Need(DOMAIN, kit.READ, lambda data: f"inbox:{data['inbox']}")

    @ws.command(
        {probatio.Required("type"): f"{DOMAIN}/read", probatio.Required("inbox"): str}, access=need
    )
    async def read(
        hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
    ) -> None:
        connection.send_result(msg["id"], {"inbox": msg["inbox"]})

    ws.async_register(hass, read)
    ana = await hass_ws_client(hass, hass_read_only_access_token)
    await ana.send_json_auto_id({"type": f"{DOMAIN}/read", "inbox": "family"})
    assert (await ana.receive_json())["result"] == {"inbox": "family"}
    admin = await hass_ws_client(hass)  # the owner, an admin without a grant
    await admin.send_json_auto_id({"type": f"{DOMAIN}/read", "inbox": "family"})
    refused = await admin.receive_json()
    assert not refused["success"]
    # the answer Home Assistant gives a translated error, without its ERROR log line: a refusal
    # is not a failure of the integration
    assert refused["error"]["code"] == "home_assistant_error"
    assert refused["error"]["translation_key"] == "not_allowed"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    # and a refused action is the caller's doing (400 over REST, not 500)
    assert issubclass(kit.NotAllowed, ServiceValidationError)


async def test_actions_check_grants(
    hass: HomeAssistant, access: Any, hass_read_only_user: User
) -> None:
    kit, services = _kit("access"), _feature("services")
    _person(hass, "person.ana", hass_read_only_user)
    await access.async_set("inbox:family", [("person.ana", kit.READ)])
    need = kit.Need(DOMAIN, kit.READ, lambda data: f"inbox:{data['inbox']}")
    calls: list[ServiceCall] = []

    @services.service("read", {probatio.Required("inbox"): str}, access=need)
    async def read_action(call: ServiceCall) -> None:
        calls.append(call)

    services.async_register(hass, DOMAIN, read_action)
    data = {"inbox": "family"}
    await hass.services.async_call(
        DOMAIN, "read", data, blocking=True, context=Context(user_id=hass_read_only_user.id)
    )
    with pytest.raises(kit.NotAllowed):  # an automation: no grant to AUTOMATIONS yet
        await hass.services.async_call(DOMAIN, "read", data, blocking=True)
    await access.async_set("inbox:family", [(kit.AUTOMATIONS, kit.READ)])
    await hass.services.async_call(DOMAIN, "read", data, blocking=True)
    assert len(calls) == 2


async def test_tools_check_grants(
    hass: HomeAssistant, access: Any, hass_read_only_user: User
) -> None:
    kit, tools = _kit("access"), _feature("llm")
    _person(hass, "person.ana", hass_read_only_user)
    need = kit.Need(DOMAIN, kit.READ, lambda data: f"inbox:{data['inbox']}")

    @tools.tool(DOMAIN, "read", "Read.", {probatio.Required("inbox"): str}, access=need)
    async def read_tool(hass: HomeAssistant, args: dict[str, Any], ctx: Any) -> dict[str, Any]:
        return {"ok": True}

    await access.async_set("inbox:family", [("device:sat1", kit.READ)])

    async def ask(user_id: str | None, device_id: str | None) -> bool:
        context = llm.LLMContext(
            platform="test",
            context=Context(user_id=user_id),
            language="en",
            assistant="conversation",
            device_id=device_id,
        )
        result = await read_tool.async_call(hass, llm.ToolInput("x", {"inbox": "family"}), context)
        return not result.error

    assert await ask(None, "sat1")  # the kitchen satellite, no user
    assert not await ask(None, "sat2")
    assert not await ask(None, None)
    assert not await ask(hass_read_only_user.id, "sat1")  # a user asks as themselves


async def test_a_subscription_ends_when_its_grant_goes(
    hass: HomeAssistant,
    access: Any,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_user: User,
    hass_read_only_access_token: str,
) -> None:
    """access= on a subscription is checked again whenever the grants or who they reach change:
    no events after the grant is gone."""
    kit, ws = _kit("access"), _feature("websocket")
    _person(hass, "person.ana", hass_read_only_user)
    await access.async_set("inbox:family", [("person.ana", kit.READ)])
    need = kit.Need(DOMAIN, kit.READ, lambda data: f"inbox:{data['inbox']}")
    listeners: list[Any] = []

    @ws.subscription(
        {probatio.Required("type"): f"{DOMAIN}/watch", probatio.Required("inbox"): str},
        access=need,
    )
    async def watch(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
        send: Any,
    ) -> Any:
        listeners.append(send)
        return lambda: listeners.remove(send)

    ws.async_register(hass, watch)
    ana = await hass_ws_client(hass, hass_read_only_access_token)
    await ana.send_json_auto_id({"type": f"{DOMAIN}/watch", "inbox": "family"})
    subscribed = await ana.receive_json()
    assert subscribed["success"]

    await access.async_set("inbox:family", [("person.ana", kit.EDIT)])  # still may read
    assert len(listeners) == 1
    await access.async_set("inbox:family", [])
    ended = await ana.receive_json()
    assert (ended["id"], ended["success"]) == (subscribed["id"], False)
    assert ended["error"]["translation_key"] == "not_allowed"
    assert listeners == []


async def test_the_grant_editor_commands(
    hass: HomeAssistant,
    access: Any,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_user: User,
    hass_read_only_access_token: str,
) -> None:
    kit = _kit("access")
    admin = await hass_ws_client(hass)
    ana = await hass_ws_client(hass, hass_read_only_access_token)
    _person(hass, "person.ana", hass_read_only_user)

    async def call(client: Any, **msg: Any) -> dict[str, Any]:
        await client.send_json_auto_id(msg)
        reply: dict[str, Any] = await client.receive_json()
        return reply

    grants = [{"who": "person.ana", "level": "read"}]
    reply = await call(admin, type=f"{DOMAIN}/access/set", resource="inbox:a", grants=grants)
    assert reply["success"], reply
    reply = await call(ana, type=f"{DOMAIN}/access/grants", resource="inbox:a")
    assert not reply["success"]  # read only: may not change grants

    grants = [{"who": "person.ana", "level": "edit"}]
    await call(admin, type=f"{DOMAIN}/access/set", resource="inbox:a", grants=grants)
    reply = await call(ana, type=f"{DOMAIN}/access/grants", resource="inbox:a")
    assert reply["result"] == {"grants": grants}  # edit: may change them
    grants = [*grants, {"who": "everyone", "level": "read"}]
    reply = await call(ana, type=f"{DOMAIN}/access/set", resource="inbox:a", grants=grants)
    assert reply["success"]
    assert access.can(kit.Who("user", user_id="someone"), kit.READ, "inbox:a")

    for bad in ({"who": "user.x", "level": "read"}, {"who": "everyone", "level": "own"}):
        reply = await call(admin, type=f"{DOMAIN}/access/set", resource="inbox:a", grants=[bad])
        assert reply["error"]["code"] == "invalid_format"
    # a resource the integration does not know: its translated invalid_grant error
    reply = await call(admin, type=f"{DOMAIN}/access/set", resource="list:a", grants=[])
    assert reply["error"]["code"] == "home_assistant_error"
    assert reply["error"]["translation_key"] == "invalid_grant"


async def test_a_handler_checks_every_other_resource_it_touches(
    hass: HomeAssistant,
    access: Any,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_user: User,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """access= checks only the resource the request names: a command for inbox:a that also
    writes to inbox:b checks inbox:b itself."""
    kit, ws = _kit("access"), _feature("websocket")
    _person(hass, "person.ana", hass_read_only_user)
    await access.async_set("inbox:a", [("person.ana", kit.CONTROL)])
    await access.async_set("inbox:b", [("person.ana", kit.READ)])
    moved: list[str] = []

    @ws.command(
        {
            probatio.Required("type"): f"{DOMAIN}/move",
            probatio.Required("inbox"): str,
            probatio.Required("to"): str,
        },
        access=kit.Need(DOMAIN, kit.CONTROL, lambda data: f"inbox:{data['inbox']}"),
    )
    async def move(
        hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
    ) -> None:
        who = kit.who_of_connection(connection)
        kit.access_of(hass, DOMAIN).require(who, kit.CONTROL, f"inbox:{msg['to']}")
        moved.append(msg["to"])
        connection.send_result(msg["id"])

    ws.async_register(hass, move)
    ana = await hass_ws_client(hass, hass_read_only_access_token)
    await ana.send_json_auto_id({"type": f"{DOMAIN}/move", "inbox": "a", "to": "b"})
    refused = await ana.receive_json()  # only read on inbox:b
    assert not refused["success"]
    assert refused["error"]["translation_key"] == "not_allowed"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]  # as access= refuses
    await access.async_set("inbox:b", [("person.ana", kit.CONTROL)])
    await ana.send_json_auto_id({"type": f"{DOMAIN}/move", "inbox": "a", "to": "b"})
    assert (await ana.receive_json())["success"]
    assert moved == ["b"]
