"""Drive control: is there a disc, get it ready to rip, eject it.

Linux asks the kernel directly (CDROM_DRIVE_STATUS ioctl). macOS uses
drutil and diskutil; the ripper is pointed at the raw device /dev/rdiskN
(otherwise libcdio probes every disk on the system), and the disc is
unmounted first because macOS auto-mounts audio CDs.

Setting DJ_DRIVE=fake selects a no-op drive for tests.
"""

from __future__ import annotations

import os
import subprocess
import time

from discjockey import tools

NO_DISC, TRAY_OPEN, NOT_READY, READY, UNKNOWN = (
    'no disc', 'tray open', 'not ready', 'ready', 'unknown')


class DriveError(Exception):
    pass


class Drive:
    """Base class; also the interface the rip engine uses."""

    def status(self) -> str:
        raise NotImplementedError

    def ripper_device(self) -> str | None:
        """Device to pass to the ripper with -d (None: let it choose)."""
        return None

    def prepare(self):
        """Make the inserted disc readable by the ripper."""

    def eject(self):
        pass

    def release(self):
        """Done with the disc but leaving it in: undo prepare()."""

    def wait_for_disc(self, poll=1.0, on_wait=None, timeout=None):
        """Block until a disc is ready. `on_wait(status)` is called once
        whenever the status changes while waiting."""
        last = None
        start = time.monotonic()
        while True:
            status = self.status()
            if status == READY:
                return
            if status != last and on_wait:
                on_wait(status)
            last = status
            if timeout is not None and time.monotonic() - start > timeout:
                raise DriveError(f'No disc after {timeout:.0f}s ({status})')
            time.sleep(poll)


class LinuxDrive(Drive):
    CDROM_DRIVE_STATUS = 0x5326
    STATUS = {0: UNKNOWN, 1: NO_DISC, 2: TRAY_OPEN, 3: NOT_READY, 4: READY}

    def __init__(self, device='/dev/cdrom', config=None):
        self.device = device
        self.config = config

    def status(self):
        import fcntl
        try:
            fd = os.open(self.device, os.O_RDONLY | os.O_NONBLOCK)
        except FileNotFoundError:
            raise DriveError(f'{self.device} does not exist') from None
        except PermissionError:
            raise DriveError(f'{self.device} is not readable (are you in '
                             'the cdrom group?)') from None
        try:
            return self.STATUS.get(
                fcntl.ioctl(fd, self.CDROM_DRIVE_STATUS, 0), UNKNOWN)
        except OSError:
            return UNKNOWN
        finally:
            os.close(fd)

    def ripper_device(self):
        return self.device

    def eject(self):
        eject = tools.find('eject', self.config)
        if eject:
            subprocess.run([eject, self.device], capture_output=True)


def parse_drutil_status(text):
    """(status, /dev/diskN or None) from `drutil status` output."""
    media_type, device = None, None
    for line in text.splitlines():
        if 'Type:' in line:
            media_type = line.split('Type:', 1)[1].split('Name:')[0].strip()
        if 'Name:' in line and '/dev/' in line:
            device = line[line.index('/dev/'):].split()[0]
    if media_type is None:
        return UNKNOWN, None
    if media_type.startswith('No Media'):
        return NO_DISC, None
    if device:
        return READY, device
    return NOT_READY, None


class MacDrive(Drive):
    def __init__(self, config=None):
        self.config = config
        self.disk = None

    def _drutil(self, *args):
        drutil = tools.require('drutil', self.config)
        return subprocess.run([drutil, *args], capture_output=True,
                              text=True, errors='replace')

    def status(self):
        status, disk = parse_drutil_status(self._drutil('status').stdout)
        self.disk = disk
        return status

    def ripper_device(self):
        if self.disk is None:
            self.status()
        if self.disk is None:
            return None
        return self.disk.replace('/dev/disk', '/dev/rdisk')

    def prepare(self):
        if self.disk is None:
            self.status()
        if self.disk:
            diskutil = tools.require('diskutil', self.config)
            # Fails harmlessly if it isn't mounted.
            subprocess.run([diskutil, 'unmountDisk', self.disk],
                           capture_output=True)

    def release(self):
        # prepare() unmounted the disc; while it's unmounted, macOS ignores
        # the drive's eject button. Mounting it again hands it back.
        if self.disk:
            diskutil = tools.require('diskutil', self.config)
            subprocess.run([diskutil, 'mountDisk', self.disk],
                           capture_output=True)

    def eject(self):
        self._drutil('eject')
        self.disk = None


class FakeDrive(Drive):
    """For tests: always ready. If DJ_FAKE_DISC_QUEUE names a file holding
    a JSON list of disc description files, each eject "inserts" the next
    one by copying it over $FAKE_PARANOIA_DISC (see tests/fake_paranoia.py).
    """

    def __init__(self, device=None):
        self.device = device
        self.ejected = 0

    def status(self):
        return READY

    def ripper_device(self):
        return self.device

    def release(self):
        self.released = getattr(self, 'released', 0) + 1
        log = os.environ.get('DJ_FAKE_DRIVE_LOG')
        if log:
            with open(log, 'a') as f:
                f.write('release\n')

    def eject(self):
        self.ejected += 1
        log = os.environ.get('DJ_FAKE_DRIVE_LOG')
        if log:
            with open(log, 'a') as f:
                f.write('eject\n')
        queue = os.environ.get('DJ_FAKE_DISC_QUEUE')
        target = os.environ.get('FAKE_PARANOIA_DISC')
        if queue and target and os.path.exists(queue):
            import json
            import shutil
            with open(queue) as f:
                pending = json.load(f)
            if pending:
                shutil.copyfile(pending.pop(0), target)
                with open(queue, 'w') as f:
                    json.dump(pending, f)


def open_drive(config) -> Drive:
    if os.environ.get('DJ_DRIVE') == 'fake':
        return FakeDrive(config.get('drive.device'))
    if tools.MAC:
        return MacDrive(config)
    if tools.LINUX:
        return LinuxDrive(config.get('drive.device') or '/dev/cdrom', config)
    raise DriveError('Only Linux and macOS are supported (see winrip for '
                     'Windows)')
