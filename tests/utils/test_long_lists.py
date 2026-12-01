"""Tests for fetching long lists (big artist discographies) without losing entries."""

from typing import Any, Dict, List

import pytest

import spotdl.utils.spotify as spotify_module
from spotdl.utils.spotify import (
    all_artist_albums,
    call_with_retries,
    is_rate_limit_error,
)


class FakeArtist:
    """
    Stands in for spotapi.Artist().

    `paginate_artist_discography` yields pages of release groups; each group
    holds one or more releases, and `total_count` counts groups.
    """

    def __init__(self, total_groups: int, page_cap: int = 50):
        self.total_groups = total_groups
        self.page_cap = page_cap
        self.pages: List[List[Any]] = []
        self.sections: List[str] = []

    def paginate_artist_discography(self, artist_id, /, *, section="all"):
        self.sections.append(section)

        offset = 0
        while True:
            self.pages.append([])  # page built below

            count = min(
                max(self.total_groups - offset, 0), self.page_cap
            )
            prefix = section[:2]
            groups = [
                {"releases": {"items": [{"id": f"{prefix}-{offset + index}"}]}}
                for index in range(count)
            ]
            self.pages[-1] = groups

            yield groups

            if count == 0:
                return

            offset += count
            if offset >= self.total_groups:
                return


class FakeAlbumClient:
    """Serves album objects by id and records which ids were fetched."""

    def __init__(self):
        self.album_ids: List[str] = []

    def album(self, album_id, *args, **kwargs):
        self.album_ids.append(album_id)
        return {
            "id": album_id,
            "name": album_id,
            "external_urls": {
                "spotify": f"https://open.spotify.com/album/{album_id}"
            },
        }


SECTIONS = ("albums", "singles", "compilations")


@pytest.fixture()
def free_client(monkeypatch):
    """Use the free-client path, with fake album lookups and no real requests."""

    monkeypatch.setattr(
        spotify_module.SpotifyClient, "is_using_official_api", lambda: False
    )
    return FakeAlbumClient()


def use_artist(monkeypatch, fake):
    """Point the free client's artist lookup at a fake."""

    monkeypatch.setattr("spotapi.Artist", lambda *a, **k: fake)


def test_discography_longer_than_one_page_is_fetched_entirely(
    monkeypatch, free_client
):
    """
    An artist with more releases than one page yields every release, not just
    the first page: this is what broke long artist downloads before.
    """

    fake = FakeArtist(total_groups=120)
    use_artist(monkeypatch, fake)

    albums = all_artist_albums(free_client, "https://open.spotify.com/artist/abc")

    assert len(albums) == 3 * 120
    assert len(set(free_client.album_ids)) == 3 * 120
    # More than one page per section was read
    assert len(fake.pages) == 3 * 3


def test_discography_of_51_releases_is_not_cut_at_fifty(monkeypatch, free_client):
    """51 releases must all come back: one page alone would only give 50."""

    fake = FakeArtist(total_groups=51)
    use_artist(monkeypatch, fake)

    albums = all_artist_albums(free_client, "spotify:artist:abc")

    assert len(albums) == 3 * 51


def test_exactly_one_page_does_not_loop(monkeypatch, free_client):
    """A discography that fits one page is read with one page per section."""

    fake = FakeArtist(total_groups=25)
    use_artist(monkeypatch, fake)

    all_artist_albums(free_client, "spotify:artist:abc")

    assert len(fake.pages) == 3


def test_empty_discography_returns_nothing(monkeypatch, free_client):
    """An artist with no releases gives no albums and stops."""

    fake = FakeArtist(total_groups=0)
    use_artist(monkeypatch, fake)

    assert all_artist_albums(free_client, "spotify:artist:abc") == []


def test_duplicate_releases_are_only_fetched_once(monkeypatch, free_client):
    """The same album appearing twice is fetched once."""

    class Duplicate:
        def paginate_artist_discography(self, artist_id, /, *, section="all"):
            yield [{"releases": {"items": [{"id": "same"}]}}]
            yield [{"releases": {"items": [{"id": "same"}]}}]

    use_artist(monkeypatch, Duplicate())

    all_artist_albums(free_client, "spotify:artist:abc")

    assert free_client.album_ids == ["same"]


def test_official_client_follows_next_pages(monkeypatch):
    """With the official client, pages linked by "next" are all collected."""

    monkeypatch.setattr(
        spotify_module.SpotifyClient, "is_using_official_api", lambda: True
    )

    pages = {
        0: {"items": [{"name": "a"}] * 2, "next": "page2"},
        "page2": {"items": [{"name": "b"}] * 2, "next": "page3"},
        "page3": {"items": [{"name": "c"}] * 2, "next": False},
    }

    class Client:
        def artist_albums(self, url, limit=50, offset=0, include_groups="album"):
            return pages[0]

        def next(self, page):
            return pages[page["next"]]

    albums = all_artist_albums(Client(), "https://open.spotify.com/artist/abc")

    assert len(albums) == 6


def test_rate_limit_errors_are_recognised():
    """Rate limits look different per client; all must be caught."""

    assert is_rate_limit_error(Exception("429 Too Many Requests"))
    assert is_rate_limit_error(Exception("Status Code: 429, Response: x"))
    assert is_rate_limit_error(Exception("Too many requests"))

    assert not is_rate_limit_error(Exception("404 Not Found"))
    assert not is_rate_limit_error(ValueError("Invalid playlist URL"))


def test_call_with_retries_retries_rate_limits_then_succeeds():
    """A rate limited call is retried, waiting longer each time."""

    attempts = {"count": 0}
    slept: List[float] = []

    def flaky():
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise Exception("429 Too Many Requests")
        return "ok"

    assert call_with_retries(flaky, sleep=slept.append) == "ok"
    assert attempts["count"] == 3
    assert slept == [1.0, 2.0]


def test_call_with_retries_gives_up_after_its_attempts():
    """A permanently rate limited call eventually raises instead of hanging."""

    def always_limited():
        raise Exception("429 Too Many Requests")

    with pytest.raises(Exception):
        call_with_retries(always_limited, attempts=3, sleep=lambda _: None)


def test_call_with_retries_does_not_retry_other_errors():
    """Real problems are raised at once, not hidden behind retries."""

    attempts = {"count": 0}

    def broken():
        attempts["count"] += 1
        raise ValueError("Invalid playlist URL")

    with pytest.raises(ValueError):
        call_with_retries(broken, sleep=lambda _: None)

    assert attempts["count"] == 1
