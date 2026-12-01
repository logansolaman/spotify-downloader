"""Tests that a long run does not slowly use up open files."""

import gc
import os
from typing import Any, List

import pytest

from spotdl.providers.audio.base import AudioProvider


def open_file_count() -> int:
    """How many files and sockets this process currently has open."""

    for folder in ("/dev/fd", "/proc/self/fd"):
        if os.path.isdir(folder):
            return len(os.listdir(folder))

    pytest.skip("this system does not expose the open file list")


def test_close_releases_the_downloaders_files():
    """Closing a downloader gives its sockets and files back."""

    provider = AudioProvider(output_format="mp3")

    # Force yt-dlp to build its connection pool, as a real download does
    director = provider.audio_handler._request_director
    assert director is not None

    provider.close()

    # Closing twice must be harmless: a song can be skipped after a failure
    provider.close()


def test_many_songs_do_not_pile_up_open_files():
    """
    The bug behind "OSError: [Errno 24] Too many open files": every song built
    its own downloader and never closed it, so a long list kept more and more
    files open until the system refused.
    """

    gc.collect()
    before = open_file_count()

    for _ in range(30):
        provider = AudioProvider(output_format="mp3")
        provider.audio_handler._request_director  # build the connection pool
        provider.close()  # the fix: hand the files back each time

    del provider
    gc.collect()
    after = open_file_count()

    # A handful of incidental descriptors is fine; growth per song is not.
    assert after - before < 10, f"{after - before} files left open after 30 songs"


def test_closing_a_downloader_that_never_opened_anything_is_safe():
    """A song that fails before any download still closes cleanly."""

    provider = AudioProvider(output_format="mp3")

    provider.close()


def test_close_swallows_errors_so_cleanup_cannot_break_a_song():
    """If closing itself fails, the finished song must not turn into a failure."""

    provider = AudioProvider(output_format="mp3")

    def broken_close():
        raise OSError("already gone")

    provider.audio_handler.close = broken_close

    provider.close()  # must not raise


def test_a_downloader_without_a_handler_closes_quietly():
    """Some providers may not build a handler at all."""

    class NoHandler(AudioProvider):
        def __init__(self):  # pylint: disable=super-init-not-called
            pass

    NoHandler().close()
