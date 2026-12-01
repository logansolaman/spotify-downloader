# Brief

**Question:** Can spotDL's localhost web portal queue downloads, keep the queue on disk, and remember which playlists are already downloaded?

**Purpose:** They want to line up several playlists on the local portal instead of pasting one address at a time, and to see at a glance which playlists are finished.

**Targets:**
- /Users/logan/Documents/GitHub/spotify-downloader

**Constraints:**
- Do not run anything that hits the real YouTube or Spotify network
- Edit in place; change only the files this request needs
- Never claim a 50-song cap exists
- Extend the existing spotdl web portal, do not build a second server
- Turn 3-9 work must not regress; the test count must grow, never shrink

**Done when:** A localhost queue page that adds, lists, removes and clears jobs, a queue stored on disk that survives restarts, and a record of which playlists are already downloaded with what is still missing - all verified by tests and a real local server run.
