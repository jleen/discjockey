"""Identify a disc: MusicBrainz, then CD-TEXT, then numbered placeholders.

`identify()` always returns a Lookup (it never fails for lack of data);
`Lookup.notes` says what happened along the way, for the user.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

SOURCES = ('musicbrainz', 'musicbrainz-toc', 'cdstub', 'cdtext', 'none')
SOURCE_NAMES = {'musicbrainz': 'MusicBrainz', 'musicbrainz-toc': 'MusicBrainz',
                'cdstub': 'The MusicBrainz CD stub', 'cdtext': 'CD-TEXT',
                'none': 'The lookup'}


@dataclass
class Lookup:
    source: str                    # one of SOURCES
    tracks: list[str]
    artist: str | None = None
    title: str | None = None
    release: str | None = None     # MusicBrainz release ID
    medium: int | None = None      # this disc's position in the release
    media: int | None = None       # how many discs the release has
    notes: list[str] = field(default_factory=list)

    def to_json(self):
        return asdict(self)

    @classmethod
    def from_json(cls, data):
        return cls(**{k: v for k, v in data.items()
                      if k in cls.__dataclass_fields__})


def placeholders(count) -> Lookup:
    return Lookup('none', [f'Track {i}' for i in range(1, count + 1)])


def fit_tracks(lookup: Lookup, count) -> Lookup:
    """Make the track list exactly `count` long, noting any mismatch."""
    have = len(lookup.tracks)
    if have != count:
        lookup.notes.append(
            f'{SOURCE_NAMES[lookup.source]} listed {have} tracks but the disc has {count}; '
            'check the draft')
        lookup.tracks = (lookup.tracks[:count] +
                         [f'Track {i}' for i in range(have + 1, count + 1)])
    return lookup


def identify(toc, *, musicbrainz=None, cdtext=None, offline=False) -> Lookup:
    """`musicbrainz(toc)` and `cdtext(toc)` return a Lookup or None and may
    raise LookupFailed (network down, tool missing): we note it and fall
    through to the next source."""
    notes = []
    for name, source in (('MusicBrainz', None if offline else musicbrainz),
                         ('CD-TEXT', cdtext)):
        if source is None:
            continue
        try:
            found = source(toc)
        except LookupFailed as e:
            notes.append(f'{name}: {e}')
            continue
        if found:
            found.notes[:0] = notes
            return fit_tracks(found, len(toc))
        notes.append(f'{name}: nothing found for this disc')
    result = placeholders(len(toc))
    result.notes = notes + ['Using numbered placeholder titles']
    return result


class LookupFailed(Exception):
    pass
