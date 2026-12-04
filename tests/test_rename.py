"""Transactional rename."""

import hashlib
import json
import shutil

import pytest

from conftest import make_flac

from discjockey import catalog, tagging
from discjockey.publish import RIP_INFO
from discjockey.rename import (JOURNAL, Plan, RenameError, execute,
                               plan_rename, roll_forward, rollback)

PRESERVE = ['REPLAYGAIN_*']
ALBUM = 'Classical/Composer/Album'


@pytest.fixture(autouse=True)
def need_flac():
    if not shutil.which('flac'):
        pytest.skip('flac not installed')


def make_album(tmp_path, names, extra_tags=None):
    album_dir = tmp_path / 'music' / ALBUM
    album_dir.mkdir(parents=True)
    for i, name in enumerate(names):
        tags = {'TITLE': f'old {i}', 'COMMENT': 'junk',
                'REPLAYGAIN_TRACK_GAIN': f'-{i}.5 dB'}
        tags.update(extra_tags or {})
        make_flac(album_dir / name, tags=tags, freq=300.0 + 50 * i)
    return album_dir


def snapshot(album_dir):
    out = {}
    for p in sorted(album_dir.iterdir()):
        if p.suffix == '.flac':
            out[p.name] = (tagging.audio_md5(p), tagging.read_tags(p))
        elif p.is_file():
            out[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


OLD = ['1 Allegro.flac', '2 Adagio.flac', '3 Presto.flac', '4 Encore.flac']
NEW_CATALOG = ('~r Composer\n* Sonata: No. 1\nAllegro\nAdagio\nPresto\n\n'
               'Encore/Bis\n')


def plan_for(tmp_path, text=NEW_CATALOG, **kw):
    album = catalog.parse(text, ALBUM)
    return album, plan_rename(album, tmp_path / 'music', PRESERVE, **kw)


def test_rename_renumbers_retags_and_writes_playlists(tmp_path):
    album_dir = make_album(tmp_path, OLD)
    (album_dir / '0 Album.m3u').write_text('1 Allegro.flac\n')
    (album_dir / 'Favorites.m3u').write_text('mine\n')
    audio = {n: tagging.audio_md5(album_dir / n) for n in OLD}

    album, plan = plan_for(tmp_path)
    execute(plan, PRESERVE)
    files = sorted(p.name for p in album_dir.iterdir())
    assert files == ['0.0 Album.m3u', '1.0 Sonata - No. 1.m3u',
                     '1.1 Allegro.flac', '1.2 Adagio.flac', '1.3 Presto.flac',
                     '2.0 Encore - Bis.flac', 'Favorites.m3u']
    # Order preserved: each file kept its audio.
    for old, new in zip(OLD, [t.filename for t in album.tracks]):
        assert tagging.audio_md5(album_dir / new) == audio[old]
    tags = tagging.read_tags(album_dir / '2.0 Encore - Bis.flac')
    assert tags == {'GENRE': ['Classical'], 'ARTIST': ['Composer'],
                    'ALBUM': ['Album'], 'TITLE': ['Encore/Bis'],
                    'TRACKNUMBER': ['4'],
                    'REPLAYGAIN_TRACK_GAIN': ['-3.5 dB']}
    assert (album_dir / '1.0 Sonata - No. 1.m3u').read_text() == \
        '1.1 Allegro.flac\n1.2 Adagio.flac\n1.3 Presto.flac\n'
    assert not (album_dir / JOURNAL).exists()

    _, again = plan_for(tmp_path)
    assert again.empty


def test_two_level_album_has_no_artist_tag(tmp_path):
    album_dir = tmp_path / 'music' / 'Arbitrary' / 'Odd'
    album_dir.mkdir(parents=True)
    make_flac(album_dir / '1 Old.flac', tags={'ARTIST': 'stale'})
    album = catalog.parse('Song\n', 'Arbitrary/Odd')
    execute(plan_rename(album, tmp_path / 'music', PRESERVE), PRESERVE)
    tags = tagging.read_tags(album_dir / '1 Song.flac')
    assert 'ARTIST' not in tags and tags['ALBUM'] == ['Odd']


def test_dry_run_plan_changes_nothing(tmp_path):
    album_dir = make_album(tmp_path, OLD)
    before = snapshot(album_dir)
    _, plan = plan_for(tmp_path)
    text = '\n'.join(plan.describe())
    assert 'rename  1 Allegro.flac\n     -> 1.1 Allegro.flac' in text
    assert 'retag   2.0 Encore - Bis.flac' in text
    assert snapshot(album_dir) == before


def test_count_mismatch_changes_nothing(tmp_path):
    album_dir = make_album(tmp_path, OLD[:3])
    before = snapshot(album_dir)
    with pytest.raises(RenameError, match='lists 4 tracks but .* has 3'):
        plan_for(tmp_path)
    assert snapshot(album_dir) == before


def test_invalid_flac_changes_nothing(tmp_path):
    album_dir = make_album(tmp_path, OLD)
    (album_dir / '3 Presto.flac').write_bytes(b'fLaC but not really')
    snapshot_names = sorted(p.name for p in album_dir.iterdir())
    with pytest.raises(RenameError, match='(?s)not valid FLACs.*3 Presto'):
        plan_for(tmp_path)
    assert sorted(p.name for p in album_dir.iterdir()) == snapshot_names


def test_dotfiles_are_ignored(tmp_path):
    album_dir = make_album(tmp_path, OLD)
    (album_dir / '._1 Allegro.flac').write_bytes(b'AppleDouble')
    _, plan = plan_for(tmp_path)          # would be 5 files if counted
    assert len(plan.moves) == 4


def test_rip_info_follows_renames(tmp_path):
    album_dir = make_album(tmp_path, OLD)
    (album_dir / RIP_INFO).write_text(json.dumps(
        {'3 Presto.flac': {'status': 'suspect'}}))
    _, plan = plan_for(tmp_path)
    execute(plan, PRESERVE)
    assert json.loads((album_dir / RIP_INFO).read_text()) == {
        '1.3 Presto.flac': {'status': 'suspect'}}


class Crash(Exception):
    pass


def checkpoints(tmp_path):
    """Every checkpoint a clean rename passes through."""
    album_dir = make_album(tmp_path / 'probe', OLD)
    seen = []
    album = catalog.parse(NEW_CATALOG, ALBUM)
    plan = plan_rename(album, tmp_path / 'probe' / 'music', PRESERVE)
    execute(plan, PRESERVE, checkpoint=lambda p, n: seen.append((p, n)))
    return seen


def test_crash_anywhere_then_finish_or_roll_back(tmp_path):
    ref_dir = make_album(tmp_path / 'ref', OLD)
    (ref_dir / RIP_INFO).write_text(json.dumps({'4 Encore.flac': {}}))
    original = snapshot(ref_dir)
    album = catalog.parse(NEW_CATALOG, ALBUM)
    execute(plan_rename(album, tmp_path / 'ref' / 'music', PRESERVE),
            PRESERVE)
    finished = snapshot(ref_dir)

    points = checkpoints(tmp_path)
    assert len(points) == 4 + 4 + 4 + 1
    for i, point in enumerate(points):
        for recover in ('forward', 'rollback'):
            root = tmp_path / f'{i}-{recover}'
            album_dir = make_album(root, OLD)
            (album_dir / RIP_INFO).write_text(json.dumps(
                {'4 Encore.flac': {}}))

            def boom(p, n, point=point):
                if (p, n) == point:
                    raise Crash()
            plan = plan_rename(album, root / 'music', PRESERVE)
            with pytest.raises(Crash):
                execute(plan, PRESERVE, checkpoint=boom)
            assert (album_dir / JOURNAL).exists()
            with pytest.raises(RenameError, match='interrupted'):
                plan_rename(album, root / 'music', PRESERVE)
            if recover == 'forward':
                roll_forward(album_dir)
                assert snapshot(album_dir) == finished, point
            else:
                rollback(album_dir)
                assert snapshot(album_dir) == original, point


def test_overlapping_names_survive_crashes(tmp_path):
    """A->B while B->C: the case that needs the journal's phases."""
    def setup(root):
        d = root / 'album'
        d.mkdir(parents=True)
        (d / 'a.flac').write_bytes(b'A')
        (d / 'b.flac').write_bytes(b'B')
        plan = Plan(d, moves=[
            {'old': 'a.flac', 'tmp': '.dj-rename-0000.flac', 'new': 'b.flac'},
            {'old': 'b.flac', 'tmp': '.dj-rename-0001.flac', 'new': 'c.flac'},
        ])
        return d, plan

    def contents(d):
        return {p.name: p.read_bytes() for p in d.iterdir()
                if not p.name.startswith('.')}

    seen = []
    d, plan = setup(tmp_path / 'probe')
    execute(plan, PRESERVE, checkpoint=lambda p, n: seen.append((p, n)))
    assert contents(d) == {'b.flac': b'A', 'c.flac': b'B'}

    for i, point in enumerate(seen):
        for recover in ('forward', 'rollback'):
            d, plan = setup(tmp_path / f'{i}-{recover}')

            def boom(p, n, point=point):
                if (p, n) == point:
                    raise Crash()
            with pytest.raises(Crash):
                execute(plan, PRESERVE, checkpoint=boom)
            if recover == 'forward':
                roll_forward(d)
                assert contents(d) == {'b.flac': b'A', 'c.flac': b'B'}, point
            else:
                rollback(d)
                assert contents(d) == {'a.flac': b'A', 'b.flac': b'B'}, point
            assert not (d / JOURNAL).exists()
