"""Grants: who may do what with which of the integration's things. Home Assistant has no way to
give one thing (an inbox, a list) to chosen users: its groups are admin, users and read-only, and
its entity policies have no editor. A grant is

    who       a person (person.ana: that person's user), EVERYONE (every logged-in user),
              ADMINS (every user who is an admin when asking, person or not), AUTOMATIONS
              (automations and scripts: a call without a user), or a voice satellite
              (device:<device id>, Assist asked on that device without a user)
    level     READ < CONTROL < EDIT (Home Assistant's own three; the integration says what each
              means for it), a higher one includes the lower
    resource  kind:id, a thing the integration names (inbox:01J...), or kind:* (all of that kind)

Nothing granted is refused, admins included (grant ADMINS to let them in); there are no deny
rules. In async_setup:

    await async_setup_access(hass, DOMAIN, kinds=["inbox"])     # loads, registers its commands

and on the kit's helpers (websocket.py, services.py, llm.py, http.py):

    INBOX_SEND = Need(DOMAIN, CONTROL, lambda data: f"inbox:{data['inbox']}")
    @command({...}, access=INBOX_SEND)        # checked before the handler runs
    @service("send", SCHEMA, access=INBOX_SEND)
    @tool(DOMAIN, "send", "...", {...}, access=INBOX_SEND)
    @handler(SCHEMA, access=INBOX_SEND)       # an HTTP view's (who_of_request)

    access = access_of(hass, DOMAIN)          # lists: only what the asker may see
    access.visible(who_of_connection(connection), READ, [f"inbox:{i}" for i in ids])

access= checks only the resource the request names. A handler that also reads or changes other
resources (moves a mail from inbox:a to inbox:b, lists or searches several) checks each of them
itself, or filters them, or it hands out what no grant gives:

    access = access_of(hass, DOMAIN)
    access.require(who_of_connection(connection), CONTROL, f"inbox:{msg['to']}")
    inboxes = access.visible(who, READ, [f"inbox:{i}" for i in all_ids])

A refusal raises NotAllowed, a ServiceValidationError translated with `exceptions.not_allowed`
(and a bad grant sent to `<domain>/access/set` `exceptions.invalid_grant`) in the
integration's translations/en.json (a kit test asks for it when the integration uses grants).
Admins, and whoever has EDIT on a resource, change its grants (with `<domain>/access/grants` and
`<domain>/access/set`, from the integration's own editor); every change is logged with who made it.
Grants are kept in Home Assistant's store (.storage/<domain>.access). A renamed person keeps its
grants. A removed person's grants go with it (Home Assistant gives its entity id to the next
person of that name, who must not get them); a removed device leaves grants that give nobody
anything (an editor shows them as unknown); async_remove_resource drops a removed thing's grants.

What grants cannot protect: entity states (every user sees them), events (admins can subscribe),
files and backups, and an admin's automations (they call actions without a user).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
import logging
import re
from typing import Any, Final

from aiohttp import web
from homeassistant.auth import EVENT_USER_ADDED, EVENT_USER_REMOVED, EVENT_USER_UPDATED
from homeassistant.components import websocket_api
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, UnknownUser
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.llm import LLMContext
from homeassistant.util.hass_dict import HassKey
import probatio

from . import Need as Need  # here too: `from ._kit.access import Need`
from .remove import on_last_removal
from .store import VersionedStore, keep_unknown

_LOGGER = logging.getLogger(__name__)

READ: Final = "read"
CONTROL: Final = "control"
EDIT: Final = "edit"
LEVELS: Final = (READ, CONTROL, EDIT)
EVERYONE: Final = "everyone"
ADMINS: Final = "admins"
AUTOMATIONS: Final = "automations"
DEVICE_PREFIX: Final = "device:"


class AccessStore(VersionedStore[dict[str, Any]]):
    """The grants, in .storage/<domain>.access: {"grants": [{who, level, resource}]}."""

    VERSION = 1
    MINOR_VERSION = 1


_WHO = re.compile(r"^(everyone|admins|automations|person\.[a-z0-9_]+|device:[A-Za-z0-9_-]+)$")


class NotAllowed(ServiceValidationError):
    """Refused: no grant gives the asker this. A ServiceValidationError (the asker's doing, not a
    failure of the integration): Home Assistant answers a refused action with 400 instead of
    500 and logs no traceback."""


@callback
def send_refusal(
    connection: websocket_api.ActiveConnection, msg: Mapping[str, Any], err: NotAllowed
) -> None:
    """Answer a WebSocket command with the refusal, as Home Assistant would (the same code and
    translation), without its ERROR log line: a refusal is not an error of the integration."""
    connection.logger.debug("Refused %s: %s", msg.get("type"), err)
    connection.send_message(
        websocket_api.messages.error_message(
            msg["id"],
            websocket_api.const.ERR_HOME_ASSISTANT_ERROR,
            str(err),
            translation_domain=err.translation_domain,
            translation_key=err.translation_key,
            translation_placeholders=err.translation_placeholders,
        )
    )


@dataclass(frozen=True)
class Who:
    """Who asks: a user, an automation (no user), an Assist device (no user), or nobody."""

    kind: str  # "user", "automation", "device", "nobody"
    user_id: str | None = None
    device_id: str | None = None
    admin: bool = False


AUTOMATION: Final = Who("automation")
NOBODY: Final = Who("nobody")


@dataclass(frozen=True)
class Grant:
    who: str
    level: str
    resource: str

    def as_dict(self) -> dict[str, str]:
        return {"who": self.who, "level": self.level, "resource": self.resource}


def who_of_connection(connection: websocket_api.ActiveConnection) -> Who:
    user = connection.user
    return Who("user", user_id=user.id, admin=user.is_admin)


def who_of_request(request: web.Request) -> Who:
    """An HTTP request's asker (http.py): its user; NOBODY without one (a device with a token)
    or for Home Assistant's own system users (the content user of signed media URLs)."""
    user = request.get("hass_user")  # http.KEY_HASS_USER (no http import: hassfest)
    if user is None or user.system_generated:
        return NOBODY
    return Who("user", user_id=user.id, admin=user.is_admin)


async def async_who_of_context(hass: HomeAssistant, context: Context) -> Who:
    """An action's caller: its user, or AUTOMATION without one (Home Assistant's own system
    users, such as the Supervisor's, count as no user)."""
    if not context.user_id:
        return AUTOMATION
    user = await hass.auth.async_get_user(context.user_id)
    if user is None:
        raise UnknownUser(context=context)
    if user.system_generated:
        return AUTOMATION
    return Who("user", user_id=user.id, admin=user.is_admin)


async def async_who_of_llm(hass: HomeAssistant, llm_context: LLMContext) -> Who:
    """Assist's asker: its user; without one the device it was asked on (a voice satellite);
    without either NOBODY."""
    if llm_context.context and llm_context.context.user_id:
        who = await async_who_of_context(hass, llm_context.context)
        if who.kind == "user":
            return who
    if llm_context.device_id:
        return Who("device", device_id=llm_context.device_id)
    return NOBODY


_ACCESS: HassKey[dict[str, Access]] = HassKey("kit_access")


def access_of(hass: HomeAssistant, domain: str) -> Access:
    try:
        return hass.data[_ACCESS][domain]
    except KeyError:
        raise RuntimeError(f"{domain}: async_setup_access has not run") from None


async def async_require(hass: HomeAssistant, need: Need, who: Who, data: Mapping[str, Any]) -> None:
    access_of(hass, need.domain).require(who, need.level, need.resource(data))


class Access:
    """The integration's grants (one per domain, from async_setup_access)."""

    def __init__(self, hass: HomeAssistant, domain: str, kinds: Collection[str]) -> None:
        self.hass = hass
        self.domain = domain
        self.kinds = frozenset(kinds)
        self._store = AccessStore(hass, f"{domain}.access")
        self._loaded: dict[str, Any] | None = None
        self._grants: list[Grant] = []
        self._stored = False
        self._listeners: list[Callable[[], None]] = []

    async def async_load(self) -> None:
        data = await self._store.async_load()
        self._loaded = data
        self._stored = data is not None
        self._grants = [
            Grant(g["who"], g["level"], g["resource"]) for g in (data or {}).get("grants", [])
        ]

    @property
    def stored(self) -> bool:
        """Whether grants were ever stored: False on a new install (and after the integration was
        deleted), when the integration sets its first grants; True from then on, even with every
        grant removed."""
        return self._stored

    @property
    def grants(self) -> list[Grant]:
        return list(self._grants)

    def grants_of(self, resource: str) -> list[Grant]:
        return [g for g in self._grants if g.resource == resource]

    @callback
    def subjects(self, who: Who) -> set[str]:
        """The `who` values of grants that apply to the asker."""
        if who.kind == "automation":
            return {AUTOMATIONS}
        if who.kind == "device" and who.device_id:
            return {DEVICE_PREFIX + who.device_id}
        if who.kind != "user":
            return set()
        persons = {
            state.entity_id
            for state in self.hass.states.async_all("person")
            if who.user_id and state.attributes.get("user_id") == who.user_id
        }
        return {EVERYONE, *persons, *([ADMINS] if who.admin else [])}

    @callback
    def can(self, who: Who, level: str, resource: str) -> bool:
        need = LEVELS.index(level)
        kind = resource.partition(":")[0]
        subjects = self.subjects(who)
        return any(
            grant.who in subjects
            and LEVELS.index(grant.level) >= need
            and grant.resource in (resource, f"{kind}:*")
            for grant in self._grants
        )

    @callback
    def require(self, who: Who, level: str, resource: str) -> None:
        if not self.can(who, level, resource):
            raise NotAllowed(translation_domain=self.domain, translation_key="not_allowed")

    @callback
    def visible(self, who: Who, level: str, resources: Iterable[str]) -> list[str]:
        return [resource for resource in resources if self.can(who, level, resource)]

    @callback
    def may_change(self, who: Who, resource: str) -> bool:
        """Admins, and users with EDIT on it, change a resource's grants."""
        return who.kind == "user" and (who.admin or self.can(who, EDIT, resource))

    def _check_resource(self, resource: str) -> None:
        kind, _, name = resource.partition(":")
        if kind not in self.kinds or not name:
            raise ValueError(f"{resource}: not a resource of {self.domain}")

    def _check(self, grant: Grant) -> None:
        self._check_resource(grant.resource)
        if grant.level not in LEVELS or not _WHO.match(grant.who):
            raise ValueError(f"not a grant: {grant}")

    async def async_set(
        self, resource: str, grants: Iterable[tuple[str, str]], *, by: Who | None = None
    ) -> None:
        """`resource`'s grants become `grants` ((who, level) pairs); a resource's first grants
        (by=None: the integration itself) or a change from an editor (`<domain>/access/set`)."""
        self._check_resource(resource)
        new = list(dict.fromkeys(Grant(who, level, resource) for who, level in grants))
        for grant in new:
            self._check(grant)
        old = self.grants_of(resource)
        if new == old:
            return
        self._grants = [g for g in self._grants if g.resource != resource] + new
        await self._save()
        _LOGGER.info(
            "%s grants of %s changed by %s: %s -> %s",
            self.domain,
            resource,
            (by.user_id or by.kind) if by else "the integration",
            [f"{g.who}:{g.level}" for g in old],
            [f"{g.who}:{g.level}" for g in new],
        )

    async def async_remove_resource(self, resource: str) -> None:
        """A removed thing's grants go with it."""
        await self.async_set(resource, [])

    async def async_rename(self, old: str, new: str) -> None:
        """A renamed person keeps its grants."""
        if not any(g.who == old for g in self._grants):
            return
        self._grants = [
            Grant(new, g.level, g.resource) if g.who == old else g for g in self._grants
        ]
        await self._save()
        _LOGGER.info("%s grants of %s now belong to %s (renamed)", self.domain, old, new)

    async def async_remove_who(self, who: str) -> None:
        """A removed person's grants go with it (its entity id may be given to a new person)."""
        gone = [g for g in self._grants if g.who == who]
        if not gone:
            return
        self._grants = [g for g in self._grants if g.who != who]
        await self._save()
        _LOGGER.info(
            "%s grants of %s removed (the person was removed): %s",
            self.domain,
            who,
            [f"{g.resource}:{g.level}" for g in gone],
        )

    @callback
    def async_listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call `listener` (in the event loop) after every change of the grants, and of who they
        reach: a user added, removed or changed (made an admin or no longer one), a person
        linked to another user. Returns how to stop."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def changed_reach(self) -> None:
        """Who the grants reach changed (async_setup_access follows users and people)."""
        self._changed()

    def _changed(self) -> None:
        for listener in list(self._listeners):
            listener()

    async def async_remove(self) -> None:
        """Every grant goes, stored and in memory (the integration was deleted: adding it again is
        a new install)."""
        self._grants = []
        self._stored = False
        self._loaded = None
        await self._store.async_remove()
        self._changed()

    async def _save(self) -> None:
        grants = {"grants": [g.as_dict() for g in self._grants]}
        await self._store.async_save(keep_unknown(self._loaded, grants))
        self._stored = True
        self._changed()


async def async_setup_access(
    hass: HomeAssistant,
    domain: str,
    *,
    kinds: Collection[str],
) -> Access:
    """Load the integration's grants, follow person renames and removals, and register the commands
    an editor uses. Call once, in async_setup. On a new install (`access.stored` is False)
    the integration sets its first grants in async_setup_entry, not in async_setup: deleted and
    added again in one run, async_setup does not run again."""
    bad = sorted(kind for kind in kinds if not re.fullmatch(r"[a-z_]+", kind))
    if bad:  # the editor's commands take a resource as `<kind>:<id>`, the kind in a-z and _
        raise ValueError(f"{', '.join(bad)}: a kind of resource is lower-case letters and _")
    access = Access(hass, domain, kinds)
    await access.async_load()
    hass.data.setdefault(_ACCESS, {})[domain] = access
    on_last_removal(hass, domain, access.async_remove)

    @callback
    def renamed(data: er.EventEntityRegistryUpdatedData) -> bool:
        return (
            data["action"] == "update"
            and "old_entity_id" in data
            and data["old_entity_id"].startswith("person.")
            and data["old_entity_id"] != data["entity_id"]
        )

    @callback
    def rename(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        data = event.data
        if data["action"] == "update" and "old_entity_id" in data:
            hass.async_create_task(access.async_rename(data["old_entity_id"], data["entity_id"]))

    hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, rename, event_filter=renamed)

    @callback
    def person_removed(data: er.EventEntityRegistryUpdatedData) -> bool:
        return data["action"] == "remove" and data["entity_id"].startswith("person.")

    @callback
    def remove_person(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        hass.async_create_task(access.async_remove_who(event.data["entity_id"]))

    hass.bus.async_listen(
        er.EVENT_ENTITY_REGISTRY_UPDATED, remove_person, event_filter=person_removed
    )

    # who the grants reach changed: users (admin or not), and a person's user
    @callback
    def reach_changed(_: Event[Any]) -> None:
        access.changed_reach()

    @callback
    def person_user_changed(data: EventStateChangedData) -> bool:
        if not data["entity_id"].startswith("person."):
            return False
        old, new = data["old_state"], data["new_state"]
        return (old.attributes.get("user_id") if old else None) != (
            new.attributes.get("user_id") if new else None
        )

    for event_type in (EVENT_USER_ADDED, EVENT_USER_UPDATED, EVENT_USER_REMOVED):
        hass.bus.async_listen(event_type, reach_changed)
    hass.bus.async_listen(EVENT_STATE_CHANGED, reach_changed, event_filter=person_user_changed)

    resource = probatio.All(str, probatio.Match(r"^[a-z_]+:.+$"))

    grants_schema: dict[Any, Any] = {
        probatio.Required("type"): f"{domain}/access/grants",
        probatio.Required("resource"): resource,
    }
    set_schema: dict[Any, Any] = {
        probatio.Required("type"): f"{domain}/access/set",
        probatio.Required("resource"): resource,
        probatio.Required("grants"): [
            {
                probatio.Required("who"): probatio.Match(_WHO),
                probatio.Required("level"): probatio.In(LEVELS),
            }
        ],
    }

    @websocket_api.websocket_command(grants_schema)
    @websocket_api.async_response
    async def ws_grants(
        hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
    ) -> None:
        who = who_of_connection(connection)
        if not access.may_change(who, msg["resource"]):
            refusal = NotAllowed(translation_domain=domain, translation_key="not_allowed")
            send_refusal(connection, msg, refusal)
            return
        grants = access.grants_of(msg["resource"])
        connection.send_result(
            msg["id"], {"grants": [{"who": g.who, "level": g.level} for g in grants]}
        )

    @websocket_api.websocket_command(set_schema)
    @websocket_api.async_response
    async def ws_set(
        hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
    ) -> None:
        who = who_of_connection(connection)
        if not access.may_change(who, msg["resource"]):
            refusal = NotAllowed(translation_domain=domain, translation_key="not_allowed")
            send_refusal(connection, msg, refusal)
            return
        try:
            await access.async_set(
                msg["resource"], [(g["who"], g["level"]) for g in msg["grants"]], by=who
            )
        except ValueError as err:
            raise HomeAssistantError(
                translation_domain=domain,
                translation_key="invalid_grant",
                translation_placeholders={"error": str(err)},
            ) from err
        connection.send_result(msg["id"])

    websocket_api.async_register_command(hass, ws_grants)
    websocket_api.async_register_command(hass, ws_set)
    return access
