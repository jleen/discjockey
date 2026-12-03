"""Catalog files: parsing, and the filenames/tags/playlists they imply.

A catalog file lives at <catalog root>/<Genre>/<Collection>/.../<Album> and
describes the album directory at the same relative path under the music root.
The path supplies default metadata: genre from the first component, artist
from the parent of the album, album from the last component. A two-level
path (<Genre>/<Album>, e.g. Arbitrary/Novelty Song) has no artist component,
so ARTIST is left unset unless the catalog provides `~r`. A catalog file at
the root of the catalog tree is an error.
This module is a pure library: no config, no I/O beyond what the caller
passes in, no subprocesses. It must reproduce the legacy naming scheme
exactly, because 20 years of album directories depend on it.

Catalog syntax (one directive per line, leading/trailing whitespace ignored):

    ~~~             disc boundary
    ---             a track on the disc that is not ripped
    * Name          start a set (a multi-track work)
    (blank line)    end the current set
    ~g Genre        metadata, applies to the tracks that follow
    ~r Artist          (~g genre, ~r artist, ~a album; other ~xx codes are
    ~a Album            kept in `Album.directives` and otherwise ignored)
    anything else   a track title
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

PLAYLIST_EXTENSION = '.m3u'

__all__ = ['Album', 'Disc', 'Playlist', 'Skipped', 'Track', 'CatalogError',
           'parse', 'parse_file', 'sanitize_filename', 'track_filename',
           'playlist_filename', 'dissect_album_path', 'write_playlists']


class CatalogError(Exception):
    """A catalog file that can't be interpreted."""

    def __init__(self, message, line_number=None, source=None):
        self.line_number = line_number
        self.source = source
        where = ''
        if source:
            where += f'{source}'
        if line_number is not None:
            where += f':{line_number}'
        super().__init__(f'{where}: {message}' if where else message)


@dataclass(frozen=True)
class Track:
    title: str            # the catalog line, used for the TITLE tag
    name: str             # title sanitized for use in a filename
    set_num: int          # 1-based; standalone tracks get their own set_num
    track_num: int        # position within its set; 0 for standalone tracks
    set_name: str | None  # sanitized name of the enclosing set, if any
    genre: str
    artist: str | None    # None: no artist known (two-level path, no ~r)
    album: str
    disc: int             # 1-based disc number
    disc_position: int    # 1-based track number on the physical disc
    linear_num: int       # 1-based among ripped tracks; the TRACKNUMBER tag
    filename: str         # e.g. "03.02 Andante.flac"

    def tags(self) -> dict[str, str]:
        tags = {'GENRE': self.genre, 'ARTIST': self.artist,
                'ALBUM': self.album, 'TITLE': self.title,
                'TRACKNUMBER': str(self.linear_num)}
        return {k: v for k, v in tags.items() if v is not None}


@dataclass(frozen=True)
class Skipped:
    """A `---` entry: present on the disc, deliberately not ripped."""
    disc: int
    disc_position: int


@dataclass
class Disc:
    number: int
    entries: list[Track | Skipped] = field(default_factory=list)

    @property
    def track_count(self) -> int:
        """Number of tracks on the physical disc, including skipped ones."""
        return len(self.entries)

    @property
    def tracks(self) -> list[Track]:
        return [e for e in self.entries if isinstance(e, Track)]


@dataclass
class Playlist:
    name: str
    set_num: int          # 0 for the master playlist
    filename: str
    tracks: list[Track]

    def content(self) -> str:
        return ''.join(f'{t.filename}\n' for t in self.tracks)


@dataclass
class Album:
    path: str                     # relative album path, e.g. Rock/Band/Album
    name: str                     # master playlist name
    discs: list[Disc]
    playlists: list[Playlist]     # master playlist first
    directives: list[tuple[int, str, str]]  # (disc, code, value), unknown ~xx

    @property
    def tracks(self) -> list[Track]:
        """All ripped tracks, in album order."""
        return [t for d in self.discs for t in d.tracks]

    @property
    def master(self) -> Playlist:
        return self.playlists[0]

    def expected_files(self) -> list[str]:
        return ([t.filename for t in self.tracks]
                + [p.filename for p in self.playlists])


def sanitize_filename(filename: str) -> str:
    """Replace characters that are unsafe in filenames."""
    filename = filename.replace('"', "'")
    filename = filename.replace('/', ' - ')
    filename = filename.replace(':', ' -')
    filename = filename.replace('?', '~')
    filename = filename.replace('*', '-')
    return filename


def track_filename(name, track_num, set_num, max_track, max_set):
    """Filename stem (no extension) for a track, e.g. "03.02 Name"."""
    slen = len(str(max_set))
    if max_track == 0:
        return f'{set_num:0{slen}d} {name}'
    tlen = len(str(max_track))
    return f'{set_num:0{slen}d}.{track_num:0{tlen}d} {name}'


def playlist_filename(name, set_num, max_track, max_set):
    return track_filename(name, 0, set_num, max_track, max_set) \
        + PLAYLIST_EXTENSION


def dissect_album_path(album_path: str) -> tuple[str, str | None, str]:
    """Default (genre, artist, album) from Genre/.../Collection/Album.

    Genre/Album (two levels) has no artist component: artist is None.
    """
    comps = album_path.split(os.path.sep)
    if len(comps) < 2:
        raise CatalogError(
            f'Album path {album_path} should be Genre/Album or deeper '
            '(catalog files cannot live at the root of the catalog)')
    if len(comps) == 2:
        return comps[0], None, comps[1]
    return comps[0], comps[-2], comps[-1]


def parse(text_or_lines, album_path: str, name: str | None = None,
          extension: str = '.flac', source: str | None = None) -> Album:
    """Parse catalog content.

    `album_path` is the album's path relative to the catalog/music roots; it
    supplies default genre/artist/album metadata. `name` is the master
    playlist name (default: the last path component).
    """
    if isinstance(text_or_lines, str):
        # Universal newlines only, like reading the file in text mode.
        # (str.splitlines would also split on \x85,   etc., which can
        # legitimately appear inside a title.)
        lines = text_or_lines.replace('\r\n', '\n').replace('\r', '\n') \
            .split('\n')
    else:
        lines = list(text_or_lines)
    if name is None:
        name = os.path.basename(album_path)

    genre, artist, album = dissect_album_path(album_path)

    discs = [Disc(1)]
    directives = []
    # Raw entries before filenames are known: dicts for tracks.
    raw_sets = []        # (set_name, set_num, [raw track dicts])
    raw_tracks = []
    current_set = None
    set_name = None
    set_num = 0
    track_num = 0
    max_track = 0
    linear_num = 0

    for number, line in enumerate(lines, 1):
        line = line.strip()

        if line.startswith('~~~'):
            discs.append(Disc(len(discs) + 1))

        elif line.startswith('---'):
            disc = discs[-1]
            disc.entries.append(Skipped(disc.number, disc.track_count + 1))

        elif line.startswith('*'):
            set_name = sanitize_filename(line[1:].strip())
            set_num += 1
            track_num = 0
            current_set = (set_name, set_num, [])
            raw_sets.append(current_set)

        elif line.startswith('~'):
            if ' ' not in line:
                raise CatalogError(f'Metadata line {line!r} has no value',
                                   number, source)
            code, value = line.split(' ', 1)
            if code == '~g':
                genre = value
            elif code == '~a':
                album = value
            elif code == '~r':
                artist = value
            else:
                directives.append((discs[-1].number, code, value))

        elif line == '':
            set_name = None
            current_set = None

        else:
            if current_set is None:
                track_num = 0
                set_num += 1
            else:
                track_num += 1
                max_track = max(max_track, track_num)
            linear_num += 1
            disc = discs[-1]
            raw = dict(title=line, name=sanitize_filename(line),
                       set_num=set_num, track_num=track_num,
                       set_name=set_name, genre=genre, artist=artist,
                       album=album, disc=disc.number,
                       disc_position=disc.track_count + 1,
                       linear_num=linear_num)
            disc.entries.append(raw)
            raw_tracks.append(raw)
            if current_set is not None:
                current_set[2].append(raw)

    max_set = set_num

    # Filenames need max_track/max_set, so materialize Tracks now.
    built = {}
    for disc in discs:
        for i, entry in enumerate(disc.entries):
            if isinstance(entry, dict):
                stem = track_filename(entry['name'], entry['track_num'],
                                      entry['set_num'], max_track, max_set)
                track = Track(**entry, filename=stem + extension)
                built[id(entry)] = track
                disc.entries[i] = track

    playlists = [Playlist(name, 0, playlist_filename(name, 0, max_track,
                                                     max_set),
                          [built[id(r)] for r in raw_tracks])]
    for (sname, snum, members) in raw_sets:
        playlists.append(Playlist(
            sname, snum, playlist_filename(sname, snum, max_track, max_set),
            [built[id(r)] for r in members]))

    return Album(album_path, name, discs, playlists, directives)


def parse_file(catalog_root, album_path, extension='.flac') -> Album:
    path = os.path.join(catalog_root, album_path)
    with open(path, encoding='utf-8') as f:
        return parse(f.read(), album_path, extension=extension, source=path)


def write_playlists(album: Album, album_dir: str, dry_run=False):
    """Write all playlists into album_dir (created; must not exist).

    Simple, non-atomic writer with the legacy semantics, used by `largo`.
    The ripper's publish step has its own atomic writer.
    """
    if not dry_run and album_dir:
        os.makedirs(album_dir)
    for playlist in album.playlists:
        path = os.path.join(album_dir, playlist.filename)
        if dry_run:
            print(f'Would write playlist {path} with tracks:')
            for track in playlist.tracks:
                print(f'   {track.filename}')
        else:
            with open(path, 'w', encoding='UTF-8') as f:
                f.write(playlist.content())
