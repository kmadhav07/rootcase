"""Enough threads for every request, so that nobody queues where nothing is recorded."""

import anyio.to_thread

# The load brings 10 customers a second, and each leaves after at most 40 seconds. A
# thread that is not needed is never started.
AT_ONCE = 400


async def allow_many() -> None:
    """Call it when a service starts. The normal limit is 40."""
    anyio.to_thread.current_default_thread_limiter().total_tokens = AT_ONCE
