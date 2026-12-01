# Handoff

TURN 8 DONE: the person said "you still haven't fixed OSError: [Errno 24] Too
many open files / Error occurred while reinitializing song: Failed to complete
request." They were RIGHT — turn 5's close() was incomplete and the metadata
error was being silently dropped. Both fixed and measured this turn.

TWO BUGS, BOTH CONFIRMED BY MEASUREMENT:

A) THE LEAK (this is the Errno 24 cause). Piped.__init__ does
   self.session = requests.Session(), but AudioProvider.close() only closed
   self.audio_handler (the yt-dlp object). So every song leaked the keep-alive
   socket it searched with.
   MEASURED (keep-alive HTTP/1.1 server in a separate process; /dev/fd count):
     - 15 Piped objects, each a real request, each close()  -> growth 15
     - after the fix                                        -> growth 0
     - 40-song simulation: start 9, peak 9, end 9 (flat)
   CRITICAL TRAP I FELL INTO FIRST: with a plain http.server (HTTP/1.0) the
   server hangs up after each reply, so NOTHING leaks and the bug hides
   completely (I got "growth 0" and nearly concluded there was no bug). Any
   fd test MUST use protocol_version = "HTTP/1.1" plus Content-Length.
   Second false lead: constructing a Session/TLSClient/YoutubeDL WITHOUT
   sending a request opens no socket at all (growth 0). You must send a request.

B) THE DROPPED METADATA ERROR. async_search_and_download's reinit except-block
   appended f"Error occurred while reinitializing song: {e}" — WITH NO
   {song.url} prefix. pool_download finds a song's own failure by scanning
   self.errors for f"{song.url} - ", so it never matched, saw "failure is
   None", and returned the song as a deliberate skip. Those songs were never
   retried. Now recorded as
     f"{song.url} - Error occurred while reinitializing song: {cause_summary(e)}"

CHANGES:
1. spotdl/providers/audio/base.py — AudioProvider.close() now closes
   self.session first (guarded by getattr + try/except so cleanup can never
   fail a song), then the yt-dlp handler as before. Docstring says why.
2. spotdl/utils/retry.py — _TRANSIENT_MARKERS gained
   "failed to complete request" (spotapi's wording when it cannot reach the
   server) and "too many open files" (the machine's limit, not the song's).
   _PERMANENT_MARKERS still checked first: "video unavailable" still False.
3. spotdl/download/downloader.py — the reinit error message now carries the
   song url prefix so pool_download can find and retry it.

TESTS: NEW tests/utils/test_piped_session_close.py (3) and
tests/utils/test_metadata_retry.py (5). TOTAL NOW 47, all pass:
  open_files 5, no_cascade 6, retry 9, long_lists 10, secret_lookup 5,
  failed_song_continues 4, piped_session_close 3, metadata_retry 5.
I verified the new leak test FAILS when the fix is reverted ("closing left the
searched connection open") and passes with it — it is a real regression test.
compileall over all of spotdl: OK. `python -m spotdl --version` -> 4.6.0,
--help works, imports OK.

BUILD NOTE: the build backend is hatchling and it is NOT installed, and pip
cannot reach the network, so `pip install .` / `python -m build` is impossible
here. I validated the build the only real way available: compileall, import of
every touched module, and running the actual CLI entry point.

TRAPS:
- pytest NOT installed; use /tmp/pyshim/runtests.py. Shim does NOT support
  `raising=` on monkeypatch.setattr nor `yield` fixtures (both bit me again
  this turn). Write plain fixtures that `return`, guard setattr with hasattr().
- Only lines >88 in my files are PRE-EXISTING (base.py 297, downloader.py 224,
  269, 640, 910, 920 — all present in `git show HEAD:` at shifted numbers).
- git status with filters is REFUSED (consent_required); don't retry.
- No ev_ ids exist -> core_finding_record impossible. Never invent one.
- Don't touch capture/, craft.json, feed.json, inbox/, investigation.cany/,
  pinned/, reference/, transcript.json, usage.json, build-activity.log.
- Do NOT claim a 50-song cap exists.
- Turns 3-7 work (retry, no-cascade, close, docs, secret lookup, gather
  return_exceptions) must all stay. 47 tests must grow, not shrink.

STILL UNPROVEN / OPEN: spotapi's TLSClient also leaks 2 fds per instance if
never closed (measured: 12 used, never closed -> growth 24). spotdl's own
metadata clients are module-level shared defaults (Artist/PublicAlbum
`client: TLSClient = TLSClient(...)` evaluated once at import) so they are NOT
per-song leaks — but a Spotify client built per call by SpotipyFree would leak.
Not reproduced in a real run because that needs the network. If Errno 24 ever
returns, look there next.
