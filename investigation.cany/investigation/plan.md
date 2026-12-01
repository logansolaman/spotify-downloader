# Plan

1. [done] Fix the open-files leak — Piped's own session was never closed; measured 15 leaked fds, now 0
2. [done] Stop the 'Failed to fetch secrets' alarm and its repeat — spotapi's warning now goes to debug and the failed lookup is cached
3. [done] Make one bad song stop cancelling the rest — asyncio.gather abandoned every later song; now return_exceptions=True
4. [done] Stop throwing away songs whose metadata lookup failed — Error lacked the song url prefix, so the retry code could never match it
5. [done] Make 'YT-DLP download error' say why it failed — The log line printed only the class name and url, dropping the cause underneath
6. [done] Document the real causes of that error — troubleshooting.md listed only Deno; now a table of the common causes and what retries happen
7. [done] Test, compile and build-check — 4 new tests (51 total, all pass); compileall + CLI smoke test OK
