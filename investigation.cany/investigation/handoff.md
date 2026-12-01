# Handoff

TURN 4 DONE: one YouTube error no longer poisons every later song.

THE PERSON ASKED: "once we get 'AudioProviderError: YT-DLP download error -', all songs after get the same error. How do we fix this?"

ROOT CAUSE (verified by running yt-dlp, not just reading):
- spotdl/providers/audio/base.py builds ONE AudioProvider whose ONE YoutubeDL
  handler is reused for every song. downloader.search() walks the same shared
  self.audio_providers list for every song.
- yt-dlp CACHES one extractor instance per site on the handler
  (YoutubeDL.get_info_extractor("Youtube") is the SAME object every call;
  confirmed `a is b` -> True, `_ies_instances` dict exists).
- Any attribute left on that cached extractor survives to the next song.
  Proved: set ie._spotdl_poison, then the next get_info_extractor returns the
  poisoned object. A call that fails half-way leaves state behind, so every
  later song fails identically.
- Second amplifier: get_views() called get_download_metadata() unguarded during
  search() tie-breaking, so ONE failed view lookup aborted the whole search.
- Third amplifier: search() called audio_provider.search() with no try/except,
  so a raising provider skipped the remaining providers and surfaced as the
  song's error.

FIXES (all in base.py + downloader.py):
1. NEW AudioProvider._discard_cached_extractors(): clears the handler's
   _ies_instances dict. Called in get_download_metadata()'s except block right
   before raising, so the next song starts from a clean extractor.
2. get_views() now catches AudioProviderError and returns 0 (a view count only
   ranks search results; it must not lose the song). Also data.get("view_count")
   or 0 instead of data["view_count"] (KeyError if absent).
3. downloader.search() wraps each provider call in try/except, logs and
   CONTINUES to the next provider; remembers last_error and re-raises it at the
   end so a refusal is not mislabelled "No results found". If no provider
   raised, still raises LookupError("No results found ...").

TESTS: NEW tests/utils/test_no_cascade.py - 6 tests, all pass:
  failing provider doesn't stop others; finds-nothing still = LookupError;
  a refusal is AudioProviderError not LookupError; failed download clears
  cached extractors (1 -> 0); next song works after one fails; missing view
  count returns 0.
Totals: 6 + 9 (test_retry) + 10 (test_long_lists) = 25 pass, 0 fail.

VERIFICATION (offline; NO YouTube/Spotify network):
- py_compile OK on base.py, downloader.py, retry.py, spotify.py, artist.py and
  all three test files. `import spotdl, ...downloader, ...audio.base,
  ...audio.youtube` OK.
- Full-stack: pool_download with a search that raises AudioProviderError from
  RuntimeError("HTTP Error 429") then stops erroring -> 2 search attempts,
  one retry warning. Turn-3 retry still works.
- Old-vs-new proof: old code next song saw stale state "HTTP Error 429";
  new code saw None.

TRAPS:
- pytest NOT installed, no network. Run tests via /tmp/pyshim
  (runtests.py + pytest.py shim supporting both setattr(obj,...) and
  setattr("mod.attr",...)).
- No ev_ ids exist (builder toolset only) -> core_finding_record impossible.
  Do not invent one.
- Do NOT claim a 50-song cap exists.
- capture/, craft.json, feed.json, inbox/, investigation.cany/ are Craft
  Anything's records - untracked, must NOT be touched or deleted.
- Remaining >88-char lines in downloader.py (224, 269, 607, 878, 888) and
  base.py:267 are all PRE-EXISTING (checked each).
- _ies_instances is yt-dlp private API; guarded with getattr + isinstance so a
  future yt-dlp without it cannot crash.
- My first attempt gated the re-raise on is_transient_error(last_error); that
  FAILED a test because a bare AudioProviderError with no __cause__ has no
  transient marker. Now any provider exception is re-raised. is_transient_error
  is still imported and still used at line ~418 by pool_download.

NEXT (optional): retry playlist/album METADATA calls; expose the pause as
--retry-delay (retry_delays() already reads constants at call time).
