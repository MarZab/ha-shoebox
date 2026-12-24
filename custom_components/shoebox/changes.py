"""Changes to files, one after the other where they touch the same path.

An edit reads a file and replaces it, so another edit, a move or a delete of the same file in
between would be lost or undone. A change names the paths it touches; it waits for every earlier
change to the same path, to a folder above it or to something below it. Only changes that are
running or waiting are kept. This module does not import Home Assistant.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable


def _overlap(a: str, b: str) -> bool:
    return a == b or a.startswith(f"{b}/") or b.startswith(f"{a}/")


class Changes:
    def __init__(self) -> None:
        self._running: dict[asyncio.Future[None], tuple[str, ...]] = {}

    async def start(self, *paths: str) -> Callable[[], None]:
        """Wait until these canonical paths are free; call what it returns when the change ended.

        Each change waits only for earlier ones, so none can wait for each other."""
        before = [
            done
            for done, held in self._running.items()
            if any(_overlap(a, b) for a in held for b in paths)
        ]
        mine = asyncio.get_running_loop().create_future()
        self._running[mine] = paths

        def end() -> None:
            del self._running[mine]
            mine.set_result(None)

        try:
            if before:
                await asyncio.wait(before)
        except BaseException:
            end()
            raise
        return end

    async def wait(self) -> None:
        """Until no change is running or waiting."""
        while self._running:
            await asyncio.wait(list(self._running))
