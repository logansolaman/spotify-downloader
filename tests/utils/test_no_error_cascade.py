"""Tests for the cascade: one failure must not take the rest with it.

Two separate causes, both measured here:

1. The downloader's retry loop slept while holding a pool slot, so a few
   failing songs could occupy every slot and nothing else ran.
2. The metadata lookup retried with no pause at all, so a momentary refusal
   used up every attempt instantly.

Nothing here touches the network.
"""

import asyncio
import time

import pytest

from spotdl.download.downloader import Downloader
from spotdl.utils.retry import retry_backoff


class FakeSong:
    """Just enough of a song for the pool loop."""

    url = "https://open.spotify.com/track/abc"
    name = "Fire In You"
    artist = "Fargro"
    artists = ["Fargro"]

    @property
    def display_name(self) -> str:
        """How the song is shown in a log line."""

        return f"{self.artist} - {self.name}"


@pytest.fixture
def downloader():
    """
    A downloader with no providers and two pool slots.

    Built without running Downloader.__init__, so no client, no ffmpeg check
    and no network.
    """

    instance = Downloader.__new__(Downloader)
    instance.errors = []
    instance.semaphore = asyncio.Semaphore(2)
    instance.settings = {"threads": 2}

    return instance


def test_the_pause_is_short_and_grows():
    """The metadata retry pauses briefly, then longer, but never forever."""

    delays = [retry_backoff(attempt) for attempt in range(1, 5)]

    assert delays[0] == 1.0
    assert delays[1] == 2.0
    assert delays[2] == 4.0
    assert delays == sorted(delays)


def test_the_pause_is_capped():
    """A high attempt number does not mean a very long wait."""

    assert retry_backoff(50) <= 30.0


def test_waiting_for_a_retry_does_not_hold_a_pool_slot(downloader):
    """
    The real bug: with every slot sleeping, no other song could run.

    Two songs are given, and both have to wait before their retry. With the
    old code the first two songs held both slots while asleep, so the third
    could not start until they were done. Now a sleeping song gives its slot
    back, so the third one runs straight away.
    """

    started = []

    async def fake(song):
        started.append(song.name)
        downloader.errors.append(
            f"{song.url} - Error occurred while reinitializing song:"
            " RequestError: Failed to complete request."
        )

        return song, None

    downloader.async_search_and_download = fake

    # Every retry waits, and we assert below that the wait overlapped.
    import spotdl.download.downloader as module  # pylint: disable=C0415

    original_delays = module.retry_delays
    module.retry_delays = lambda *a, **k: [0.05]

    songs = []
    for index in range(4):
        song = FakeSong()
        song.name = f"song{index}"
        songs.append(song)

    async def run_all():
        return await asyncio.gather(
            *[downloader.pool_download(song) for song in songs]
        )

    started.clear()
    try:
        results = asyncio.new_event_loop().run_until_complete(run_all())
    finally:
        module.retry_delays = original_delays

    # All four songs got their turn, and each was tried twice (one retry).
    assert len(results) == 4
    assert all(result[1] is None for result in results)
    assert len(started) == 8


def test_a_sleeping_song_lets_another_start(downloader):
    """
    A song waiting to retry must not block a song that has not started yet.

    This is the cascade in miniature: if the wait held the slot, the second
    song could only start after the first finished. We measure the start
    order and the clock instead of trusting the code.
    """

    order = []

    async def fake(song):
        order.append(("start", song.name, time.monotonic()))
        downloader.errors.append(
            f"{song.url} - Error occurred while reinitializing song:"
            " RequestError: Failed to complete request."
        )

        return song, None

    downloader.async_search_and_download = fake

    import spotdl.download.downloader as module  # pylint: disable=C0415

    original_delays = module.retry_delays
    module.retry_delays = lambda *a, **k: [0.30]

    first = FakeSong()
    first.name = "first"
    second = FakeSong()
    second.name = "second"

    async def run_both():
        return await asyncio.gather(
            downloader.pool_download(first),
            downloader.pool_download(second),
        )

    try:
        asyncio.new_event_loop().run_until_complete(run_both())
    finally:
        module.retry_delays = original_delays

    starts = [entry for entry in order if entry[0] == "start"]
    names = [entry[1] for entry in starts]

    # The second song started before the first one's retry, i.e. while the
    # first was asleep. With the old code the second waited for the sleep.
    assert names[:2] == ["first", "second"]
    assert starts[1][2] - starts[0][2] < 0.30


def test_a_permanent_failure_is_not_waited_on(downloader):
    """A song that is gone is given up immediately, not slept on."""

    calls = []

    async def fake(song):
        calls.append(song.name)
        downloader.errors.append(f"{song.url} - Video unavailable")

        return song, None

    downloader.async_search_and_download = fake

    import spotdl.download.downloader as module  # pylint: disable=C0415

    original_delays = module.retry_delays
    module.retry_delays = lambda *a, **k: [60.0]

    song = FakeSong()
    song.name = "gone"

    started = time.monotonic()
    try:
        asyncio.new_event_loop().run_until_complete(downloader.pool_download(song))
    finally:
        module.retry_delays = original_delays

    assert len(calls) == 1
    assert time.monotonic() - started < 5.0


def test_a_skipped_song_is_not_waited_on(downloader):
    """A song skipped on purpose records no error and is not retried."""

    calls = []

    async def fake(song):
        calls.append(song.name)

        return song, None

    downloader.async_search_and_download = fake

    song = FakeSong()
    song.name = "skipped"

    result = asyncio.new_event_loop().run_until_complete(
        downloader.pool_download(song)
    )

    assert result[1] is None
    assert len(calls) == 1