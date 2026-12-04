> **Provenance:** Written by Claude (Anthropic) while doing the work it
> describes. Reviewed in the normal course of review, but not audited line by
> line. See [README.md](README.md).

# The catalog format

A catalog file describes one album: its discs, its tracks in order, how
they group into sets, and the metadata that goes into tags. Its path under
the catalog root is the album's path under the music root.

This is the complete reference. The naming scheme it produces is the same
one discjockey has used for decades, and is checked against a frozen copy of
the original parser (`tests/legacy_reference.py`), so a change to anything
below is a change to the format and needs a matching change to the tests.

## Example

`<catalog>/Rock/Someone/Album`:

```
~discid NrDZIw.PS9GPaN7829clhigsyIs-
~r Band

Intro
* Suite: Part 1
A
B

Outro
~~~
~discid pzgJU6c7t2OBgF9e3dMymn.WX2o-

---
Bonus?
```

produces, in `<music>/Rock/Someone/Album/`:

| File | Disc, track | Tags (besides `GENRE=Rock`, `ARTIST=Band`, `ALBUM=Album`) |
|---|---|---|
| `1.0 Intro.flac` | 1, 1 | `TITLE=Intro`, `TRACKNUMBER=1` |
| `2.1 A.flac` | 1, 2 | `TITLE=A`, `TRACKNUMBER=2` |
| `2.2 B.flac` | 1, 3 | `TITLE=B`, `TRACKNUMBER=3` |
| `3.0 Outro.flac` | 1, 4 | `TITLE=Outro`, `TRACKNUMBER=4` |
| `4.0 Bonus~.flac` | 2, 2 | `TITLE=Bonus?`, `TRACKNUMBER=5` |
| `0.0 Album.m3u` | | all five tracks, in order |
| `2.0 Suite - Part 1.m3u` | | `2.1 A.flac`, `2.2 B.flac` |

Disc 2's first track is skipped (`---`), so nothing is ripped from it.

## Lines

The file is UTF-8 (anything else is an error). Each line is stripped of
leading and trailing whitespace, then classified by the first rule that
matches:

| Line | Meaning |
|---|---|
| starts with `~~~` | The next disc starts here |
| starts with `---` | A track on the disc that isn't ripped. It takes the next position on the disc but no set number, no file and no `TRACKNUMBER`, and doesn't end a set |
| starts with `*` | A set starts here, named by the rest of the line. The tracks that follow belong to it until a blank line |
| starts with `~` | Metadata or a directive: `~code value` (a code with no value is an error); see below |
| empty | Ends the current set, if any. Otherwise means nothing |
| anything else | A track title |

So a track title can't begin with `~`, `*` or `---`. `dj ident` and
`dj intake` remove such characters from looked-up titles and say so.

**`~~~` does not end a set.** A set that runs to the end of one disc
continues onto the next unless there's a blank line. That's occasionally
what you want (a work split across discs); drafts start each later disc
with a blank line so it doesn't happen by accident.

## Metadata and directives

| Line | Effect |
|---|---|
| `~g Genre` | `GENRE` for the tracks that follow |
| `~r Artist` | `ARTIST` for the tracks that follow |
| `~a Album` | `ALBUM` for the tracks that follow |
| `~discid ID` | The MusicBrainz disc ID of the current disc. `dj rip` rejects a different disc in its place, and publishes an already-staged disc with this ID without asking for it. Written by `dj ident`/`dj intake` |
| `~anything value` | Ignored (kept for the current disc as a directive). The original parser ignores unknown `~` lines too, which is what makes new directives backward compatible |

`~g`, `~r` and `~a` hold until changed, across discs.

**Defaults come from the album path.** For `Genre/…/Artist/Album`, genre is
the first component, artist the second to last, album the last. A two-level
path, `Genre/Album`, has no artist: tracks get no `ARTIST` tag unless the
catalog sets one with `~r`. A catalog file directly in the catalog root is an
error.

## Names

**Set numbers.** Every set, and every track outside a set, takes the next set
number, in order through the whole album (across discs).

**Filenames.**
- If the album has no sets, a track is `N Title.flac`.
- If it has any set, a track in set N at position M is `N.M Title.flac`,
  and a track outside a set is `N.0 Title.flac`.
- Numbers are zero-padded: set numbers to the width of the largest set
  number, positions to the width of the largest position in any set (so
  `01.05`, `12.10`).

**Characters** that aren't safe in filenames are replaced in filenames (and
playlist names) only; tags keep the original:

| In the title | In the filename |
|---|---|
| `"` | `'` |
| `/` | ` - ` |
| `:` | ` -` |
| `?` | `~` |
| `*` | `-` |

**Playlists.**
- The master playlist lists every ripped track. It's named after the
  album directory, with set number 0: `0 Album.m3u`, or `0.0 Album.m3u`
  when there are sets.
- Each set gets `N.0 Set Name.m3u` listing its tracks.
- Playlists hold bare filenames, one per line.

`dj rename` treats any `.m3u` named like `N Name.m3u` or `N.N Name.m3u` as
its own and rewrites or removes it; other playlists in the album directory
are yours and are left alone.

## Tags

Publishing and renaming write `GENRE`, `ARTIST` (unless there's none),
`ALBUM`, `TITLE` (the catalog line exactly) and `TRACKNUMBER` (the track's
position among ripped tracks in the whole album, counting across discs).
Every other tag is removed except those matching `tags.preserve` (default
`REPLAYGAIN_*`).

## Discs and track counts

A disc's track count is its number of title and `---` lines. `dj rip`
checks it against the physical disc before ripping (unless
`--allow-wrong-length`), and `dj intake` checks the edited draft against what
it ripped. The Nth title-or-`---` line of a disc is the Nth track on that
disc.
