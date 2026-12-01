"""A local download queue, and a record of which playlists are already done.

Everything here is plain data kept in one JSON file, so the queue survives a
restart and can be read by the portal without touching the network. Nothing in
this module downloads anything: it only remembers what was asked for and how far
it got.
"""

import json
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from spotdl.utils.config import get_spotdl_path

__all__ = [
    "PENDING",
    "RUNNING",
    "DONE",
    "FAILED",
    "JOB_STATUSES",
    "QueueError",
    "QueueJob",
    "PlaylistRecord",
    "DownloadQueue",
    "get_queue_file",
]

# The four states a queued download can be in.
PENDING = "pending"
RUNNING = "running"
DONE = "done"
FAILED = "failed"

JOB_STATUSES = (PENDING, RUNNING, DONE, FAILED)


class QueueError(Exception):
    """Raised when a queue file cannot be read or a job cannot be found."""


def get_queue_file() -> Path:
    """Where the queue is kept, beside spotDL's other local files."""

    return get_spotdl_path() / "queue.json"


@dataclass
class QueueJob:
    """One thing the person asked to download."""

    url: str
    name: str = ""
    job_id: str = ""
    status: str = PENDING
    song_count: int = 0
    downloaded: int = 0
    failed: int = 0
    error: str = ""
    added_at: float = 0.0
    started_at: Optional[float] = None
    finished_at: Optional[float] = None

    def __post_init__(self):
        if not self.job_id:
            self.job_id = uuid.uuid4().hex[:12]
        if not self.added_at:
            self.added_at = time.time()
        if self.status not in JOB_STATUSES:
            self.status = PENDING

    @property
    def title(self) -> str:
        """A readable name, falling back to the address."""

        return self.name or self.url

    def to_dict(self) -> Dict[str, Any]:
        """Plain data, ready to be written out."""

        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "QueueJob":
        """Rebuild a job from what was written out."""

        known = {key: value for key, value in data.items() if key in cls.__annotations__}

        return cls(**known)


@dataclass
class PlaylistRecord:
    """What is known about one playlist, album or artist page."""

    url: str
    name: str = ""
    song_urls: List[str] = field(default_factory=list)
    downloaded_urls: List[str] = field(default_factory=list)
    runs: int = 0
    last_downloaded_at: Optional[float] = None

    @property
    def song_count(self) -> int:
        """How many songs the list holds."""

        return len(self.song_urls)

    @property
    def downloaded_count(self) -> int:
        """How many of them are already on disk."""

        return len(set(self.downloaded_urls) & set(self.song_urls))

    @property
    def is_complete(self) -> bool:
        """True when every known song of the list has been downloaded."""

        return self.song_count > 0 and self.downloaded_count >= self.song_count

    @property
    def missing_urls(self) -> List[str]:
        """The songs of the list that are not downloaded yet, in order."""

        done = set(self.downloaded_urls)

        return [url for url in self.song_urls if url not in done]

    def to_dict(self) -> Dict[str, Any]:
        """Plain data, ready to be written out."""

        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PlaylistRecord":
        """Rebuild a record from what was written out."""

        known = {key: value for key, value in data.items() if key in cls.__annotations__}

        return cls(**known)


class DownloadQueue:
    """The queue and the playlist record, kept in one JSON file.

    Safe to use from the web server's several threads: every change takes the
    same lock, and the file is replaced in one step so a crash part-way through
    writing cannot leave half a queue behind.
    """

    def __init__(self, path: Optional[Path] = None):
        """
        ### Arguments
        - path: where to keep the queue; spotDL's own folder by default.
        """

        self.path = Path(path) if path is not None else get_queue_file()
        self.jobs: List[QueueJob] = []
        self.playlists: Dict[str, PlaylistRecord] = {}
        self._lock = threading.RLock()

    # READING AND WRITING

    def load(self) -> bool:
        """Read the queue from disk.

        ### Returns
        - True when a file was read, False when there was nothing to read.
        """

        with self._lock:
            if not self.path.exists():
                return False

            try:
                with open(self.path, "r", encoding="utf-8") as queue_file:
                    data = json.load(queue_file)
            except (OSError, json.JSONDecodeError):
                # A damaged file must not stop the portal from starting.
                return False

            if not isinstance(data, dict):
                return False

            jobs = data.get("jobs") or []
            playlists = data.get("playlists") or {}

            self.jobs = [
                QueueJob.from_dict(job) for job in jobs if isinstance(job, dict)
            ]
            self.playlists = {
                url: PlaylistRecord.from_dict(record)
                for url, record in playlists.items()
                if isinstance(record, dict)
            }

            # Anything left running was interrupted by a restart.
            changed = False
            for job in self.jobs:
                if job.status == RUNNING:
                    job.status = PENDING
                    job.started_at = None
                    changed = True

            if changed:
                self._write()

            return True

    def save(self) -> bool:
        """Write the queue out now.

        ### Returns
        - True when it was written.
        """

        with self._lock:
            return self._write()

    def _write(self) -> bool:
        """Write the file, replacing the old one in a single step."""

        data = {
            "version": 1,
            "jobs": [job.to_dict() for job in self.jobs],
            "playlists": {
                url: record.to_dict() for url, record in self.playlists.items()
            },
        }

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".json.tmp")
            with open(temporary, "w", encoding="utf-8") as queue_file:
                json.dump(data, queue_file, indent=2)

            os.replace(temporary, self.path)
        except OSError:
            return False

        return True

    # JOBS

    def add(self, url: str, name: str = "") -> QueueJob:
        """Put something at the end of the queue.

        ### Arguments
        - url: the Spotify address to download.
        - name: a readable name, when one is already known.

        ### Returns
        - the job that was added.

        ### Notes
        - The same address is not queued twice while it is still waiting or
          running; adding it again hands back the job already there.
        """

        url = url.strip()
        if not url:
            raise QueueError("A download needs an address.")

        with self._lock:
            for job in self.jobs:
                if job.url == url and job.status in (PENDING, RUNNING):
                    return job

            job = QueueJob(url=url, name=name)
            self.jobs.append(job)
            self._write()

            return job

    def get(self, job_id: str) -> Optional[QueueJob]:
        """Find one job by its id."""

        with self._lock:
            for job in self.jobs:
                if job.job_id == job_id:
                    return job

        return None

    def remove(self, job_id: str) -> bool:
        """Take one job out of the queue.

        ### Returns
        - True when a job was removed.
        """

        with self._lock:
            for index, job in enumerate(self.jobs):
                if job.job_id == job_id:
                    del self.jobs[index]
                    self._write()

                    return True

        return False

    def clear_finished(self) -> int:
        """Forget every job that is done or failed.

        ### Returns
        - how many jobs were removed.
        """

        with self._lock:
            before = len(self.jobs)
            self.jobs = [
                job for job in self.jobs if job.status in (PENDING, RUNNING)
            ]
            removed = before - len(self.jobs)

            if removed:
                self._write()

            return removed

    def next_pending(self) -> Optional[QueueJob]:
        """The oldest job still waiting, or None when the queue is empty."""

        with self._lock:
            for job in self.jobs:
                if job.status == PENDING:
                    return job

        return None

    def mark_running(self, job_id: str) -> Optional[QueueJob]:
        """Note that a job has started."""

        return self._set_status(job_id, RUNNING, started_at=time.time())

    def mark_done(
        self, job_id: str, downloaded: int = 0, failed: int = 0
    ) -> Optional[QueueJob]:
        """Note that a job finished."""

        return self._set_status(
            job_id,
            DONE,
            downloaded=downloaded,
            failed=failed,
            finished_at=time.time(),
        )

    def mark_failed(self, job_id: str, error: str = "") -> Optional[QueueJob]:
        """Note that a job could not be finished."""

        return self._set_status(
            job_id, FAILED, error=str(error), finished_at=time.time()
        )

    def _set_status(self, job_id: str, status: str, **changes: Any):
        """Set a job's state and any other fields in one locked step."""

        with self._lock:
            job = self.get(job_id)
            if job is None:
                return None

            job.status = status
            for key, value in changes.items():
                setattr(job, key, value)

            self._write()

            return job

    def counts(self) -> Dict[str, int]:
        """How many jobs are in each state."""

        with self._lock:
            counts = {status: 0 for status in JOB_STATUSES}
            for job in self.jobs:
                counts[job.status] = counts.get(job.status, 0) + 1

            return counts

    # PLAYLISTS

    def remember_playlist(
        self,
        url: str,
        name: str = "",
        song_urls: Optional[Iterable[str]] = None,
    ) -> PlaylistRecord:
        """Record a playlist and the songs it holds.

        ### Arguments
        - url: the playlist, album or artist address.
        - name: its readable name.
        - song_urls: every song address it contains, when known.

        ### Returns
        - the record.
        """

        with self._lock:
            record = self.playlists.get(url)
            if record is None:
                record = PlaylistRecord(url=url, name=name)
                self.playlists[url] = record

            if name:
                record.name = name

            if song_urls is not None:
                # Keep the playlist's own order, drop repeats.
                seen = set()
                ordered = []
                for song_url in song_urls:
                    if song_url in seen:
                        continue
                    seen.add(song_url)
                    ordered.append(song_url)

                record.song_urls = ordered

            self._write()

            return record

    def record_playlist_run(
        self,
        url: str,
        downloaded_urls: Iterable[str] = (),
    ) -> Optional[PlaylistRecord]:
        """Note that a playlist was attempted and which songs came back.

        ### Returns
        - the record, or None when that playlist was never recorded.
        """

        with self._lock:
            record = self.playlists.get(url)
            if record is None:
                return None

            downloaded = set(record.downloaded_urls)
            downloaded.update(downloaded_urls)
            record.downloaded_urls = sorted(downloaded)
            record.runs += 1
            record.last_downloaded_at = time.time()

            self._write()

            return record

    def playlist_progress(self, url: str) -> Dict[str, Any]:
        """How much of a playlist is downloaded.

        ### Returns
        - a small dictionary the portal can show as-is.
        """

        record = self.playlists.get(url)
        if record is None:
            return {
                "known": False,
                "url": url,
                "name": "",
                "song_count": 0,
                "downloaded": 0,
                "complete": False,
            }

        return {
            "known": True,
            "url": url,
            "name": record.name,
            "song_count": record.song_count,
            "downloaded": record.downloaded_count,
            "complete": record.is_complete,
        }

    def already_downloaded(self, song_url: str) -> bool:
        """True when that song is known to be on disk from some playlist."""

        with self._lock:
            return any(
                song_url in record.downloaded_urls
                for record in self.playlists.values()
            )

    def playlists_summary(self) -> List[Dict[str, Any]]:
        """Every known playlist with its progress, newest first."""

        with self._lock:
            records = sorted(
                self.playlists.values(),
                key=lambda record: record.last_downloaded_at or 0,
                reverse=True,
            )

            return [
                {
                    "url": record.url,
                    "name": record.name,
                    "song_count": record.song_count,
                    "downloaded": record.downloaded_count,
                    "complete": record.is_complete,
                    "runs": record.runs,
                    "last_downloaded_at": record.last_downloaded_at,
                }
                for record in records
            ]

    def summary(self) -> Dict[str, Any]:
        """Everything the portal needs in one call."""

        with self._lock:
            return {
                "jobs": [job.to_dict() for job in self.jobs],
                "counts": self.counts(),
                "playlists": self.playlists_summary(),
            }
