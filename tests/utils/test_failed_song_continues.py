"""Tests that one bad song never stops the songs after it."""

import asyncio
from typing import Any, List, Optional, Tuple

import pytest

from spotdl.download.downloader import Downloader
from spotdl.providers.audio.base import AudioProviderError


class FakeSong:
    """Just enough of a Song for the queue to work with."""

    def __init__(self, name: str):
        self.name = name
        self.artists = ["Artist"]
        self.artist = "Artist"
        self.url = f"https://example.invalid/{name}"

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
        if key == "fetch_albums":
            return False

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
    instance.settings = FakeSettings({"threads": 1, "archive": None})

    return instance


def test_one_failing_song_does_not_stop_the_rest(downloader):
    """
    The person's complaint: after a failure it was "not trying to skip to next
    song". A single song that raised used to cancel every song after it.
    """

    songs = [FakeSong("one"), FakeSong("bad"), FakeSong("two"), FakeSong("three")]

    async def fake(song) -> Tuple[FakeSong, Optional[str]]:
        if song.name == "bad":
            raise AudioProviderError("YT-DLP download error -")

        return song, None

    downloader.async_search_and_download = fake

    results = downloader.download_multiple_songs(songs)

    assert len(results) == len(songs), "some songs were abandoned"
    assert len(downloader.errors) == 1
    assert "YT-DLP download error" in downloader.errors[0]


def test_the_failure_is_recorded_against_the_right_song(downloader):
    """The recorded error names the song that actually failed."""

    songs = [FakeSong("good"), FakeSong("bad")]

    async def fake(song):
        if song.name == "bad":
            raise AudioProviderError("boom")

        return song, None

    downloader.async_search_and_download = fake

    downloader.download_multiple_songs(songs)

    assert len(downloader.errors) == 1
    assert songs[1].url in downloader.errors[0]


def test_every_song_failing_is_reported_not_raised(downloader):
    """A list where everything fails must end, not crash."""

    songs = [FakeSong("a"), FakeSong("b")]

    async def fake(song):
        raise AudioProviderError("nope")

    downloader.async_search_and_download = fake

    results = downloader.download_multiple_songs(songs)

    assert len(results) == len(songs)
    assert len(downloader.errors) == len(songs)


def test_unexpected_errors_are_contained_too(downloader):
    """Not just known provider errors: any surprise stays with its song."""

    songs = [FakeSong("ok"), FakeSong("weird")]

    async def fake(song):
        if song.name == "weird":
            raise ValueError("something unexpected")

        return song, None

    downloader.async_search_and_download = fake

    results = downloader.download_multiple_songs(songs)

    assert len(results) == len(songs)
    assert len(downloader.errors) == 1
