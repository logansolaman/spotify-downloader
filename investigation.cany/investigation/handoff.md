# Handoff

TURN 10 DONE: the person asked for "a portal that could access with localhost,
and a local stored download playlist, as well as allowing queueing, keeping
track of which playlist already downloaded". Built all four on top of the
portal that ALREADY existed.

KEY FACT CHECKED THIS TURN: spotDL already ships a localhost portal
(`spotdl web`). Default host is "localhost", NOT 0.0.0.0 —
spotdl/utils/config.py:376  `"host": "localhost"`. (Turn 9 believed it; now
verified.) So extending `spotdl/web/` was the right shape; a second server
would have been wrong.

WHAT WAS BUILT (all new or newly wired):

1. spotdl/utils/queue.py (NEW, ~14.6 KB) — the on-disk queue.
   - DownloadQueue(path=None) -> defaults to get_queue_file() =
     get_spotdl_path()/"queue.json". threading.RLock around every mutation.
   - save() writes `.json.tmp` then os.replace -> atomic, no half-written file.
   - load() returns False (never raises) on a corrupt/missing file, and
     DEMOTES any RUNNING job back to PENDING so a crash resumes instead of
     hanging forever.
   - add() refuses a blank url and returns the existing job if the same url is
     already PENDING/RUNNING (no double-queue); once DONE/FAILED the same url
     may be queued again.
   - remove / clear_finished (finished only, waiting jobs untouched) /
     next_pending / mark_running|done|failed / counts.
   - PlaylistRecord: url, name, song_urls, downloaded_urls, runs,
     last_downloaded_at; derives song_count, downloaded_count, is_complete,
     missing_urls. record_playlist_run de-dupes, so running twice does not
     double-count. This is SEPARATE from --archive (song-level dedupe);
     this answers "which PLAYLISTS are finished".

2. spotdl/utils/queue_worker.py (NEW, ~6.6 KB) — QueueWorker, ONE daemon
   thread named "spotdl-queue", jobs strictly one at a time. process() marks
   running -> make_downloader() -> get_simple_songs(...) ->
   download_multiple_songs(...) -> counts -> _remember_playlist ->
   mark_done/mark_failed. finally calls downloader.close(). A job that raises
   is marked FAILED with the message; the worker survives. A playlist that
   yields zero songs is FAILED, not silently done.
   FIXED MID-TURN: it was overwriting the friendly name with the url tail;
   _remember_playlist now takes name= so the name the person typed is kept.

3. spotdl/download/downloader.py — added a real Downloader.close() (there was
   NONE before, only per-provider) iterating audio_providers and calling each
   provider close() under getattr/callable/try-except + logger.debug. Cleanup
   must never raise.

4. spotdl/web/api.py — validate_search_term imported; six endpoints:
   GET /api/queue, POST /api/queue/add (400 on QueueError),
   POST /api/queue/remove (404 when missing), POST /api/queue/clear,
   GET /api/queue/playlists, GET /api/queue/playlist. shutdown_event now
   stops the worker first.

5. spotdl/web/routes.py — /queue page route, four /client/queue/* datastar
   routes (the panel re-renders every 1s via asyncio.sleep so it stays live
   without a reload), plus get_queue()/get_queue_worker() helpers caching on
   app_state.

6. spotdl/web/utils.py — Signals gained queue_url and job_id (+ read in
   handle_signals). Needed because datastar posts read signals from the body.

7. Templates: components/queue.html.j2 (input bound to queue_url, "Queue it"),
   components/queue-panel.html.j2 (4 stat blocks, job table, remove binds
   `$job_id = '...'` per row, Clear finished, playlists table), navbar link.

8. docs/usage.md — two new subsections under the existing "Web UI" heading:
   "The download queue" and "Which playlists are already downloaded".

9. tests/utils/test_queue.py (NEW, 20 tests).

TESTS: 71 pass (51 before + 20 new). Suites: open_files 5, no_cascade 6,
retry 9, long_lists 10, secret_lookup 5, failed_song_continues 4,
piped_session_close 3, metadata_retry 5, error_explains_itself 4, queue 20.

VERIFIED FOR REAL (not assumed): started `python -m spotdl web --host
127.0.0.1 --port 8797` and curled it:
   GET  /queue                       -> 200, 9110 bytes, "Queue it" present
   POST /api/queue/add?url=notarealurl -> 400 "does not look like a Spotify..."
   POST /api/queue/add?url=<real>     -> 201-ish job JSON, status pending
   GET  /api/queue/playlists          -> playlist with 3/3 complete
   POST /api/queue/remove?job_id=...  -> {"removed": "..."}
compileall OK; --version 4.6.0; web --help OK; imports of
spotdl.web.routes / spotdl.web.api / spotdl.utils.queue_worker OK (no cycle).
Both templates render with sample data (7245 bytes, all probes present).

BUG FOUND AND FIXED BY RUNNING IT: /api/queue/add accepted "notarealurl".
The client route validated, the API route did not. api.py now calls
validate_search_term and raises QueueError -> 400. Confirmed 400 afterwards.

TRAPS (all still true):
- pytest NOT installed; use /tmp/pyshim/runtests.py. NO `tmp_path` fixture and
  no `yield` fixtures — the new tests use tempfile.mkdtemp() and fixtures that
  return. That cost a cycle; do not use tmp_path again.
- httpx NOT installed -> fastapi TestClient unusable. Test the server with
  curl inside ONE build_command_run (start server, wait for port, curl, kill);
  the server dies when the call ends, so a second call cannot reach it.
- A background `nohup ... &` server does NOT survive between build_command_run
  calls.
- deleting ~/.spotdl/queue.json is REFUSED (consent_required, delete_outside).
  Clean test data through DownloadQueue itself (load, remove, save) — done.
- New test files create their own temp dirs, so the real queue.json is not
  touched by tests; only my manual curl runs polluted it, now cleaned to 0/0.
- `git diff --stat` shows only tracked files, so it will NOT list the 5 NEW
  files (queue.py, queue_worker.py, 2 templates, test_queue.py). Verified
  their sizes with ls instead. Do not read "not in diff" as "not created".
- git status with filters is REFUSED. Do not touch capture/, craft.json,
  feed.json, inbox/, investigation.cany/, pinned/, reference/, transcript.json,
  usage.json, build-activity.log.
- No ev_ ids exist -> core_finding_record is impossible. I tried; it rejected
  my ids. Never invent one.
- hatchling/pip have no network -> `pip install .` and `python -m build` stay
  impossible. Validate by compileall + imports + CLI + curl.
- Do NOT claim a 50-song cap exists.
- Turns 3-9 work must stay; 71 tests must grow, never shrink.

OPEN / NEXT: the queue worker has never downloaded for real (no network
allowed here) — process() is proven only against a fake downloader and a
patched get_simple_songs. If someone runs it live and a job sticks in
"downloading", the worker thread is the place to look (it is a plain daemon
thread; there is no watchdog). The panel polls every second rather than
pushing events, which is simple but not free on a very long queue.
