"""Runs queued downloads, one at a time, in the background.

The queue itself (spotdl.utils.queue) only remembers things. This is the part
that does the work: it takes the oldest waiting job, turns its address into
songs with the same code the command line uses, downloads them, and writes down
what came back.
"""

import logging
import threading
from typing import Any, Callable, Dict, List, Optional

from spotdl.download.downloader import Downloader
from spotdl.utils.queue import DownloadQueue, QueueError, QueueJob
from spotdl.utils.search import get_simple_songs

__all__ = ["QueueWorker"]

logger = logging.getLogger(__name__)


class QueueWorker:
    """Takes jobs from the queue and downloads them.

    One worker runs at a time: a single background thread takes the oldest
    waiting job, finishes it, then looks for the next. That keeps the machine
    from being asked to download several lists at once while still letting the
    portal answer immediately.
    """

    def __init__(
        self,
        queue: DownloadQueue,
        make_downloader: Optional[Callable[[], Downloader]] = None,
    ):
        """
        ### Arguments
        - queue: the queue to take jobs from.
        - make_downloader: how to build a downloader, so tests can supply one.
        """

        self.queue = queue
        self._make_downloader = make_downloader
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    # STARTING AND STOPPING

    @property
    def running(self) -> bool:
        """True while the background thread is alive."""

        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Begin working through the queue in the background."""

        with self._lock:
            if self.running:
                return

            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run, name="spotdl-queue", daemon=True
            )
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Ask the worker to stop after the job it is on."""

        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    # THE LOOP

    def _run(self) -> None:
        """Take jobs until asked to stop or the queue empties."""

        while not self._stop.is_set():
            job = self.queue.next_pending()
            if job is None:
                return

            try:
                self.process(job)
            except Exception as exception:  # pylint: disable=broad-except
                # One job must never take the worker down with it.
                logger.error("Queued download failed: %s", exception)
                self.queue.mark_failed(job.job_id, str(exception))

    def process(self, job: QueueJob) -> QueueJob:
        """Download one job, recording progress as it goes.

        ### Arguments
        - job: the job to work on.

        ### Returns
        - the job, updated.
        """

        logger.info("Starting queued download: %s", job.title)
        self.queue.mark_running(job.job_id)

        downloader: Optional[Downloader] = None
        try:
            downloader = (
                self._make_downloader()
                if self._make_downloader is not None
                else Downloader()
            )

            songs = get_simple_songs(
                [job.url],
                use_ytm_data=downloader.settings["ytm_data"],
                playlist_numbering=downloader.settings["playlist_numbering"],
                albums_to_ignore=downloader.settings["ignore_albums"],
                album_type=downloader.settings["album_type"],
                playlist_retain_track_cover=downloader.settings[
                    "playlist_retain_track_cover"
                ],
            )

            if not songs:
                raise QueueError(f"No songs found at {job.url}")

            job.song_count = len(songs)
            job.name = job.name or _name_from_url(job.url)

            results = downloader.download_multiple_songs(songs)

            downloaded = [result for result in results if result[1] is not None]
            failed = len(results) - len(downloaded)

            self._remember_playlist(job.url, songs, downloaded, name=job.name)

            self.queue.mark_done(
                job.job_id, downloaded=len(downloaded), failed=failed
            )
        except Exception as exception:  # pylint: disable=broad-except
            logger.error("Queued download failed: %s", exception)
            self.queue.mark_failed(job.job_id, str(exception))
        finally:
            # Hand the sockets back, exactly as a command-line run does.
            if downloader is not None:
                close = getattr(downloader, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:  # pylint: disable=broad-except
                        logger.debug("Could not close the downloader cleanly")

        finished = self.queue.get(job.job_id)

        return finished if finished is not None else job

    def _remember_playlist(
        self,
        url: str,
        songs: List[Any],
        downloaded: List[Any],
        name: str = "",
    ) -> None:
        """Write down which songs this list holds and which came back."""

        song_urls = [song.url for song in songs if getattr(song, "url", None)]
        downloaded_urls = [
            result[0].url
            for result in downloaded
            if getattr(result[0], "url", None) is not None
        ]

        try:
            self.queue.remember_playlist(
                url=url,
                name=name or _name_from_url(url),
                song_urls=song_urls,
            )
            self.queue.record_playlist_run(url, downloaded_urls)
        except QueueError:
            # Remembering is a convenience; failing it must not fail the job.
            logger.debug("Could not record playlist progress for %s", url)

    def status(self) -> Dict[str, Any]:
        """What the portal shows: the queue plus whether it is working."""

        summary = self.queue.summary()
        summary["running"] = self.running

        return summary


def _name_from_url(url: str) -> str:
    """A short readable name for an address, used until a real one is known."""

    cleaned = url.split("?")[0].rstrip("/")
    tail = cleaned.rsplit("/", 1)[-1]

    return tail or url
