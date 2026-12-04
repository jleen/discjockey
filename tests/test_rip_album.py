"""`dj rip <album>` and publishing, end to end with the fake ripper."""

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

import fake_paranoia
from discjockey import catalog, tagging
from discjockey.publish import (PublishError, RIP_INFO, plan_disc,
                                publish_disc)
from discjockey.ripper.staging import Staging

FAKE = Path(__file__).parent / 'fake_paranoia.py'
ALBUM = 'Classical/Composer/Sonatas'
DISC1 = [[1, 0, 30], [2, 30, 20], [3, 50, 25], [4, 75, 20]]
DISC2 = [[1, 0, 22], [2, 22, 28]]
CATALOG = """~r The Composer

Prelude
---
* Sonata No. 1
I. Allegro
II. Adagio
~~~
* Sonata No. 2
I. Presto
II. Finale
"""


class Env:
    def __init__(self, tmp_path):
        if not shutil.which('flac'):
            pytest.skip('flac not installed')
        self.tmp = tmp_path
        bindir = tmp_path / 'bin'
        bindir.mkdir()
        ripper = bindir / 'cdparanoia'
        ripper.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
        ripper.chmod(0o755)
        (tmp_path / 'state').mkdir()
        self.music = tmp_path / 'music'
        self.music.mkdir()
        self.catalog = tmp_path / 'catalog'
        self.album_dir = self.music / ALBUM
        self.env = dict(os.environ)
        self.env.update({
            'PATH': f'{bindir}{os.pathsep}{os.environ["PATH"]}',
            'DJ_CONFIG': str(tmp_path / 'none.toml'),
            'DJ_PATHS_STAGING': str(tmp_path / 'staging'),
            'DJ_PATHS_MUSIC': str(self.music),
            'DJ_PATHS_CATALOG': str(self.catalog),
            'DJ_RIP_ENGINE': 'cdparanoia',
            'DJ_DRIVE': 'fake',
            'FAKE_PARANOIA_DISC': str(tmp_path / 'disc.json'),
            'FAKE_PARANOIA_STATE': str(tmp_path / 'state'),
            'FAKE_PARANOIA_LOG': str(tmp_path / 'fake.log'),
        })
        self.write_catalog(CATALOG)
        self.insert(DISC1)

    def write_catalog(self, text):
        path = self.catalog / ALBUM
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def disc_spec(self, tracks, faults=None, name='disc'):
        path = self.tmp / f'{name}.json'
        path.write_text(json.dumps({'engine': 'cdparanoia', 'tracks': tracks,
                                    'faults': faults or {}}))
        return path

    def insert(self, tracks, faults=None):
        shutil.copyfile(self.disc_spec(tracks, faults, 'spec'),
                        self.tmp / 'disc.json')
        for f in (self.tmp / 'state').iterdir():
            f.unlink()

    def queue(self, *specs):
        q = self.tmp / 'queue.json'
        q.write_text(json.dumps([str(s) for s in specs]))
        self.env['DJ_FAKE_DISC_QUEUE'] = str(q)

    def dj(self, *args):
        return subprocess.run([console_script('dj'), *args], env=self.env,
                              capture_output=True, text=True, timeout=120)

    def rips(self):
        log = self.tmp / 'fake.log'
        if not log.exists():
            return []
        return [int(a[a.index('-w') + 1]) for a in
                map(json.loads, log.read_text().splitlines()) if '-w' in a]

    def files(self):
        if not self.album_dir.exists():
            return []
        return sorted(p.name for p in self.album_dir.iterdir())


@pytest.fixture
def e(tmp_path):
    return Env(tmp_path)


SINGLE = """~r The Composer

Prelude
---
* Sonata No. 1
I. Allegro
II. Adagio
"""


def test_single_disc_rip_and_publish(e):
    e.write_catalog(SINGLE)
    r = e.dj('rip', ALBUM)
    assert r.returncode == 0, r.stdout + r.stderr
    assert e.rips() == [1, 3, 4]             # track 2 is "---"
    assert e.files() == ['.dj-rip.json', '0.0 Sonatas.m3u',
                         '1.0 Prelude.flac', '2.0 Sonata No. 1.m3u',
                         '2.1 I. Allegro.flac', '2.2 II. Adagio.flac']
    tags = tagging.read_tags(e.album_dir / '2.2 II. Adagio.flac')
    assert tags == {'GENRE': ['Classical'], 'ARTIST': ['The Composer'],
                    'ALBUM': ['Sonatas'], 'TITLE': ['II. Adagio'],
                    'TRACKNUMBER': ['3']}
    pcm = subprocess.run(['flac', '-d', '-s', '-c', '--force-raw-format',
                          '--endian=little', '--sign=signed',
                          str(e.album_dir / '2.1 I. Allegro.flac')],
                         capture_output=True, check=True).stdout
    assert pcm == fake_paranoia.pcm(3, 25)   # disc track 3
    info = json.loads((e.album_dir / RIP_INFO).read_text())
    assert info['2.1 I. Allegro.flac']['status'] == 'ok'
    assert 'Published the disc: 3 copied (' in r.stdout
    assert '  [3/3] 2.2 II. Adagio.flac' in r.stdout    # not a tty: per file

    r = e.dj('rip', ALBUM)
    assert r.returncode == 0
    assert 'Every disc is already in the library.' in r.stdout
    assert e.rips() == [1, 3, 4]


def test_wrong_track_count_writes_nothing(e):
    e.write_catalog('One\nTwo\n')
    r = e.dj('rip', ALBUM)
    assert r.returncode == 1
    assert 'This disc has 4 tracks, but disc 1 in the catalog lists 2' \
        in r.stdout
    assert e.files() == [] and e.rips() == []


def test_allow_wrong_length_rips_what_matches(e):
    e.write_catalog('One\nTwo\n')
    r = e.dj('rip', ALBUM, '--allow-wrong-length')
    assert r.returncode == 0, r.stdout + r.stderr
    assert e.rips() == [1, 2]
    assert '2 Two.flac' in e.files()


def test_multi_disc_with_wrong_disc_in_between(e):
    disc1 = e.disc_spec(DISC1, name='d1')
    disc2 = e.disc_spec(DISC2, name='d2')
    e.queue(disc1, disc2)          # after disc 1, disc 1 again, then disc 2
    r = e.dj('rip', ALBUM)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "That's disc 1 of this album; please insert disc 2." in r.stdout
    assert 'Published disc 1 of 2' in r.stdout
    assert 'Published disc 2 of 2' in r.stdout
    names = e.files()
    assert '3.1 I. Presto.flac' in names and '3.2 II. Finale.flac' in names
    # TRACKNUMBER keeps counting across discs (the old -d bug).
    assert tagging.read_tags(e.album_dir / '3.2 II. Finale.flac')[
        'TRACKNUMBER'] == ['5']
    assert (e.album_dir / '0.0 Sonatas.m3u').read_text().splitlines() == [
        '1.0 Prelude.flac', '2.1 I. Allegro.flac', '2.2 II. Adagio.flac',
        '3.1 I. Presto.flac', '3.2 II. Finale.flac']


def test_library_unavailable_then_publish_without_disc(e):
    e.write_catalog(SINGLE)
    blocker = e.music / 'Classical'
    blocker.write_text('not a directory')      # publishing will fail
    r = e.dj('rip', ALBUM)
    assert r.returncode == 1
    assert 'Publishing failed' in r.stdout
    assert 'the disc is not needed' in r.stdout
    blocker.unlink()

    e.insert([[1, 0, 10]])                     # some other disc in the drive
    r = e.dj('rip', ALBUM)
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'already ripped; publishing it (no disc needed)' in r.stdout
    assert e.rips() == [1, 3, 4]               # nothing re-ripped
    assert '2.2 II. Adagio.flac' in e.files()


def test_suspect_tracks_are_published_and_flagged(e):
    e.write_catalog(SINGLE)
    e.insert(DISC1, {'3': [{'skips': 2}] * 3})
    r = e.dj('rip', ALBUM)
    assert r.returncode == 3, r.stdout + r.stderr
    assert '1 suspect track in this album' in r.stdout
    assert '! 2.1 I. Allegro.flac' in r.stdout
    assert json.loads((e.album_dir / RIP_INFO).read_text())[
        '2.1 I. Allegro.flac']['status'] == 'suspect'
    assert e.dj('rip', ALBUM).returncode == 3   # stays flagged


def test_failed_track_blocks_publishing(e):
    e.write_catalog(SINGLE)
    e.insert(DISC1, {'4': [{'exit': 1}] * 3})
    r = e.dj('rip', ALBUM)
    assert r.returncode == 1
    assert 'Not publishing the disc: 1 track failed' in r.stdout
    assert e.files() == []
    r = e.dj('rip', ALBUM)                       # 4th attempt is clean
    assert r.returncode == 0, r.stdout
    assert e.rips() == [1, 3, 4, 4, 4, 4]


def test_ctrl_c_then_resume(e):
    e.write_catalog(SINGLE)
    e.insert(DISC1, {'3': [{'sleep': 0.1}]})
    proc = subprocess.Popen([console_script('dj'), 'rip', ALBUM], env=e.env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, start_new_session=True)
    deadline = time.monotonic() + 30
    while 3 not in e.rips():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    time.sleep(0.4)
    os.killpg(proc.pid, signal.SIGINT)
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 130, out + err
    assert 'Paused during track 3' in out
    assert e.files() == []
    r = e.dj('rip', ALBUM)
    assert r.returncode == 0, r.stdout + r.stderr
    assert e.rips() == [1, 3, 3, 4]


def test_status_shows_binding(e):
    e.write_catalog(SINGLE)
    e.dj('rip', ALBUM)
    out = e.dj('status').stdout
    assert ALBUM in out and 'published' in out


# In-process publish tests


def staged_disc(e):
    e.write_catalog(SINGLE)
    e.album_dir.parent.mkdir(parents=True, exist_ok=True)
    (e.music / 'Classical' / 'Composer' / 'Sonatas').write_text('block')
    e.dj('rip', ALBUM)                         # rips, fails to publish
    (e.music / 'Classical' / 'Composer' / 'Sonatas').unlink()
    staging = Staging(e.tmp / 'staging')
    return catalog.parse(SINGLE, ALBUM), staging.find_bound(ALBUM, 1)


def library_state(album_dir):
    out = {}
    for p in sorted(album_dir.iterdir()):
        if p.suffix == '.flac':
            out[p.name] = (tagging.audio_md5(p), tagging.read_tags(p))
        elif p.name != RIP_INFO:
            out[p.name] = p.read_text()
    return out


def test_publish_crash_anywhere_then_rerun(e):
    album, staged = staged_disc(e)
    seen = []
    music_ref = e.tmp / 'ref'
    publish_disc(album, 1, staged, music_ref, ['REPLAYGAIN_*'],
                 checkpoint=lambda p, n: seen.append((p, n)))
    reference = library_state(music_ref / ALBUM)
    assert len(seen) == 3 * 2 + 1
    for i, point in enumerate(seen):
        music = e.tmp / f'crash{i}'

        def boom(p, n, point=point):
            if (p, n) == point:
                raise RuntimeError('boom')
        with pytest.raises(RuntimeError):
            publish_disc(album, 1, staged, music, ['REPLAYGAIN_*'],
                         checkpoint=boom)
        assert not [p for p in (music / ALBUM).iterdir()
                    if p.name.startswith('.dj-partial')]
        publish_disc(album, 1, staged, music, ['REPLAYGAIN_*'])
        assert library_state(music / ALBUM) == reference, point


def test_publish_refuses_to_overwrite_different_audio(e):
    album, staged = staged_disc(e)
    e.album_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(staged.flac_path(4), e.album_dir / '1.0 Prelude.flac')
    with pytest.raises(PublishError, match='different audio.*1.0 Prelude'):
        plan_disc(album, 1, staged, e.album_dir)
    assert e.files() == ['1.0 Prelude.flac']


def test_republish_after_catalog_edit_retags_in_place(e):
    album, staged = staged_disc(e)
    publish_disc(album, 1, staged, e.music, ['REPLAYGAIN_*'])
    edited = catalog.parse(SINGLE.replace('The Composer', 'Someone'), ALBUM)
    result = publish_disc(edited, 1, staged, e.music, ['REPLAYGAIN_*'])
    assert len(result.retagged) == 3 and not result.copied
    assert tagging.read_tags(e.album_dir / '1.0 Prelude.flac')['ARTIST'] \
        == ['Someone']


def test_staging_gc(e):
    album, staged = staged_disc(e)
    publish_disc(album, 1, staged, e.music, ['REPLAYGAIN_*'])
    staging = Staging(e.tmp / 'staging')
    assert staging.gc(1) == []
    staged.set(published='2020-01-01T00:00:00+00:00')
    assert staging.gc(1) == [staged.discid]
    assert staging.discs() == []


def test_discid_pin_finds_disc_staged_by_dj_stage(e):
    """A disc staged with `dj stage` (no album binding) publishes without
    being reinserted when the catalog pins its ID."""
    from discjockey.ripper.toc import Toc, TocTrack
    r = e.dj('stage')
    assert r.returncode == 0, r.stdout + r.stderr
    did = Toc(tuple(TocTrack(*t) for t in DISC1)).discid
    e.write_catalog(f'~discid {did}\n' + SINGLE)
    e.insert([[1, 0, 10]])                    # some other disc in the drive
    r = e.dj('rip', ALBUM)
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'already ripped; publishing it (no disc needed)' in r.stdout
    assert e.rips() == [1, 2, 3, 4]           # only the dj stage rips
    assert '2.2 II. Adagio.flac' in e.files()

    # Without the pin, the drive has to say which disc it is.
    e.write_catalog(SINGLE.replace('Prelude', 'Overture'))
    shutil.rmtree(e.album_dir)
    r = e.dj('rip', ALBUM)                    # binding from the run above
    assert r.returncode == 0 and 'no disc needed' in r.stdout


def test_dj_catalog_restores_discs_and_skips(e):
    """A rebuilt catalog keeps disc breaks, ~discid pins and `---` skips,
    so it describes the same discs as the original."""
    from discjockey.ripper.toc import Toc, TocTrack
    e.queue(e.disc_spec(DISC2, name='d2'))
    assert e.dj('rip', ALBUM).returncode == 0
    r = e.dj('catalog', ALBUM, '--stdout')
    assert r.returncode == 0, r.stderr
    ids = [Toc(tuple(TocTrack(*t) for t in d)).discid for d in (DISC1, DISC2)]
    assert r.stdout == (f'~discid {ids[0]}\n~r The Composer\nPrelude\n---\n* Sonata No. 1\n'
                        f'I. Allegro\nII. Adagio\n~~~\n~discid {ids[1]}\n'
                        '* Sonata No. 2\nI. Presto\nII. Finale\n')
    rebuilt = catalog.parse(r.stdout, ALBUM)
    original = catalog.parse(CATALOG, ALBUM)
    assert [t.filename for t in rebuilt.tracks] == \
        [t.filename for t in original.tracks]
    assert [(t.disc, t.disc_position) for t in rebuilt.tracks] == \
        [(t.disc, t.disc_position) for t in original.tracks]
