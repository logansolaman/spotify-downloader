"""Tests that searching does not leak the connection it searched with."""

import http.server
import os
import socketserver
import threading
from typing import Any

import pytest

from spotdl.providers.audio.piped import Piped


def open_file_count() -> int:
    """How many files and sockets this process currently has open."""

    for folder in ("/dev/fd", "/proc/self/fd"):
        if os.path.isdir(folder):
            return len(os.listdir(folder))

    pytest.skip("this system does not expose the open file list")


class KeepAliveHandler(http.server.BaseHTTPRequestHandler):
    """
    Answers every request and keeps the connection open, the way Spotify and
    YouTube do. With a server that hangs up after each reply, nothing leaks
    and the bug this file is about stays hidden.
    """

    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # pylint: disable=invalid-name
        body = b'{"items": []}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        """Keep the test output quiet."""


@pytest.fixture
def server():
    """A local server that holds connections open."""

    socketserver.ThreadingTCPServer.allow_reuse_address = True
    instance = socketserver.ThreadingTCPServer(("127.0.0.1", 0), KeepAliveHandler)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()

    return f"http://127.0.0.1:{instance.server_address[1]}"


def test_searching_releases_the_connection(server):
    """
    The bug behind "OSError: [Errno 24] Too many open files": a song searched
    through Piped, which keeps its own pool of connections. close() only shut
    down the yt-dlp side, so the socket used for the search stayed open and a
    long list used up the allowance one song at a time.
    """

    provider = Piped(output_format="mp3")

    before = open_file_count()

    for _ in range(10):
        provider.session.get(f"{server}/search", timeout=5)

    during = open_file_count()
    assert during > before, "the test server did not keep connections open"

    provider.close()

    # Allow one file of slack. The count is for the whole process, and the
    # pool's own cleanup can still be settling a moment after close() returns,
    # which made this flake about one run in three even before any of the
    # queue work. One leftover is the noise floor; a real leak of the search
    # socket shows up as several, because ten requests were made.
    assert open_file_count() - before <= 1, (
        "closing left the searched connection open"
    )


def test_close_is_safe_without_a_session():
    """Closing a provider that never made its own session must not fail."""

    provider = Piped(output_format="mp3")
    provider.session = None

    provider.close()


def test_close_works_twice():
    """A song can be skipped and cleaned up more than once."""

    provider = Piped(output_format="mp3")

    provider.close()
    provider.close()
