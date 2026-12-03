"""`dj ident` and `dj intake` end to end: fake drive, fake ripper, a local
stand-in for MusicBrainz, a fake cd-info and a scripted editor."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import console_script
from test_rip_album import DISC1, DISC2, Env

from discjockey import tagging
from discjockey.ripper.toc import Toc, TocTrack

ALBUM = 'Classical/Composer/Sonatas'


def discid(tracks):
    return Toc(tuple(TocTrack(*t) for t in tracks)).discid


def mb_release(did, titles, title='Sonatas', position=1, media=1):
    return {'id': 'rel', 'title': title,
            'artist-credit': [{'name': 'Pianist', 'joinphrase': ''}],
            'media': [{'position': p, 'format': 'CD',
                       'track-count': len(titles),
                       'discs': [{'id': did if p == position else 'x'}],
                       'tracks': [{'position': i, 'title': t}
                                  for i, t in enumerate(titles, 1)]}
                      for p in range(1, media + 1)]}


class FakeMusicBrainz:
    def __init__(self):
        self.responses = {}          # disc id -> (status, body)
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests.append(self.path)
                did = self.path.split('/discid/')[1].split('?')[0]
                status, body = outer.responses.get(did, (404, {}))
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_port}/ws/2'
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()

    def add(self, tracks, titles, **kw):
        did = discid(tracks)
        self.responses[did] = (200, {'id': did, 'releases': [
            mb_release(did, titles, **kw)]})


@pytest.fixture
def mbz():
    server = FakeMusicBrainz()
    yield server
    server.server.shutdown()


EDITOR = """
import json, os, sys
path = sys.argv[1]
text = open(path, encoding='utf-8').read()
with open(os.environ['EDIT_LOG'], 'a', encoding='utf-8') as f:
    f.write(json.dumps(text) + '\\n')
session = sum(1 for _ in open(os.environ['EDIT_LOG'])) - 1
steps = json.load(open(os.environ['EDIT_SCRIPT']))
for old, new in (steps[session] if session < len(steps) else []):
    assert old in text, old
    text = text.replace(old, new)
open(path, 'w', encoding='utf-8').write(text)
"""


class IntakeEnv(Env):
    def __init__(self, tmp_path, mbz):
        super().__init__(tmp_path)
        (self.catalog / ALBUM).unlink()
        self.env['DJ_LOOKUP_MUSICBRAINZ_URL'] = mbz.url
        self.env['NO_PROXY'] = self.env['no_proxy'] = '127.0.0.1,localhost'
        self.env['DJ_TOOLS_CD_INFO'] = str(tmp_path / 'no-cd-info')
        editor = tmp_path / 'editor.py'
        editor.write_text(EDITOR)
        self.env['DJ_EDITOR_COMMAND'] = f'"{sys.executable}" "{editor}"'
        self.env['EDIT_LOG'] = str(tmp_path / 'edits.log')
        self.edits([])

    def edits(self, steps):
        """Each step is a list of (old, new) replacements for one editor
        session."""
        path = self.tmp / 'edits.json'
        path.write_text(json.dumps(steps))
        self.env['EDIT_SCRIPT'] = str(path)

    def drafts(self):
        log = self.tmp / 'edits.log'
        return ([json.loads(line) for line in log.read_text().splitlines()]
                if log.exists() else [])

    def cd_info(self, text):
        script = self.tmp / 'bin' / 'cd-info'
        (self.tmp / 'cd-info.txt').write_text(text)
        script.write_text(f'#!/bin/sh\ncat "{self.tmp / "cd-info.txt"}"\n')
        script.chmod(0o755)
        self.env['DJ_TOOLS_CD_INFO'] = str(script)

    def dj(self, *args, input=''):
        return subprocess.run([console_script('dj'), *args], env=self.env,
                              capture_output=True, text=True, timeout=120,
                              input=input)

    def catalog_text(self):
        return (self.catalog / ALBUM).read_text()


@pytest.fixture
def e(tmp_path, mbz):
    return IntakeEnv(tmp_path, mbz)


TITLES1 = ['Prelude', 'Interlude', 'Sonata No. 1: I. Allegro',
           'Sonata No. 1: II. Adagio']


def test_peek_prints_and_writes_nothing(e, mbz):
    mbz.add(DISC1, TITLES1)
    e.env['DJ_FAKE_DRIVE_LOG'] = str(e.tmp / 'drive.log')
    r = e.dj('ident')
    # Leaves the disc in, handed back to the OS (on macOS: remounted, so
    # the drive's eject button works).
    assert (e.tmp / 'drive.log').read_text() == 'release\n'
    assert r.returncode == 0, r.stderr
    assert r.stdout == (f'~discid {discid(DISC1)}\n~r Pianist\n~a Sonatas\n\n'
                        + '\n'.join(TITLES1) + '\n')
    assert 'from MusicBrainz' in r.stderr
    assert not e.catalog.exists() or not any(e.catalog.rglob('*.*'))
    assert e.rips() == []
    assert '/discid/' + discid(DISC1) in mbz.requests[0]


def test_peek_falls_back_to_cdtext_then_placeholders(e, mbz):
    e.cd_info('CD-TEXT for Disc:\n\tTITLE: From Text\n'
              'CD-TEXT for Track  1:\n\tTITLE: T one\n'
              'CD-TEXT for Track  2:\n\tTITLE: T two\n')
    r = e.dj('ident')
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[1:] == [
        '~a From Text', '', 'T one', 'T two', 'Track 3', 'Track 4']
    assert 'MusicBrainz: nothing found' in r.stderr
    assert 'CD-TEXT listed 2 tracks but the disc has 4' in r.stderr

    e.env['DJ_TOOLS_CD_INFO'] = str(e.tmp / 'gone')
    r = e.dj('ident', '--offline')
    assert r.stdout.splitlines()[1:] == ['Track 1', 'Track 2', 'Track 3',
                                         'Track 4']
    assert 'cd-info not installed' in r.stderr


def test_peek_survives_musicbrainz_being_down(e, mbz):
    mbz.server.shutdown()
    mbz.server.server_close()
    r = e.dj('ident')
    assert r.returncode == 0, r.stderr
    assert 'MusicBrainz: unreachable after 5 tries' in r.stderr
    assert 'Track 4' in r.stdout


def test_ident_writes_multi_disc_draft_atomically(e, mbz):
    mbz.add(DISC1, TITLES1, position=1, media=2)
    mbz.add(DISC2, ['Presto', 'Finale'], position=2, media=2)
    e.queue(e.disc_spec(DISC1, name='d1'), e.disc_spec(DISC2, name='d2'))
    r = e.dj('ident', ALBUM, '2')
    assert r.returncode == 0, r.stdout + r.stderr
    assert "That's disc 1 again; please insert disc 2 of 2." in r.stdout
    assert e.catalog_text() == (
        f'~discid {discid(DISC1)}\n~r Pianist\n~a Sonatas\n\n'
        + '\n'.join(TITLES1) +
        f'\n~~~\n~discid {discid(DISC2)}\n\nPresto\nFinale\n')
    r = e.dj('ident', ALBUM)
    assert r.returncode == 1 and 'already exists' in r.stderr


def test_ident_warns_about_disc_numbering(e, mbz):
    mbz.add(DISC1, TITLES1, position=2, media=3)
    r = e.dj('ident', ALBUM)
    assert r.returncode == 0
    assert 'MusicBrainz says this is disc 2 of 3' in r.stdout
    assert 'MusicBrainz lists 3 discs in this release; you asked for 1' \
        in r.stdout


def test_intake_single_pass(e, mbz):
    mbz.add(DISC1, TITLES1, position=1, media=2)
    mbz.add(DISC2, ['Presto', 'Finale'], position=2, media=2)
    e.queue(e.disc_spec(DISC2, name='d2'))
    e.edits([[
        ('\nInterlude\n', '\n---\n'),
        ('Sonata No. 1: I. Allegro\nSonata No. 1: II. Adagio\n',
         '* Sonata No. 1\nI. Allegro\nII. Adagio\n'),
    ]])
    r = e.dj('intake', ALBUM, '2')
    assert r.returncode == 0, r.stdout + r.stderr
    assert e.rips() == [1, 2, 3, 4, 1, 2]     # each disc once, all tracks
    assert len(e.drafts()) == 1
    files = e.files()
    assert '1.0 Prelude.flac' in files
    assert not any('Interlude' in f for f in files)
    assert '2.2 II. Adagio.flac' in files and '4.0 Finale.flac' in files
    assert tagging.read_tags(e.album_dir / '4.0 Finale.flac')[
        'TRACKNUMBER'] == ['5']
    assert 'Published disc 2 of 2' in r.stdout
    assert '(no disc needed)' in r.stdout


def test_intake_reedit_then_quit_keeps_everything(e, mbz):
    mbz.add(DISC1, TITLES1)
    e.edits([[('Interlude\n', '')], [('Prelude\n', '')]])   # drop a track
    r = e.dj('intake', ALBUM, input='e\nq\n')
    assert r.returncode == 1, r.stdout + r.stderr
    assert len(e.drafts()) == 2
    assert 'the catalog lists 3 tracks, the disc has 4' in r.stdout
    assert 'every disc is staged' in r.stdout
    assert e.files() == []

    (e.catalog / ALBUM).write_text('\n'.join(TITLES1) + '\n')
    r = e.dj('rip', ALBUM)
    assert r.returncode == 0, r.stdout
    assert e.rips() == [1, 2, 3, 4]


def test_intake_resumes_without_reinserting_finished_discs(e, mbz):
    mbz.add(DISC1, TITLES1)
    mbz.add(DISC2, ['Presto', 'Finale'])
    # The fake ripper counts attempts per track number across discs, so
    # disc 2's track 1 is attempt 2.
    e.queue(e.disc_spec(DISC2, {'1': [{}, {'sleep': 0.1}]}, name='d2'))
    proc = subprocess.Popen([console_script('dj'), 'intake', ALBUM, '2'],
                            env=e.env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True,
                            start_new_session=True)
    deadline = time.monotonic() + 60
    while e.rips().count(1) < 2:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    time.sleep(0.4)
    os.killpg(proc.pid, signal.SIGINT)
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 130, out + err
    assert f'dj intake {ALBUM} 2` again' in out
    assert not (e.catalog / ALBUM).exists()

    requests = len(mbz.requests)
    r = e.dj('intake', ALBUM, '2')
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'Disc 1 of 2 was already ripped.' in r.stdout
    assert e.rips() == [1, 2, 3, 4, 1, 1, 2]
    assert len(mbz.requests) == requests + 1    # only disc 2 looked up
    assert '6 Finale.flac' in e.files()


def test_intake_with_existing_catalog_is_rip(e, mbz):
    (e.catalog / ALBUM).write_text('\n'.join(TITLES1) + '\n')
    r = e.dj('intake', ALBUM)
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'exists; ripping from it' in r.stdout
    assert mbz.requests == [] and e.drafts() == []


def test_mac_release_remounts(monkeypatch):
    from discjockey import tools
    from discjockey.ripper import drive as drive_mod
    calls = []
    monkeypatch.setattr(tools, 'require', lambda name, config=None: name)
    monkeypatch.setattr(drive_mod.subprocess, 'run',
                        lambda cmd, **kw: calls.append(cmd))
    d = drive_mod.MacDrive()
    d.disk = '/dev/disk4'
    d.prepare()
    d.release()
    assert calls == [['diskutil', 'unmountDisk', '/dev/disk4'],
                     ['diskutil', 'mountDisk', '/dev/disk4']]


def test_dj_eject(e):
    e.env['DJ_FAKE_DRIVE_LOG'] = str(e.tmp / 'drive.log')
    assert e.dj('eject').returncode == 0
    assert (e.tmp / 'drive.log').read_text() == 'eject\n'


def test_peek_describes_position_in_release(e, mbz):
    mbz.add(DISC1, TITLES1, position=1, media=4)
    r = e.dj('ident')
    assert 'This is disc 1 of 4 in the MusicBrainz release' in r.stderr
    assert 'you asked for' not in r.stderr
