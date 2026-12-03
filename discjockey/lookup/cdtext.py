"""CD-TEXT, read with libcdio's `cd-info` (cdparanoia can't read it).

cd-info prints, per language block:

    CD-TEXT for Disc:
    \tTITLE: Album
    \tPERFORMER: Artist
    CD-TEXT for Track  1:
    \tTITLE: First Song

We take the first language block only.
"""

from __future__ import annotations

import re
import subprocess

from discjockey.lookup import Lookup, LookupFailed

HEADER = re.compile(r'^\s*CD-TEXT for (Disc|Track\s+(\d+))\s*:?\s*$')
FIELD = re.compile(r'^\s+([A-Z_]+):\s?(.*)$')
LANGUAGE = re.compile(r'^\s*Language\s+\d+')


def parse_cd_info(text) -> Lookup | None:
    disc, tracks = {}, {}
    current = None
    languages = 0
    for line in text.splitlines():
        if LANGUAGE.match(line):
            languages += 1
            if languages > 1:
                break
            continue
        m = HEADER.match(line)
        if m:
            if m[2] is None:
                if disc:                 # a second disc block: next language
                    break
                current = disc
            else:
                current = tracks.setdefault(int(m[2]), {})
            continue
        m = FIELD.match(line)
        if m and current is not None:
            current.setdefault(m[1], m[2].strip())
        elif line.strip() and not line.startswith((' ', '\t')):
            current = None
    titles = {n: t.get('TITLE', '') for n, t in tracks.items()}
    if not any(titles.values()):
        return None
    numbers = range(1, max(titles) + 1)
    return Lookup('cdtext', [titles.get(n) or f'Track {n}' for n in numbers],
                  artist=disc.get('PERFORMER') or None,
                  title=disc.get('TITLE') or None,
                  notes=['Titles come from the disc\'s CD-TEXT'])


def make_lookup(cd_info, device=None, run=subprocess.run):
    """`cd_info` is the path to cd-info, or None if it isn't installed."""
    def lookup(toc):
        if not cd_info:
            raise LookupFailed('cd-info not installed (part of libcdio), '
                               'so CD-TEXT was not checked')
        base = [cd_info] + (['-C', device] if device else [])
        output = ''
        for extra in (['--no-header', '--no-device-info', '--no-cddb'], []):
            try:
                p = run(base + extra, capture_output=True, text=True,
                        errors='replace', timeout=120)
            except subprocess.TimeoutExpired:
                raise LookupFailed('cd-info timed out') from None
            output = p.stdout
            if p.returncode == 0:
                break
        return parse_cd_info(output)
    return lookup
