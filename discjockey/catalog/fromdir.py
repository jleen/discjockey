"""Reconstruct a catalog file from an existing album directory.

Inverts the naming scheme: "03 Name.flac" is a standalone track,
"02.05 Name.flac" is track 5 of set 2, whose name comes from the
"02.00 Set Name.m3u" playlist. Titles come from the TITLE tag when it
matches the filename (filenames lose characters like ':' and '/'), and
GENRE/ARTIST/ALBUM tags that differ from what the path implies become
`~g`/`~r`/`~a` lines. Files that don't follow the scheme are listed as-is.
"""

from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path

from discjockey import catalog, tagging

NUMBERED = re.compile(r'^(\d+)(?:\.(\d+))? (.*)$')


def nfc(s):
    return unicodedata.normalize('NFC', s)


def _tag(tags, key):
    values = tags.get(key)
    return values[0] if values else None


def catalog_from_dir(album_dir, album_path, extension='.flac'):
    """Returns (catalog text, warnings)."""
    album_dir = Path(album_dir)
    warnings = []
    names = sorted(f for f in os.listdir(album_dir) if not f.startswith('.'))
    tracks = [f for f in names if f.endswith(extension)]
    set_names = {}
    for f in names:
        if f.endswith('.m3u'):
            m = NUMBERED.match(f[:-4])
            if m and m[2] is not None and int(m[2]) == 0 and int(m[1]) > 0:
                set_names[int(m[1])] = m[3]

    genre, artist, album = catalog.dissect_album_path(album_path)
    current = {'GENRE': genre, 'ARTIST': artist, 'ALBUM': album}
    codes = {'GENRE': '~g', 'ARTIST': '~r', 'ALBUM': '~a'}

    lines, in_set = [], None
    for f in tracks:
        stem = f[:-len(extension)] if extension else f
        m = NUMBERED.match(stem)
        name = m[3] if m else stem
        set_num = int(m[1]) if m else None
        track_num = int(m[2]) if m and m[2] is not None else 0

        try:
            tags = tagging.read_tags(album_dir / f)
        except tagging.TagError as e:
            warnings.append(str(e))
            tags = {}

        meta = []
        for key in ('GENRE', 'ARTIST', 'ALBUM'):
            value = _tag(tags, key)
            if value is not None and value != current[key]:
                meta.append(f'{codes[key]} {value}')
                current[key] = value

        title = _tag(tags, 'TITLE')
        if not (title and nfc(catalog.sanitize_filename(title)) == nfc(name)):
            title = name

        if track_num > 0:
            if in_set != set_num:
                lines.extend(meta)
                meta = []
                lines.append('* ' + set_names.get(set_num, f'Set {set_num}'))
                if set_num not in set_names:
                    warnings.append(f'No playlist names set {set_num}; '
                                    f'called it "Set {set_num}"')
                in_set = set_num
        elif in_set is not None:
            lines.append('')
            in_set = None
        lines.extend(meta)
        lines.append(title)

    text = '\n'.join(lines) + '\n'
    try:
        parsed = catalog.parse(text, album_path, extension=extension)
        expected = {nfc(n) for n in parsed.expected_files()
                    if n.endswith(extension)}
        actual = {nfc(n) for n in tracks}
        if expected != actual:
            warnings.append('The generated catalog does not reproduce every '
                            'filename exactly; review it before renaming '
                            '(differences: '
                            + ', '.join(sorted(actual ^ expected)[:6]) + ')')
    except catalog.CatalogError as e:
        warnings.append(f'Generated catalog does not parse: {e}')
    return text, warnings
