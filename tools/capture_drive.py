#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["discid==1.2.0"]
# ///
"""Capture real CD drive behaviour, to build faithful test fixtures.

Run this on each machine you rip on (Mac and Linux). It is read-only with
respect to your music library: everything goes to a new directory under
./captures/ (or --out), plus a .tar.gz of it.

What it records:
  * OS, drive and tool versions (cdparanoia, cd-paranoia, flac, cd-discid)
  * cd-info (libcdio) output if available, including any CD-TEXT
  * Drive status with the tray EMPTY, then with a disc inserted
  * cdparanoia -Q (TOC) and libdiscid's view of the same disc
  * A full `cdparanoia -e` rip of one track (stderr progress protocol, exit
    code, timing; the WAV is deleted afterwards unless --keep-wav)
  * What happens on Ctrl-C (SIGINT) partway through a rip
  * cdparanoia's error output for a track that doesn't exist
  * Eject

Usage:
  tools/capture_drive.py                     # normal disc, track 1
  tools/capture_drive.py --track 3
  tools/capture_drive.py --label scratched --track 5 --skip-empty
  tools/capture_drive.py --device /dev/sr0   # Linux, if not /dev/cdrom
  tools/capture_drive.py --engine cd-paranoia  # force libcdio's ripper

By default the ripper is cdparanoia if installed, else libcdio's cd-paranoia
(e.g. Homebrew's libcdio-paranoia on macOS).
"""

import argparse
import datetime
import fcntl
import gzip
import hashlib
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import time
from pathlib import Path

MAC = platform.system() == 'Darwin'
LINUX = platform.system() == 'Linux'

# Linux <linux/cdrom.h>
CDROM_DRIVE_STATUS = 0x5326
CDS_NAMES = {0: 'CDS_NO_INFO', 1: 'CDS_NO_DISC', 2: 'CDS_TRAY_OPEN',
             3: 'CDS_DRIVE_NOT_READY', 4: 'CDS_DISC_OK'}


class Capture:
    def __init__(self, out_dir):
        self.dir = out_dir
        self.dir.mkdir(parents=True)
        self.summary = {}

    def run(self, name, cmd, timeout=60, **kwargs):
        """Run a command, save stdout/stderr/exit code under `name`."""
        print(f'  $ {" ".join(cmd)}')
        start = time.monotonic()
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=timeout,
                               **kwargs)
            result = {'cmd': cmd, 'returncode': p.returncode,
                      'seconds': round(time.monotonic() - start, 2)}
            self.save(f'{name}.stdout', p.stdout)
            self.save(f'{name}.stderr', p.stderr)
        except FileNotFoundError:
            result = {'cmd': cmd, 'error': 'not found'}
        except subprocess.TimeoutExpired as e:
            result = {'cmd': cmd, 'error': f'timeout after {timeout}s'}
            self.save(f'{name}.stdout', e.stdout or b'')
            self.save(f'{name}.stderr', e.stderr or b'')
        self.summary[name] = result
        return result

    def save(self, name, data):
        if isinstance(data, str):
            data = data.encode('utf-8')
        if len(data) > 256 * 1024:
            with gzip.open(self.dir / f'{name}.gz', 'wb') as f:
                f.write(data)
        elif data:
            (self.dir / name).write_bytes(data)

    def note(self, name, value):
        self.summary[name] = value

    def finish(self):
        (self.dir / 'summary.json').write_text(
            json.dumps(self.summary, indent=2, default=str) + '\n')
        archive = self.dir.with_suffix('.tar.gz')
        with tarfile.open(archive, 'w:gz') as tar:
            tar.add(self.dir, arcname=self.dir.name)
        return archive


def which(*names):
    for name in names:
        path = shutil.which(name)
        if path:
            return path
    return None


def linux_drive_status(device):
    try:
        fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as e:
        return {'error': str(e)}
    try:
        code = fcntl.ioctl(fd, CDROM_DRIVE_STATUS, 0)
        return {'code': code, 'name': CDS_NAMES.get(code, '?')}
    except OSError as e:
        return {'error': str(e)}
    finally:
        os.close(fd)


def drive_state(cap, label, args):
    if LINUX:
        cap.note(f'{label}_ioctl_status', linux_drive_status(args.device))
        cap.run(f'{label}_cd-discid', ['cd-discid', args.device])
    if MAC:
        cap.run(f'{label}_drutil_status', ['drutil', 'status'])
    cap.run(f'{label}_paranoia_Q', paranoia(args) + ['-Q'])


def paranoia(args):
    cmd = [args.cdparanoia]
    if args.device and (LINUX or args.device_given):
        cmd += ['-d', args.device]
    return cmd


def mac_disc_device():
    out = subprocess.run(['drutil', 'status'], capture_output=True,
                         text=True).stdout
    for line in out.splitlines():
        if '/dev/disk' in line:
            return line[line.index('/dev/disk'):].split()[0]
    return None


def wait_for_enter(prompt):
    input(f'\n>>> {prompt} Then press Enter. ')


def capture_discid(cap, args):
    try:
        import discid
        dev = args.device if (LINUX or args.device_given) else None
        disc = discid.read(dev) if dev else discid.read()
        cap.note('discid', {
            'id': disc.id, 'freedb_id': disc.freedb_id,
            'toc_string': disc.toc_string, 'first_track': disc.first_track_num,
            'last_track': disc.last_track_num, 'sectors': disc.sectors,
            'tracks': [{'number': t.number, 'offset': t.offset,
                        'sectors': t.sectors} for t in disc.tracks],
            'submission_url': disc.submission_url})
    except Exception as e:
        cap.note('discid', {'error': repr(e)})


def capture_rip(cap, args):
    wav = cap.dir / f'track{args.track:02d}.wav'
    result = cap.run('rip_e', paranoia(args) + ['-e', '-w', str(args.track),
                                                str(wav)], timeout=3600)
    if wav.exists():
        data = wav.read_bytes()
        cap.note('rip_wav', {'size': len(data),
                             'sha256': hashlib.sha256(data).hexdigest(),
                             'header_hex': data[:44].hex()})
        if not args.keep_wav:
            wav.unlink()
    stderr_text = None
    if (cap.dir / 'rip_e.stderr').exists():
        stderr_text = (cap.dir / 'rip_e.stderr').read_text(errors='replace')
    elif (cap.dir / 'rip_e.stderr.gz').exists():
        with gzip.open(cap.dir / 'rip_e.stderr.gz', 'rt',
                       errors='replace') as f:
            stderr_text = f.read()
    if stderr_text is not None:
        counts = {}
        for line in stderr_text.splitlines():
            if line.startswith('##:'):
                parts = line.split()
                key = ' '.join(parts[1:3]) if len(parts) > 2 else line
                counts[key] = counts.get(key, 0) + 1
        cap.note('rip_e_event_counts', counts)
    return result


def capture_sigint(cap, args):
    wav = cap.dir / 'sigint.wav'
    cmd = paranoia(args) + ['-e', '-w', str(args.track), str(wav)]
    print(f'  $ {" ".join(cmd)}   (SIGINT after {args.sigint_after}s)')
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    time.sleep(args.sigint_after)
    p.send_signal(signal.SIGINT)
    try:
        out, err = p.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        p.kill()
        out, err = p.communicate()
    cap.save('sigint.stderr', err)
    cap.note('sigint', {'cmd': cmd, 'returncode': p.returncode,
                        'partial_wav_size': wav.stat().st_size
                        if wav.exists() else None})
    if wav.exists():
        wav.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument('--label', default='normal',
                        help='name for this capture (e.g. "scratched")')
    parser.add_argument('--track', type=int, default=1,
                        help='track to rip (default 1; pick a short one)')
    parser.add_argument('--device', help='CD device (Linux default /dev/cdrom)')
    parser.add_argument('--skip-empty', action='store_true',
                        help="don't capture the empty-tray state")
    parser.add_argument('--keep-wav', action='store_true')
    parser.add_argument('--sigint-after', type=float, default=4.0)
    parser.add_argument('--out', default='captures')
    parser.add_argument('--engine', default='auto',
                        choices=['auto', 'cdparanoia', 'cd-paranoia'],
                        help='ripper binary (default: cdparanoia if present, '
                             'else cd-paranoia)')
    args = parser.parse_args()
    args.device_given = args.device is not None
    if not args.device and LINUX:
        args.device = '/dev/cdrom'

    if args.engine == 'auto':
        args.cdparanoia = which('cdparanoia', 'cd-paranoia')
    else:
        args.cdparanoia = which(args.engine)
    if not args.cdparanoia:
        sys.exit('Neither cdparanoia nor cd-paranoia found on PATH'
                 if args.engine == 'auto' else f'{args.engine} not found')
    engine = Path(args.cdparanoia).name

    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    host = socket.gethostname().split('.')[0]
    cap = Capture(Path(args.out) / f'{host}-{engine}-{args.label}-{stamp}')
    print(f'Capturing to {cap.dir}')

    print('\n[1/7] System and tools')
    cap.note('platform', {'system': platform.system(),
                          'release': platform.release(),
                          'machine': platform.machine(),
                          'python': sys.version, 'label': args.label,
                          'engine': engine, 'engine_path': args.cdparanoia,
                          'track': args.track})
    cap.note('tool_paths', {t: which(t) for t in [
        'cdparanoia', 'cd-paranoia', 'cd-info', 'flac', 'metaflac',
        'cd-discid',
        'eject', 'drutil', 'diskutil', 'caffeinate', 'systemd-inhibit']})
    for tool in ['cdparanoia', 'cd-paranoia']:
        if which(tool):
            cap.run(f'{tool}_version', [tool, '-V'])
    cap.run('flac_version', ['flac', '--version'])
    if MAC:
        cap.run('drutil_info', ['drutil', 'info'])
        cap.run('sw_vers', ['sw_vers'])
    if LINUX:
        cap.run('ls_dev', ['sh', '-c', 'ls -l /dev/cdrom /dev/sr* 2>&1'])
        cap.run('udevadm', ['udevadm', 'info', '--query=property',
                            '--name', args.device])

    if not args.skip_empty:
        print('\n[2/7] Empty tray')
        wait_for_enter('Make sure the drive is EMPTY (tray closed if possible).')
        drive_state(cap, 'empty', args)
    else:
        print('\n[2/7] Empty tray (skipped)')

    print('\n[3/7] Disc inserted')
    wait_for_enter('Insert an audio CD and wait for it to spin up.')
    if MAC:
        cap.run('mount_before', ['mount'])
        dev = mac_disc_device()
        cap.note('mac_disc_device', dev)
        if dev:
            cap.run('diskutil_unmount', ['diskutil', 'unmountDisk', dev])
    drive_state(cap, 'disc', args)
    capture_discid(cap, args)
    if which('cd-info'):
        cmd = ['cd-info', '--no-device-info']
        if args.device and (LINUX or args.device_given):
            cmd += ['-C', args.device]
        cap.run('cd-info', cmd)

    print(f'\n[4/7] Full rip of track {args.track} with -e '
          '(this takes a few minutes)')
    capture_rip(cap, args)

    print('\n[5/7] Ctrl-C partway through a rip')
    capture_sigint(cap, args)

    print('\n[6/7] Nonexistent track')
    cap.run('bad_track', paranoia(args) + ['-e', '-w', '99',
                                           str(cap.dir / 'bad.wav')])

    print('\n[7/7] Eject')
    if MAC:
        cap.run('eject', ['drutil', 'eject'])
    else:
        cap.run('eject', ['eject', args.device])

    archive = cap.finish()
    print(f'\nDone. Captured to {cap.dir}\nArchive: {archive}')
    print('Please send me the archive (or commit it under '
          'tests/fixtures/captures/ on the overhaul branch).')


if __name__ == '__main__':
    main()
