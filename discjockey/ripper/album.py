"""`dj rip <album>`: rip and publish an album described by a catalog file.

For each catalog disc that isn't yet in the music library:
  * if it's already fully staged (say the network was down last time),
    publish it straight away; no disc needed
  * otherwise ask for it, check it's the right disc *before* writing
    anything, rip it into staging, publish it, eject it

Run it again after any interruption and it picks up where it stopped.
"""

from __future__ import annotations

import signal
import sys
from pathlib import Path

from discjockey import catalog, tools
from discjockey.config import ConfigError
from discjockey.publish import (PublishError, album_suspects,
                                disc_is_published, publish_disc)
from discjockey.ripper.drive import READY, DriveError, open_drive
from discjockey.ripper.engine import RipInterrupted, rip_disc
from discjockey.ripper.inhibit import prevent_sleep
from discjockey.ripper.paranoia import NoDisc, Paranoia
from discjockey.ripper.staging import Staging, now
from discjockey.ripper.ui import CopyMeter, Style, TerminalReporter, plural

EXIT_OK, EXIT_FAILED, EXIT_SETUP, EXIT_SUSPECT, EXIT_INTERRUPTED = \
    0, 1, 2, 3, 130


class WrongDisc(Exception):
    pass


def _sigterm(signum, frame):
    raise KeyboardInterrupt


def disc_checker(album, disc_number, staging, allow_wrong_length):
    """Returns an `expect(toc)` that raises WrongDisc for the wrong disc."""
    disc = album.discs[disc_number - 1]
    pinned = [v for (d, code, v) in album.directives
              if d == disc_number and code == '~discid']

    def expect(toc):
        staged = staging.disc(toc.discid)
        if staged and staged.state.get('album') == album.path:
            other = staged.state.get('disc_number')
            if other and other != disc_number:
                raise WrongDisc(f"That's disc {other} of this album; "
                                f'please insert disc {disc_number}.')
        if pinned and toc.discid not in pinned:
            raise WrongDisc(
                f'This disc ({toc.discid}) is not disc {disc_number}: the '
                f'catalog pins it to {", ".join(pinned)}.')
        if len(toc) != disc.track_count:
            if not allow_wrong_length:
                raise WrongDisc(
                    f'This disc has {plural(len(toc), "track")}, but disc '
                    f'{disc_number} in the catalog lists {disc.track_count}. '
                    'Wrong disc? (Or fix the catalog, or pass '
                    '--allow-wrong-length.)')
            present = {t.number for t in toc.tracks}
            return [t.disc_position for t in disc.tracks
                    if t.disc_position in present]
        return None
    return expect


def rip_album(config, album_path, *, allow_wrong_length=False, eject=True,
              out=sys.stdout, drive=None) -> int:
    err = sys.stderr
    s = Style(out)
    try:
        catalog_root = config.require('paths.catalog')
        music_root = config.require('paths.music')
        album = catalog.parse_file(catalog_root, album_path)
    except (ConfigError, catalog.CatalogError, OSError) as e:
        print(f'dj: {e}', file=err)
        return EXIT_SETUP
    if not Path(music_root).is_dir():
        print(f'dj: music library {music_root} is not available '
              '(not mounted?)', file=err)
        return EXIT_SETUP

    staging = Staging(config['paths.staging'])
    staging.gc(config['rip.keep_staging_days'])
    preserve = config['tags.preserve']
    total = len(album.discs)
    todo = [d.number for d in album.discs
            if d.tracks and not disc_is_published(album, d.number,
                                                  music_root)]
    print(s.bold(album.path) + s.dim(
        f'  {plural(total, "disc")}, {plural(len(album.tracks), "track")}'),
        file=out)
    if not todo:
        print('Every disc is already in the library.', file=out)
        return finish(album, music_root, out, s)
    if len(todo) < total:
        done = [d for d in range(1, total + 1) if d not in todo]
        print(f'Already in the library: disc(s) '
              f'{", ".join(map(str, done))}.', file=out)

    reporter = TerminalReporter(out)
    previous = signal.signal(signal.SIGTERM, _sigterm)
    try:
        with prevent_sleep(config):
            for number in todo:
                code = do_disc(config, album, number, total, staging,
                               music_root, preserve, reporter, out, s,
                               allow_wrong_length, eject, drive)
                if code != EXIT_OK:
                    return code
    except KeyboardInterrupt:
        print('\nInterrupted. Run the same command again to continue.',
              file=out)
        return EXIT_INTERRUPTED
    finally:
        signal.signal(signal.SIGTERM, previous)
    return finish(album, music_root, out, s)


def finish(album, music_root, out, s):
    suspects = album_suspects(album, music_root)
    if suspects:
        print(s.yellow(f'\n{plural(len(suspects), "suspect track")} in this '
                       'album (paranoia skipped sectors it could not read):'),
              file=out)
        for name in suspects:
            print(s.yellow(f'  ! {name}'), file=out)
        return EXIT_SUSPECT
    print(s.green('\nDone.'), file=out)
    return EXIT_OK


def find_staged(album, number, staging, wanted):
    """A fully staged copy of this disc, if we can tell which one it is
    without the disc: one bound to this album and disc number (by an
    earlier `dj rip` or `dj intake`), or one whose ID the catalog pins with
    `~discid` (say, staged by `dj stage`)."""
    def complete(d):
        return d is not None and all(d.is_done(t) for t in wanted)
    bound = staging.find_bound(album.path, number)
    if complete(bound):
        return bound
    for d, code, value in album.directives:
        if d == number and code == '~discid':
            staged = staging.disc(value.strip())
            if complete(staged):
                staged.set(album=album.path, disc_number=number, bound=now())
                return staged
    return None


def do_disc(config, album, number, total, staging, music_root, preserve,
            reporter, out, s, allow_wrong_length, eject, drive):
    label = f'disc {number} of {total}' if total > 1 else 'the disc'
    disc = album.discs[number - 1]
    wanted = [t.disc_position for t in disc.tracks]

    staged = find_staged(album, number, staging, wanted)
    if not staged:
        try:
            engine, ripper_path = tools.ripper(config)
            flac = tools.require('flac', config)
            drive = drive or open_drive(config)
        except (tools.ToolError, DriveError) as e:
            print(f'dj: {e}', file=sys.stderr)
            return EXIT_SETUP
        expect = disc_checker(album, number, staging, allow_wrong_length)
        while True:
            if drive.status() != READY:
                print(s.bold(f'\n--- Insert {label} ---'), file=out,
                      flush=True)
            try:
                drive.wait_for_disc()
                paranoia = Paranoia(ripper_path, drive.ripper_device())
                report = rip_disc(
                    drive=drive, paranoia=paranoia, flac=flac,
                    staging=staging, engine_name=engine,
                    tracks=wanted,
                    retries=config['rip.retry_suspect'], reporter=reporter,
                    eject=False, expect=expect,
                    annotate={'album': album.path, 'disc_number': number,
                              'bound': now()})
                break
            except WrongDisc as e:
                print(s.red(f'\n{e}'), file=out)
                if total == 1:
                    return EXIT_FAILED
                drive.eject()
            except NoDisc as e:
                print(f'dj: {e}', file=sys.stderr)
                return EXIT_FAILED
            except ValueError as e:     # e.g. a track the disc doesn't have
                print(s.red(f'\n{e}'), file=out)
                return EXIT_FAILED
            except RipInterrupted as e:
                done = len(e.disc.done_tracks())
                print(f'\n\nPaused during track {e.track} of {label} '
                      f'({done} of {len(e.disc.toc)} tracks staged).\n'
                      f'Run `dj rip {album.path}` again to continue.',
                      file=out)
                return EXIT_INTERRUPTED
        if report.failed:
            print(s.red(f'\nNot publishing {label}: '
                        f'{plural(len(report.failed), "track")} failed. '
                        'Run the same command again to retry them.'),
                  file=out)
            return EXIT_FAILED
        staged = report.disc
        ejectable = True
    else:
        print(f'\n{label.capitalize()} is already ripped; publishing it '
              '(no disc needed).', file=out)
        ejectable = False

    print(f'Publishing {label} to {Path(music_root) / album.path}…',
          file=out, flush=True)
    meter = CopyMeter(out)
    try:
        result = publish_disc(album, number, staged, music_root, preserve,
                              progress=meter)
    except (PublishError, OSError) as e:
        if meter.tty and meter.started:
            print(file=out)
        print(s.red(f'\nPublishing failed: {e}'), file=out)
        print(f'The ripped tracks are safe in {staged.dir}. Once the problem '
              f'is fixed, run `dj rip {album.path}` again; the disc is not '
              'needed.', file=out)
        if ejectable and eject and drive:
            drive.eject()
        return EXIT_FAILED
    parts = [f'{len(result.copied)} copied']
    if meter.summary():
        parts[0] += f' ({meter.summary()})'
    if result.unchanged:
        parts.append(f'{len(result.unchanged)} already there')
    if result.retagged:
        parts.append(f'{len(result.retagged)} retagged')
    print(s.green('✓ ') + f'Published {label}: {", ".join(parts)}.',
          file=out)
    if ejectable and eject and drive:
        drive.eject()
    return EXIT_OK
