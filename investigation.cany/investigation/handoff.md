# Handoff

TURN 9 DONE: the person asked what could cause "AudioProviderError: YT-DLP
download error - <url>". Investigated the real code path and made one fix plus
docs. 51 tests pass, compileall OK, CLI runs.

THE FINDING: that message is spotDL's catch-all. spotdl/providers/audio/base.py:470
    raise AudioProviderError(f"YT-DLP download error - {url}") from exception
The REAL reason is in the `from exception` cause, never in the message. So the
message alone genuinely cannot tell anyone why. Two gaps I actually fixed:

1. THE LOG LINE THREW THE CAUSE AWAY (the real defect for this question).
   spotdl/download/progress_handler.py SongTracker.notify_error() printed
       logger.error("%s: %s", traceback.__class__.__name__, traceback)
   -> "AudioProviderError: YT-DLP download error - <url>", reason gone.
   NOW: logger.error("%s", cause_summary(traceback))
   -> prints "... (caused by: ExtractorError: Sign in to confirm you're not a bot)".
   VERIFIED end-to-end by logging through a real SongTracker instance
   (note: notify_error is on SongTracker, NOT ProgressHandler — I wasted a call
   on that). Also verified the new test FAILS when reverted (restored from
   /tmp/ph.bak).
   measure: `logger` in that module is module-level (line 35), so the test
   attaches a handler to progress_handler.logger and sets propagate=False.

2. "HTTP Error 403" WAS TREATED AS PERMANENT. It matched no marker, so a 403
   was written off with no retry — and a 403 is normally YouTube refusing the
   media address it just handed out, which often works on a fresh attempt.
   spotdl/utils/retry.py _TRANSIENT_MARKERS gained "http error 403".
   Confirmed _PERMANENT_MARKERS still wins: "HTTP Error 403 ...; Video
   unavailable" -> False. Also still TEMP: "not a bot" (was already there).

DOCS: docs/troubleshooting.md already had an "AudioProviderError: YT-DLP
download error" section, but it named ONLY Deno. Rewrote it to lead with the
new "(caused by: ...)" output plus a table of common causes (not-a-bot, 403,
unavailable/private/members/age, format unavailable) and what retries happen.
Verified every flag I mention really exists: --cookie-file (arguments.py:400),
--print-errors (430), --download-deno (771).

CHANGES THIS TURN:
1. spotdl/download/progress_handler.py — import cause_summary; error log line
   now prints the reason.
2. spotdl/utils/retry.py — "http error 403" added to _TRANSIENT_MARKERS.
3. docs/troubleshooting.md — real causes table.
4. NEW tests/utils/test_error_explains_itself.py (4 tests).

TESTS: 51 pass. open_files 5, no_cascade 6, retry 9, long_lists 10,
secret_lookup 5, failed_song_continues 4, piped_session_close 3,
metadata_retry 5, error_explains_itself 4.

BUILD VALIDATION: compileall over all of spotdl OK; imports of spotdl,
progress_handler, retry, downloader, base OK (also checked progress_handler
imported FIRST to rule out a cycle — retry.py imports only logging/typing, so
no cycle exists); `python -m spotdl --version` -> 4.6.0; --help OK.
hatchling still NOT installed and pip has no network, so `pip install .` /
`python -m build` remain impossible here.

TRAPS (unchanged, still all true):
- pytest NOT installed; use /tmp/pyshim/runtests.py. Shim lacks `raising=` and
  `yield` fixtures. Fixtures must `return`.
- fd tests MUST use HTTP/1.1 + Content-Length or the leak hides completely.
- Plain `http.server` is HTTP/1.0 and hides leaks. Constructing a client
  without sending a request opens no socket.
- notify_error lives on SongTracker, not ProgressHandler.
- Over-length lines are all PRE-EXISTING; verified progress_handler.py against
  `git show HEAD:` — HEAD already has 6 over-88 lines (212, 258, 372, 381,
  435, 443), so none are mine.
- git status with filters is REFUSED (consent_required).
- No ev_ ids exist -> core_finding_record impossible. Never invent one.
- Don't touch capture/, craft.json, feed.json, inbox/, investigation.cany/,
  pinned/, reference/, transcript.json, usage.json, build-activity.log.
- Do NOT claim a 50-song cap exists.
- Turns 3-8 work must all stay; 51 tests must grow, not shrink.

OPEN / NEXT: the 403 retry is one extra attempt (TRANSIENT_RETRY_ATTEMPTS=3
applies, delays [60,120]). Not tested against the real YouTube network (forbidden
and impossible here) — the marker logic is unit-tested only. If someone reports
403s still failing, the next lever is cookie support (--cookie-file already
exists) rather than more retries. spotapi's TLSClient fd leak remains unproven
per-song; not reproduced (needs network).
