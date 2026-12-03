"""Running cdparanoia / cd-paranoia and interpreting its `-e` events.

With -e, every paranoia callback is written to stderr as

    ##: <code> [<name>] @ <position>

The numeric codes differ between cdparanoia and libcdio's cd-paranoia
(e.g. "wrote" is -2 in one and 14 in the other), so we key on the name.
"wrote" is emitted once per sector written, which gives us both progress
and a completeness check.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field

from discjockey.ripper.toc import TocError, parse_query

EVENT = re.compile(r'^##:\s*(-?\d+)\s+\[([^\]]*)\]\s+@\s+(-?\d+)')

# Paranoia gave up on these sectors: the output may not match the disc.
LOSS_EVENTS = frozenset({'skip'})
# Paranoia found a problem and (as far as it knows) fixed it.
REPAIR_EVENTS = frozenset({'correction', 'scratch', 'scratch repair',
                           'dropped', 'duped', 'drift', 'transport error',
                           'cache error'})


class ParanoiaError(Exception):
    pass


class NoDisc(ParanoiaError):
    pass


@dataclass
class TrackResult:
    track: int
    sectors: int
    returncode: int | None = None
    events: Counter = field(default_factory=Counter)
    stderr_tail: list[str] = field(default_factory=list)

    @property
    def written(self) -> int:
        return self.events['wrote']

    @property
    def complete(self) -> bool:
        return self.returncode == 0 and self.written == self.sectors

    @property
    def skips(self) -> int:
        return sum(self.events[e] for e in LOSS_EVENTS)

    @property
    def repairs(self) -> int:
        return sum(self.events[e] for e in REPAIR_EVENTS)

    @property
    def suspect(self) -> bool:
        return self.skips > 0

    def problem(self) -> str | None:
        """Why this attempt failed outright, or None."""
        if self.returncode != 0:
            tail = '; '.join(self.stderr_tail[-3:])
            return (f'ripper exited with status {self.returncode}'
                    + (f' ({tail})' if tail else ''))
        if self.written != self.sectors:
            return (f'ripper wrote {self.written} of {self.sectors} '
                    'sectors')
        return None


class Paranoia:
    def __init__(self, path, device=None):
        self.path = path
        self.device = device

    def command(self, *args):
        cmd = [self.path]
        if self.device:
            cmd += ['-d', self.device]
        return cmd + list(args)

    def query(self):
        """Read the TOC. Raises NoDisc if there's no audio disc."""
        p = subprocess.run(self.command('-Q'), capture_output=True,
                           text=True, errors='replace')
        output = p.stderr + p.stdout
        if p.returncode != 0:
            raise NoDisc(_last_meaningful_line(output)
                         or f'{self.path} -Q failed')
        try:
            return parse_query(output)
        except TocError as e:
            raise NoDisc(str(e)) from e

    def rip(self, track, sectors, wav_path, progress=None) -> TrackResult:
        """Rip one track to wav_path. `progress(result)` is called as
        sectors are written. The caller owns cleanup of wav_path."""
        result = TrackResult(track, sectors)
        proc = subprocess.Popen(
            self.command('-e', '-w', str(track), os.fspath(wav_path)),
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, errors='replace', bufsize=1)
        try:
            for line in proc.stderr:
                line = line.rstrip('\n')
                m = EVENT.match(line)
                if m:
                    name = m[2]
                    result.events[name] += 1
                    if progress and (name == 'wrote' and
                                     result.events['wrote'] % 75 == 0
                                     or name in LOSS_EVENTS):
                        progress(result)
                elif line.strip():
                    result.stderr_tail = (result.stderr_tail + [line])[-10:]
            result.returncode = proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if progress:
            progress(result)
        return result


def _last_meaningful_line(text):
    lines = [line.strip() for line in text.splitlines()
             if line.strip() and not line.startswith('++ WARN')]
    return lines[-1] if lines else ''
