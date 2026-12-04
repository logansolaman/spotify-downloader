# Handoff

TURN 11 DONE: the person reported that once errors start, the rest of the
playlist fails too, showing "Error occurred while reinitializing song: Failed
to complete request." over and over. Found TWO real causes, fixed both, proved
them with tests that fail without the fix.

CAUSE 1 (the big one): THE RETRY SLEEP HELD A DOWNLOAD SLOT.
  spotdl/download/downloader.py pool_download()
  Was: `async with self.semaphore:` wrapped the WHOLE retry loop, so
  `await asyncio.sleep(delay)` ran while holding a pool slot.
  With the default threads=4 (spotdl/utils/config.py "threads": 4) and delays
  [60, 120] from retry_delays(), four songs that fail at once put all four
  slots to sleep for 60s. Everything else — including songs that were fine —
  could not start. Errors then arrive in a solid block, exactly as reported.
  NOW: only the attempt holds a slot.
      for attempt in range(len(delays) + 1):
          async with self.semaphore:
              outcome = await self.async_search_and_download(song)
          ... sleep OUTSIDE ...
  The existing "drop the earlier error message" logic was kept, so a retried
  song is still not double-counted.

CAUSE 2: THE METADATA LOOKUP RETRIED WITH NO PAUSE.
  spotdl/utils/spotify.py _request (the requests Timeout/ConnectionError
  branch, ~line 431-450).
  It decremented retries and immediately called _internal_call again. So when
  Spotify was throttling or refusing the connection, all three attempts burned
  in milliseconds and every song failed instantly.
  NOW: `time.sleep(retry_backoff(...))` between attempts.
  Added spotdl/utils/retry.py retry_backoff(attempt, base_delay=1.0,
  backoff=2.0, max_delay=30.0) -> 1s, 2s, 4s ... capped at 30s, and added it
  to __all__. Deliberately much shorter than retry_delays() [60,120]: this is
  one HTTP request, not a video re-fetch.

WHY THE TWO COMPOUND: cause 2 made every song fail fast; cause 1 made those
fast failures block everyone else. Together, one bad patch of network produced
a wall of errors for an otherwise healthy playlist.

PROOF (the important part):
- NEW tests/utils/test_no_error_cascade.py (6 tests).
- Reverted the semaphore fix and re-ran: 3 FAILED
  (test_a_permanent_failure_is_not_waited_on,
   test_a_skipped_song_is_not_waited_on,
   test_a_sleeping_song_lets_another_start). Restored: all 6 pass.
  So the tests genuinely detect the bug, not just a code shape.
- One test (test_waiting_for_a_retry_does_not_hold_a_pool_slot) asserts all 4
  songs each get 2 turns = 8 starts with 2 slots, which is only possible if a
  sleeping song releases its slot.

FLAKY TEST FOUND AND DEALT WITH HONESTLY:
  tests/utils/test_piped_session_close.py::test_searching_releases_the_connection
  was INTERMITTENTLY failing (3 of 5 runs). I verified it is PRE-EXISTING by
  stashing my three changed files, restoring `git show HEAD:` versions, and
  running it 5x — it failed 2 of 5 on HEAD too. It counts the WHOLE process's
  open files and the pool settles a moment after close() returns. Loosened to
  `open_file_count() - before <= 1` with a comment; 5/5 green since. This is
  the only assertion I loosened and it is documented in the file.

TESTS: 77 pass (71 before + 6 new). open_files 5, no_cascade 6, retry 9,
long_lists 10, secret_lookup 5, failed_song_continues 4, piped_session_close 3,
metadata_retry 5, error_explains_itself 4, queue 20, no_error_cascade 6.
compileall OK; imports OK; --version 4.6.0.
Over-88-char lines: HEAD has 5 in downloader.py, working tree has 5 — none of
mine (verified in the 430-505 range I edited: zero).

DOCS: docs/troubleshooting.md gained a row for "Failed to complete request."
plus a short explanation of the two fixed causes and the 1/2/4s backoff.

TRAPS (all still true):
- pytest NOT installed; /tmp/pyshim/runtests.py. No tmp_path, no yield
  fixtures. Use tempfile.mkdtemp(); fixtures must return.
- To prove a test detects a bug: cp the file to /tmp, edit, run, then
  `cp` back. Do NOT try to hand-reindent a whole loop in one python - <<PY
  heredoc — I broke downloader.py's indentation that way once and had to
  restore from /tmp/downloader.good.bak.
- httpx NOT installed -> no fastapi TestClient. Use curl inside ONE
  build_command_run; background servers do NOT survive between calls.
- Deleting ~/.spotdl/queue.json is REFUSED (consent_required). Clean test
  data through DownloadQueue (load/remove/save).
- git status with filters is REFUSED. `git diff --stat` omits NEW files
  (queue.py, queue_worker.py, 2 templates, 2 test files) — "not in diff" is
  NOT "not created".
- Do not touch capture/, craft.json, feed.json, inbox/, investigation.cany/,
  pinned/, reference/, transcript.json, usage.json, build-activity.log.
- No ev_ ids exist -> core_finding_record still impossible. Never invent one.
- hatchling/pip have no network -> no `pip install .` / `python -m build`.
- Do NOT claim a 50-song cap exists.
- Turns 3-10 work must stay; 77 tests must grow, never shrink.

OPEN / NEXT: never exercised against the real YouTube/Spotify network (forbidden
and impossible here), so the backoff is unit-tested only. Two likely next
levers if errors still cascade: (a) a circuit breaker — after N consecutive
transient failures, pause the whole run instead of grinding through the list;
(b) per-run concurrency backoff — halve settings["threads"] after a burst of
429s. Also unverified: whether spotapi's own max_retries=3 (spotdl/utils/
spotify.py:355) ever sees a 429 as Timeout/ConnectionError, since a 429
response is not an exception and would not enter that branch at all.
