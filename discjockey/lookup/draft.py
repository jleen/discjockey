"""Catalog drafts from lookups.

    ~discid <MusicBrainz disc ID>
    ~r Artist
    ~a Album

    Track one
    ...
    ~~~
    ~discid <disc 2's ID>

    Disc two, track one
    ...

`~r`/`~a` are repeated on later discs only when they change. Later discs
start with a blank line, so a set the user adds at the end of one disc
doesn't swallow the next disc's tracks. `~discid` pins each catalog disc
to the physical disc; the legacy parser ignores it.
"""

from __future__ import annotations

import re

# Line starts the catalog format treats specially.
SPECIAL = re.compile(r'^(\*|~|---)+\s*')


def clean_title(title, number, notes):
    title = ' '.join((title or '').split())
    stripped = SPECIAL.sub('', title)
    if stripped != title:
        notes.append(f'Track {number}: removed a leading "{title[0]}" from '
                     f'"{title}" (the catalog reads it as markup)')
        title = stripped
    return title or f'Track {number}'


def disc_lines(toc, lookup, previous=None, meta=True):
    """Catalog lines for one disc. `previous` is the prior disc's lookup."""
    lines = [f'~discid {toc.discid}']
    if meta:
        changed = False
        for code, attr in (('~r', 'artist'), ('~a', 'title')):
            value = ' '.join((getattr(lookup, attr) or '').split())
            if value and (previous is None
                          or value != getattr(previous, attr)):
                lines.append(f'{code} {value}')
                changed = True
        if changed and previous is None:
            lines.append('')
    if previous is not None:
        lines.append('')      # `~~~` alone doesn't end a set; this does
    for i, title in enumerate(lookup.tracks, 1):
        lines.append(clean_title(title, i, lookup.notes))
    return lines


def draft(discs, meta=True) -> str:
    """`discs` is a list of (toc, lookup)."""
    lines, previous = [], None
    for i, (toc, lookup) in enumerate(discs):
        if i:
            lines.append('~~~')
        lines.extend(disc_lines(toc, lookup, previous, meta))
        previous = lookup
    return '\n'.join(lines) + '\n'
