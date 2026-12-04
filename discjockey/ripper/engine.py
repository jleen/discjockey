"""Rip a disc into local staging, resumably.

For each wanted track that isn't already staged:
  1. rip it with paranoia to NN.partial.wav (local disk)
  2. if paranoia reported skipped sectors, try again (up to
     rip.retry_suspect more times) and keep the attempt with fewest skips
  3. encode with `flac --verify` to NN.partial.flac, fsync, rename to
     NN.flac
  4. record the result in disc.json (atomically)

Nothing here touches the music library or the network.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field

from discjockey.ripper.paranoia import Paranoia, TrackResult
from discjockey.ripper.staging import (OK, SUSPECT, StagedDisc, Staging,
                                       fsync_path)


class RipInterrupted(Exception):
    def __init__(self, disc, track):
        self.disc = disc
        self.track = track
        super().__init__(f'Interrupted while ripping track {track}')


class EncodeError(Exception):
    pass


@dataclass
class TrackOutcome:
    track: int
    status: str                    # ok | suspect | failed | already
    attempts: int = 0
    skips: int = 0
    repairs: int = 0
    message: str = ''


@dataclass
class DiscReport:
    disc: StagedDisc
    outcomes: list[TrackOutcome] = field(default_factory=list)

    def by_status(self, status):
        return [o for o in self.outcomes if o.status == status]

    @property
    def failed(self):
        return self.by_status('failed')

    @property
    def suspect(self):
        return self.by_status(SUSPECT)

    @property
    def complete(self):
        return not self.failed


class Reporter:
    """Receives progress; the CLI provides a terminal implementation."""

    def disc_start(self, disc, wanted, pending): pass
    def track_start(self, track, attempt, max_attempts): pass
    def progress(self, result: TrackResult): pass
    def track_retry(self, track, reason): pass
    def track_done(self, outcome: TrackOutcome): pass
    def disc_done(self, report: DiscReport): pass


def encode_flac(flac, wav_path, out_path):
    p = subprocess.run([flac, '--verify', '--silent', '--force',
                        '-o', os.fspath(out_path), os.fspath(wav_path)],
                       capture_output=True, text=True, errors='replace')
    if p.returncode != 0:
        raise EncodeError(f'flac failed (status {p.returncode}): '
                          f'{p.stderr.strip()[-500:]}')
    fsync_path(out_path)


def _remove(*paths):
    for p in paths:
        try:
            os.unlink(p)
        except FileNotFoundError:
            pass


def rip_track(disc: StagedDisc, paranoia: Paranoia, flac, track, retries,
              reporter, checkpoint) -> TrackOutcome:
    sectors = disc.toc.track(track).length
    attempt_wav = disc.partial_path(track, 'wav')
    best_wav = disc.partial_path(track, 'best.wav')
    flac_partial = disc.partial_path(track, 'flac')
    best, failures = None, []
    max_attempts = 1 + retries
    attempts = 0

    for attempt in range(1, max_attempts + 1):
        attempts = attempt
        reporter.track_start(track, attempt, max_attempts)
        result = paranoia.rip(track, sectors, attempt_wav, reporter.progress)
        checkpoint('ripped', track)
        problem = result.problem()
        if problem:
            failures.append(problem)
            _remove(attempt_wav)
            if attempt < max_attempts:
                reporter.track_retry(track, problem)
            continue
        if best is None or result.skips < best.skips:
            os.replace(attempt_wav, best_wav)
            best = result
        else:
            _remove(attempt_wav)
        if not best.suspect:
            break
        if attempt < max_attempts:
            reporter.track_retry(
                track, f'{result.skips} skipped sector'
                f'{"" if result.skips == 1 else "s"}; trying again')

    if best is None:
        _remove(best_wav)
        return TrackOutcome(track, 'failed', attempts,
                            message=failures[-1] if failures else 'no output')

    try:
        encode_flac(flac, best_wav, flac_partial)
        checkpoint('encoded', track)
        os.replace(flac_partial, disc.flac_path(track))
        checkpoint('renamed', track)
    except EncodeError as e:
        _remove(best_wav, flac_partial)
        return TrackOutcome(track, 'failed', attempts, message=str(e))
    _remove(best_wav)

    status = SUSPECT if best.suspect else OK
    disc.record_track(track, status=status, attempts=attempts,
                      skips=best.skips, repairs=best.repairs,
                      sectors=sectors, events=dict(best.events))
    checkpoint('recorded', track)
    return TrackOutcome(track, status, attempts, best.skips, best.repairs)


def rip_disc(*, drive, paranoia: Paranoia, flac, staging: Staging,
             engine_name, tracks=None, retries=2, reporter=None,
             eject=True, checkpoint=None, annotate=None,
             expect=None) -> DiscReport:
    """Rip the inserted disc into staging. Raises RipInterrupted on
    Ctrl-C (partial files are removed; finished tracks are kept).

    `expect(toc)` may raise to reject the disc before anything is written,
    or return a narrowed list of tracks; `annotate` fields are recorded in
    disc.json (read after `expect` runs, so `expect` may add to it)."""
    reporter = reporter or Reporter()
    checkpoint = checkpoint or (lambda point, track: None)

    drive.prepare()
    toc = paranoia.query()
    wanted = list(tracks) if tracks else [t.number for t in toc.tracks]
    if expect:
        narrowed = expect(toc)
        if narrowed is not None:
            wanted = list(narrowed)
    disc = staging.open(toc, engine_name)
    if annotate:
        disc.set(**annotate)
    unknown = [t for t in wanted if t not in {x.number for x in toc.tracks}]
    if unknown:
        raise ValueError(f'Disc has no track(s) {unknown}')
    pending = disc.pending(wanted)
    reporter.disc_start(disc, wanted, pending)

    report = DiscReport(disc)
    for t in wanted:
        if t not in pending:
            st = disc.track_state(t)
            report.outcomes.append(TrackOutcome(
                t, 'already', st.get('attempts', 0), st.get('skips', 0),
                st.get('repairs', 0), st['status']))
    current = None
    try:
        for t in pending:
            current = t
            outcome = rip_track(disc, paranoia, flac, t, retries, reporter,
                                checkpoint)
            report.outcomes.append(outcome)
            reporter.track_done(outcome)
    except BaseException as e:
        disc.clean_partials()
        if isinstance(e, KeyboardInterrupt):
            raise RipInterrupted(disc, current) from None
        raise
    report.outcomes.sort(key=lambda o: o.track)
    reporter.disc_done(report)
    if eject and report.complete:
        drive.eject()
    return report
