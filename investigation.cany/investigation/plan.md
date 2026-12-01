# Plan

1. [done] Fix the open-files leak — Per-song downloaders closed in a finally block
2. [done] Find where the 'Failed to fetch secrets' message comes from — spotapi, a dependency, prints it and then falls back; it never blocks a song
3. [done] Stop that message alarming people and repeating — quiet_secret_lookup() sends it to debug and caches the failed lookup
4. [done] Make one bad song stop cancelling the rest — asyncio.gather abandoned every later song; now return_exceptions=True records it
5. [done] Test and compile-check — 9 new tests; 39 tests pass in total
