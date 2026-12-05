"""Who may see and who may change what in the media folders: the kit's grants (_kit/access.py).

A grant is who, what and where. Who: a person, Admins, Everyone, or Automations. What, two
levels: READ ("see": browse, search, open, download, the list action) and EDIT ("change": upload,
new folder, rename, move, delete, turn and crop). The kit's CONTROL gives nothing more than READ
here. EDIT also lets that person change who may see and change the folder (the kit's rule for its
grant editor). Where: a folder, at any depth, and everything below it:

    folder:local                  a media folder and everything in it ("local" is My media)
    folder:local/Family/2025      that folder and everything below it
    folder:*                      every media folder

A grant covers the folders below it, so the grants that apply to a path are those on its folder
and on every folder above it. A file or folder belongs to the folder it is in: "local/Kids/a.jpg"
and "local/Kids/2025" to folder:local/Kids, so renaming, moving or deleting a folder is a change
in the folder above it. Someone with a grant further down may open the folders on the way to it,
and sees in them only that way, not the other files and folders.

Paths are checked in their canonical form (Library.relative of the resolved path), so a link or a
different spelling cannot reach another folder's resource.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
import logging
from typing import Final

from homeassistant.auth.models import User
from homeassistant.core import HomeAssistant

from ._kit.access import (
    ADMINS,
    AUTOMATION,
    AUTOMATIONS,
    EDIT,
    READ,
    Access,
    Grant,
    NotAllowed,
    Who,
    access_of,
    async_setup_access,
)
from .const import DOMAIN
from .media import Entry

_LOGGER = logging.getLogger(__name__)

KIND: Final = "folder"
SEE: Final = READ
CHANGE: Final = EDIT
EVERY_FOLDER: Final = f"{KIND}:*"


def folder_resource(folder: str) -> str:
    """The resource of what is in a folder ("local", "local/Kids/2025")."""
    return f"{KIND}:{folder.strip('/')}"


def parent(path: str) -> str:
    return path.rpartition("/")[0]


def item_resource(path: str) -> str:
    """The resource a file or folder belongs to: the folder it is in."""
    return folder_resource(parent(path))


def _covering(resource: str) -> list[str]:
    """The resource and those of every folder above it, narrowest first (folder:* the kit's
    `can` adds)."""
    path = resource.partition(":")[2]
    parts = path.split("/")
    return [f"{KIND}:{'/'.join(parts[:n])}" for n in range(len(parts), 0, -1)]


def _below(resource: str, other: str) -> bool:
    """Whether `other` is a folder below `resource`'s."""
    return other.startswith(f"{resource}/")


def where(resource: str) -> str:
    """A resource as the grant editor shows it: the folder's path, or "*" for every folder."""
    return resource.partition(":")[2]


def who_of_user(user: User) -> Who:
    """The asker of an HTTP request (request[KEY_HASS_USER]), as the kit's who_of_connection."""
    if user.system_generated:
        return AUTOMATION
    return Who("user", user_id=user.id, admin=user.is_admin)


class Grants:
    """Shoebox's checks on top of the kit's grant table."""

    def __init__(self, access: Access) -> None:
        self.access = access

    def can(self, who: Who, level: str, resource: str) -> bool:
        return any(self.access.can(who, level, r) for r in _covering(resource))

    def require(self, who: Who, level: str, resource: str) -> None:
        if not self.can(who, level, resource):
            raise NotAllowed(translation_domain=DOMAIN, translation_key="not_allowed")

    def sees_into(self, who: Who, folder: str) -> bool:
        """Whether the asker may open this folder: see what is in it, or a folder below it (they
        then see only the way to it)."""
        return self.visibility(who)(Entry(folder, "folder", 0, 0))

    def require_into(self, who: Who, folder: str) -> None:
        if not self.sees_into(who, folder):
            raise NotAllowed(translation_domain=DOMAIN, translation_key="not_allowed")

    def visibility(self, who: Who) -> Callable[[Entry], bool]:
        """Whether the asker may see an entry: a folder when they may open it, a file when they
        may see the folder it is in. Taken from the grants as they are now (in the event loop),
        so the executor can use it while it walks the media folders (search)."""
        subjects = self.access.subjects(who)
        # every level includes SEE
        granted = {g.resource for g in self.access.grants if g.who in subjects}
        if EVERY_FOLDER in granted:
            return lambda _: True

        def sees(resource: str) -> bool:
            return any(r in granted for r in _covering(resource))

        def visible(entry: Entry) -> bool:
            if entry.type != "folder":
                return sees(item_resource(entry.path))
            resource = folder_resource(entry.path)
            # what is in it, or the way to a folder below it
            return sees(resource) or any(_below(resource, r) for r in granted)

        return visible

    def visible(self, who: Who, entries: Iterable[Entry]) -> list[Entry]:
        return list(filter(self.visibility(who), entries))

    def may_change(self, who: Who, resource: str) -> bool:
        """Admins, and whoever may change the folder (or one above it), change its grants."""
        return who.kind == "user" and (who.admin or self.can(who, CHANGE, resource))

    def changeable(self, who: Who) -> list[Grant]:
        """The grants the asker may change (the grant editor's list)."""
        return [g for g in self.access.grants if self.may_change(who, g.resource)]

    async def async_replace(self, who: Who, grants: Iterable[tuple[str, str, str]]) -> None:
        """The grants the asker may change become `grants` ((who, level, resource)): the grant
        editor saves its whole list. A grant on a folder they may not change is refused, before
        anything changes."""
        new: dict[str, dict[str, str]] = {}
        for subject, level, resource in grants:
            new.setdefault(resource, {})[subject] = level  # the same person twice: the last
        for resource in new:
            if not self.may_change(who, resource):
                raise NotAllowed(translation_domain=DOMAIN, translation_key="not_allowed")
        old = {g.resource for g in self.changeable(who)}
        for resource in sorted(old | set(new)):
            await self.access.async_set(resource, list(new.get(resource, {}).items()), by=who)

    def sharing(self, who: Who, folder: str) -> list[str]:
        """The resources whose grants the asker may change, from the narrowest that covers the
        folder ("" is the top level) to folder:*."""
        resources = (
            [*_covering(folder_resource(folder)), EVERY_FOLDER] if folder else [EVERY_FOLDER]
        )
        return [r for r in resources if self.access.may_change(who, r)]

    async def async_paths_moved(self, old: str, new: str | None) -> None:
        """A renamed or moved folder keeps its grants, and so do the folders below it; a deleted
        one's grants go with it."""
        resource = folder_resource(old)
        moved = sorted(
            {
                g.resource
                for g in self.access.grants
                if g.resource == resource or _below(resource, g.resource)
            }
        )
        for each in moved:
            if new is not None:
                grants = [(g.who, g.level) for g in self.access.grants_of(each)]
                target = folder_resource(new) + each[len(resource) :]
                await self.access.async_set(target, grants, by=None)
            await self.access.async_remove_resource(each)


def grants_of(hass: HomeAssistant) -> Grants:
    return Grants(access_of(hass, DOMAIN))


async def async_shared_beyond_admins(hass: HomeAssistant) -> bool:
    """Whether a grant gives something to someone who is not an admin: everyone logged in, a voice
    satellite, or a person whose user is not an admin."""
    for grant in access_of(hass, DOMAIN).grants:
        if grant.who in (ADMINS, AUTOMATIONS):
            continue
        if not grant.who.startswith("person."):
            return True
        state = hass.states.get(grant.who)
        user_id = state.attributes.get("user_id") if state else None
        user = await hass.auth.async_get_user(user_id) if user_id else None
        if user is not None and not user.is_admin:
            return True
    return False


async def async_setup_grants(hass: HomeAssistant) -> None:
    await async_setup_access(hass, DOMAIN, kinds=[KIND])


async def async_first_grants(hass: HomeAssistant) -> None:
    """Once, on a new install (or an update from before grants): admins and automations see and
    change everything, what Shoebox allowed before; nobody else sees anything until it is shared.
    Grants removed later stay removed."""
    access = access_of(hass, DOMAIN)
    if not access.stored:
        await access.async_set(EVERY_FOLDER, [(ADMINS, CHANGE), (AUTOMATIONS, CHANGE)])
