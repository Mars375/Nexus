"""`barrier_hook` (readback_support): `release()` is safe in any order with the frame, so a test
that fails before the hook is reached fails cleanly instead of masking itself or hanging."""

import asyncio

from readback_support import barrier_hook


def test_release_before_the_hook_runs_does_not_raise():
    _hook, _entered, release = barrier_hook()
    release()


def test_a_hook_arriving_after_release_returns_at_once():
    hook, entered, release = barrier_hook()
    release()

    async def arrive():
        return await asyncio.wait_for(hook(None, {}), 2)

    assert asyncio.run(arrive()) is False and entered.is_set()


def test_the_hook_blocks_until_release():
    hook, entered, release = barrier_hook()

    async def scenario():
        task = asyncio.create_task(hook(None, {}))
        while not entered.is_set():
            await asyncio.sleep(0)
        await asyncio.sleep(0.05)
        assert not task.done()  # held at the barrier
        release()  # from the loop's own thread here; the route tests call it from another
        assert await asyncio.wait_for(task, 2) is False

    asyncio.run(scenario())
