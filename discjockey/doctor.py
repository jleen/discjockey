"""`dj doctor`: check that this machine is ready to rip.

Read-only: it reports problems and how to fix them, but changes nothing.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass

from discjockey import tools
from discjockey.config import Config, legacy_djrc_path

OK, WARN, FAIL, INFO = 'ok', 'warn', 'FAIL', 'info'
SYMBOL = {OK: '✓', WARN: '!', FAIL: '✗', INFO: '·'}

MIN_STAGING_FREE = 2 * 1024 ** 3
DISC_BYTES = 450 * 1024 ** 2
CDROM_DRIVE_STATUS = 0x5326
CDS_NAMES = {0: 'no info', 1: 'no disc', 2: 'tray open',
             3: 'drive not ready', 4: 'disc OK'}


@dataclass
class Check:
    section: str
    status: str
    label: str
    detail: str = ''
    fix: str = ''


def _run(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout, errors='replace')
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, '', str(e)


def ripper_version(path):
    _, out, err = _run([path, '-V'])
    for line in (err + out).splitlines():
        if 'cdparanoia' in line.lower():
            return line.strip()
    return 'unknown version'


def flac_version(path):
    _, out, err = _run([path, '--version'])
    return (out or err).strip().splitlines()[0] if (out or err) else '?'


def check_config(config: Config):
    s = 'Config'
    if config.file_found:
        yield Check(s, OK, 'config file', str(config.path))
    else:
        djrc = legacy_djrc_path()
        fix = (f'Run `dj config migrate --write` to convert {djrc}'
               if djrc.exists() else
               f'Create {config.path} (see `dj config show` for settings)')
        yield Check(s, WARN, 'config file', f'{config.path} not found', fix)
    for w in config.warnings:
        yield Check(s, WARN, 'config', w)


def check_paths(config: Config):
    s = 'Paths'
    for key, need_write in [('paths.music', True), ('paths.catalog', True)]:
        value = config.get(key)
        if not value:
            yield Check(s, FAIL, key, 'not set',
                        f'Set {key} in {config.path}')
        elif not os.path.isdir(value):
            yield Check(s, FAIL, key, f'{value} is not a directory '
                        '(not mounted?)')
        elif need_write and not os.access(value, os.W_OK):
            yield Check(s, FAIL, key, f'{value} is not writable')
        else:
            yield Check(s, OK, key, value)

    staging = config['paths.staging']
    existing = staging
    while not os.path.exists(existing):
        parent = os.path.dirname(existing)
        if parent == existing:
            break
        existing = parent
    if not os.access(existing, os.W_OK):
        yield Check(s, FAIL, 'paths.staging', f'{staging} is not writable')
    else:
        free = shutil.disk_usage(existing).free
        detail = f'{staging} ({free / 1024 ** 3:.1f} GB free)'
        days = config['rip.keep_staging_days']
        if free < MIN_STAGING_FREE:
            yield Check(s, WARN, 'paths.staging', detail,
                        'Each disc needs ~0.5 GB of local space while ripping')
        elif days and free < 10 * 1024 ** 3:
            yield Check(s, WARN, 'paths.staging', detail,
                        f'Published discs are kept {days} days (~0.45 GB '
                        f'each), so room for ~{int(free // DISC_BYTES)} '
                        'discs. Consider a lower rip.keep_staging_days.')
        else:
            yield Check(s, OK, 'paths.staging', detail)


def check_rip_tools(config: Config):
    s = 'Ripping tools'
    try:
        engine, path = tools.ripper(config)
        yield Check(s, OK, 'ripper', f'{path} ({ripper_version(path)})')
    except tools.ToolError as e:
        yield Check(s, FAIL, 'ripper', str(e))

    path = tools.find('flac', config)
    if path:
        yield Check(s, OK, 'flac', f'{path} ({flac_version(path)})')
    else:
        yield Check(s, FAIL, 'flac', 'not found', tools.install_hint('flac'))

    if tools.MAC:
        for name in ['drutil', 'diskutil']:
            p = tools.find(name, config)
            yield (Check(s, OK, name, p) if p
                   else Check(s, FAIL, name, 'not found (part of macOS)'))
        sleeper = 'caffeinate'
    else:
        p = tools.find('eject', config)
        yield (Check(s, OK, 'eject', p) if p
               else Check(s, WARN, 'eject', 'not found; discs won\'t be '
                          'ejected automatically', tools.install_hint('eject')))
        sleeper = 'systemd-inhibit'
    p = tools.find('cd-info', config)
    yield (Check(s, OK, 'cd-info', f'{p} (reads CD-TEXT when MusicBrainz '
                 'has no match)') if p
           else Check(s, WARN, 'cd-info', 'not found; CD-TEXT won\'t be '
                      'used as a fallback for disc lookup',
                      tools.install_hint('cd-info')))
    p = tools.find(sleeper, config)
    yield (Check(s, OK, sleeper, f'{p} (prevents sleep during rips)') if p
           else Check(s, WARN, sleeper, 'not found; the machine may sleep '
                      'during long rips'))


def linux_drive_status(device):
    import fcntl
    fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
    try:
        return fcntl.ioctl(fd, CDROM_DRIVE_STATUS, 0)
    finally:
        os.close(fd)


def check_drive(config: Config):
    s = 'Drive'
    if tools.LINUX:
        device = config.get('drive.device') or '/dev/cdrom'
        if not os.path.exists(device):
            yield Check(s, FAIL, 'device', f'{device} does not exist',
                        'Set drive.device (e.g. /dev/sr0)')
            return
        if not os.access(device, os.R_OK):
            yield Check(s, FAIL, 'device', f'{device} is not readable',
                        'Add yourself to the cdrom group: '
                        'sudo usermod -aG cdrom $USER (then log in again)')
            return
        try:
            code = linux_drive_status(device)
            yield Check(s, OK, 'device',
                        f'{device} ({CDS_NAMES.get(code, code)})')
        except OSError as e:
            yield Check(s, WARN, 'device', f'{device}: {e}')
    elif tools.MAC:
        drutil = tools.find('drutil', config)
        if not drutil:
            return
        _, out, _ = _run([drutil, 'status'])
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        if len(lines) < 2:
            yield Check(s, FAIL, 'drive', 'no optical drive found')
            return
        model = ' '.join(lines[1].split())
        media = next((line for line in lines if line.startswith('Type:')), '')
        yield Check(s, OK, 'drive', f'{model} ({" ".join(media.split())})')


MUSIC_CD_KEY = 'com.apple.digihub.cd.music.appeared'


def check_macos(config: Config):
    if not tools.MAC:
        return
    s = 'macOS'
    _, out, _ = _run(['defaults', 'read', 'com.apple.digihub', MUSIC_CD_KEY])
    normalized = ''.join(out.split())
    if 'action=1;' in normalized:
        yield Check(s, OK, 'music CD action', 'Ignore')
    else:
        yield Check(
            s, WARN, 'music CD action',
            'inserting a music CD launches an app (e.g. Apple Music)',
            'System Settings → CDs & DVDs → "When you insert a music CD": '
            'Ignore. (The pane only appears while a drive is connected.)')
    yield Check(s, INFO, 'disc automount',
                'expected; dj unmounts the disc before ripping')


def check_transcode(config: Config):
    """Informational only: transcode takes tool paths as flags."""
    s = 'Transcode tools (informational)'
    for name in ['flac', 'metaflac', 'oggenc', 'oggdec', 'ogginfo', 'file']:
        p = tools.find(name, config)
        yield (Check(s, INFO, name, p) if p
               else Check(s, INFO, name, 'not found on PATH'))


def run_checks(config: Config):
    for group in [check_config, check_paths, check_rip_tools, check_drive,
                  check_macos, check_transcode]:
        yield from group(config)


def doctor(config: Config, out=sys.stdout) -> int:
    print(f'discjockey doctor ({platform.system()} {platform.machine()}, '
          f'Python {platform.python_version()})', file=out)
    section = None
    failures = warnings = 0
    for check in run_checks(config):
        if check.section != section:
            section = check.section
            print(f'\n{section}', file=out)
        line = f'  {SYMBOL[check.status]} {check.label}'
        if check.detail:
            line += f': {check.detail}'
        print(line, file=out)
        if check.fix:
            print(f'      → {check.fix}', file=out)
        failures += check.status == FAIL
        warnings += check.status == WARN
    print(f'\n{failures} problem(s), {warnings} warning(s).', file=out)
    return 1 if failures else 0
