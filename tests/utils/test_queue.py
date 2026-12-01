"""Tests for the local download queue and the playlist record.

Nothing here touches the network: the queue only remembers things, and the
worker is given a stand-in downloader so the real one is never asked to fetch
anything.
"""

import json
import shutil
import tempfile
import time
from pathlib import Path

import pytest

from spotdl.utils.queue import (
    DONE,
    FAILED,
    PENDING,
    RUNNING,
    DownloadQueue,
    QueueError,
    QueueJob,
)
from spotdl.utils.queue_worker import QueueWorker, _name_from_url


class Song:
    """A song with just the address, which is all the queue reads."""

    def __init__(self, url: str):
        self.url = url


class FakeDownloader:
    """Stands in for the real downloader, handing back fixed results."""

    settings = {
        "ytm_data": False,
        "playlist_numbering": False,
        "ignore_albums": None,
        "album_type": "album",
        "playlist_retain_track_cover": False,
    }

    def __init__(self, results=None, fail=False):
        self.results = results or []
        self.fail = fail
        self.closed = False

    def download_multiple_songs(self, songs):
        """Return the results this stand-in was told to give."""

        if self.fail:
            raise RuntimeError("could not reach the provider")

        return self.results

    def close(self):
        """Note that it was closed."""

        self.closed = True


@pytest.fixture
def queue():
    """A queue kept in a throwaway folder.

    A plain fixture that returns, because the throwaway test runner does not
    support yield-based fixtures.
    """

    folder = tempfile.mkdtemp(prefix="spotdl-queue-test-")

    return DownloadQueue(Path(folder) / "queue.json")


@pytest.fixture
def patched_search(monkeypatch):
    """Keep the worker off the network by replacing its song lookup."""

    songs = [Song("song1"), Song("song2")]

    def fake(url, **kwargs):  # pylint: disable=unused-argument
        return list(songs)

    monkeypatch.setattr("spotdl.utils.queue_worker.get_simple_songs", fake)

    return songs


def test_a_job_waits_until_the_worker_takes_it(queue):
    """A new job starts out waiting."""

    job = queue.add("https://open.spotify.com/playlist/AAA")

    assert job.status == PENDING
    assert queue.next_pending().job_id == job.job_id


def test_the_same_playlist_is_not_queued_twice(queue):
    """Asking for the same address twice while it waits hands back one job."""

    first = queue.add("https://open.spotify.com/playlist/AAA")
    second = queue.add("https://open.spotify.com/playlist/AAA")

    assert first.job_id == second.job_id
    assert len(queue.jobs) == 1


def test_a_finished_playlist_can_be_queued_again(queue):
    """Once a job is finished, the same address may be asked for again."""

    first = queue.add("https://open.spotify.com/playlist/AAA")
    queue.mark_done(first.job_id)

    second = queue.add("https://open.spotify.com/playlist/AAA")

    assert second.job_id != first.job_id


def test_an_empty_address_is_refused(queue):
    """A job needs something to download."""

    with pytest.raises(QueueError):
        queue.add("   ")


def test_the_queue_survives_a_restart():
    """Jobs and playlist progress are still there after a restart."""

    path = Path(tempfile.mkdtemp(prefix="spotdl-queue-test-")) / "queue.json"
    first = DownloadQueue(path)
    job = first.add("https://open.spotify.com/playlist/AAA", "My list")
    first.remember_playlist(job.url, "My list", ["song1", "song2"])
    first.record_playlist_run(job.url, ["song1"])

    second = DownloadQueue(path)
    assert second.load() is True

    assert len(second.jobs) == 1
    assert second.playlist_progress(job.url)["downloaded"] == 1


def test_an_interrupted_job_is_retried_after_a_restart():
    """A job left running by a crash goes back to waiting, not stuck."""

    path = Path(tempfile.mkdtemp(prefix="spotdl-queue-test-")) / "queue.json"
    first = DownloadQueue(path)
    job = first.add("https://open.spotify.com/playlist/AAA")
    first.mark_running(job.job_id)

    second = DownloadQueue(path)
    second.load()

    assert second.jobs[0].status == PENDING


def test_a_damaged_queue_file_does_not_stop_the_server():
    """A half-written or corrupt file is ignored, not raised."""

    path = Path(tempfile.mkdtemp(prefix="spotdl-queue-test-")) / "queue.json"
    path.write_text("{ this is not json", encoding="utf-8")

    queue = DownloadQueue(path)

    assert queue.load() is False


def test_a_playlist_that_is_done_is_known_to_be_done(queue):
    """Every song downloaded means the playlist is complete."""

    url = "https://open.spotify.com/playlist/AAA"
    queue.remember_playlist(url, "My list", ["song1", "song2"])

    assert queue.playlist_progress(url)["complete"] is False

    queue.record_playlist_run(url, ["song1", "song2"])
    progress = queue.playlist_progress(url)

    assert progress["complete"] is True
    assert progress["downloaded"] == 2


def test_a_half_done_playlist_lists_what_is_missing(queue):
    """The songs not yet downloaded are known by name."""

    url = "https://open.spotify.com/playlist/AAA"
    queue.remember_playlist(url, "My list", ["song1", "song2", "song3"])
    queue.record_playlist_run(url, ["song2"])

    assert queue.playlists[url].missing_urls == ["song1", "song3"]


def test_running_a_playlist_twice_does_not_double_count(queue):
    """Downloading the same songs again keeps the count the same."""

    url = "https://open.spotify.com/playlist/AAA"
    queue.remember_playlist(url, "My list", ["song1", "song2"])
    queue.record_playlist_run(url, ["song1", "song2"])
    queue.record_playlist_run(url, ["song1", "song2"])

    progress = queue.playlist_progress(url)

    assert progress["downloaded"] == 2
    assert progress["complete"] is True


def test_finished_jobs_can_be_cleared_and_waiting_ones_stay(queue):
    """Clearing only removes what is finished."""

    done = queue.add("https://open.spotify.com/playlist/AAA")
    waiting = queue.add("https://open.spotify.com/playlist/BBB")
    queue.mark_done(done.job_id)

    assert queue.clear_finished() == 1
    assert [job.job_id for job in queue.jobs] == [waiting.job_id]


def test_the_worker_downloads_a_queued_playlist(queue, patched_search):
    """The worker turns a job into downloads and records the outcome."""

    results = [(patched_search[0], Path("a.mp3")), (patched_search[1], None)]
    downloader = FakeDownloader(results=results)
    worker = QueueWorker(queue, make_downloader=lambda: downloader)

    job = queue.add("https://open.spotify.com/playlist/AAA", "My list")
    worker.process(job)

    finished = queue.get(job.job_id)
    assert finished.status == DONE
    assert finished.downloaded == 1
    assert finished.failed == 1


def test_the_worker_closes_its_downloader(queue, patched_search):
    """Connections are handed back even when only some songs worked."""

    results = [(patched_search[0], Path("a.mp3"))]
    downloader = FakeDownloader(results=results)
    worker = QueueWorker(queue, make_downloader=lambda: downloader)

    worker.process(queue.add("https://open.spotify.com/playlist/AAA"))

    assert downloader.closed is True


def test_a_failing_job_does_not_take_the_worker_down(queue, patched_search):
    """One bad job is marked failed; the queue carries on."""

    downloader = FakeDownloader(fail=True)
    worker = QueueWorker(queue, make_downloader=lambda: downloader)

    job = queue.add("https://open.spotify.com/playlist/AAA")
    worker.process(job)

    finished = queue.get(job.job_id)
    assert finished.status == FAILED
    assert "could not reach" in finished.error


def test_a_playlist_with_no_songs_is_a_failure(queue, monkeypatch):
    """An address that yields nothing is reported, not silently done."""

    monkeypatch.setattr(
        "spotdl.utils.queue_worker.get_simple_songs",
        lambda url, **kwargs: [],
    )
    worker = QueueWorker(queue, make_downloader=lambda: FakeDownloader([]))

    job = queue.add("https://open.spotify.com/playlist/AAA")
    worker.process(job)

    assert queue.get(job.job_id).status == FAILED


def test_the_worker_records_which_songs_a_playlist_holds(
    queue, patched_search
):
    """After a run the playlist knows its songs and which came back."""

    results = [(patched_search[0], Path("a.mp3"))]
    worker = QueueWorker(queue, make_downloader=lambda: FakeDownloader(results))
    job = queue.add("https://open.spotify.com/playlist/AAA", "My list")

    worker.process(job)

    progress = queue.playlist_progress(job.url)
    assert progress["known"] is True
    assert progress["name"] == "My list"
    assert progress["song_count"] == 2
    assert progress["downloaded"] == 1


def test_the_worker_runs_jobs_in_the_background(queue, patched_search):
    """Starting the worker works through what is waiting, then stops."""

    results = [(patched_search[0], Path("a.mp3"))]
    worker = QueueWorker(queue, make_downloader=lambda: FakeDownloader(results))
    job = queue.add("https://open.spotify.com/playlist/AAA")

    worker.start()
    for _ in range(100):
        if queue.get(job.job_id).status == DONE:
            break
        import time

        time.sleep(0.02)
    worker.stop()

    assert queue.get(job.job_id).status == DONE
    assert worker.running is False


def test_a_short_name_is_made_from_an_address():
    """An address with no known name still gets something readable."""

    assert (
        _name_from_url("https://open.spotify.com/playlist/ABC123?si=xyz")
        == "ABC123"
    )


def test_the_queue_file_is_plain_json(queue):
    """The queue is readable by a person, not a private format."""

    queue.add("https://open.spotify.com/playlist/AAA")

    data = json.loads(queue.path.read_text(encoding="utf-8"))

    assert data["version"] == 1
    assert data["jobs"][0]["url"] == "https://open.spotify.com/playlist/AAA"


def test_a_job_starts_in_the_waiting_state():
    """The default state of a job is waiting, whatever it is built from."""

    assert QueueJob(url="x").status == PENDING
    assert RUNNING != PENDING