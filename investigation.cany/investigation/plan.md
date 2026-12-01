# Plan

1. [done] Find where YouTube errors surface — async_search_and_download swallows errors and records a string
2. [done] Add a wait-and-retry for YouTube-side failures — spotdl/utils/retry.py; 60s then 120s, retried from pool_download
3. [done] Find why one error spreads to every later song — One shared YoutubeDL per provider caches one extractor per site, and a failed call leaves stale state on it that every later song inherits
4. [done] Clear yt-dlp's cached extractors after a failure — New _discard_cached_extractors(); proven old code leaked state, new code does not
5. [done] Stop a view-count lookup from killing the song, and one bad provider from blocking the rest — get_views returns 0 on failure; search() tries every provider and keeps the real error
6. [done] Test and compile-check — 6 new no-cascade tests + 9 retry + 10 long-list = 25 pass
