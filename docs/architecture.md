> **Provenance:** Written by Claude (Anthropic) while doing the work it
> describes. Reviewed in the normal course of review, but not audited line by
> line. See [README.md](README.md).

# Architecture

The rip side was rewritten in 2026 ([history](history/overhaul-2026.md)).
The one idea behind it: **the drive, the catalog and the network never meet
in one step.**

```
 CD ─► rip ─► local staging ─► publish ─► music library (often SMB)
       (drive only)  <staging>/<discid>/   (catalog + network only)
                       disc.json, NN.flac
```

Ripping writes only to local staging, keyed by the disc's MusicBrainz ID,
and never needs the catalog's names. Publishing reads only staging and the
catalog, never the drive. So a lost network share costs nothing (publish
later, no disc), a catalog mistake never means re-ripping, and every step can
be repeated.

## Module map

| Module | Role |
|---|---|
| `dj.py` | Entry point. Dispatches `transcode` and `beautify` itself (frozen code paths), everything else to `cli.py` |
| `cli.py` | argparse; global options work before or after the command |
| `config.py` | TOML config + `DJ_*` env + `--set`; `config show`, `.djrc` migration. Nothing is read at import time |
| `tools.py` | Finding native tools (`[tools]` overrides, PATH, Homebrew/system dirs) and install hints |
| `doctor.py` | Read-only checks behind `dj doctor` |
| `catalog/` | The pure catalog parser and naming scheme (no I/O except `parse_file`); `fromdir.py` inverts it for `dj catalog` |
| `ripper/toc.py` | TOC from `-Q` output; the MusicBrainz disc ID algorithm |
| `ripper/paranoia.py` | Runs the ripper, parses `-e` events into a `TrackResult` |
| `ripper/drive.py` | Disc presence, prepare/release, eject (Linux, macOS, fake) |
| `ripper/staging.py` | The staging directory and `disc.json` |
| `ripper/engine.py` | `rip_disc`: retries, best attempt, FLAC encoding, resume |
| `ripper/album.py` | `dj rip`: disc checking, rip, publish, per-disc loop |
| `ripper/commands.py`, `ui.py`, `inhibit.py` | `dj stage`/`status`, terminal output, sleep prevention |
| `publish.py` | Staged disc → library, atomically; `.dj-rip.json` |
| `rename.py` | Journaled rename, roll forward, rollback |
| `tagging.py` | mutagen: read, compare, write tags; audio MD5 |
| `fsutil.py` | Atomic writes and copies, fsync, temp names |
| `lookup/` | MusicBrainz, CD-TEXT, fallbacks, catalog drafts |
| `intake.py` | `dj ident` and `dj intake` |
| `library_commands.py` | `dj rename` and `dj catalog` front ends |
| `audit.py` | `dj audit` |
| `transcode.py` | Frozen; see [transcode.md](transcode.md) |
| `largo.py`, `decamp.py`, `beautify.py` | Small, independent tools |
| `winrip/` | Frozen original rip for Windows; imported by nothing |

## Ripping

**The ripper** is cdparanoia or libcdio's cd-paranoia (same CLI), run once
per track as `ripper [-d DEV] -e -w N out.wav`. With `-e` it writes one line
per paranoia callback to stderr, `##: <code> [<name>] @ <pos>`. Events are
counted **by name**; the two engines number them differently. `wrote` fires
once per sector, so a complete track has exactly as many `wrote` events as
sectors, which is the completeness check. `skip` means paranoia gave up on
sectors: the track is **suspect**. Everything else (`correction`,
`scratch repair`, …) is a repair, shown but not alarming.

**Per track** (`engine.rip_track`): rip to `NN.partial.wav`; on skips or a
failure, retry up to `rip.retry_suspect` times, keeping the attempt with the
fewest skips as `NN.partial.best.wav`; encode with `flac --verify` to a
partial name; fsync and rename to `NN.flac`; then record the result in
`disc.json`. A track is done only if `disc.json` records it *and* the FLAC
exists, so a crash between any two steps re-rips at most one track.

**Ctrl-C** (and SIGTERM, mapped to the same) kills the ripper, which doesn't
handle signals itself and leaves a partial WAV; partials are deleted and
`RipInterrupted` reports where it stopped. Exit 130.

**`disc.json`** holds the TOC, engine, creation time, per-track results
(status, attempts, skips, repairs, finish time), and once a disc is part of
an album: `album`, `disc_number`, `bound` (when), `published` (when),
and for intake, `lookup` (the identification, so a resumed intake needn't
ask again).

**Drives.**
- **Linux** asks the kernel (`CDROM_DRIVE_STATUS` ioctl).
- **macOS** parses `drutil status`, then `prepare()` runs `diskutil
  unmountDisk` (macOS auto-mounts audio CDs) and the ripper is pointed at
  `/dev/rdiskN`, because otherwise libcdio probes every disk on the
  system. While the disc is unmounted macOS ignores the drive's eject
  button, so anything that leaves a disc in the drive calls `release()`,
  which remounts it.
- `DJ_DRIVE=fake` selects the test drive.

**Sleep** is prevented for the length of a rip with `caffeinate -i -w PID`
(macOS) or `systemd-inhibit … tail --pid=PID -f /dev/null` (Linux).

## `dj rip ALBUM`

For each catalog disc not already published (`publish.disc_is_published`):

1. **Find it in staging without the drive** (`album.find_staged`): a fully
   staged disc bound to this album and disc number, or one whose ID the
   catalog pins with `~discid`. If found, skip to publishing.
2. Otherwise ask for the disc and run `rip_disc` with an `expect(toc)` hook
   (`album.disc_checker`) that rejects the wrong disc **before anything is
   written**: already staged as another disc of this album, a different
   `~discid`, or the wrong track count. `annotate` binds the staged disc to
   the album.
3. Publish it, then eject.

Failed tracks stop that disc from being published (exit 1). Suspect tracks
are published, then listed from `.dj-rip.json` at the end (exit 3). Staging
GC (`Staging.gc`) runs at the start: discs published more than
`rip.keep_staging_days` ago are deleted. Discs never published are kept.

## Publishing (`publish.py`)

`plan_disc` maps each staged track to its catalog filename and checks,
before any write, that every track is staged and that no existing library
file has *different audio* (STREAMINFO MD5). Then per track:

- **New file:** copy the staged FLAC to a local partial, tag it, then
  `fsutil.atomic_copy` to the library: write `.dj-partial-<name>`, fsync,
  rename, fsync the directory.
- **Existing file:** retag in place if its tags differ (catalog edited
  since), otherwise leave it.

Then playlists (atomic, unchanged ones untouched), then `.dj-rip.json`
(per-filename rip status, disc ID, disc and track number, engine), then
`published` in `disc.json`. Checkpoints `tagged`/`copied`/`playlists` are
where the crash-sweep test interrupts it. A `progress` object (see
`ui.CopyMeter`) gets per-file and per-chunk callbacks.

## Rename (`rename.py`)

The album's FLACs, sorted, pair one-to-one with the catalog's tracks; that's
what makes the numbered names order-preserving. `plan_rename` validates
everything first (count, every file a valid FLAC, optional full decode, no
duplicate targets) and builds the moves through temporary names
`.dj-rename-NNNN.flac`. Names equal after NFC normalization don't move.

`execute` writes the journal `.dj-rename.json` (the plan, old tags, old
playlists) and then runs phases **tags → stash → place → finish**, saving
the phase as it goes. The phase is what makes recovery unambiguous when
names overlap (A→B while B→C): in `stash`, files are found at old-or-temp
names; in `place`, at temp-or-new names. `roll_forward` resumes from the
recorded phase; `rollback` undoes in reverse and restores the exact old
tags and playlists. `.dj-rip.json` entries are remapped to the new names
(and back), tracked by a flag in the journal so it happens exactly once.

## Identification (`lookup/`, `intake.py`)

`lookup.identify(toc)` tries MusicBrainz, then CD-TEXT, then placeholders,
and records why each step fell through in `Lookup.notes`, which are
printed. It always returns a result with exactly as many tracks as the disc.

- **MusicBrainz** (`lookup/musicbrainz.py`): one GET per disc,
  `/ws/2/discid/<id>?toc=…&inc=recordings+artist-credits&fmt=json`. With
  the TOC included, MusicBrainz falls back to a fuzzy TOC match when the
  disc ID is unknown. 15 s timeout, four retries backing off 1, 2, 4, 8 s
  on network errors, 429 and 5xx; 404 is "not found". The medium is chosen
  by disc ID (exact match) or track count (TOC match). Titles are the
  release's track titles. CD stubs are accepted, with a note.
- **CD-TEXT** (`lookup/cdtext.py`): parses `cd-info` output, first
  language block only. Written from libcdio's source; not yet checked
  against real output.
- **Drafts** (`lookup/draft.py`): `~discid` per disc, `~r`/`~a` when they
  change, a blank line at the start of later discs, and leading catalog
  markup removed from titles.

**`dj intake`** identifies inside `rip_disc`'s `expect` hook, so a disc is
read once: identify, then rip, with the lookup stored in `disc.json` through
`annotate` (which is read after `expect` runs). After the last disc it
writes the draft atomically, runs the editor until `check_draft` passes,
then calls `rip_album`, which finds every disc in staging and publishes.

## Configuration and tools

Settings are declared once in `config.SETTINGS` (key, type, default, help,
choices); env names are derived (`paths.music` → `DJ_PATHS_MUSIC`).
`tools.find(name)` checks `[tools]`/`DJ_TOOLS_<NAME>`, then PATH, then
`/opt/homebrew/bin`, `/usr/local/bin` (macOS) or `/usr/local/bin`, `/usr/bin`, `/bin` (Linux).
`tools.ripper()` honors `rip.engine`.

## Exit codes

0 ok · 1 failed · 2 setup problem · 3 suspect tracks · 130 interrupted.
These are part of the interface (scripts and the maintainer rely on them).
