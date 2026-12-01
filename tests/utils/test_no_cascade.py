"""Tests for one failed song not poisoning the songs that follow it."""

from typing import Any, List

import pytest

from spotdl.download.downloader import Downloader
from spotdl.providers.audio.base import AudioProvider, AudioProviderError


class FakeSong:
    """Just enough of a song for search to work with."""

    def __init__(self, url: str = "https://open.spotify.com/track/a"):
        self.url = url
        self.name = "Test Song"
        self.artists = ["Test Artist"]
        self.artist = "Test Artist"
        self.display_name = "Test Artist - Test Song"


class BreakingProvider:
    """A provider that refuses to answer."""

    name = "YouTube"

    def search(self, song: Any, only_verified: bool = False):
        raise AudioProviderError("YT-DLP download error - https://youtube.com/x")


class _SilentProvider:
    """A provider that answers with nothing."""

    name = "YouTube"

    def search(self, song: Any, only_verified: bool = False):
        return None


class WorkingProvider:
    """A provider that finds the song."""

    name = "Piped"

    def search(self, song: Any, only_verified: bool = False):
        return "https://piped.example/watch/1"


def make_downloader(providers: List[Any]) -> Downloader:
    downloader = Downloader.__new__(Downloader)
    downloader.settings = {"only_verified_results": False}
    downloader.audio_providers = providers

    return downloader


def test_a_failing_provider_does_not_stop_the_others():
    """If YouTube breaks, another provider still gets a turn."""

    downloader = make_downloader([BreakingProvider(), WorkingProvider()])

    assert downloader.search(FakeSong()) == "https://piped.example/watch/1"


def test_a_provider_that_finds_nothing_still_means_no_results():
    """"Nothing found" is still reported as nothing found."""

    downloader = make_downloader([_SilentProvider()])

    with pytest.raises(LookupError):
        downloader.search(FakeSong())


def test_a_refusal_is_not_reported_as_no_results():
    """A refusal is kept as an error, so it can be waited out and retried."""

    downloader = make_downloader([BreakingProvider()])

    with pytest.raises(AudioProviderError):
        downloader.search(FakeSong())


def test_a_failed_download_clears_yt_dlps_cached_extractors():
    """
    yt-dlp reuses one extractor per site on the shared handler. A failed call
    leaves state on it, so the next song must not inherit it.
    """

    provider = AudioProvider(output_format="mp3")

    # Pretend yt-dlp cached an extractor for YouTube
    provider.audio_handler.get_info_extractor("Youtube")
    assert len(provider.audio_handler._ies_instances) == 1

    def broken(url: str, download: bool = False):
        raise RuntimeError("HTTP Error 429: Too Many Requests")

    provider.audio_handler.extract_info = broken

    with pytest.raises(AudioProviderError):
        provider.get_download_metadata("https://youtube.com/watch?v=x")

    # The stale extractor must be gone
    assert len(provider.audio_handler._ies_instances) == 0


def test_the_next_song_still_works_after_one_fails():
    """The song after a failure downloads normally."""

    provider = AudioProvider(output_format="mp3")
    calls = {"count": 0}

    def fails_once(url: str, download: bool = False):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("HTTP Error 429: Too Many Requests")

        return {"id": "ok", "view_count": 7}

    provider.audio_handler.extract_info = fails_once

    with pytest.raises(AudioProviderError):
        provider.get_download_metadata("https://youtube.com/watch?v=bad")

    data = provider.get_download_metadata("https://youtube.com/watch?v=good")

    assert data["id"] == "ok"


def test_a_missing_view_count_does_not_lose_the_song():
    """A view count only ranks results; failing to get it must not fail the song."""

    provider = AudioProvider(output_format="mp3")

    def broken(url: str, download: bool = False):
        raise RuntimeError("HTTP Error 429: Too Many Requests")

    provider.audio_handler.extract_info = broken

    assert provider.get_views("https://youtube.com/watch?v=x") == 0
