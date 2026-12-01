# What happens when you run `spotdl`

This page follows one command from the moment you press Enter to the moment you
have a tagged music file. It is written from the code, so you can jump to any
step to read it yourself.

```bash
spotdl https://open.spotify.com/track/0VjIjW4GlUZAMYd2vXMi3b
```

---

## 1. The command starts

`spotdl` is a small entry point installed with the package
(`pyproject.toml` → `spotdl = "spotdl:console_entry_point"`).

`console_entry_point()` calls `entry_point()`, which is the start of everything.

## 2. Housekeeping before any download

`entry_point()` (`spotdl/console/entry_point.py`) does a short list of checks:

1. **Creates a config file** if you don't have one yet.
2. **Runs a one-off action and stops** if you asked for one — `--generate-config`,
   `--check-for-updates`, `--download-ffmpeg`, `--download-deno`. These never
   download music.
3. **Reads your options** and merges them with defaults into settings.
4. **Checks FFmpeg is installed.** FFmpeg is the separate program that turns
   audio into mp3/flac/…; without it there is nothing to convert with, so it
   stops with a clear message.
5. **Warns (but carries on)** if YouTube Music might be blocking you.
6. **Sets up the Spotify login** used for reading song details.
7. **Builds the `Downloader`** and hooks up Ctrl-C so an interrupt still saves
   its cache and closes cleanly.

## 3. The `Downloader` gets ready

The `Downloader` constructor (`spotdl/download/downloader.py`) prepares the
tools every song will need:

- **a limit on how many songs run at once** (the `threads` setting),
- **a progress display** for the terminal,
- **a scan of your output folder** so it already knows which songs you have,
- **the lyrics providers** you enabled,
- **the audio providers** — the services that will actually supply the audio
  (YouTube, YouTube Music, Piped, …).

This is a one-time setup: the same providers are reused for the whole run.

## 4. Your link becomes a list of songs

`download()` (`spotdl/console/download.py`) calls `get_simple_songs()`, which
turns each thing you typed into a `Song` record:

| You type | What happens |
| --- | --- |
| A Spotify track, album or playlist URL | It is expanded into that list of tracks |
| `Artist - Song name` | It is looked up on Spotify |
| A YouTube/SoundCloud/Bandcamp link plus a Spotify link | The first is used as the audio source for the second |

The result is a flat list of songs. Your options are applied here too —
playlist numbering, skipping albums, using YouTube Music's extra data, and so on.

## 5. Every song is queued

`download_multiple_songs()` does the bookkeeping:

- adds whole albums if `--fetch-albums` is on, and removes duplicates,
- drops anything already in your archive file,
- tells the progress display how many songs to expect,
- and starts one task per song, all at once.

The `threads` limit from step 3 decides how many of those actually run
simultaneously; the rest wait their turn. That waiting is why a big list doesn't
overwhelm the network.

## 6. One song, step by step

Each song runs `pool_download()` → `async_search_and_download()`. If a song hits
a temporary YouTube refusal, `pool_download()` waits about a minute and tries
again before giving up (see `spotdl/utils/retry.py`).

Inside a single song:

1. **Sanity check.** If the song has neither a Spotify id nor a URL, it is
   reported and skipped.
2. **Fill in the blanks.** If details are missing (title, genres, track number…)
   it asks Spotify again.
3. **Work out the file name** from your `output` template, e.g.
   `{artists} - {title}.{output-ext}`.
4. **Skip it if you already have it.** An existing file (or a `.skip` file next
   to it) means no download at all.
5. **Find audio on a provider.** `search()` asks each audio provider in turn for
   the best match. YouTube searches for `"artist - title"`, compares the
   candidates, and returns the winning video's URL. A provider that errors is
   skipped and the next one is asked — one refusal does not cancel the song.
6. **Download the audio** with yt-dlp into a temporary folder, as
   `<video-id>.<ext>`.
7. **Convert it** with FFmpeg to your chosen format and bitrate. If yt-dlp
   already produced exactly the format you wanted, the file is simply moved
   instead of re-encoded — faster, and no quality loss.
8. **Trim sponsor segments** (if `--sponsor-block` is on), using community
   timestamps from SponsorBlock.
9. **Write the tags** — title, artists, album, cover art, track number and the
   Spotify URL — into the finished file.
10. **Write a lyrics file** if `--generate-lrc` is on.
11. **Close the downloader.** The per-song downloader keeps a connection to the
    audio provider; closing it hands those files back so a long list can't run
    out of open files.

Then the finished path is recorded, so later songs in the same run know about it.

## 7. Afterwards

When every song has finished, `download_multiple_songs()` reports:

- **how many songs failed**, and which ones if you passed `--print-errors`
  (`--save-errors <file>` writes them down),
- the updated **archive**, if you use one,
- and finally the Spotify cache is saved and the progress display is closed.

You end up with audio files named from your template, tagged, and ready to play.

---

## Where to look in the code

| Step | File |
| --- | --- |
| Command starts | `spotdl/console/entry_point.py` |
| Options and config | `spotdl/utils/arguments.py`, `spotdl/utils/config.py` |
| Your link → songs | `spotdl/utils/search.py` |
| Queueing, retries, one song | `spotdl/download/downloader.py` |
| Choosing the right video | `spotdl/providers/audio/base.py` |
| Downloading audio | `spotdl/providers/audio/youtube.py` |
| Converting | `spotdl/utils/ffmpeg.py` |
| Tags and cover art | `spotdl/utils/metadata.py` |
