> **Provenance:** Written by Claude (Anthropic) while doing the work it
> describes. Reviewed in the normal course of review, but not audited line by
> line. See [README.md](README.md).

# Backlog

Known follow-ups, roughly in order. Remove an item in the same change that
finishes it.

## Small

- **Staged discs nobody will publish.** A disc staged with `dj stage` and
  never published (or published from another machine) stays in staging for
  ever; GC only removes discs this machine published. `dj status` should flag
  unbound discs older than `rip.keep_staging_days`, and a `dj discard
  <discid>` command should remove one. (Seen on tazmily, which is short on
  space.)
- **Progress line padding.** Redrawn progress lines can leave a couple of
  trailing spaces when a shorter line replaces a longer one. Invisible;
  cosmetic.

## Needs the maintainer's hardware

- **CD-TEXT.** `lookup/cdtext.py` parses `cd-info` output as libcdio's
  source prints it, but has never seen real output. When a disc with
  CD-TEXT turns up, capture plain `cd-info` and add it as a test fixture.
- **A disc with real skipped sectors.** The suspect-track path is tested
  only with the fake ripper. A capture from a scratched disc would confirm
  the event format on both engines.
- **A MusicBrainz response fixture.** The JSON parsing follows the web
  service's documented format and worked on a real 4-disc release, but the
  tests use hand-written responses. A saved real response (disc ID match,
  TOC match, CD stub) would pin it.

## Larger, optional

- **AccurateRip / CTDB verification:** proof that a rip is bit-perfect.
  Needs per-drive read offsets; the two machines' rips of the same track
  differ, which this would explain.
- **Shell completion** for `dj` (the original issue #5).
- **Catalog format improvements**, always as `~code value` directives so
  old readers ignore them.
