"""Tests for waiting and retrying when YouTube refuses a request for now."""

import asyncio
from typing import Any, List

import pytest

import spotdl.utils.retry as retry_module
from spotdl.download.downloader import Downloader
from spotdl.utils.retry import (
    cause_summary,
    is_transient_error,
    retry_delays,
)


class FakeSong:
    """Just enough of a song for pool_download to work with."""

    def __init__(self, url: str = "https://open.spotify.com/track/a"):
        self.url = url
        self.name = "Test Song"
        self.artists = ["Test Artist"]
        self.artist = "Test Artist"
        self.display_name = "Test Artist - Test Song"


def make_downloader(errors: List[str]) -> Downloader:
    """A downloader with a real semaphore but no other setup."""

    downloader = Downloader.__new__(Downloader)
    downloader.semaphore = asyncio.Semaphore(4)
    downloader.errors = errors

    return downloader


@pytest.fixture()
def quick_retry(monkeypatch):
    """Keep the pauses short so tests do not really wait a minute."""

    monkeypatch.setattr(retry_module, "TRANSIENT_RETRY_DELAY", 0.0)


def test_rate_limit_errors_are_worth_retrying():
    """YouTube's "not now" answers are recognised."""

    assert is_transient_error("song - AudioProviderError: 429 Too Many Requests")
    assert is_transient_error("song - Sign in to confirm you're not a bot")
    assert is_transient_error("song - HTTP Error 503: Service Unavailable")
    assert is_transient_error("song - The read operation timed out")


def test_permanent_errors_are_not_retried():
    """A video that is gone stays gone: waiting cannot help."""

    assert not is_transient_error("song - Video unavailable")
    assert not is_transient_error("song - Private video")
    assert not is_transient_error(
        "song - LookupError: No results found for song: Test"
    )
    assert not is_transient_error("song - Sign in to confirm your age")


def test_the_real_cause_is_found_under_a_general_message():
    """The downloader wraps the useful error, so its cause is read too."""

    class Wrapped(Exception):
        pass

    wrapped = Wrapped("YT-DLP download error - https://youtube.com/watch?v=x")
    wrapped.__cause__ = Wrapped("HTTP Error 429: Too Many Requests")

    assert is_transient_error(cause_summary(wrapped))
    assert is_transient_error(wrapped)

    summary = cause_summary(wrapped)
    assert "YT-DLP download error" in summary
    assert "429" in summary


def test_retry_delays_wait_about_a_minute_then_longer():
    """The first pause is about a minute, and later pauses grow."""

    delays = retry_delays(attempts=3, base_delay=60.0, backoff=2.0)

    assert delays == [60.0, 120.0]


def test_a_rate_limited_song_is_retried_until_it_works(quick_retry):
    """A song YouTube refused is tried again and then downloads."""

    errors: List[str] = []
    downloader = make_downloader(errors)
    attempts = {"count": 0}

    async def flaky(song: Any):
        attempts["count"] += 1
        if attempts["count"] < 3:
            errors.append(f"{song.url} - AudioProviderError: 429 Too Many Requests")
            return song, None

        return song, "/tmp/song.mp3"

    downloader.async_search_and_download = flaky

    song, path = asyncio.run(downloader.pool_download(FakeSong()))

    assert attempts["count"] == 3
    assert path == "/tmp/song.mp3"
    # The failed attempts do not count as failed songs afterwards
    assert errors == []


def test_a_song_that_keeps_failing_is_tried_a_limited_number_of_times(quick_retry):
    """Retrying stops after the allowed attempts, and the failure is kept once."""

    errors: List[str] = []
    downloader = make_downloader(errors)
    attempts = {"count": 0}

    async def always_limited(song: Any):
        attempts["count"] += 1
        errors.append(f"{song.url} - AudioProviderError: 429 Too Many Requests")
        return song, None

    downloader.async_search_and_download = always_limited

    song, path = asyncio.run(downloader.pool_download(FakeSong()))

    assert path is None
    assert attempts["count"] == retry_module.TRANSIENT_RETRY_ATTEMPTS
    assert len(errors) == 1


def test_a_permanent_failure_is_tried_only_once(quick_retry):
    """A dead video is not retried, so it costs no waiting at all."""

    errors: List[str] = []
    downloader = make_downloader(errors)
    attempts = {"count": 0}

    async def dead(song: Any):
        attempts["count"] += 1
        errors.append(f"{song.url} - AudioProviderError: Video unavailable")
        return song, None

    downloader.async_search_and_download = dead

    _, path = asyncio.run(downloader.pool_download(FakeSong()))

    assert path is None
    assert attempts["count"] == 1


def test_one_song_retrying_does_not_disturb_another(quick_retry):
    """Two songs downloading at once keep their own errors."""

    errors: List[str] = []
    downloader = make_downloader(errors)
    attempts = {"a": 0, "b": 0}

    async def both(song: Any):
        attempts[song.url] += 1

        if song.url == "a" and attempts["a"] < 2:
            errors.append("a - AudioProviderError: 429 Too Many Requests")
            return song, None

        if song.url == "b":
            errors.append("b - AudioProviderError: Video unavailable")
            return song, None

        return song, "/tmp/a.mp3"

    downloader.async_search_and_download = both

    async def main():
        return await asyncio.gather(
            downloader.pool_download(FakeSong("a")),
            downloader.pool_download(FakeSong("b")),
        )

    (_, path_a), (_, path_b) = asyncio.run(main())

    assert path_a == "/tmp/a.mp3"
    assert path_b is None
    assert attempts == {"a": 2, "b": 1}
    # Only the genuinely dead song is reported
    assert [error for error in errors if error.startswith("b - ")]
    assert [error for error in errors if error.startswith("a - ")] == []


def test_a_skipped_song_is_not_retried(quick_retry):
    """A song skipped without any error (already downloaded) is left alone."""

    errors: List[str] = []
    downloader = make_downloader(errors)
    attempts = {"count": 0}

    async def skipped(song: Any):
        attempts["count"] += 1
        return song, None

    downloader.async_search_and_download = skipped

    asyncio.run(downloader.pool_download(FakeSong()))

    assert attempts["count"] == 1
