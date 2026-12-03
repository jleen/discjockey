"""Table of contents and MusicBrainz disc IDs.

The TOC comes from the ripper's `-Q` output (identical format for
cdparanoia and libcdio's cd-paranoia), so there's no libdiscid dependency.

Limitation: `-Q` lists audio tracks only. On an Enhanced CD (audio followed
by a data session) the last audio track's length runs up to the data track,
so the computed disc ID won't match MusicBrainz's for those discs. It is
still a stable, unique key for staging.
"""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass

LEAD_IN = 150          # sectors before LSN 0; MusicBrainz offsets include it
SECTOR_BYTES = 2352
SAMPLE_WORDS_PER_SECTOR = SECTOR_BYTES // 2   # unit of -e positions

_TRACK_LINE = re.compile(
    r'^\s*(\d+)\.\s+(\d+)\s+\[[^\]]*\]\s+(\d+)\s+\[[^\]]*\]')


class TocError(Exception):
    pass


@dataclass(frozen=True)
class TocTrack:
    number: int
    begin: int       # LSN of the first sector
    length: int      # sectors

    @property
    def seconds(self) -> float:
        return self.length / 75


@dataclass(frozen=True)
class Toc:
    tracks: tuple[TocTrack, ...]

    @property
    def first(self) -> int:
        return self.tracks[0].number

    @property
    def last(self) -> int:
        return self.tracks[-1].number

    @property
    def audio_sectors(self) -> int:
        return sum(t.length for t in self.tracks)

    @property
    def leadout(self) -> int:
        t = self.tracks[-1]
        return t.begin + t.length

    def track(self, number) -> TocTrack:
        for t in self.tracks:
            if t.number == number:
                return t
        raise KeyError(number)

    def __len__(self):
        return len(self.tracks)

    @property
    def discid(self) -> str:
        return musicbrainz_discid(
            self.first, self.last, self.leadout + LEAD_IN,
            [t.begin + LEAD_IN for t in self.tracks])

    @property
    def musicbrainz_toc(self) -> str:
        """The `toc` parameter for MusicBrainz's fuzzy lookup."""
        return ' '.join(str(n) for n in
                        [self.first, self.last, self.leadout + LEAD_IN]
                        + [t.begin + LEAD_IN for t in self.tracks])

    def to_json(self):
        return [[t.number, t.begin, t.length] for t in self.tracks]

    @classmethod
    def from_json(cls, data):
        return cls(tuple(TocTrack(*row) for row in data))


def musicbrainz_discid(first, last, leadout_offset, offsets) -> str:
    """The MusicBrainz disc ID algorithm (same result as libdiscid)."""
    padded = [leadout_offset] + list(offsets)
    padded += [0] * (100 - len(padded))
    text = f'{first:02X}{last:02X}' + ''.join(f'{o:08X}' for o in padded)
    digest = hashlib.sha1(text.encode('ascii')).digest()
    return base64.b64encode(digest).decode('ascii').translate(
        str.maketrans('+/=', '._-'))


def parse_query(output: str) -> Toc:
    """Parse the table printed by `cdparanoia -Q` / `cd-paranoia -Q`."""
    tracks = []
    for line in output.splitlines():
        m = _TRACK_LINE.match(line)
        if m:
            tracks.append(TocTrack(int(m[1]), int(m[3]), int(m[2])))
    if not tracks:
        raise TocError('No audio tracks in table of contents')
    return Toc(tuple(tracks))
