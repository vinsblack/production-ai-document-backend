import asyncio
import threading

import pytest

from app.core import security
from app.core.security import hash_password_async, verify_password_async

PASSWORD = "Strong-offload-password-123!"


async def test_async_password_primitives_preserve_argon2_behavior() -> None:
    encoded_hash = await hash_password_async(PASSWORD)
    assert encoded_hash.startswith("$argon2")
    assert await verify_password_async(PASSWORD, encoded_hash) is True
    assert await verify_password_async("wrong-password", encoded_hash) is False
    assert await verify_password_async(PASSWORD, "malformed-hash") is False


async def test_password_verification_runs_outside_event_loop_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event_loop_thread = threading.get_ident()
    worker_threads: list[int] = []

    def instrumented_verify(value: str, encoded_hash: str) -> bool:
        del value, encoded_hash
        worker_threads.append(threading.get_ident())
        return True

    monkeypatch.setattr(security, "verify_password", instrumented_verify)
    assert await verify_password_async(PASSWORD, "synthetic-hash") is True
    assert worker_threads
    assert worker_threads[0] != event_loop_thread


async def test_password_verification_keeps_event_loop_responsive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event_loop = asyncio.get_running_loop()
    all_started = asyncio.Event()
    arrival_lock = threading.Lock()
    release = threading.Event()
    arrivals = 0

    def controlled_verify(value: str, encoded_hash: str) -> bool:
        nonlocal arrivals
        del value, encoded_hash
        with arrival_lock:
            arrivals += 1
            if arrivals == 3:
                event_loop.call_soon_threadsafe(all_started.set)
        return release.wait(timeout=1)

    monkeypatch.setattr(security, "verify_password", controlled_verify)
    verifications = [
        asyncio.create_task(verify_password_async(PASSWORD, "synthetic-hash"))
        for _ in range(3)
    ]
    async with asyncio.timeout(1):
        await all_started.wait()

    heartbeat_observed = False

    async def heartbeat() -> None:
        nonlocal heartbeat_observed
        await asyncio.sleep(0)
        heartbeat_observed = True

    await heartbeat()
    assert heartbeat_observed is True
    assert all(verification.done() is False for verification in verifications)
    release.set()
    assert await asyncio.gather(*verifications) == [True, True, True]
