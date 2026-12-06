> **Provenance:** Written by Claude (Anthropic) while doing the work it
> describes. Reviewed in the normal course of review, but not audited line by
> line. See [README.md](README.md).

# Testing

`uv run pytest` is the whole gate (about 45 s). CI runs it on Ubuntu (3.11,
3.13, 3.14) and macOS (3.13, 3.14) with `flac` and `vorbis-tools`
installed. Tests needing `flac` skip without it.

## What protects what

| Test file | Guards |
|---|---|
| `test_transcode_frozen.py`, `test_transcode_golden.py` | transcode is byte-identical and still produces the same caches from a fixture tree, run the way the maintainer's cron runs it ([transcode.md](transcode.md)) |
| `test_catalog.py`, `test_catalog_characterization.py` | The catalog parser names files exactly as the original did: golden cases plus a Hypothesis differential test against `tests/legacy_reference.py` |
| `test_ripper_captures.py` | Event and TOC parsing against logs from real drives |
| `test_ripper_engine.py` | Retries, best attempt, resume, and a crash sweep over every step of every track |
| `test_stage_cli.py` | `dj stage` end to end, including real SIGINT and SIGTERM |
| `test_rip_album.py` | `dj rip` end to end (multi-disc, wrong disc, library down then publish without the disc, suspect and failed tracks, Ctrl-C and resume, `~discid` pins) and a crash sweep over publishing |
| `test_rename.py` | Rename, including crash sweeps rolling forward and back, and overlapping names |
| `test_lookup.py`, `test_intake.py` | MusicBrainz parsing and retries, CD-TEXT, drafts; `dj ident`/`dj intake` end to end against a local stand-in for MusicBrainz with a scripted editor |
| `test_library_commands.py` | `dj catalog` round trips, `dj rename` from the CLI |
| `test_config.py`, `test_cli.py`, `test_audit.py`, `test_tools_characterization.py`, `test_copy_meter.py` | The rest; `test_tools_characterization.py` pins `beautify`, `largo` and `decamp` |

Golden files are in `tests/golden/`; `UPDATE_GOLDEN=1 uv run pytest`
rewrites them. Only do that for an intended change in output, and say so in
the commit.

## Fakes

**The fake ripper** (`tests/fake_paranoia.py`) speaks the subset of the
cdparanoia/cd-paranoia CLI that discjockey uses (`-V`, `-Q`, `-e -w N
out.wav`, `-d`) with output formats copied from real captures, for either
engine. It's configured by environment:

- `FAKE_PARANOIA_DISC`: a JSON disc: `{"engine", "tracks": [[n, begin,
  length], …], "faults": {"3": [fault for attempt 1, attempt 2, …]}}`. A
  fault can inject `skips`, `corrections`, an `exit` code partway (`at`), or
  a per-sector `sleep` to give a test time to interrupt.
- `FAKE_PARANOIA_STATE`: per-track attempt counters. They're keyed by track
  number and **carry over between discs**, so in a multi-disc test, disc 2's
  track 1 is attempt 2.
- `FAKE_PARANOIA_LOG`: every invocation's argv, which is how tests check
  what was (re-)ripped.

Audio is deterministic per track (`fake_paranoia.pcm(track, sectors)`), so
tests can check a published FLAC holds the right track.

**The fake drive**, `DJ_DRIVE=fake`, is always ready. `DJ_FAKE_DISC_QUEUE`
names a JSON list of disc files; each eject copies the next one over
`FAKE_PARANOIA_DISC`, which is how multi-disc and wrong-disc tests "insert"
discs. `DJ_FAKE_DRIVE_LOG` records ejects and releases.

`tests/test_rip_album.py`'s `Env` sets all of this up (a temp library,
catalog, staging, the fake ripper on PATH) and `test_intake.py`'s
`IntakeEnv` adds a local HTTP server standing in for MusicBrainz
(`DJ_LOOKUP_MUSICBRAINZ_URL`, with `NO_PROXY` for localhost), a fake
`cd-info`, and a scripted editor.

## Crash sweeps

Multi-step operations take a `checkpoint(point, name)` callback. A sweep runs
the operation once to collect every checkpoint, then for each one: start
fresh, raise at that checkpoint, recover (resume, rerun, roll forward or
roll back), and assert the result is identical to an uninterrupted run. Add a
checkpoint, and a sweep, for any new multi-step change to staging or the
library.

## Real hardware

Nobody working in a cloud session has a CD drive, so anything that depends
on real hardware, real MusicBrainz, or the maintainer's network share is
tested by the maintainer on:

- **Emolgabook:** macOS, Apple Silicon, libcdio `cd-paranoia` 2.4, Pioneer
  BDR-XD08, Python 3.14.
- **tazmily:** Linux aarch64, cdparanoia 10.2, Python 3.13. The usual
  ripping machine, with little free staging space.

When you need a run, give exact commands (one per code block), what to look
for at each step, and what to send back. The maintainer pushes captures and
transcripts to `tests/fixtures/captures/`; `tools/capture_drive.py` makes
raw drive captures (`--engine auto|cdparanoia|cd-paranoia`). What the
captures taught us is in that directory's README.

Still never seen for real: a disc with **skipped sectors** (no scratched
disc has turned up; the fake simulates skips in the captured format), and
**CD-TEXT** output from `cd-info`.
