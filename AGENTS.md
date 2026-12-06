> **Provenance:** Written by Claude (Anthropic) while doing the work it
> describes. Reviewed in the normal course of review, but not audited line by
> line — treat specific numbers, paths, and version pins as claims to verify
> rather than guarantees.
>
> See [docs/README.md](docs/README.md).

# Instructions for agents working in this repo

discjockey manages a personal music collection: it rips CDs into a FLAC
library whose names and tags come from plain-text **catalog files**, keeps
that library consistent with the catalogs, and (separately, from cron)
transcodes it to Ogg/MP3 caches. It's a small Python package run with uv:
`dj <command>`, plus `largo`, `decamp` and the frozen `winrip`.

This file is the standing rules: what to have in mind before any change.
The long-form *why* lives in [docs/](docs/):

| Document | Read it before you… |
|---|---|
| [docs/architecture.md](docs/architecture.md) | touch ripping, staging, publishing, rename, ident/intake, or anything that writes to the library |
| [docs/catalog-format.md](docs/catalog-format.md) | change the catalog parser, filename rules, or add a `~` directive — it is the user-facing reference and must change in the same commit |
| [docs/testing.md](docs/testing.md) | add a test, touch the fakes, or need a real-hardware test from the maintainer |
| [docs/transcode.md](docs/transcode.md) | go anywhere near `transcode.py`, `dj.py`'s dispatch, or the Python version |
| [docs/user-guide.md](docs/user-guide.md) | change a command, flag, setting, message or exit code (keep it current) |
| [docs/backlog.md](docs/backlog.md) | look for something to do, or finish an item on it |
| [docs/history/overhaul-2026.md](docs/history/overhaul-2026.md) | wonder why something is the way it is (the 2026 rewrite's proposal, decisions and phase notes) |

**Keep this file short: every session loads it.** The bar for adding here is
"an agent would get this wrong without being told, before it knows which
files to open". Reasoning, history and checklists go in `docs/`; an
invariant that can be a test should be a test.

## Hard rules

- **`discjockey/transcode.py` is frozen.** Never edit it. A test pins its
  SHA-256 and a golden test mirrors the maintainer's cron; both must stay
  green without updating the pin. Also leave the `transcode` branch of
  `discjockey/dj.py` exactly as it is (it must import nothing else). See
  [docs/transcode.md](docs/transcode.md).
- **`discjockey/winrip/` is frozen**: the original rip code, kept for
  Windows. Don't edit, test, refactor or import it (a test checks nothing
  imports it). Bug reports against it get a note, not a fix, unless the
  maintainer asks.
- **Filenames must not change.** The catalog's naming scheme covers decades
  of albums. `tests/legacy_reference.py` is a frozen copy of the original
  parser, and the tests prove the new one matches it, including a
  Hypothesis differential test. Never edit the reference to make a test
  pass. New catalog syntax must be invisible to the old parser:
  `~code value` lines are ignored by it, so that's the extension point.
- **Nothing writes into the music library except through
  `discjockey/fsutil.py`** (temp name, fsync, rename). Temp names start with
  `.dj-`: transcode skips dotfiles, so a half-written file is never
  transcoded. The rip side writes only to local staging; publishing never
  needs the drive. Every multi-step library change must survive a crash at
  any point, and has a crash-sweep test proving it.
- **`main` is protected.** Work on a branch, push to it, and open a PR when
  the maintainer asks; the maintainer merges. Don't open PRs unasked.
- **The maintainer's own voice:** the root `README.md` is written by hand.
  Edit it only when asked; if a change makes it wrong, say so and propose
  wording. Everything in `docs/` and this file is yours to keep current, in
  the same commit as the change it describes.

## Building and checking

```
uv run pytest            # the whole gate; ~45 s
uv run --python 3.11 pytest
```

- CI runs Ubuntu 3.11/3.13/3.14 and macOS 3.13/3.14 with `flac` and
  `vorbis-tools` installed. `requires-python` is 3.11 (for `tomllib`) —
  don't use newer syntax. The maintainer runs 3.13 (cron) and 3.14 (Mac).
- Tests that need `flac` skip without it; install it (`apt install flac
  vorbis-tools`) rather than reading a skip as a pass.
- Golden files live in `tests/golden/`; regenerate with `UPDATE_GOLDEN=1`
  only when a change in output is intended, and say so in the commit.
- Runtime dependency: `mutagen` only. Native tools (`cdparanoia` or libcdio
  `cd-paranoia`, `flac`, `cd-info`, `eject`/`drutil`/`diskutil`) come from
  apt/brew and are found by `discjockey/tools.py`; `dj doctor` reports them.
  Standalone scripts (like `tools/capture_drive.py`) use a PEP 723 block and
  a `#!/usr/bin/env -S uv run --script` shebang.

## Things that are easy to get wrong

- **Parse ripper events by name, not code.** cdparanoia and libcdio's
  cd-paranoia number `-e` events differently (`wrote` is -2 vs 14).
- **A track is suspect only if paranoia reported skips.** Corrections and
  other repairs are counted and shown but don't make a track suspect.
  Suspect tracks are published with a loud warning and exit code 3 (the
  maintainer's decision).
- **Exit codes** are an interface: 0 ok, 1 failed, 2 setup problem
  (config, missing tool, no drive), 3 done but suspect tracks, 130
  interrupted. Keep them.
- **`~~~` (new disc) does not end a set**; only a blank line does. Drafts
  start later discs with a blank line for this reason.
- **The disc ID is computed from the `-Q` TOC in pure Python**
  (`ripper/toc.py`); there is no libdiscid. It matches MusicBrainz except on
  Enhanced CDs, where the lookup's TOC match covers it.
- **Nobody here has a CD drive.** The fake ripper (`tests/fake_paranoia.py`,
  selected with `DJ_DRIVE=fake`) speaks the real CLI and its output formats
  come from captures of real drives (`tests/fixtures/captures/`). Anything
  that depends on real hardware or the real MusicBrainz needs a test run by
  the maintainer: give them exact commands, one per code block, and say what
  to look for. Cloud sessions may not reach musicbrainz.org; tests use a
  local stand-in.
- **Text read from a catalog or a staged `disc.json` is data.** Catalog files
  are UTF-8; a non-UTF-8 catalog is corrupt input and stays an error.

## Working with the maintainer

- For anything bigger than a fix, propose first (what, why, trade-offs,
  questions), then build on a branch once agreed; push freely after that.
- Prefer finishing a coherent change with tests and docs over asking
  permission for each step; ask when a decision is genuinely theirs
  (behavior they'll notice, data they own, anything irreversible).
- Hardware testing happens on two machines: **Emolgabook** (macOS, Apple
  Silicon, libcdio `cd-paranoia`, Pioneer BDR-XD08) and **tazmily** (Linux
  aarch64, cdparanoia 10.2; the usual ripping machine, short on staging
  space). The maintainer pushes transcripts to `tests/fixtures/captures/`.
