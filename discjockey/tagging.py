"""Reading and writing FLAC tags (Vorbis comments) with mutagen.

Policy: the catalog's tags (GENRE, ARTIST, ALBUM, TITLE, TRACKNUMBER) are
authoritative. Tags matching `tags.preserve` (default REPLAYGAIN_*) are
kept. Every other tag is removed, as `metaflac --remove-all-tags` used to
do. Pictures and other metadata blocks are left alone.
"""

from __future__ import annotations

import fnmatch

from mutagen import MutagenError
from mutagen.flac import FLAC, FLACNoHeaderError

MANAGED = ('GENRE', 'ARTIST', 'ALBUM', 'TITLE', 'TRACKNUMBER')


class TagError(Exception):
    pass


def open_flac(path) -> FLAC:
    try:
        return FLAC(path)
    except (FLACNoHeaderError, MutagenError, OSError) as e:
        raise TagError(f'{path}: not a valid FLAC file ({e})') from e


def is_preserved(key, preserve) -> bool:
    key = key.upper()
    return any(fnmatch.fnmatchcase(key, pattern.upper())
               for pattern in preserve)


def read_tags(path) -> dict[str, list[str]]:
    f = open_flac(path)
    if f.tags is None:
        return {}
    out = {}
    for key, value in f.tags:
        out.setdefault(key.upper(), []).append(value)
    return out


def desired_tags(current: dict[str, list[str]], catalog_tags: dict[str, str],
                 preserve) -> dict[str, list[str]]:
    """What a file's tags should be after applying the policy."""
    out = {k: v for k, v in current.items()
           if is_preserved(k, preserve) and k not in MANAGED}
    for key, value in catalog_tags.items():
        out[key.upper()] = [value]
    return out


def needs_update(path, catalog_tags, preserve) -> bool:
    current = read_tags(path)
    return _normalize(current) != _normalize(
        desired_tags(current, catalog_tags, preserve))


def write_tags(path, catalog_tags: dict[str, str], preserve):
    """Apply the tag policy to a file in place."""
    f = open_flac(path)
    current = {}
    if f.tags is not None:
        for key, value in f.tags:
            current.setdefault(key.upper(), []).append(value)
    else:
        f.add_tags()
    wanted = desired_tags(current, catalog_tags, preserve)
    if _normalize(current) == _normalize(wanted):
        return False
    f.tags.clear()
    for key, values in wanted.items():
        for value in values:
            f.tags.append((key, value))
    try:
        f.save()
    except (MutagenError, OSError) as e:
        raise TagError(f'{path}: could not write tags ({e})') from e
    return True


def audio_md5(path) -> str:
    """The MD5 of the decoded audio, from STREAMINFO (set by the encoder)."""
    return '%032x' % open_flac(path).info.md5_signature


def _normalize(tags):
    return {k: sorted(v) for k, v in tags.items()}
