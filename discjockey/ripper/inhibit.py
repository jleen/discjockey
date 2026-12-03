"""Keep the machine awake while ripping.

macOS: `caffeinate -i -w <our pid>`. Linux: `systemd-inhibit` holding a
lock for as long as `tail --pid=<our pid>` runs. Both end by themselves if
we die, so a crash can't leave the machine unable to sleep.
"""

from __future__ import annotations

import contextlib
import os
import subprocess

from discjockey import tools


@contextlib.contextmanager
def prevent_sleep(config=None, why='Ripping a CD'):
    pid = str(os.getpid())
    cmd = None
    if tools.MAC:
        caffeinate = tools.find('caffeinate', config)
        if caffeinate:
            cmd = [caffeinate, '-i', '-w', pid]
    elif tools.LINUX:
        inhibit = tools.find('systemd-inhibit', config)
        tail = tools.find('tail', config)
        if inhibit and tail:
            cmd = [inhibit, '--what=sleep:idle', '--who=discjockey',
                   f'--why={why}', '--mode=block', tail, f'--pid={pid}',
                   '-f', '/dev/null']
    proc = None
    if cmd:
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL,
                                    start_new_session=True)
        except OSError:
            proc = None
    try:
        yield proc is not None
    finally:
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
