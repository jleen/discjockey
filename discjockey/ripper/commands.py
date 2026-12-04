"""`dj stage` and `dj status`."""

from __future__ import annotations

import signal
import sys

from discjockey import tools
from discjockey.ripper.drive import READY, DriveError, open_drive
from discjockey.ripper.engine import RipInterrupted, rip_disc
from discjockey.ripper.inhibit import prevent_sleep
from discjockey.ripper.paranoia import NoDisc, Paranoia
from discjockey.ripper.staging import Staging
from discjockey.ripper.ui import TerminalReporter, fmt_duration, plural

EXIT_OK, EXIT_FAILED, EXIT_SUSPECT, EXIT_INTERRUPTED = 0, 1, 3, 130


def parse_tracks(spec):
    """'1,3-5' -> [1, 3, 4, 5]"""
    if not spec:
        return None
    out = []
    for part in spec.split(','):
        part = part.strip()
        if '-' in part:
            a, b = part.split('-', 1)
            out.extend(range(int(a), int(b) + 1))
        elif part:
            out.append(int(part))
    return sorted(set(out))


def _sigterm(signum, frame):
    raise KeyboardInterrupt


def stage(config, tracks=None, eject=True, out=sys.stdout) -> int:
    err = sys.stderr
    try:
        engine, ripper_path = tools.ripper(config)
        flac = tools.require('flac', config)
        drive = open_drive(config)
    except (tools.ToolError, DriveError) as e:
        print(f'dj: {e}', file=err)
        return 2
    staging = Staging(config['paths.staging'])
    reporter = TerminalReporter(out)

    previous = signal.signal(signal.SIGTERM, _sigterm)
    try:
        with prevent_sleep(config):
            try:
                if drive.status() != READY:
                    print('Waiting for a disc…', file=out, flush=True)
                drive.wait_for_disc()
                paranoia = Paranoia(ripper_path, drive.ripper_device())
                report = rip_disc(drive=drive, paranoia=paranoia, flac=flac,
                                  staging=staging, engine_name=engine,
                                  tracks=parse_tracks(tracks),
                                  retries=config['rip.retry_suspect'],
                                  reporter=reporter, eject=eject)
            except KeyboardInterrupt:
                print('\nInterrupted before ripping started.', file=out)
                return EXIT_INTERRUPTED
    except RipInterrupted as e:
        done = len(e.disc.done_tracks())
        total = len(e.disc.toc)
        print(f'\n\nPaused during track {e.track}. {done} of {total} tracks '
              f'are staged in {e.disc.dir}.\nRun `dj stage` again with the '
              'same disc to continue where you left off.', file=out)
        return EXIT_INTERRUPTED
    except (NoDisc, DriveError) as e:
        print(f'dj: {e}', file=err)
        return EXIT_FAILED
    finally:
        signal.signal(signal.SIGTERM, previous)

    if report.failed:
        return EXIT_FAILED
    if report.suspect or any(o.status == 'already' and o.message == 'suspect'
                             for o in report.outcomes):
        return EXIT_SUSPECT
    return EXIT_OK


def status(config, out=sys.stdout) -> int:
    staging = Staging(config['paths.staging'])
    discs = staging.discs()
    if not discs:
        print(f'Nothing staged in {staging.root}.', file=out)
        return 0
    print(f'Staged discs in {staging.root}:', file=out)
    for disc in discs:
        toc = disc.toc
        done = disc.done_tracks()
        suspect = [t for t in done
                   if disc.track_state(t)['status'] == 'suspect']
        line = (f'  {disc.discid}  {len(done)}/{len(toc)} tracks'
                f'  {fmt_duration(toc.audio_sectors)}  started '
                f'{disc.state["created"][:16].replace("T", " ")}')
        if suspect:
            line += f'  {plural(len(suspect), "suspect track")} ' \
                    f'({", ".join(map(str, suspect))})'
        print(line, file=out)
        state = disc.state
        if state.get('album'):
            where = f'    {state["album"]}, disc {state.get("disc_number", 1)}'
            if state.get('published'):
                where += (f'  published '
                          f'{state["published"][:16].replace("T", " ")}')
            else:
                where += '  not yet published'
            print(where, file=out)
    return 0
