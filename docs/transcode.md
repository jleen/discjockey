> **Provenance:** Written by Claude (Anthropic) while doing the work it
> describes. Reviewed in the normal course of review, but not audited line by
> line. See [README.md](README.md).

# transcode

`dj transcode` keeps lossy caches of the FLAC library up to date (Ogg
Vorbis, MP3, and per-device "sigil" subsets). It runs unattended from cron on
the maintainer's server, on Python 3.13. It works, and it is **frozen**:

- **`discjockey/transcode.py` is never edited.** `tests/test_transcode_frozen.py`
  pins its SHA-256 and checks it imports nothing from the package. Changing
  the hash would have to be the maintainer's deliberate decision, made in
  its own commit with the reason in the message.
- **The dispatch in `discjockey/dj.py` stays as it is:** the `transcode`
  branch strips the command from `sys.argv`, lazily imports `transcode`,
  and calls `transcode.transcode()`, before anything else is imported. The
  rest of the package can change freely without transcode noticing.
- **It has its own flags** and takes no part in `config.toml`. Folding them
  into the shared config was offered and declined; if it ever happens, it
  should be a wrapper that leaves `transcode.py` untouched.

## How it's run

The golden test (`tests/test_transcode_golden.py`) mirrors the cron job:

1. Master library → Ogg cache: `dj transcode` with explicit tool paths
   (`--ogg_bin=oggenc --oggdec_bin=oggdec --ogginfo_bin=ogginfo
   --flac_bin=flac --lame_bin=lame --file_bin=file --metaflac_bin=metaflac`),
   `--music $MUSIC --cache $OGG_CACHE`, a `--skip_dir` for each of
   `.AppleDouble .DS_Store .fseventsd .Spotlight-V100 .Trashes @eadir
   .djcache #recycle`, a `--keep_sigil` for each of `.nanobit .nanobot
   .mareep .dad`, and `--ogg_quality`.
2. Then, per sigil: `--music $OGG_CACHE --cache $CACHE_ROOT/$sigil --sigil
   .$sigil`.

It checks the resulting trees (names, hard links, playlists, tags) against a
golden snapshot, and that a second run changes nothing.

## Why the rest of discjockey is safe for it

transcode skips names starting with `.`. Everything discjockey writes into
the library while it's incomplete has a dot name (`.dj-partial-*` during
publish, `.dj-rename-NNNN.flac` during a rename), as do its bookkeeping files
(`.dj-rip.json`, `.dj-rename.json`). A transcode run that overlaps a rip or a
rename never sees a half-written file.
