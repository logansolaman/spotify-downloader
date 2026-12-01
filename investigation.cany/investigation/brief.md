# Brief

**Question:** What keeps opening files/sockets in spotdl so that a longer run exhausts the open-file limit, and how do we fix it?

**Purpose:** Long downloads eventually crash with \"OSError: [Errno 24] Too many open files\", which ruins a whole run.

**Targets:**
- /Users/logan/Documents/GitHub/spotify-downloader

**Constraints:**
- Do not run anything that hits the real YouTube or Spotify network
- Edit in place; change only the files this request needs
- Never claim a 50-song cap exists
- Keep the turn-3 retry and turn-4 no-cascade behaviour working

**Done when:** The file-descriptor leak is found in the code and fixed, with a test proving descriptors are released as songs are processed.
