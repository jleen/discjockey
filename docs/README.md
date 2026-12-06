---
author: Claude (Anthropic)
ai-generated: true
---

> **Provenance:** This file, and every other file in this directory, was
> written by Claude (Anthropic) while doing the work it describes. Reviewed in
> the normal course of review, but not audited line by line — treat specific
> numbers, paths, and version pins as claims to verify rather than guarantees.

# Documentation

The standing rules for anyone (human or agent) changing the code are in
[AGENTS.md](../AGENTS.md) at the repo root. This directory holds the rest.

## For users

| Document | What it's for |
|---|---|
| [user-guide.md](user-guide.md) | Setting up a machine, every `dj` command, the everyday workflows, exit codes, and what to do when something goes wrong |
| [catalog-format.md](catalog-format.md) | The complete rules of the catalog file format and the naming scheme it produces. The fine print; the user guide has the overview |

## For developers

| Document | Read it before you… |
|---|---|
| [architecture.md](architecture.md) | touch ripping, staging, publishing, rename, ident/intake, or anything that writes to the library |
| [testing.md](testing.md) | add a test, touch the fakes, or need a real-hardware test |
| [transcode.md](transcode.md) | go near `transcode.py`, `dj.py`'s dispatch, or the Python version |
| [backlog.md](backlog.md) | look for something to do |

## History

[history/overhaul-2026.md](history/overhaul-2026.md) is the proposal for the
2026 rewrite of the rip side, as approved, with the maintainer's decisions
and notes from each phase appended as the work happened. It's kept as a
record of *why*; where it disagrees with the documents above, they win.

[../tests/fixtures/captures/README.md](../tests/fixtures/captures/README.md)
records what real drives on the maintainer's two machines actually do. It's
AI-written too, from captures the maintainer made with
`tools/capture_drive.py`.

## About authorship

This repository distinguishes between documentation the maintainer wrote and
documentation Claude wrote, because some readers care about the difference
and should not have to guess.

- **Everything in this directory is AI-written.** Each file carries
  `ai-generated: true` in its YAML frontmatter (this one) or a prose
  provenance banner at the top. [AGENTS.md](../AGENTS.md) carries the same
  banner, without frontmatter, which would otherwise be loaded verbatim into
  an agent's context.
- **[README.md](../README.md) is the maintainer's.** It's where the
  maintainer greets visitors in their own voice, so agents edit it only when
  asked. An unmarked document in this repository should be read as
  human-authored.
- **Commits already say so too.** This convention extends the existing
  `Co-Authored-By: Claude …` trailers to the file level, rather than
  introducing a new claim.

The banner's hedge is deliberate and should not be quietly upgraded. These
documents were written alongside the work and reviewed in the normal way, but
"reviewed" is not "independently verified every figure". Where a document
cites a measurement, a file path, or a version, it is reporting what was
observed at the time of writing.

If you are a human contributor and you substantially rewrite one of these
files, amend its marker to say so, or drop the marker entirely: a stale
authorship claim is worse than none.
