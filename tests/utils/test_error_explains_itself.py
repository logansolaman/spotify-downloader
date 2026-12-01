"""Tests that a failed download says WHY it failed."""

import logging
from typing import Any, List

import pytest

import spotdl.download.progress_handler as progress_handler
from spotdl.providers.audio.base import AudioProviderError
from spotdl.utils.retry import cause_summary


class ExtractorError(Exception):
    """Stands in for the error yt-dlp raises underneath."""


def wrapped(failure: Exception) -> AudioProviderError:
    """Wrap a real failure the way the downloader does."""

    try:
        try:
            raise failure
        except Exception as inner:  # pylint: disable=broad-except
            raise AudioProviderError(
                "YT-DLP download error - "
                "https://music.youtube.com/watch?v=VFTxxlgLdJE"
            ) from inner
    except AudioProviderError as error:
        return error


@pytest.fixture
def captured():
    """Collect what the song tracker logs."""

    records: List[str] = []

    class Collect(logging.Handler):
        """Keeps each message."""

        def emit(self, record: logging.LogRecord) -> None:
            records.append(record.getMessage())

    handler = Collect()
    progress_handler.logger.addHandler(handler)
    previous = progress_handler.logger.level
    progress_handler.logger.setLevel(logging.INFO)
    progress_handler.logger.propagate = False

    return records


def tracker():
    """A song tracker that does not need a screen."""

    instance = progress_handler.SongTracker.__new__(progress_handler.SongTracker)
    instance.update = lambda *args, **kwargs: None
    instance.progress = 0

    return instance


def test_the_error_message_is_not_empty_of_reason():
    """
    The person's question: why did this song fail? The message they saw was
    only "YT-DLP download error - <url>", which answers nothing. The reason
    lives in the wrapped error and must be shown.
    """

    error = wrapped(ExtractorError("Sign in to confirm you're not a bot"))

    summary = cause_summary(error)

    assert "YT-DLP download error" in summary
    assert "not a bot" in summary, "the reason was dropped"


def test_the_reason_reaches_the_log(captured):
    """End to end: what the tracker writes contains the reason."""

    error = wrapped(ExtractorError("HTTP Error 403: Forbidden"))

    tracker().notify_error("traceback text", error, True)

    assert captured, "nothing was logged"
    joined = " ".join(captured)
    assert "403" in joined, f"the reason was dropped: {joined}"


def test_a_plain_message_is_never_used_as_the_only_output(captured):
    """The logged line is not just the class name and the url."""

    error = wrapped(ExtractorError("Requested format is not available"))

    tracker().notify_error("traceback text", error, True)

    joined = " ".join(captured)
    assert "AudioProviderError" in joined
    assert "format is not available" in joined


def test_an_error_without_a_cause_still_reads():
    """An error with nothing underneath must not print a bare "(caused by:)".

    This is the shape cause_summary produces, so it is checked directly.
    """

    plain = AudioProviderError("No metadata found for the provided url x")

    summary = cause_summary(plain)

    assert summary.startswith("AudioProviderError:")
    assert summary.endswith("x")
    assert "caused by" not in summary
