> **Provenance:** Written by Claude (Anthropic) while doing the work it
> describes. Reviewed in the normal course of review, but not audited line by
> line. See [README.md](README.md).

# User guide

discjockey rips CDs into a FLAC library. Each album's names and tags come
from a **catalog file**: a plain-text list of track titles at the same path
under a catalog root as the album has under the music root. For the album
`Classical/Scarlatti/Ross`, the catalog is `<catalog>/Classical/Scarlatti/Ross`
and the FLACs go in `<music>/Classical/Scarlatti/Ross/`. The format is in
[catalog-format.md](catalog-format.md).

Everything is safe to interrupt. Ctrl-C, a reboot, a lost network share or a
crash never leaves a half-written file in the library, and running the same
command again picks up where it stopped.

## Setting up a machine

1. Native tools:
   - **Linux:** `sudo apt install cdparanoia flac libcdio-utils eject`
   - **macOS:** `brew install libcdio-paranoia flac libcdio`

   `libcdio-utils`/`libcdio` provide `cd-info`, used only to read CD-TEXT
   when MusicBrainz doesn't know a disc. It's optional.
2. The package: `uv sync` in a checkout, then run commands as `uv run dj …`.
3. Configuration: `~/.config/discjockey/config.toml` (or `$DJ_CONFIG`). If
   you have an old `~/.djrc`, `dj config migrate --write` converts it.
   Minimal:

   ```toml
   [paths]
   music = "/Volumes/Music"      # the FLAC library (a mounted share is fine)
   catalog = "/Volumes/Catalog"
   ```

4. `dj doctor` checks everything: paths, tools and versions, the drive, free
   staging space, and on macOS whether inserting a music CD launches Apple
   Music (set System Settings → CDs & DVDs → "When you insert a music CD" to
   Ignore; the pane appears only while a drive is connected).

### Settings

`dj config show` prints every setting, its value and where it came from.
Precedence: command line (`--set key=value`, or `--music`/`--catalog`) >
environment (`DJ_<SECTION>_<KEY>`, e.g. `DJ_PATHS_MUSIC`) > config file >
default.

| Setting | Default | Meaning |
|---|---|---|
| `paths.music` | — | Root of the FLAC library |
| `paths.catalog` | — | Root of the catalog files |
| `paths.staging` | `~/.local/share/discjockey/staging` | Local space for rips in progress. Keep it off the network |
| `drive.device` | Linux `/dev/cdrom`; found on macOS | CD device |
| `rip.engine` | `auto` | `cdparanoia`, `cd-paranoia` (libcdio), or `auto` (cdparanoia if installed) |
| `rip.retry_suspect` | `2` | Extra attempts for a track that had skipped sectors |
| `rip.keep_staging_days` | `14` | Days a published disc stays in staging |
| `tags.preserve` | `["REPLAYGAIN_*"]` | Tags kept when (re)tagging; globs allowed. Everything else not set by the catalog is cleared |
| `lookup.musicbrainz_url` | `https://musicbrainz.org/ws/2` | Only change for a mirror |
| `editor.command` | `$VISUAL`, `$EDITOR`, `vi` | Editor for catalog drafts |
| `[tools]` table | PATH lookup | e.g. `flac = "/opt/homebrew/bin/flac"` |

## Everyday workflows

### A new album: `dj intake`

```
dj intake Soundtracks/Videogames/Triangle\ Strategy 4
```

Each disc goes in once. For each disc, discjockey identifies it
(MusicBrainz, then CD-TEXT, then `Track N` placeholders), rips it into local
staging, and ejects it. Insert the same disc twice and it says so. After the
last disc it writes a draft catalog and opens your editor. Fix titles, add
sets, mark unwanted tracks with `---`; leave the `~discid` lines alone. When
you save, it checks the catalog against what was ripped (it must parse, and
each disc's track count must match), lets you re-edit if not, and then
publishes every disc from staging. No disc is needed for that.

The catalog file doesn't appear until after the last disc, so an interrupted
intake never leaves a partial catalog. Run the same command again to
continue: discs already ripped aren't asked for again.

If the catalog already exists, `dj intake` is the same as `dj rip`.

### An album you already have a catalog for: `dj rip`

```
dj rip Classical/Scarlatti/Ross
```

For each disc not yet in the library, it asks for the disc, checks it's the
right one *before writing anything* (track count; its `~discid` if the
catalog has one; whether it's another disc of this album you've already
ripped), rips it to staging, publishes it, and ejects it. A disc that's
already fully staged is published without being inserted. Running it on a
finished album changes nothing.

`--allow-wrong-length` rips a disc whose track count differs from the
catalog, taking only the tracks the catalog covers. `--no-eject` leaves each
disc in.

### Changing an album: edit the catalog, then `dj rename`

```
dj rename Classical/Scarlatti/Ross --dry-run
dj rename Classical/Scarlatti/Ross
```

The dry run shows every rename, retag and playlist change. The real run
checks everything first (file count, every file a readable FLAC; `--verify`
also fully decodes each one, slow over a network share) and changes nothing
if any check fails. Then it retags, renames through temporary names (so
renumbering is safe), and rewrites the playlists. Your own playlists, ones
not named like `N.N Name.m3u`, are left alone.

If it's interrupted, the album keeps a journal (`.dj-rename.json`). Run
`dj rename` again to finish, or `dj rename --rollback` to put back the old
names, tags and playlists exactly.

### Peeking at a disc: `dj ident`

`dj ident` with no arguments identifies the disc in the drive and prints a
catalog draft. It writes nothing and leaves the disc in. Status goes to
stderr, so `dj ident > draft.txt` works. `dj ident ALBUM [DISCS]` writes the
draft catalog for a whole album (all discs at once, atomically) without
ripping; `--force` replaces an existing catalog. Both `ident` and `intake`
take `--offline` (skip MusicBrainz) and `--no-meta` (no `~r`/`~a` lines).

### A catalog for an album that has none: `dj catalog`

`dj catalog ALBUM` rebuilds a catalog from an album directory: it strips the
number prefixes, recovers set names from the set playlists, takes titles
from the `TITLE` tags (which keep characters like `:` and `/` that filenames
lose), and for albums published by `dj rip` restores disc breaks,
`~discid` lines and `---` skips. `--stdout` prints instead of writing;
`--force` replaces an existing catalog. Set names containing `:` or `/`
can't be recovered, and a skipped track at the very end of a disc can't be
either.

## Other commands

| Command | What it does |
|---|---|
| `dj status` | Staged discs: progress, suspect tracks, and which album/disc each belongs to and whether it's published |
| `dj stage` | Rip the inserted disc into staging without a catalog (`--tracks 1,3-5`) |
| `dj eject` | Eject the disc |
| `dj doctor` | Check this machine is ready |
| `dj audit [PATH…]` | Check every catalog parses and each album directory matches its catalog (`--no-music`, `-v`) |
| `dj config show` / `path` / `migrate` | Settings |
| `dj transcode …` | The Ogg/MP3 cache builder, unchanged; see [transcode.md](transcode.md) |
| `dj beautify` | stdin filter: turns a pasted track list into catalog lines, inferring sets from shared title prefixes |
| `largo ZIP` | Extract a zip holding one album directory into the current directory, naming the tracks with the catalog scheme (sets inferred as by `beautify`) and writing its playlists. `-n` shows what it would do |
| `decamp ZIP` | Extract a Bandcamp zip into `Artist/Album/` in the current directory (`Anthology/Album/` for various artists; guest artists noted in filenames) |
| `winrip` | The original rip, frozen, for Windows; see `discjockey/winrip/__init__.py` |

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Done |
| 1 | Something failed (a track, a publish, a rename check); details above it |
| 2 | Setup problem: config, a missing tool, no drive, library not mounted |
| 3 | Done, but some tracks are suspect |
| 130 | Interrupted; run the same command again to continue |

## When something goes wrong

- **Suspect tracks.** paranoia skipped sectors it couldn't read, even after
  `rip.retry_suspect` extra attempts (the best attempt is kept). The track
  is published anyway, listed at the end, recorded in `.dj-rip.json` in the
  album directory, and `dj rip` exits 3 for that album from then on. Cleaning
  the disc and re-ripping is up to you. Corrections and other repairs are
  normal and don't make a track suspect.
- **A track failed.** That disc isn't published. Run the command again to
  retry; finished tracks aren't re-ripped.
- **The library is unreachable.** Ripping still works. Publishing fails with
  a message saying the tracks are safe in staging; once the share is back,
  `dj rip ALBUM` publishes them with no disc needed.
- **"refusing to overwrite … different audio".** A library file already
  exists with different audio than the rip. Nothing was written. Move one of
  them aside and run again.
- **macOS: the drive's eject button does nothing.** macOS ignores it while
  an audio disc is unmounted. `dj` remounts discs it leaves in the drive;
  otherwise use `dj eject` or `drutil eject`.
- **Staging is filling up.** Published discs are deleted after
  `rip.keep_staging_days`. Discs staged with `dj stage` and never published
  stay until removed by hand (`dj status` shows them).
