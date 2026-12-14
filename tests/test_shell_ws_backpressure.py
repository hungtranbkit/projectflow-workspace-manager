"""Per-viewer bound on queued shell WebSocket sends (Codex review P1, #130)."""
import asyncio
import threading
import time

from app.shell_routes import BoundedSender


def _loop_in_thread():
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    return loop, t


def _stop(loop, t):
    loop.call_soon_threadsafe(loop.stop)
    t.join(timeout=5)


def test_stalled_viewer_is_disconnected_and_pending_stays_bounded():
    loop, t = _loop_in_thread()
    stall = asyncio.Event()
    closes = []

    async def stalled_send():
        await stall.wait()  # a viewer that never reads

    async def close():
        closes.append(1)

    try:
        sender = BoundedSender(loop, close, limit=8)
        results = [sender.submit(stalled_send) for _ in range(50)]
        time.sleep(0.2)
        assert results[:8] == [True] * 8
        assert not any(results[8:])
        assert sender.pending == 8  # never grows past the limit
        assert sender.overflowed
        assert closes == [1]  # closed exactly once
    finally:
        loop.call_soon_threadsafe(stall.set)
        time.sleep(0.1)
        _stop(loop, t)


def test_reading_viewer_drains_and_never_overflows():
    loop, t = _loop_in_thread()
    sent = []

    async def close():
        raise AssertionError("must not close a reading viewer")

    try:
        sender = BoundedSender(loop, close, limit=4)
        for i in range(200):
            async def send(i=i):
                sent.append(i)
            while not sender.submit(send):
                assert not sender.overflowed
            while sender.pending >= 4:
                time.sleep(0.001)
        deadline = time.time() + 5
        while sender.pending and time.time() < deadline:
            time.sleep(0.01)
        assert sender.pending == 0
        assert not sender.overflowed
        assert sorted(sent) == list(range(200))
    finally:
        _stop(loop, t)
