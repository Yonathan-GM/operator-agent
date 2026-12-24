"""The one way to write to the world: WorldGate.write.

Before every write it checks the stop flag and records the idempotency key in send_ledger, in
one transaction (Store.begin_write). A key that is already done returns its stored result; a key
whose outcome is unknown (a crash or an error mid-call) is refused, because sending again could
repeat it: the caller must first look in the world whether it happened.
"""
import asyncio
import json
from collections import defaultdict
from collections.abc import Awaitable, Callable

from .store import Store


class Stopped(Exception):
    """The run is stopped (or unknown): the write was not made."""


class WriteUncertain(Exception):
    """This key was sent before and its outcome is not known: the write was not repeated."""


class NotDone(Exception):
    """Raised by `call` when the world surely did NOT do the write: the key may be used again."""


class WorldGate:
    def __init__(self, store: Store):
        self.store = store
        self._on_the_wire: dict[str, set[asyncio.Future]] = defaultdict(set)

    async def write(self, run_id: str, tool: str, args: dict, idempotency_key: str,
                    call: Callable[[str, dict], Awaitable], *, repeat_safe: bool = False):
        """Makes the write with `await call(tool, args)`, at most once per key.

        repeat_safe: the world itself deduplicates on this key, so a write whose outcome is
        unknown is sent again under the same key instead of refused."""
        verdict, row = self.store.begin_write(run_id, idempotency_key, tool, args, repeat_safe)
        if verdict == "stopped":
            raise Stopped(f"run {run_id} is stopped: {tool} not sent")
        if verdict == "exists":
            if row["state"] == "done":
                return json.loads(row["result"])
            raise WriteUncertain(f"{tool} with this key is {row['state']}")
        finished = asyncio.get_running_loop().create_future()
        self._on_the_wire[run_id].add(finished)
        try:
            try:
                result = await call(tool, args)
            except NotDone:
                self.store.end_write(run_id, idempotency_key, "refused")
                raise
            except BaseException:
                self.store.end_write(run_id, idempotency_key, "unknown")
                raise
            self.store.end_write(run_id, idempotency_key, "done", result)
            return result
        finally:
            self._on_the_wire[run_id].discard(finished)
            finished.set_result(None)

    async def settle(self, run_id: str, timeout: float) -> None:
        """Waits for the writes already on the wire to end."""
        waiting = list(self._on_the_wire[run_id])
        if waiting:
            await asyncio.wait(waiting, timeout=timeout)
