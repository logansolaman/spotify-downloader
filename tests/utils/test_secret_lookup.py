"""Tests for the quiet login-secret lookup of the free Spotify client."""

import socket
from typing import Any, List

import pytest

import spotapi.client as spotapi_client
from spotapi.utils.logger import Logger as SpotapiLogger

from spotdl.utils.spotify import quiet_secret_lookup


@pytest.fixture
def no_dns(monkeypatch):
    """Make every network call fail the way the person's error did."""

    calls: List[str] = []

    def fail(url, *args, **kwargs):
        calls.append(url)
        raise ConnectionError(
            socket.gaierror(8, "nodename nor servname provided, or not known")
        )

    monkeypatch.setattr("requests.get", fail)
    return calls


@pytest.fixture
def fresh_secret_cache(monkeypatch):
    """Forget any remembered secret so a lookup really goes to the network."""

    def put(name: str, value: Any) -> None:
        """Set an attribute that may not exist yet."""

        if hasattr(spotapi_client, name):
            monkeypatch.setattr(spotapi_client, name, value)
        else:
            setattr(spotapi_client, name, value)

    put("_secret_cache", None)
    put("_cache_expiry", -1)
    put("_spotdl_secret_lookup_quiet", False)

    return spotapi_client


def test_the_alarming_message_is_not_shown(no_dns, fresh_secret_cache, monkeypatch):
    """
    The message says "Failed to fetch secrets" but nothing is broken: the client
    falls back to a built-in secret. It must not be printed as an error, because
    it looks like the reason a download stopped.
    """

    shown: List[str] = []
    monkeypatch.setattr(
        SpotapiLogger, "error", staticmethod(lambda s, **e: shown.append(s))
    )

    quiet_secret_lookup()

    version, secret = spotapi_client.get_latest_totp_secret()

    assert version  # a usable fallback came back
    assert secret
    assert shown == [], f"the warning was still printed: {shown}"


def test_other_client_errors_are_still_shown(no_dns, fresh_secret_cache, monkeypatch):
    """Only this one message is silenced; real errors must still be reported."""

    shown: List[str] = []
    monkeypatch.setattr(
        SpotapiLogger, "error", staticmethod(lambda s, **e: shown.append(s))
    )

    quiet_secret_lookup()

    SpotapiLogger.error("Something else went wrong", detail="x")

    assert shown == ["Something else went wrong"]


def test_a_failed_lookup_is_only_attempted_once(no_dns, fresh_secret_cache):
    """
    The bug behind "not trying to skip to next song?": the failure was never
    remembered, so every song waited on the network again (up to five seconds
    each). After the first attempt the built-in secret must be reused.
    """

    quiet_secret_lookup()

    from spotapi.client import generate_totp  # fetches the secret itself

    for _ in range(6):
        code, version = generate_totp()
        assert code

    assert len(no_dns) == 1, f"went to the network {len(no_dns)} times, expected 1"


def test_calling_it_twice_is_harmless(no_dns, fresh_secret_cache):
    """It runs from SpotiflyClient.init, which may be called more than once."""

    quiet_secret_lookup()
    quiet_secret_lookup()

    version, secret = spotapi_client.get_latest_totp_secret()

    assert version
    assert secret


def test_a_working_lookup_still_uses_the_network(monkeypatch, fresh_secret_cache):
    """When the server IS reachable, the real secret must still be used."""

    class Response:
        ok = True

        @staticmethod
        def json() -> Any:
            return {"70": [1, 2, 3]}

    monkeypatch.setattr("requests.get", lambda *a, **k: Response())

    quiet_secret_lookup()

    version, secret = spotapi_client.get_latest_totp_secret()

    assert int(version) == 70
    assert list(secret) == [1, 2, 3]
