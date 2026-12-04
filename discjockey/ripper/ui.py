"""Terminal progress and summaries for ripping."""

from __future__ import annotations

import os
import sys
import time

from discjockey.ripper.engine import DiscReport, Reporter, TrackOutcome
from discjockey.ripper.paranoia import TrackResult


def fmt_duration(sectors):
    seconds = sectors // 75
    return f'{seconds // 60}:{seconds % 60:02d}'


def plural(n, word):
    return f'{n} {word}' + ('' if n == 1 else 's')


class Style:
    def __init__(self, stream):
        self.color = (stream.isatty() and 'NO_COLOR' not in os.environ
                      and os.environ.get('TERM') != 'dumb')

    def _wrap(self, code, text):
        return f'\033[{code}m{text}\033[0m' if self.color else text

    def red(self, t): return self._wrap('31;1', t)
    def yellow(self, t): return self._wrap('33;1', t)
    def green(self, t): return self._wrap('32', t)
    def dim(self, t): return self._wrap('2', t)
    def bold(self, t): return self._wrap('1', t)


def track_problems(outcome_or_state_skips, repairs):
    parts = []
    if outcome_or_state_skips:
        parts.append(plural(outcome_or_state_skips, 'skipped sector'))
    if repairs:
        parts.append(plural(repairs, 'repair'))
    return ', '.join(parts)


class TerminalReporter(Reporter):
    BAR = 24

    def __init__(self, out=sys.stdout):
        self.out = out
        self.tty = out.isatty()
        self.s = Style(out)
        self.disc = None
        self.track_started = 0.0
        self.attempt = (1, 1)
        self.line_open = False

    def _print(self, text=''):
        self._end_line()
        print(text, file=self.out, flush=True)

    def _end_line(self):
        if self.line_open:
            print(file=self.out)
            self.line_open = False

    def disc_start(self, disc, wanted, pending):
        self.disc = disc
        toc = disc.toc
        total = sum(toc.track(t).length for t in wanted)
        self._print(self.s.bold(f'Disc {disc.discid}') + self.s.dim(
            f'  {plural(len(toc), "track")}, {fmt_duration(toc.audio_sectors)}'))
        self._print(self.s.dim(f'Staging in {disc.dir}'))
        done = len(wanted) - len(pending)
        if done:
            self._print(f'{done} of {len(wanted)} tracks already staged; '
                        f'resuming.')
        if pending:
            self._print(f'Ripping {plural(len(pending), "track")} '
                        f'({fmt_duration(sum(toc.track(t).length for t in pending))} '
                        f'of {fmt_duration(total)}).')
            self._print()

    def track_start(self, track, attempt, max_attempts):
        self.track_started = time.monotonic()
        self.attempt = (attempt, max_attempts)
        self.current = track
        if not self.tty:
            suffix = f' (attempt {attempt}/{max_attempts})' if attempt > 1 \
                else ''
            self._print(f'Track {track:2d}: ripping…{suffix}')

    def progress(self, result: TrackResult):
        if not self.tty:
            return
        frac = result.written / result.sectors if result.sectors else 1
        filled = int(frac * self.BAR)
        bar = '█' * filled + '░' * (self.BAR - filled)
        elapsed = time.monotonic() - self.track_started
        speed = (result.written / 75 / elapsed) if elapsed > 0.5 else 0
        notes = []
        if result.skips:
            notes.append(self.s.red(plural(result.skips, 'skip')))
        if result.repairs:
            notes.append(self.s.yellow(plural(result.repairs, 'repair')))
        attempt = (f' try {self.attempt[0]}/{self.attempt[1]}'
                   if self.attempt[0] > 1 else '')
        line = (f'\rTrack {result.track:2d} {bar} {frac * 100:3.0f}%'
                f'  {speed:4.1f}×{attempt}  {"  ".join(notes)}')
        print(line + '\033[K' if self.s.color else line.ljust(78),
              end='', file=self.out, flush=True)
        self.line_open = True

    def track_retry(self, track, reason):
        self._print(self.s.yellow(f'  ↻ track {track}: {reason}'))

    def track_done(self, o: TrackOutcome):
        length = fmt_duration(self.disc.toc.track(o.track).length)
        detail = track_problems(o.skips, o.repairs)
        tries = f' after {plural(o.attempts, "attempt")}' \
            if o.attempts > 1 else ''
        if o.status == 'ok':
            line = self.s.green('✓') + f' Track {o.track:2d}  {length}'
            if detail or tries:
                line += self.s.dim(f'  ({detail}{tries})'
                                   if detail else f'  ({tries.strip()})')
        elif o.status == 'suspect':
            line = self.s.yellow('!') + self.s.yellow(
                f' Track {o.track:2d}  {length}  SUSPECT: {detail}{tries}')
        else:
            line = self.s.red('✗') + self.s.red(
                f' Track {o.track:2d}  FAILED{tries}: {o.message}')
        self._print(line)

    def disc_done(self, report: DiscReport):
        if any(o.status != 'already' for o in report.outcomes):
            self._print()
        self._print(summary(report, self.s))


def summary(report: DiscReport, s: Style) -> str:
    counts = {}
    for o in report.outcomes:
        key = o.message if o.status == 'already' else o.status
        counts[key] = counts.get(key, 0) + 1
    lines = [s.bold('Summary: ') + ', '.join(
        f'{n} {k}' for k, n in sorted(counts.items()))]
    for o in report.outcomes:
        if o.status == 'already' and o.message == 'suspect':
            st = report.disc.track_state(o.track)
            lines.append(s.yellow(
                f'  ! Track {o.track}: suspect from an earlier run '
                f'({track_problems(st.get("skips", 0), 0)})'))
    for o in report.suspect:
        lines.append(s.yellow(
            f'  ! Track {o.track}: {plural(o.skips, "skipped sector")} even '
            f'in the best of {plural(o.attempts, "attempt")}. It will be '
            'published, flagged as suspect.'))
    for o in report.failed:
        lines.append(s.red(f'  ✗ Track {o.track}: {o.message}. Not staged; '
                           'run again to retry.'))
    if report.complete:
        lines.append(s.green('All tracks staged.') if not report.suspect
                     else 'All tracks staged (some suspect).')
    else:
        lines.append(s.red(f'{plural(len(report.failed), "track")} could '
                           'not be ripped. The disc was not ejected.'))
    return '\n'.join(lines)


def fmt_bytes(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1000 or unit == 'GB':
            return f'{n:.0f} {unit}' if unit == 'B' else f'{n:.1f} {unit}'
        n /= 1000


def fmt_seconds(seconds):
    seconds = int(seconds)
    if seconds >= 3600:
        return f'{seconds // 3600}:{seconds % 3600 // 60:02d}:' \
               f'{seconds % 60:02d}'
    return f'{seconds // 60}:{seconds % 60:02d}'


class CopyMeter:
    """Progress for publishing: a live bar on a terminal, one line per file
    otherwise."""
    BAR = 24
    INTERVAL = 0.2

    def __init__(self, out=sys.stdout, clock=time.monotonic):
        self.out = out
        self.tty = out.isatty()
        self.clock = clock
        self.files = self.total = self.copied = self.index = 0
        self.name = ''
        self.started = self.last_draw = 0.0
        self.width = 0

    def start(self, files, total_bytes):
        self.files, self.total = files, total_bytes
        self.started = self.clock()

    def file(self, name, index):
        self.name, self.index = name, index
        if self.tty:
            self._draw(force=True)
        else:
            print(f'  [{index}/{self.files}] {name}', file=self.out,
                  flush=True)

    def bytes(self, n):
        self.copied += n
        if self.tty:
            self._draw()

    def rate(self):
        elapsed = self.clock() - self.started
        return self.copied / elapsed if elapsed > 0 else 0.0

    def line(self):
        frac = self.copied / self.total if self.total else 1.0
        filled = int(frac * self.BAR)
        bar = '█' * filled + '░' * (self.BAR - filled)
        parts = [f'Copying {bar} {frac * 100:3.0f}%',
                 f'{fmt_bytes(self.copied)} of {fmt_bytes(self.total)}']
        rate = self.rate()
        if rate > 0 and self.copied:
            parts.append(f'{fmt_bytes(rate)}/s')
            parts.append(f'{fmt_seconds((self.total - self.copied) / rate)}'
                         ' left')
        parts.append(f'file {self.index}/{self.files}')
        return '  '.join(parts)

    def _draw(self, force=False):
        now = self.clock()
        if not force and now - self.last_draw < self.INTERVAL:
            return
        self.last_draw = now
        text = self.line()
        pad = max(0, self.width - len(text))
        self.width = len(text)
        print('\r' + text + ' ' * pad, end='', file=self.out, flush=True)

    def done(self):
        if self.tty:
            self.last_draw = 0
            self._draw(force=True)
            print(file=self.out, flush=True)

    def summary(self):
        """e.g. '1.2 GB in 2:03, 9.8 MB/s' (None if nothing was copied)."""
        if not self.copied:
            return None
        elapsed = self.clock() - self.started
        return (f'{fmt_bytes(self.copied)} in {fmt_seconds(elapsed)}, '
                f'{fmt_bytes(self.rate())}/s')
