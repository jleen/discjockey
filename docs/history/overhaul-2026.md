> **Provenance:** Written by Claude (Anthropic) while doing the work it
> describes. See [../README.md](../README.md).
>
> **This is a historical record.** It's the proposal for the 2026 rewrite as
> the maintainer approved it (sections 1–9, addressed to the maintainer),
> their decisions (section 10), and notes written at the end of each phase
> (sections 11 onward). Plans in the early sections changed as the work
> went on; the phase notes say how. For how things work now, see
> [../architecture.md](../architecture.md) and the other documents in
> `docs/`.

# discjockey overhaul: proposal

Status: **done.** Merged to `main` at the end of phase 5 (section 15).

---

## 1. What's there today

### Transcode: isolated already, so we keep it that way

`discjockey/transcode.py` is **fully self-contained**. It has its own argparse, uses only the stdlib, and imports nothing from `config.py`, `platform.py` or any other module in the package. Its one link to the rest of the codebase is the `transcode` branch in `dj.py`, which lazy-imports it.

So protecting transcode is easy. **The proposal never edits `transcode.py`**, and `dj transcode …` keeps behaving exactly as it does now. Section 7 covers how we guard that.

### Rip and related commands: what I found

Beyond the problems you listed, reading the code turned up these:

| # | Problem | Where | Effect |
|---|---|---|---|
| 1 | `write_playlists` calls `os.makedirs(album_path)` unconditionally | `rip.py` | Re-running a rip fails if the album dir exists. That's why you have to delete it by hand or pass `-d` |
| 2 | flac won't overwrite an existing output file | `rip.py` | Resuming a partly ripped disc fails on the first track that already exists |
| 3 | With `-d N`, `linear_num` restarts at 1 | `rip_and_encode` | **TRACKNUMBER tags are wrong** on resumed rips (a later `rename` hides this) |
| 4 | The cleanup handler calls `os.remove(output_file)` on the SMB mount | `rip_and_encode` | When the network drops, the cleanup fails too and **hides the original error** |
| 5 | cdparanoia exits 0 even after skipping unreadable sectors (unless `-X`) | `rip_and_encode` | Unrecoverable errors are **silent**, as you've seen. Only the scrollback shows them |
| 6 | `rename` rewrites the playlists *before* renaming any files, then renames and retags one file at a time | `rip.py` | A failure partway leaves a mix of old and new names, and playlists that point at files that don't exist |
| 7 | `rename` raises if a new name equals some other file's *old* name | `rename_files` | Renumbering (e.g. inserting a set that shifts `03 X` to `04 X`) can't be done in one go |
| 8 | `config.py` parses `sys.argv` and reads `~/.djrc` **at import time** | `config.py`, `platform.py` | That's where the "load_eagerly_initialized_modules" hack comes from. Every command gets the rip flags |
| 9 | `fit.intake` calls `ident.ident(exit_on_fail=False)`, but `ident()` takes no arguments | `fit.py` | `dj intake` is **broken** (TypeError) |
| 10 | `register.py` refers to `config.gracenote_client`, which doesn't exist, and runs at import | `register.py` | Dead code (Gracenote) |
| 11 | `pmset.py` needs `pyobjc`, which isn't in the dependencies | `pmset.py` | On a clean uv install, Mac rips would hit an ImportError |
| 12 | Tool paths are hardcoded to `/usr/local/bin/...` on Mac | `platform.py` | Wrong on Apple Silicon Homebrew (`/opt/homebrew`) |
| 13 | Disc detection uses `cd-discid` (a subprocess), but ident uses libdiscid (python `discid`) | `platform.py`, `ident.py` | Two mechanisms for one job |
| 14 | A multi-disc `ident` appends to the catalog disc by disc | `ident.py` | A failure on disc 2 leaves a partial catalog, and the next run refuses with "Already exists" |
| 15 | Support code for Windows, Cygwin and WSL, plus the `rip_bin`/`scratch` hook for an external ripper | `platform.py`, `config.py` | Cygwin and WSL get dropped. The Windows path is kept as a frozen `winrip` (see section 10) |

Your open issues line up with this: #2 (store TOC in catalog), #4 (fail fast on the wrong disc), #6 (retry if the catalog or album exists) and #3 (less chatty status) are all covered below.

---

## 2. Rewrite or refactor? Recommendation: **a clean reimplementation, in Python, in this repo**

**A clean rewrite**, because the problems are in the architecture: import-time config, a pipeline that writes straight to the network destination, and no persistent state. The rip side is only about 900 lines, and it's the architecture that needs to change, not the details. The few parts that are good get ported deliberately, with tests proving the port matches the original. The main one is the **catalog parser and filename generator**, which has to stay byte-for-byte compatible with 20 years of albums.

**Python** because:
- The work is orchestration: subprocesses, file state, a network API, terminal UI. Python does all of that well, and the speed-critical parts (ripping, encoding) run in external tools anyway.
- You know it, transcode stays in Python, and uv already handles the environment.
- The ecosystem fits: `discid`/libdiscid, `musicbrainzngs`, `mutagen` (tags in pure Python, so no metaflac), `rich` (progress display).
- Rust or Go's main draw would be shipping a single binary. We still depend on cdparanoia, flac and libdiscid either way, so that benefit mostly disappears. Two languages in one small personal repo would cost more than they gain.

**Existing rippers** (whipper, cyanrip, XLD, abcde): I looked at building on one. whipper is Linux-only, XLD is Mac-only, and none of them speak your catalog format or naming scheme. The resume and publish logic below would have to be written either way, and that's the hard part. I recommend our own orchestration with a **pluggable engine** (cdparanoia, or libcdio's maintained `cd-paranoia` fork, which has the same CLI including `-e`).

**libparanoia versus `cdparanoia -e`:** I recommend `-e`. Binding the C library through ctypes or cffi on two operating systems is fragile. `-e` gives us a stable, line-oriented stream of every paranoia callback (`##: <code> [<name>] @ <sector>`), including **read, verify, jitter, correction, scratch, skip, drift and read error**. From that we get a live progress bar, counts per track, and above all reliable detection of skipped sectors. libparanoia would give the same information with much more risk.

---

## 3. Core architecture: stage locally, publish atomically

The main design change is to **separate ripping from naming and from the network**:

```
 CD ──► [RIP] ──► local staging (keyed by disc ID) ──► [PUBLISH] ──► music dir (SMB)
                    ~/.local/share/discjockey/              uses the catalog
                    staging/<discid>/                        for names and tags
                      disc.json   (TOC, per-track results)
                      01.flac 02.flac …
```

### Rip (talks to the drive, never to the network)
- Each track: `cdparanoia -e` writes a WAV to local scratch, then `flac --verify` encodes it to `NN.flac.partial`, which is renamed to `NN.flac` with fsync. The result goes into `disc.json`: ok, or suspect (skips, read errors), with the counts.
- **Resume is automatic.** A track counts as done when `NN.flac` exists and `disc.json` says so. Ctrl-C, a reboot or a crash loses at most the current track's partial file. No `-d` flag.
- **Ctrl-C** is handled: cdparanoia is killed, the partial file discarded, and you get a clear "paused at disc 2, track 7, run `dj rip <album>` to continue" message.
- **Sleep is prevented** with `caffeinate -i -w <pid>` (Mac) and `systemd-inhibit` (Linux). No pyobjc.
- **Wrong disc detection (#4):** the inserted disc's TOC/discid is checked against what the catalog expects *before anything is written*. The disc ID is recorded once a disc has been seen. With the optional catalog `~discid` directive (phase 4) the tool can even say "this is disc 3, I need disc 2".
- **Suspect tracks still get published, with a loud warning** (your call). They are flagged in the end-of-disc summary, in `dj status`, and by a non-zero exit code.
- **Unrecoverable errors are reported loudly:** an end-of-disc summary table, suspect tracks in red, a log saved to disk (`dj status` shows it later), and a **non-zero exit code**. A retry policy is configurable, for example re-rip a suspect track up to N times before marking it bad; `dj rip --retry-suspect` re-rips only those tracks.

### Publish (talks to the network, never to the drive)
- Builds a full **plan** from the catalog: each staged track maps to a destination filename and tags, plus the playlists. Everything is validated *before* any write: track counts, name collisions, catalog parse errors.
- Each staged FLAC is **verified as a valid FLAC** (decode check) before publishing. A corrupt file from a bad rip is caught here, not halfway through a later rename.
- Each track is tagged in staging (mutagen), copied to `dest/.<name>.partial`, fsynced, then renamed to its final name. Playlists are written last, also via temp file and rename.
- **Idempotent:** a file that already exists with matching content (size plus a checksum or verify) is skipped. If the network drops, the files are safe in staging. You just run `dj rip <album>` (or `dj publish <album>`) again when it's back, **without the disc**.
- Staging is cleaned up after a successful publish (kept N days, configurable, so you can re-publish).

### Benefits
- **Network down during rip:** ripping carries on locally; publishing retries later. No manual cleanup.
- **Ctrl-C or reboot:** just run the same command again.
- **cdparanoia errors:** detected, summarized, recorded, exit code ≠ 0.
- **A better intake flow:** today `intake` makes you swap discs twice (ident pass, then rip pass). With staging keyed by disc ID, **intake is one pass**: insert disc → identify → rip to staging → eject → next disc. Then the editor opens on the catalog draft, and saving it publishes. A catalog mistake never means re-ripping.

### Rename: transactional
`rename` uses the same planner, but the source is the files already in the music dir:
1. **Plan and validate everything** (sorted old names map to new names and tags). Every file must parse as a valid FLAC, which catches the corrupt file that broke your last rename before anything changes. `--dry-run` shows a diff.
2. Write a **journal** (`.discjockey-rename.json` in the album dir) before changing anything.
3. **Tags first.** Tag changes don't affect sort order, so a half-finished tag pass is harmless and safe to repeat.
4. **Rename in two steps:** old → `.djtmp-NNN` → new. This handles any renumbering (bug 7), and the journal records how far it got.
5. Playlists are replaced atomically, and stale ones removed. Then the journal is deleted.
6. If interrupted, `dj rename <album>` sees the journal and **rolls forward**; `--rollback` restores the old names. Order is never lost, because the journal holds the full mapping.

### Other things transcode won't trip over
- Dotfiles and `.partial` files in the music dir are already ignored by transcode (it skips names starting with `.`), so the publish and rename temp files are safe. I checked this against `transcode.py`.

---

## 4. Configuration

One clear rule: **CLI flag > environment variable > config file > built-in default**, and nothing is parsed at import time.

- **File:** `~/.config/discjockey/config.toml` (XDG, on both Mac and Linux), overridable with `DJ_CONFIG`. One file per machine, since paths differ between your Mac and your Linux box.
- **Environment:** `DJ_<SECTION>_<KEY>` (e.g. `DJ_PATHS_MUSIC`). The old `DJRC` is read only by the migration command.
- **Tools** are found on `PATH` by default (`shutil.which`). No hardcoded `/usr/local/bin`; overrides go under `[tools]`.
- **`dj config show`** prints the effective value of every setting **and where it came from**. **`dj config migrate`** turns an existing `~/.djrc` into TOML.
- **CLI:** real subcommands (`dj rip`, `dj rename`, …), each with only its own flags and `--help`. Shell completion (#5) comes cheaply.
- **transcode keeps its existing flags**, untouched. It's outside this system unless you later decide otherwise.

Sketch:

```toml
[paths]
music   = "/Volumes/Music"        # or the existing "host:share:dir" form, if you still use it
catalog = "~/Catalog"
staging = "~/.local/share/discjockey/staging"

[drive]
device = "/dev/cdrom"             # Linux; on Mac it's found automatically

[rip]
engine = "cdparanoia"             # or "cd-paranoia" (libcdio)
retry_suspect = 2
keep_staging_days = 14

[tools]                           # all optional; default is PATH lookup
cdparanoia = "/opt/homebrew/bin/cdparanoia"

[editor]
command = "vi"                    # default $VISUAL / $EDITOR
```

---

## 5. Dependencies

**Recommendation: keep using brew and apt for the native tools.** That is still the standard approach for mature system packages like cdparanoia and flac. On top of that:

- **`dj doctor`** checks every required tool and library (presence, version, a quick functional check such as reading the drive's TOC) and prints the exact `brew install` / `apt install` line for anything missing.
- A **`Brewfile`** and an **apt package list** checked into the repo (`brew bundle` / `xargs apt install`).
- **Fewer native dependencies:** **metaflac** is replaced by `mutagen` for rip and rename, **cd-discid** by libdiscid (already used), **drutil-parsing for TOC** goes, and **pyobjc** is replaced by `caffeinate` and `systemd-inhibit`. What remains for rip: `cdparanoia`, `flac`, `libdiscid`, and `eject`/`drutil`/`diskutil` from the OS.
- Python: `requires-python >= 3.11` (for `tomllib`), managed by uv as now. transcode is stdlib-only and runs fine on 3.11+.
- Nix or containers would be more reproducible, but they're overkill here and awkward with optical drive access on a Mac. Not recommended.

---

## 6. Testing and mocking (so neither of us needs the drive most of the time)

Three layers:

1. **Fake `cdparanoia` executable** (a small Python script installed in the test PATH). It speaks the real CLI: `-Q` TOC output, the `-e` stderr protocol, WAV output, exit codes. It's driven by a fixture "disc" (TOC plus generated audio) and a **fault script**: skip sectors in track 3, die with a read error in track 5, hang, run slowly. This exercises the real subprocess and parsing code end to end. Its output format will be **based on captures from your actual drives** (see section 8).
2. **In-process fakes** for the drive (wait, TOC, eject), MusicBrainz (recorded JSON responses, including a 404 and a CD stub), and the destination filesystem. The destination fake can **inject errors** such as EIO, ENOTCONN or "disk vanished" at any point.
3. **Crash-point sweep tests**, which give the strongest guarantee of idempotence: for rip, publish and rename, inject a failure (exception, SIGINT, network loss) at *every* step k, resume, and assert that the final state is **identical** to an uninterrupted run.

Plus:
- **Catalog compatibility tests:** the new parser and filename generator are checked against the *old* `make_playlists` on a large set of synthetic catalogs (sets, skips, `~` metadata, multiple discs, unicode, odd characters).
- **`dj catalog audit` (a new command, also for you to run):** parses **every catalog file** you have with both the old and new parser and reports any difference, then checks each album dir against the filenames its catalog says it should contain. Run once on your real library, this proves the port is safe, and it remains a useful library health check (it also covers part of #1, "detect moved files").
- **CI:** GitHub Actions on `ubuntu-latest` and `macos-latest`, with flac/vorbis-tools/libdiscid installed.

---

## 7. Protecting transcode

- `transcode.py` stays **byte-identical**. A test pins its SHA-256, so CI fails if anyone, including me, edits it by accident. Changing the hash would be a deliberate, visible act.
- **A golden test for transcode:** a small fixture music tree (FLAC, Ogg, MP3, m3u, nested dirs, a spurious cache file) is run through `dj transcode` and the resulting cache tree is compared to a golden snapshot: names, link counts, playlist contents, tags. A second run must be a no-op. This guards against changes to `dj.py`, pyproject or the Python version.
- `dj transcode` dispatch stays a lazy import that passes argv straight through and loads nothing else. I'll also add a `dj-transcode` console script as a stable direct entry point; you don't have to use it.
- The golden test follows your cron (on Python 3.13): a first pass from the master tree to the ogg cache, with your tool flags, `--skip_dir` list and `--keep_sigil` list, then per-sigil passes (`--music $OGG_CACHE --cache …/$sigil --sigil .$sigil`). **Done in phase 0.**

---

## 8. Hardware testing: when I'll need you

| When | What | Time |
|---|---|---|
| **Phase 0** (early) | Run a capture script I'll write on **both** machines: `cdparanoia --version`, `-Q` TOC, a `-e` rip of one track (to a throwaway file), drive model. If you have a **scratched disc**, capturing a track from it with skips would be very valuable. This makes the fake cdparanoia faithful | ~15 min |
| End of phase 2 | First real rip into staging on each machine | one disc each |
| Phase 5 (acceptance) | Real scenarios: unmount or disconnect SMB mid-rip, Ctrl-C mid-track, reboot mid-album, wrong disc, scratched disc, rename interrupted | an evening |

If you'd rather I run things myself, this cloud session can attach to a folder on your Mac or Linux box through Remote Control (with your approval each time). Otherwise I'll hand you scripts and you paste the output back.

---

## 9. Phases

Each phase ends with green CI and a short note from me. You review at whatever granularity you like.

**Phase 0: safety net** (no behavior change). *Done, except branch protection (yours) and the hardware captures (yours, with `tools/capture_drive.py`).*
- Create the `overhaul` branch; protect `main` (require PRs, no force-push or deletion). Your token has admin, so I can do this through the API once you approve.
- CI, the transcode hash pin and golden test, catalog compatibility tests written against the *current* code.
- Hardware capture script.

**Phase 1: foundations.** *Done; see the notes after this list.*
- New package layout and CLI skeleton (`dj <subcommand>`), the config system (`config show`, `config migrate`), tool discovery, `dj doctor`.
- `discjockey/catalog/`: the ported parser and filename generator, proven equivalent; `dj catalog audit`.

**Phase 2: rip engine.** *Done; `dj stage` tested on both machines.*
- Drive abstraction (Linux: ioctl drive status, no cd-discid; Mac: drutil/diskutil), `-e` parser, staging with `disc.json`, live progress (`rich`), suspect detection and summary, retry policy, SIGINT handling, sleep inhibition, fake cdparanoia, crash-point sweep.

**Phase 3: publish and rename.** *Done; tested on both machines. See section 13.*
- Planner, atomic publish, transactional rename with journal, roll forward and rollback, `dj status`.
- Port `largo` and `decamp` (Bandcamp import) to the new catalog module.

**Phase 4: ident and intake.** *Done; tested on a real 4-disc set. See section 14.*
- MusicBrainz with timeouts and retries, a single-pass `intake`, atomic catalog drafts (no partial multi-disc catalogs; fixes #6).
- Better fallback for a missing MusicBrainz entry: try **CD-TEXT** (many discs have it), then numbered placeholders.
- Optional **backward-compatible catalog directive** `~discid <id>` per disc (#2). Your current parser already ignores unknown `~xx value` lines, so old code reads new catalogs fine.

**Phase 5: hardware acceptance and cutover.** *Done; see section 15.*
- Real-drive tests on Mac and Linux. With your sign-off, merge to `main` and delete the legacy modules (`config.py`, `platform.py`, `rip.py`, `fit.py`, `ident.py`, `register.py`, `pmset.py`, `sleepless.py`).

**Later or optional**
- AccurateRip / CTDB verification (strong proof that a rip is bit-perfect).
- Further catalog format improvements, always backward compatible.
- Optionally bringing transcode's flags into the shared config, *only* if you want that, and as a thin wrapper that leaves `transcode.py` itself untouched.

---

## 10. Decisions (your answers)

1. **Branch:** `overhaul`. The proxy this cloud session uses won't let me change branch protection settings, so **you turn on protection for `main`** (Settings → Branches, or the `gh api` command in the phase 0 handoff). I push only to `overhaul`.
2. **Platforms:** Cygwin and WSL are dropped. The **Windows path is kept as a frozen `winrip`**: at cutover the legacy rip, platform and config code moves to `discjockey/winrip/`, minus the Cygwin and WSL branches, behind a `winrip` entry point. Its external-ripper hook (`rip_bin`/`rip_args`/`scratch`) and `ps1_eject` stay with it. No tests; it's preserved, not maintained. No other code imports it.
3. **Network paths:** the `host:share:dir` syntax is dropped; config takes plain mount paths.
4. **Commands:**
   - `decamp`: already fully independent. It stays as is.
   - `largo`: depends on `rip.make_playlists` and `beautify`. It will use the new `discjockey/catalog/` module, a pure library with no rip, drive or config dependencies, so it stays decoupled from the rip machinery. Characterization tests pin its current output (phase 0).
   - `beautify`: stays (`dj beautify`). It's a pure text filter, also pinned by tests.
   - `sleepless`: dropped. The rip handles sleep prevention internally (`caffeinate` / `systemd-inhibit`); for anything else, those two tools do the same job directly.
   - **Disc lookup in isolation:** `dj ident` with no arguments **peeks**: it reads the disc in the drive, looks it up, prints a catalog draft to stdout and writes nothing. `dj ident <album> [ndiscs]` writes a draft catalog (atomically). `dj intake` is the single-pass identify, rip, edit, publish flow. Open for further discussion.
   - `catalog` (makes a catalog file from an existing album dir): ported to the new module.
5. **Tags:** our tags are written authoritatively, and other descriptive tags are cleared. **Technical tags are kept**: `REPLAYGAIN_*` by default, plus a configurable list (e.g. `ENCODER`, `ACCURATERIP*`). In other words: clear everything *except* the preserve list, which is close to today's `--remove-all-tags` but keeps ReplayGain.
6. **metaflac choking:** caused by an invalid FLAC from a bad rip. Covered two ways: publish verifies every staged FLAC, and rename validates every file before changing anything. A corrupt FLAC fixture goes in the tests.
7. **Transcode:** the golden test follows your cron, as described in section 7.
8. **Suspect tracks:** publish with a loud warning.
9. **Staging space:** fine.

---

## 11. Notes from phases 0 and 1

- **Hardware findings** are in `tests/fixtures/captures/README.md`. The ones
  that change the design: (a) the two engines number their events
  differently, so events are parsed by name; (b) neither engine handles
  Ctrl-C (both die and leave a partial WAV); (c) the disc ID is computed
  from the TOC, so libdiscid isn't needed (verified against your disc);
  (d) on macOS, the ripper gets `-d /dev/rdiskN` from `drutil`.
- **Package layout:** the old rip machinery now lives in
  `discjockey/legacy/` (moved verbatim, apart from import paths). `dj rip`,
  `rename`, `ident`, `intake` and `catalog` still run it until their
  replacements land.
- **New modules:** `catalog/` (pure parser and naming, proven equivalent to
  the old code), `config.py`, `tools.py`, `doctor.py`, `audit.py`, `cli.py`.
  `largo` now uses `catalog/`.
- **`requires-python` is now 3.11** (for `tomllib`). transcode is
  unaffected; its golden test runs on 3.11 and 3.13 in CI.
- **Found by `dj audit`:** the legacy `dj catalog` copies existing filenames
  (number prefix included, e.g. `1 One`) into the catalog, so renaming
  against it would produce `1 1 One.flac`. The port in phase 3 will strip
  the prefix.

## 12. Notes from phase 2

- **`dj stage`** rips the inserted disc into local staging
  (`<staging>/<discid>/NN.flac` plus `disc.json`). Re-running it with the
  same disc resumes; finished tracks are never re-ripped. **`dj status`**
  lists staged discs. Publishing into the music library (with catalog
  names and tags) is phase 3; until then `dj rip` is still the legacy one.
- **Exit codes:** 0 all good; 3 everything staged but some tracks suspect;
  1 some tracks failed (the disc isn't ejected); 130 interrupted
  (Ctrl-C or SIGTERM: partial files are removed, finished tracks kept);
  2 setup problem (missing tool, no drive).
- **Suspect vs repaired:** a track is *suspect* only if paranoia reported
  skipped sectors (it gave up). Corrections and other repairs are counted
  and shown, but don't make a track suspect. A suspect track is retried up
  to `rip.retry_suspect` times; the attempt with the fewest skips is kept.
  A failed attempt (ripper error, short output) is retried the same way.
- **Every FLAC is encoded with `flac --verify`.** Staged FLACs are untagged:
  tags are written at publish time from the catalog.
- **Tests:** the parsers are checked against the real captured logs; the
  fake ripper (`tests/fake_paranoia.py`) can inject skips, corrections,
  mid-track failures and slowness; a crash sweep interrupts every step of
  every track and requires resume to produce exactly the uninterrupted
  result; `dj stage` is tested end to end with real SIGINT and SIGTERM.


## 13. Notes from phase 3

- **`dj rip <album>`** is now the new one (the old one is `dj legacy-rip`
  until cutover). It rips each disc into staging, then publishes it:
  catalog names and tags, playlists, and a `.dj-rip.json` in the album
  directory recording each track's rip status. Before ripping, it checks
  the disc against the catalog (track count; a `~discid` line if present;
  whether it's another disc of the same album you've already ripped). Use
  `--allow-wrong-length` to rip just the tracks the catalog covers.
- **Multi-disc albums** prompt for each disc in turn. Insert the wrong one
  and it says which disc that is, ejects, and waits. `TRACKNUMBER` keeps
  counting across discs.
- **Publishing never needs the disc.** If the library is unreachable
  (SMB down), the rip stays in staging. Rerun `dj rip <album>` with any
  disc in the drive, or none, and it publishes what's staged without
  re-ripping. A second run on a finished album changes nothing.
- **Publishing is crash-safe:** each file is tagged locally, copied to a
  hidden `.dj-partial-*` name, fsynced, and renamed into place. Before
  writing anything it refuses to overwrite a library file with different
  audio. If the catalog changed since the last publish, existing files are
  retagged in place rather than copied again.
- **Suspect tracks** are published with a warning, listed at the end, and
  `dj rip` exits 3 (and keeps exiting 3 for that album, since the status is
  recorded). A failed track blocks publishing that disc (exit 1). Rerun
  to retry it.
- **Staging cleanup:** discs published more than `rip.keep_staging_days`
  (14) days ago are deleted at the start of each `dj rip`. `dj status` shows
  which album and disc each staged disc belongs to and whether it's been
  published.
- **`dj rename <album>`** is transactional. It validates everything first
  (file count, that every file is a readable FLAC, `--verify` for a full
  decode) and changes nothing if any check fails. It writes a journal
  (`.dj-rename.json`) and works in phases: retag, move to temporary names,
  move to final names, playlists. After a crash or a lost network,
  `dj rename` finishes the job and `dj rename --rollback` restores the old
  names, tags and playlists exactly. `-n`/`--dry-run` shows the plan. Only
  playlists that we generate (`N.N Name.m3u`) are touched; your own
  playlists stay. `.dj-rip.json` entries follow the renames.
- **`dj catalog <album>`** rebuilds a catalog file from an album directory.
  It strips number prefixes (the legacy bug from section 11), recovers set
  names from playlists, takes titles from `TITLE` tags when the filename is
  a sanitized form of the tag (bringing back `:` and `/`), emits
  `~g`/`~r`/`~a` only where tags differ from the path, and warns if the
  result wouldn't reproduce the filenames. It won't overwrite an existing
  catalog without `--force`; `--stdout` just prints.
  For albums published by `dj rip` or `dj intake`, it also reads
  `.dj-rip.json` to restore the `~~~` disc breaks, the `~discid` lines and
  `---` for skipped tracks. A skipped track at the very end of a disc can't
  be recovered, because nothing records how many tracks the disc had.
- **Tags:** publish and rename both clear everything except
  `tags.preserve` (default `REPLAYGAIN_*`) and write the catalog tags.
  Two-level albums (`Arbitrary/Album`) get no `ARTIST` unless the catalog
  has a `~r` line.
- **Tests:** crash sweeps over every publish and rename checkpoint (rename
  is tested both rolling forward and rolling back, including the
  overlapping A→B, B→C case); `dj rip` end to end with the fake drive,
  covering a multi-disc album with a wrong disc inserted, a library failure
  followed by a disc-free publish, suspect and failed tracks, and Ctrl-C
  with resume.

## 14. Notes from phase 4

- **`dj ident`** (no arguments) identifies the disc in the drive and prints
  a catalog draft. It writes nothing and doesn't eject. Status messages go
  to stderr, so `dj ident > draft.txt` works.
  **`dj ident ALBUM [DISCS]`** identifies each disc and then writes the
  whole draft at once, atomically: an interrupted multi-disc ident leaves
  no half-written catalog (#6). It refuses to replace an existing catalog
  without `--force`. Inserting the same disc twice is caught.
- **`dj intake ALBUM [DISCS]`** is single-pass: each disc goes in once. It
  is identified and ripped into staging right away; after the last disc the
  draft is written and opened in your editor (`editor.command`, else
  `$VISUAL`, `$EDITOR`, `vi`). When you save, the draft is checked (it must
  parse, and each disc's track count must match what was ripped; use `---`
  for unwanted tracks). If it fails you can edit again or quit. Then it
  publishes from staging, with no disc needed. Interrupted intake resumes,
  and discs already ripped aren't asked for again (their lookup is saved
  in staging). If the catalog already exists, `dj intake` is `dj rip`.
  The old commands remain as `dj legacy-ident` and `dj legacy-intake` until
  cutover.
- **Lookup order:** MusicBrainz, then CD-TEXT, then `Track N`
  placeholders. Each step's outcome is printed (e.g. "MusicBrainz:
  unreachable after 5 tries"), so a missing match is never silent.
  `--offline` skips MusicBrainz; `--no-meta` leaves out `~r`/`~a` (the old
  `--nometa`).
- **MusicBrainz** is queried directly over its JSON web service, with a
  15 s timeout and four retries (backing off 1, 2, 4, 8 s) on network
  errors, 429 and 5xx. One request per disc sends both the disc ID and the
  TOC, so when there's no exact disc ID match (an Enhanced CD, say),
  MusicBrainz's table-of-contents match still finds the release. The draft
  says so when that happens. Titles are the release's *track* titles (as
  printed on that release) rather than the recording titles the old code
  used. If the release has several discs, it warns when the disc you
  inserted isn't the one it expected, or when you asked for fewer discs
  than the release has. musicbrainzngs and discid are still dependencies
  of the legacy code until cutover.
- **CD-TEXT** comes from libcdio's `cd-info` (`brew install libcdio` /
  `apt install libcdio-utils`); `dj doctor` reports whether it's there.
  The parser follows libcdio's source; it hasn't seen real output yet.
- **Drafts** start each disc with `~discid <id>`, which `dj rip` uses to
  reject the wrong disc. Later discs start with a blank line, because `~~~`
  alone doesn't end a set and a set added at the end of disc 1 would
  otherwise swallow disc 2. Titles beginning with catalog markup (`*`, `~`,
  `---`) have it removed, with a note.
- **Tests:** MusicBrainz response parsing (exact, TOC match, CD stub,
  multi-disc releases), retries and give-up, CD-TEXT parsing, fallback
  order, drafts read identically by the legacy parser; end to end against
  a local stand-in for MusicBrainz (including one that's down), with a
  scripted editor, re-edit, quit, Ctrl-C and resume.

## 15. Phase 5: acceptance and cutover

**Hardware acceptance.** On Emolgabook, a two-disc album (`dj rip`, one
disc already staged with `dj stage`). On tazmily, the full happy path with a
new 4-disc set: `dj ident` peek, `dj intake` (including a deliberately
reinserted disc 1), editing, publishing, a no-op rerun, `dj status`, a
catalog edit with `dj rename --dry-run` and `dj rename`, and `dj catalog`
round trip. Changes that came out of it:

- `dj rip` finds a staged disc by its `~discid` pin without asking for it.
- macOS: discs left in the drive are remounted, because macOS ignores the
  drive's eject button for an unmounted audio disc. Added `dj eject`.
- `dj ident` (peek) describes the disc's place in the MusicBrainz release
  instead of comparing it to a disc count it wasn't given.
- A progress meter for copying to the library (the share is slow).
- `dj catalog` restores disc breaks, `~discid` and `---` from
  `.dj-rip.json`; without them a rebuilt multi-disc catalog read as one disc.
- CI also covers Python 3.14.

The scenarios in section 8's phase 5 row that weren't run by hand (SMB lost
mid-rip, reboot mid-album, rename interrupted) are covered by the end-to-end
and crash-sweep tests rather than by hardware runs. A scratched disc and a
CD-TEXT disc are still wanted ([../backlog.md](../backlog.md)).

**Cutover.**
- The legacy rip, platform, config and pmset modules moved to
  `discjockey/winrip/`, minus Cygwin, WSL and the `host:share:dir` paths,
  behind a `winrip` entry point.
- The legacy `ident`, `fit` (intake), `catalog` and `register` (dead
  Gracenote code) were deleted, along with `sleepless` and the `legacy-*`
  commands.
- `discid` and `musicbrainzngs` are no longer dependencies.
- The tests' reference for the old naming scheme is now a frozen copy of
  the original parser in `tests/legacy_reference.py`.
- `dj audit` no longer compares the two parsers (it found no mismatches in
  1,849 catalogs); it checks parsing and library contents, and exits 1 if a
  catalog can't be read or parsed.
- Documentation moved into `AGENTS.md` and `docs/`; this file moved here.
