# Brief

**Question:** Why does one error make the rest of the songs in a download run fail with "Error occurred while reinitializing song: Failed to complete request."?

**Purpose:** They see a cascading failure in real runs and want the cause fixed, not just explained.

**Targets:**
- /Users/logan/Documents/GitHub/spotify-downloader

**Constraints:**
- Do not hit the real YouTube or Spotify network
- Edit in place; change only the files this request needs
- Never claim a 50-song cap exists
- Turns 3-10 work must not regress; 71 tests must grow, never shrink

**Done when:** The real code path that turns one failure into many is identified, and a fix is verified by tests that fail without it.
