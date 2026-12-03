"""The rip engine, driven by the fake ripper."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import fake_paranoia
from discjockey.ripper.drive import FakeDrive
from discjockey.ripper.engine import RipInterrupted, rip_disc
from discjockey.ripper.paranoia import NoDisc, Paranoia
from discjockey.ripper.staging import Staging

FAKE = Path(__file__).parent / 'fake_paranoia.py'
TRACKS = [[1, 0, 40], [2, 40, 25], [3, 65, 30]]


@pytest.fixture(autouse=True)
def need_flac():
    if not shutil.which('flac'):
        pytest.skip('flac not installed')


class Rig:
    def __init__(self, tmp_path, monkeypatch, engine='cdparanoia'):
        self.tmp = tmp_path
        self.engine = engine
        self.bin = tmp_path / 'bin'
        self.bin.mkdir(parents=True)
        self.ripper = self.bin / engine
        self.ripper.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
        self.ripper.chmod(0o755)
        self.state = tmp_path / 'fake-state'
        self.state.mkdir()
        self.log = tmp_path / 'fake.log'
        self.disc_file = tmp_path / 'disc.json'
        self.staging = Staging(tmp_path / 'staging')
        self.drive = FakeDrive('/dev/fake')
        monkeypatch.setenv('FAKE_PARANOIA_DISC', str(self.disc_file))
        monkeypatch.setenv('FAKE_PARANOIA_STATE', str(self.state))
        monkeypatch.setenv('FAKE_PARANOIA_LOG', str(self.log))
        self.set_disc()

    def set_disc(self, faults=None, tracks=TRACKS, empty=False):
        self.disc_file.write_text(json.dumps(
            {'engine': self.engine, 'tracks': tracks,
             'faults': faults or {}, 'empty': empty}))

    def rip(self, **kwargs):
        kwargs.setdefault('retries', 2)
        return rip_disc(drive=self.drive,
                        paranoia=Paranoia(str(self.ripper), '/dev/fake'),
                        flac=shutil.which('flac'), staging=self.staging,
                        engine_name=self.engine, **kwargs)

    def rip_invocations(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()
                if '-w' in json.loads(line)]


def decoded_pcm(flac_path):
    return subprocess.run(
        ['flac', '-d', '-s', '-c', '--force-raw-format', '--endian=little',
         '--sign=signed', str(flac_path)], capture_output=True,
        check=True).stdout


def clean_pcm(track):
    _, _, length = TRACKS[track - 1]
    return fake_paranoia.pcm(track, length)


def staged_snapshot(staging):
    """Everything that matters about staging, minus timestamps."""
    out = {}
    for disc in staging.discs():
        files = sorted(p.name for p in disc.dir.iterdir())
        tracks = {k: {kk: vv for kk, vv in v.items() if kk != 'finished'}
                  for k, v in disc.state['tracks'].items()}
        audio = {t: decoded_pcm(disc.flac_path(t))
                 for t in disc.done_tracks()}
        out[disc.discid] = (files, tracks, audio)
    return out


@pytest.mark.parametrize('engine', ['cdparanoia', 'cd-paranoia'])
def test_clean_rip(tmp_path, monkeypatch, engine):
    rig = Rig(tmp_path, monkeypatch, engine)
    report = rig.rip()
    assert [o.status for o in report.outcomes] == ['ok', 'ok', 'ok']
    disc = report.disc
    assert sorted(p.name for p in disc.dir.iterdir()) == [
        '01.flac', '02.flac', '03.flac', 'disc.json']
    for t in (1, 2, 3):
        assert decoded_pcm(disc.flac_path(t)) == clean_pcm(t)
        st = disc.track_state(t)
        assert st['status'] == 'ok' and st['skips'] == 0
        assert st['events']['wrote'] == TRACKS[t - 1][2]
    assert rig.drive.ejected == 1
    assert ['-d', '/dev/fake'] == rig.rip_invocations()[0][0:2]


def test_resume_only_rips_missing_tracks(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    first = rig.rip(tracks=[1, 2])
    assert [o.track for o in first.outcomes] == [1, 2]
    second = rig.rip()
    assert [(o.track, o.status) for o in second.outcomes] == [
        (1, 'already'), (2, 'already'), (3, 'ok')]
    ripped = [inv[inv.index('-w') + 1] for inv in rig.rip_invocations()]
    assert ripped == ['1', '2', '3']
    assert rig.rip().outcomes[2].status == 'already'


def test_suspect_track_is_retried_until_clean(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    rig.set_disc({'2': [{'skips': 2}, {'corrections': 3}]})
    report = rig.rip()
    o = report.outcomes[1]
    assert (o.status, o.attempts, o.skips, o.repairs) == ('ok', 2, 0, 3)
    assert decoded_pcm(report.disc.flac_path(2)) == clean_pcm(2)


def test_persistent_suspect_keeps_best_attempt(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    rig.set_disc({'2': [{'skips': 3}, {'skips': 1}, {'skips': 2}]})
    report = rig.rip()
    o = report.outcomes[1]
    assert (o.status, o.attempts, o.skips) == ('suspect', 3, 1)
    assert report.disc.track_state(2)['status'] == 'suspect'
    audio = bytearray(clean_pcm(2))
    audio[len(audio) // 3:len(audio) // 3 + 4 * 588] = bytes(4 * 588)
    assert decoded_pcm(report.disc.flac_path(2)) == bytes(audio)
    assert rig.drive.ejected == 1      # suspect tracks don't block the disc


def test_failed_track_is_not_staged_and_resume_retries_it(tmp_path,
                                                          monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    rig.set_disc({'2': [{'exit': 1}, {'exit': 1}, {'exit': 1, 'at': 0.1}]})
    report = rig.rip()
    assert [o.status for o in report.outcomes] == ['ok', 'failed', 'ok']
    assert 'exited with status 1' in report.failed[0].message
    assert 'Unable to read sector.' in report.failed[0].message
    assert not report.disc.is_done(2)
    assert sorted(p.name for p in report.disc.dir.iterdir()) == [
        '01.flac', '03.flac', 'disc.json']
    assert rig.drive.ejected == 0      # incomplete: keep the disc in

    again = rig.rip()                  # 4th attempt has no fault
    assert [o.status for o in again.outcomes] == ['already', 'ok', 'already']


def test_transient_failure_within_retries(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    rig.set_disc({'1': [{'exit': 1}]})
    o = rig.rip().outcomes[0]
    assert (o.status, o.attempts) == ('ok', 2)


def test_no_disc(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    rig.set_disc(empty=True)
    with pytest.raises(NoDisc, match='Unable to open disc'):
        rig.rip()


def test_staged_disc_with_different_toc_is_refused(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    disc = rig.rip(tracks=[1]).disc
    state = json.loads((disc.dir / 'disc.json').read_text())
    state['toc'][0][2] += 1
    (disc.dir / 'disc.json').write_text(json.dumps(state))
    with pytest.raises(ValueError, match='different TOC'):
        rig.rip()


def test_unknown_track(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match=r'no track\(s\) \[9\]'):
        Rig(tmp_path, monkeypatch).rip(tracks=[9])


POINTS = ['ripped', 'encoded', 'renamed', 'recorded']


@pytest.mark.parametrize('exc', [RuntimeError, KeyboardInterrupt])
def test_crash_at_every_point_then_resume(tmp_path, monkeypatch, exc):
    reference_rig = Rig(tmp_path / 'ref', monkeypatch)
    reference_rig.rip()
    reference = staged_snapshot(reference_rig.staging)

    for track in (1, 2, 3):
        for point in POINTS:
            rig = Rig(tmp_path / f'{exc.__name__}-{track}-{point}',
                      monkeypatch)

            def checkpoint(p, t, track=track, point=point):
                if (p, t) == (point, track):
                    raise exc('boom')

            expected = RipInterrupted if exc is KeyboardInterrupt else exc
            with pytest.raises(expected):
                rig.rip(checkpoint=checkpoint)
            disc = rig.staging.discs()[0]
            leftovers = [p.name for p in disc.dir.iterdir()
                         if '.partial.' in p.name]
            assert leftovers == [], (track, point)
            rig.rip()
            assert staged_snapshot(rig.staging) == reference, (track, point)
