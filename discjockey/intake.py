"""`dj ident` and `dj intake`.

dj ident                  peek: identify the disc in the drive, print a
                          catalog draft, write nothing
dj ident ALBUM [DISCS]    identify each disc, then write the draft catalog
                          (atomically, all discs at once)
dj intake ALBUM [DISCS]   single pass: for each disc, identify it and rip it
                          into staging; then write the draft, open it in
                          your editor, and publish. Each disc goes in once.
                          If the catalog already exists, this is `dj rip`.

Interrupted intake resumes: discs already ripped (and identified) aren't
asked for again.
"""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import sys
from pathlib import Path

from discjockey import catalog, tools
from discjockey.config import ConfigError
from discjockey.fsutil import atomic_write_text
from discjockey.lookup import Lookup, identify
from discjockey.lookup import cdtext as cdtext_mod
from discjockey.lookup import musicbrainz as mb_mod
from discjockey.lookup.draft import draft
from discjockey.ripper.album import (EXIT_FAILED, EXIT_INTERRUPTED, EXIT_OK,
                                     EXIT_SETUP, WrongDisc, _sigterm,
                                     rip_album)
from discjockey.ripper.drive import READY, DriveError, open_drive
from discjockey.ripper.engine import RipInterrupted, rip_disc
from discjockey.ripper.inhibit import prevent_sleep
from discjockey.ripper.paranoia import NoDisc, Paranoia
from discjockey.ripper.staging import Staging, now
from discjockey.ripper.ui import Style, TerminalReporter, plural

SOURCE_LABEL = {'musicbrainz': 'MusicBrainz',
                'musicbrainz-toc': 'MusicBrainz (table-of-contents match)',
                'cdstub': 'a MusicBrainz CD stub', 'cdtext': 'CD-TEXT',
                'none': 'nothing (placeholders)'}


class Setup(Exception):
    pass


def make_identifier(config, device, offline=False):
    mb = mb_mod.make_lookup(config['lookup.musicbrainz_url'])
    cdt = cdtext_mod.make_lookup(tools.find('cd-info', config), device)

    def ident(toc):
        return identify(toc, musicbrainz=mb, cdtext=cdt, offline=offline)
    return ident


def report_lookup(lookup, number, total, out, s, peek=False):
    label = f'Disc {number}: ' if total > 1 else ''
    what = ' - '.join(x for x in (lookup.artist, lookup.title) if x) or \
        '(untitled)'
    print(f'{label}{s.bold(what)}  ' + s.dim(
        f'{plural(len(lookup.tracks), "track")}, from '
        f'{SOURCE_LABEL[lookup.source]}'), file=out)
    if peek and lookup.media and lookup.media > 1 and lookup.medium:
        lookup.notes.append(f'This is disc {lookup.medium} of '
                            f'{lookup.media} in the MusicBrainz release')
    elif lookup.media and lookup.media > 1 and lookup.medium:
        if lookup.medium != number:
            lookup.notes.append(f'MusicBrainz says this is disc '
                                f'{lookup.medium} of {lookup.media}')
        if number == 1 and lookup.media > total:
            lookup.notes.append(
                f'MusicBrainz lists {lookup.media} discs in this release; '
                f'you asked for {total}')
    for note in lookup.notes:
        print(s.yellow(f'  ! {note}'), file=out)


def _open(config):
    try:
        engine, ripper_path = tools.ripper(config)
        drive = open_drive(config)
    except (tools.ToolError, DriveError) as e:
        raise Setup(str(e)) from e
    return engine, ripper_path, drive


def _insert(drive, label, out, s):
    if drive.status() != READY:
        print(s.bold(f'--- Insert {label} ---'), file=out, flush=True)
    drive.wait_for_disc()


def peek(config, offline=False, meta=True, out=sys.stdout) -> int:
    err = sys.stderr
    s = Style(err)
    try:
        _, ripper_path, drive = _open(config)
        _insert(drive, 'a disc', err, s)
        drive.prepare()
        try:
            toc = Paranoia(ripper_path, drive.ripper_device()).query()
        finally:
            drive.release()
    except Setup as e:
        print(f'dj: {e}', file=err)
        return EXIT_SETUP
    except NoDisc as e:
        print(f'dj: {e}', file=err)
        return EXIT_FAILED
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    lookup = make_identifier(config, drive.ripper_device(), offline)(toc)
    report_lookup(lookup, 1, 1, err, s, peek=True)
    print(file=err)
    out.write(draft([(toc, lookup)], meta=meta))
    return EXIT_OK


def _catalog_path(config, album_path):
    root = config.require('paths.catalog')
    catalog.dissect_album_path(album_path)     # validates the shape
    return Path(root) / album_path


def ident(config, album_path, discs=1, force=False, offline=False,
          meta=True, out=sys.stdout) -> int:
    err = sys.stderr
    s = Style(out)
    try:
        dest = _catalog_path(config, album_path)
        if dest.exists() and not force:
            print(f'dj: {dest} already exists (use --force to replace it)',
                  file=err)
            return EXIT_FAILED
        _, ripper_path, drive = _open(config)
    except (ConfigError, catalog.CatalogError, Setup) as e:
        print(f'dj: {e}', file=err)
        return EXIT_SETUP

    identifier = make_identifier(config, drive.ripper_device(), offline)
    results = []
    try:
        for number in range(1, discs + 1):
            label = f'disc {number} of {discs}' if discs > 1 else 'the disc'
            if number > 1:
                drive.eject()
                print(file=out)
            while True:
                _insert(drive, label, out, s)
                drive.prepare()
                toc = Paranoia(ripper_path, drive.ripper_device()).query()
                again = [i for i, (t, _) in enumerate(results, 1)
                         if t.discid == toc.discid]
                if not again:
                    break
                print(s.red(f"That's disc {again[0]} again; please insert "
                            f'{label}.'), file=out)
                drive.eject()
            lookup = identifier(toc)
            report_lookup(lookup, number, discs, out, s)
            results.append((toc, lookup))
    except NoDisc as e:
        print(f'dj: {e}', file=err)
        return EXIT_FAILED
    except KeyboardInterrupt:
        print('\nInterrupted; nothing was written.', file=out)
        return EXIT_INTERRUPTED
    if discs > 1:
        drive.eject()
    else:
        drive.release()

    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(dest, draft(results, meta=meta))
    print(f'\nWrote {dest}\nEdit it, then run `dj rip {album_path}`.',
          file=out)
    return EXIT_OK


# intake


def editor_command(config):
    cmd = (config.get('editor.command') or os.environ.get('VISUAL')
           or os.environ.get('EDITOR') or 'vi')
    return shlex.split(cmd)


def check_draft(path, album_path, tocs):
    """Returns a list of problems with the edited catalog (empty: good)."""
    try:
        album = catalog.parse(path.read_text(encoding='utf-8'), album_path,
                              source=str(path))
    except (catalog.CatalogError, OSError, UnicodeDecodeError) as e:
        return [str(e)]
    problems = []
    if len(album.discs) != len(tocs):
        problems.append(f'The catalog has {plural(len(album.discs), "disc")}'
                        f' but {plural(len(tocs), "disc")} were ripped')
    for disc, toc in zip(album.discs, tocs):
        if disc.track_count != len(toc):
            problems.append(
                f'Disc {disc.number}: the catalog lists '
                f'{plural(disc.track_count, "track")}, the disc has '
                f'{len(toc)} (use "---" for a track you don\'t want)')
    return problems


def edit_until_valid(config, path, album_path, tocs, out, s,
                     ask=input) -> bool:
    while True:
        cmd = editor_command(config)
        try:
            subprocess.run(cmd + [str(path)])
        except OSError as e:
            print(f'dj: could not run editor {cmd[0]}: {e}', file=sys.stderr)
            return False
        problems = check_draft(path, album_path, tocs)
        if not problems:
            return True
        for p in problems:
            print(s.red(f'  {p}'), file=out)
        try:
            answer = ask('[e]dit again or [q]uit? ').strip().lower()
        except EOFError:
            answer = 'q'
        if not answer.startswith('e'):
            return False


def intake(config, album_path, discs=1, offline=False, meta=True,
           out=sys.stdout, ask=input) -> int:
    err = sys.stderr
    s = Style(out)
    try:
        dest = _catalog_path(config, album_path)
    except (ConfigError, catalog.CatalogError) as e:
        print(f'dj: {e}', file=err)
        return EXIT_SETUP
    if dest.exists():
        print(f'{dest} exists; ripping from it.\n', file=out)
        return rip_album(config, album_path, out=out)
    try:
        music_root = Path(config.require('paths.music'))
        engine, ripper_path, drive = _open(config)
        flac = tools.require('flac', config)
    except (ConfigError, Setup, tools.ToolError) as e:
        print(f'dj: {e}', file=err)
        return EXIT_SETUP
    if not music_root.is_dir():
        # Ripping would work, but say so now rather than after an hour.
        print(s.yellow(f'Note: the music library {music_root} is not '
                       'available; discs will be ripped and you can publish '
                       'later with `dj rip`.'), file=out)

    staging = Staging(config['paths.staging'])
    identifier = make_identifier(config, drive.ripper_device(), offline)
    reporter = TerminalReporter(out)
    results = []
    previous = signal.signal(signal.SIGTERM, _sigterm)
    try:
        with prevent_sleep(config):
            for number in range(1, discs + 1):
                code = _intake_disc(
                    config, album_path, number, discs, staging, drive,
                    ripper_path, engine, flac, identifier, reporter, results,
                    out, s)
                if code != EXIT_OK:
                    return code
    except KeyboardInterrupt:
        print(f'\nInterrupted. Run `dj intake {album_path}'
              f'{" " + str(discs) if discs > 1 else ""}` again to continue.',
              file=out)
        return EXIT_INTERRUPTED
    finally:
        signal.signal(signal.SIGTERM, previous)

    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(dest, draft(results, meta=meta))
    print(f'\nWrote the draft catalog {dest}; opening it for editing.',
          file=out, flush=True)
    if not edit_until_valid(config, dest, album_path,
                            [t for t, _ in results], out, s, ask):
        print(f'\nStopped. The draft is at {dest} and every disc is '
              f'staged; once the catalog is right, `dj rip {album_path}` '
              'publishes it (no discs needed).', file=out)
        return EXIT_FAILED
    print(file=out)
    return rip_album(config, album_path, out=out, drive=drive)


def _intake_disc(config, album_path, number, total, staging, drive,
                 ripper_path, engine, flac, identifier, reporter, results,
                 out, s):
    label = f'disc {number} of {total}' if total > 1 else 'the disc'
    staged = staging.find_bound(album_path, number)
    if staged and staged.state.get('lookup') and \
            not staged.pending([t.number for t in staged.toc.tracks]):
        lookup = Lookup.from_json(staged.state['lookup'])
        print(f'\n{label.capitalize()} was already ripped.', file=out)
        report_lookup(lookup, number, total, out, s)
        results.append((staged.toc, lookup))
        return EXIT_OK

    def expect(toc):
        for i, (t, _) in enumerate(results, 1):
            if t.discid == toc.discid:
                raise WrongDisc(f"That's disc {i} again; please insert "
                                f'{label}.')
        bound = staging.disc(toc.discid)
        if bound and bound.state.get('album') == album_path and \
                bound.state.get('disc_number') not in (None, number):
            raise WrongDisc(f"That's disc {bound.state['disc_number']} of "
                            f'this album; please insert {label}.')
        lookup = identifier(toc)
        report_lookup(lookup, number, total, out, s)
        annotate['lookup'] = lookup.to_json()
        found.append((toc, lookup))
        return None

    print(file=out)
    while True:
        found = []
        annotate = {'album': album_path, 'disc_number': number,
                    'bound': now()}
        try:
            _insert(drive, label, out, s)
            report = rip_disc(
                drive=drive, paranoia=Paranoia(ripper_path,
                                               drive.ripper_device()),
                flac=flac, staging=staging, engine_name=engine,
                retries=config['rip.retry_suspect'], reporter=reporter,
                eject=True, expect=expect, annotate=annotate)
            break
        except WrongDisc as e:
            print(s.red(str(e)), file=out)
            drive.eject()
        except NoDisc as e:
            print(f'dj: {e}', file=sys.stderr)
            return EXIT_FAILED
        except RipInterrupted as e:
            print(f'\n\nPaused during track {e.track} of {label}. Run '
                  f'`dj intake {album_path}'
                  f'{" " + str(total) if total > 1 else ""}` again to '
                  'continue.', file=out)
            return EXIT_INTERRUPTED
    if report.failed:
        print(s.red(f'\n{plural(len(report.failed), "track")} of {label} '
                    'failed. Run the same command again to retry.'),
              file=out)
        return EXIT_FAILED
    results.extend(found)
    return EXIT_OK
