# Plan

1. [done] Fix the open-files leak — Per-song downloaders closed in a finally block
2. [done] Find where the 'Failed to fetch secrets' message comes from — spotapi, a dependency, prints it and then falls back; it never blocks a song
3. [done] Stop that message alarming people and repeating — quiet_secret_lookup() sends it to debug and caches the failed lookup
4. [done] Make one bad song stop cancelling the rest — asyncio.gather abandoned every later song; now return_exceptions=True records it
5. [done] Close the leak that Errno 24 actually came from — Piped keeps its own requests.Session and close() only shut the yt-dlp side; measured 15 leaked fds, now 0
6. [done] Stop throwing away songs whose metadata lookup failed — The error went into self.errors with no song url, so the retry code could not match it; now prefixed and retried
7. [done] Test, compile and build-check — 8 new tests (47 total, all pass); compileall + CLI smoke test OK
