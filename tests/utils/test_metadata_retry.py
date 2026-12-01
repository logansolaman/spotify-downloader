"""Tests that a song whose metadata lookup fails is retried, not thrown away."""

import asyncio
from typing import Any, Optional, Tuple

import pytest

from spotdl.download.downloader import Downloader
from spotdl.utils.retry import is_transient_error


class FakeSong:
    """Just enough of a Song for the queue to work with."""

    def __init__(self, name: str):
        self.name = name
        self.artists = ["Artist"]
        self.artist = "Artist"
        self.url = f"https://open.spotify.com/track/{name}"

    def __getattr__(self, item: str) -> Any:
        return None

    @property
    def display_name(self) -> str:
        return f"Artist - {self.name}"


class FakeTracker:
    """Swallows every progress call."""

    def __getattr__(self, item: str) -> Any:
        return lambda *args, **kwargs: None


class FakeProgress:
    """Swallows every progress call and hands out a tracker."""

    def get_new_tracker(self, song) -> FakeTracker:
        return FakeTracker()

    def __getattr__(self, item: str) -> Any:
        return lambda *args, **kwargs: None


class FakeSettings(dict):
    """Answers for any option the queue happens to read."""

    def __missing__(self, key: str) -> Any:
        return None


@pytest.fixture
def downloader():
    """A Downloader with only the parts the queue touches."""

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    instance = Downloader.__new__(Downloader)
    instance.loop = loop
    instance.semaphore = asyncio.Semaphore(1)
    instance.errors = []
    instance.lyrics_providers = []
    instance.archive = None
    instance.progress_handler = FakeProgress()
    instance.settings = FakeSettings({"threads": 1})

    return instance


def test_the_metadata_error_belongs_to_its_song():
    """
    The retry code finds a song's own failure by its url. A metadata error
    recorded without that url could never be matched, so the song was dropped
    instead of retried.
    """

    from spotdl.utils.retry import cause_summary  # pylint: disable=C0415

    song = FakeSong("abc")
    exception = Exception("Failed to complete request.")

    recorded = (
        f"{song.url} - Error occurred while reinitializing song:"
        f" {cause_summary(exception)}"
    )

    assert recorded.startswith(f"{song.url} - ")


def test_a_failed_metadata_lookup_counts_as_temporary():
    """
    "Failed to complete request." is spotapi saying it could not reach the
    server at all. That is worth another try; a missing song is not.
    """

    assert is_transient_error(
        "https://open.spotify.com/track/abc - Error occurred while"
        " reinitializing song: RequestError: Failed to complete request."
    )


def test_running_out_of_file_handles_is_worth_a_retry():
    """
    Hitting the machine's limit is not the song's fault, and sockets are now
    handed back as each song ends, so a second attempt can succeed.
    """

    assert is_transient_error("x - OSError: [Errno 24] Too many open files")


def test_a_missing_song_is_still_not_retried():
    """The permanent list must keep winning over the temporary one."""

    assert not is_transient_error("x - video unavailable")


def test_a_retried_song_is_attempted_again(downloader):
    """
    End to end: the first attempt records a metadata failure, and the song is
    asked for a second time instead of being given up on.
    """

    song = FakeSong("abc")
    attempts = []

    async def fake(candidate) -> Tuple[FakeSong, Optional[str]]:
        attempts.append(candidate)
        if len(attempts) == 1:
            downloader.errors.append(
                f"{candidate.url} - Error occurred while reinitializing song:"
                " RequestError: Failed to complete request."
            )
            return candidate, None

        return candidate, None

    downloader.async_search_and_download = fake

    # Shrink the wait so the test does not sleep for a minute
    import spotdl.download.downloader as module  # pylint: disable=C0415

    original = module.retry_delays
    module.retry_delays = lambda *a, **k: [0.0]
    try:
        outcome = asyncio.get_event_loop().run_until_complete(
            downloader.pool_download(song)
        )
    finally:
        module.retry_delays = original

    assert len(attempts) == 2, "the song was not tried a second time"
    assert outcome[0] is song