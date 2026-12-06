"""`dj stage` / `dj status` end to end, with the fake ripper and drive."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import console_script

FAKE = Path(__file__).parent / 'fake_paranoia.py'
TRACKS = [[1, 0, 40], [2, 40, 25], [3, 65, 30]]


@pytest.fixture
def env(tmp_path):
    if not shutil.which('flac'):
        pytest.skip('flac not installed')
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    ripper = bindir / 'cdparanoia'
    ripper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    ripper.chmod(0o755)
    (tmp_path / 'state').mkdir()
    e = dict(os.environ)
    e.update({
        'PATH': f'{bindir}{os.pathsep}{os.environ["PATH"]}',
        'DJ_CONFIG': str(tmp_path / 'none.toml'),
        'DJ_PATHS_STAGING': str(tmp_path / 'staging'),
        'DJ_RIP_ENGINE': 'cdparanoia',
        'DJ_DRIVE': 'fake',
        'FAKE_PARANOIA_DISC': str(tmp_path / 'disc.json'),
        'FAKE_PARANOIA_STATE': str(tmp_path / 'state'),
        'FAKE_PARANOIA_LOG': str(tmp_path / 'fake.log'),
    })
    set_disc(tmp_path)
    return e


def set_disc(tmp_path, faults=None):
    (tmp_path / 'disc.json').write_text(json.dumps(
        {'engine': 'cdparanoia', 'tracks': TRACKS, 'faults': faults or {}}))


def dj(env, *args):
    return subprocess.run([console_script('dj'), *args], env=env,
                          capture_output=True, text=True, timeout=120)


def ripped_tracks(tmp_path):
    log = tmp_path / 'fake.log'
    if not log.exists():
        return []
    out = []
    for line in log.read_text().splitlines():
        argv = json.loads(line)
        if '-w' in argv:
            out.append(int(argv[argv.index('-w') + 1]))
    return out


def staged_files(tmp_path):
    staging = tmp_path / 'staging'
    return sorted(str(p.relative_to(staging)).split('/', 1)[1]
                  for p in staging.rglob('*') if p.is_file())


def test_stage_and_status(env, tmp_path):
    r = dj(env, 'stage')
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'Track  1: ripping…' in r.stdout
    assert 'All tracks staged.' in r.stdout
    assert staged_files(tmp_path) == ['01.flac', '02.flac', '03.flac',
                                      'disc.json']
    r = dj(env, 'status')
    assert '3/3 tracks' in r.stdout

    r = dj(env, 'stage')
    assert r.returncode == 0
    assert '3 of 3 tracks already staged' in r.stdout
    assert ripped_tracks(tmp_path) == [1, 2, 3]


def test_suspect_exit_code_and_summary(env, tmp_path):
    set_disc(tmp_path, {'3': [{'skips': 2}] * 3})
    r = dj(env, 'stage')
    assert r.returncode == 3
    assert 'SUSPECT' in r.stdout
    assert '2 skipped sectors even in the best of 3 attempts' in r.stdout
    assert 'suspect track' in dj(env, 'status').stdout
    assert dj(env, 'stage').returncode == 3   # still flagged on re-run


def test_failure_exit_code(env, tmp_path):
    set_disc(tmp_path, {'2': [{'exit': 1}] * 3})
    r = dj(env, 'stage')
    assert r.returncode == 1
    assert 'FAILED' in r.stdout and 'not be ripped' in r.stdout
    assert dj(env, 'stage').returncode == 0   # 4th attempt succeeds


def test_tracks_option(env, tmp_path):
    assert dj(env, 'stage', '--tracks', '1,3').returncode == 0
    assert ripped_tracks(tmp_path) == [1, 3]


def wait_for(predicate, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError('timed out')


@pytest.mark.parametrize('how', ['ctrl-c', 'sigterm'])
def test_interrupt_then_resume(env, tmp_path, how):
    set_disc(tmp_path, {'2': [{'sleep': 0.1}]})
    proc = subprocess.Popen([console_script('dj'), 'stage'], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, start_new_session=True)
    wait_for(lambda: 2 in ripped_tracks(tmp_path))
    time.sleep(0.5)
    if how == 'ctrl-c':
        os.killpg(proc.pid, signal.SIGINT)    # what a terminal does
    else:
        proc.send_signal(signal.SIGTERM)      # e.g. shutdown
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 130, out + err
    assert 'Paused during track 2. 1 of 3 tracks are staged' in out
    assert staged_files(tmp_path) == ['01.flac', 'disc.json']

    r = dj(env, 'stage')
    assert r.returncode == 0, r.stdout + r.stderr
    assert ripped_tracks(tmp_path) == [1, 2, 2, 3]
    assert staged_files(tmp_path) == ['01.flac', '02.flac', '03.flac',
                                      'disc.json']
