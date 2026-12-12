"""Work done for a browser tab, in the background - and what happens when the tab goes.

NiceGUI cancels a tab's running tasks when the tab is closed or reloaded, and its
``run.io_bound`` then returns None in place of raising (an interim shape, its 4.0 raises). A
caller that stores the answer stored None: 2026-10-21 - a second ``kcs ui`` tab opened,
the first one closed while its full scan ran, and the dashboard's data became None
("TypeError: 'NoneType' object is not subscriptable", and nothing scanned again).

``io_bound`` here raises ``asyncio.CancelledError`` in that case, so the caller's work stops
where it is and nothing half-done is kept; a None the work itself returned is passed on.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from nicegui import core, run


def cancelled() -> bool:
    """The running task was cancelled (its tab closed), or the app is stopping."""
    task = asyncio.current_task()
    return core.app.is_stopping or (task is not None and task.cancelling() > 0)


async def io_bound(callback: Callable[..., Any], *args, **kwargs) -> Any:
    """``nicegui.run.io_bound``, raising ``CancelledError`` when it was cancelled."""
    result = await run.io_bound(callback, *args, **kwargs)
    if result is None and cancelled():
        raise asyncio.CancelledError
    return result
