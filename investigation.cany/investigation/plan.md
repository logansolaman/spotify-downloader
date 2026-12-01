# Plan

1. [done] Fix the open-files leak — Piped's own session was never closed; measured 15 leaked fds, now 0
2. [done] Stop the 'Failed to fetch secrets' alarm and its repeat — spotapi's warning now goes to debug and the failed lookup is cached
3. [done] Make one bad song stop cancelling the rest — asyncio.gather abandoned every later song; now return_exceptions=True
4. [done] Stop throwing away songs whose metadata lookup failed — Error lacked the song url prefix, so the retry code could never match it
5. [done] Make 'YT-DLP download error' say why it failed — The log line printed only the class name and url, dropping the cause underneath
6. [done] Document the real causes of that error — troubleshooting.md listed only Deno; now a table of the common causes and what retries happen
7. [done] Store the download queue on disk — spotdl/utils/queue.py: atomic JSON file, survives restarts, interrupted job goes back to waiting
8. [done] Run queued downloads one at a time in the background — spotdl/utils/queue_worker.py: one thread, closes its Downloader, marks jobs done or failed
9. [done] Add the queue page and endpoints to the portal — /queue page, queue + queue-panel templates, /client/queue routes and /api/queue JSON endpoints, navbar link
10. [done] Remember which playlists are downloaded and what is missing — PlaylistRecord keeps every song address and which came back, so 42/57 and complete are known
11. [done] Reject addresses that are not Spotify links — Verified live: 'notarealurl' was accepted, now 400 with a plain message
12. [done] Test, compile and run the portal for real — 20 new tests (71 total, all pass); compileall OK; real localhost server served the page and every endpoint
