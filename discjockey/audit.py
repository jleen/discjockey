"""`dj audit`: check catalogs against the parser and the music library.

For every catalog file:
  1. Parse it with both the legacy parser and the new catalog module and
     confirm they agree on every filename, tag and playlist. Any
     disagreement is a bug in the new module; please report it.
  2. If the album directory exists, compare its contents with the files the
     catalog says it should contain.

Read-only.
"""

from __future__ import annotations

import os
import sys
import unicodedata
from dataclasses import dataclass, field

from discjockey import catalog
from discjockey.catalog import CatalogError


@dataclass
class Result:
    album_path: str
    status: str                  # ok | mismatch | unparseable | no-album
    #                              | differs | unreadable
    detail: list[str] = field(default_factory=list)


def nfc(s):
    return unicodedata.normalize('NFC', s)


def legacy_view(lines, album_path, name, extension):
    """Filenames/tags/playlists according to the legacy parser."""
    from discjockey.legacy import rip
    sets = rip.make_playlists(name, lines, album_path, extension)
    tracks = [t for t in sets[0]['tracks'] if not rip.is_metatrack(t)]
    return (
        [(t['filename'], t['genre'], t['artist'], t['album'], t['title'])
         for t in tracks],
        [(s['filename'], [t['filename'] for t in s['tracks']
                          if not rip.is_metatrack(t)]) for s in sets],
        [len(d) for d in rip.divide_tracks_by_disc(sets[0]['tracks'])],
    )


def new_view(album: catalog.Album):
    return (
        [(t.filename, t.genre, t.artist, t.album, t.title)
         for t in album.tracks],
        [(p.filename, [t.filename for t in p.tracks])
         for p in album.playlists],
        [d.track_count for d in album.discs],
    )


def describe_difference(old, new):
    labels = ['tracks', 'playlists', 'disc lengths']
    out = []
    for label, o, n in zip(labels, old, new):
        if o != n:
            out.append(f'{label} differ:')
            out.append(f'    legacy: {o!r}')
            out.append(f'    new:    {n!r}')
    return out


def audit_one(catalog_root, music_root, album_path, extension) -> Result:
    path = os.path.join(catalog_root, album_path)
    name = os.path.basename(album_path)
    try:
        with open(path, encoding='utf-8') as f:
            lines = f.readlines()
    except (OSError, UnicodeDecodeError) as e:
        return Result(album_path, 'unreadable', [str(e)])

    legacy_error = new_error = None
    try:
        old = legacy_view(lines, album_path, name, extension)
    except Exception as e:  # legacy fails with assorted exception types
        legacy_error = e
    try:
        album = catalog.parse(''.join(lines), album_path, name=name,
                              extension=extension, source=path)
        new = new_view(album)
    except CatalogError as e:
        new_error = e

    if (legacy_error and not new_error
            and len(album_path.split(os.path.sep)) == 2):
        # Two-level paths (Genre/Album) are new: legacy rejects them, so
        # there is nothing to compare against.
        legacy_error = None
        old = new
    if legacy_error or new_error:
        if legacy_error and new_error:
            return Result(album_path, 'unparseable', [str(new_error)])
        return Result(album_path, 'mismatch', [
            f'legacy: {legacy_error or "parsed OK"}',
            f'new:    {new_error or "parsed OK"}'])
    if old != new:
        return Result(album_path, 'mismatch', describe_difference(old, new))

    if not music_root:
        return Result(album_path, 'ok')
    album_dir = os.path.join(music_root, album_path)
    if not os.path.isdir(album_dir):
        return Result(album_path, 'no-album')
    actual = {nfc(f) for f in os.listdir(album_dir) if not f.startswith('.')
              and os.path.isfile(os.path.join(album_dir, f))}
    expected = {nfc(f) for f in album.expected_files()}
    missing = sorted(expected - actual)
    extra = sorted(f for f in actual - expected
                   if f.endswith(extension) or f.endswith('.m3u'))
    if missing or extra:
        detail = [f'missing: {f}' for f in missing]
        detail += [f'unexpected: {f}' for f in extra]
        return Result(album_path, 'differs', detail)
    return Result(album_path, 'ok')


def iter_catalogs(catalog_root, subpaths):
    roots = subpaths or ['']
    for sub in roots:
        top = os.path.join(catalog_root, sub)
        if os.path.isfile(top):
            yield os.path.normpath(sub)
            continue
        for dirpath, dirnames, filenames in os.walk(top):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith('.'))
            for name in sorted(filenames):
                if name.startswith('.'):
                    continue
                yield os.path.relpath(os.path.join(dirpath, name),
                                      catalog_root)


ORDER = ['mismatch', 'unreadable', 'unparseable', 'differs', 'no-album', 'ok']
TITLES = {
    'mismatch': 'PARSER MISMATCH (a bug in the new catalog module; '
                'please report)',
    'unreadable': 'Unreadable catalog files',
    'unparseable': 'Catalog files neither parser accepts',
    'differs': 'Album directory differs from its catalog',
    'no-album': 'No album directory in the music library',
    'ok': 'OK',
}


def audit(catalog_root, music_root, subpaths=(), extension='.flac',
          verbose=False, out=sys.stdout) -> int:
    results = {k: [] for k in ORDER}
    for i, album_path in enumerate(iter_catalogs(catalog_root, subpaths), 1):
        r = audit_one(catalog_root, music_root, album_path, extension)
        results[r.status].append(r)
        if out.isatty() and i % 50 == 0:
            print(f'  …{i} catalogs checked', end='\r', file=out, flush=True)

    for status in ORDER:
        items = results[status]
        if not items or (status in ('ok', 'no-album') and not verbose):
            continue
        print(f'\n== {TITLES[status]} ({len(items)})', file=out)
        for r in items:
            print(f'  {r.album_path}', file=out)
            for line in r.detail:
                print(f'      {line}', file=out)

    total = sum(len(v) for v in results.values())
    summary = ', '.join(f'{len(results[k])} {k}' for k in ORDER
                        if results[k])
    print(f'\nChecked {total} catalog files: {summary or "none found"}.',
          file=out)
    return 1 if results['mismatch'] else 0
