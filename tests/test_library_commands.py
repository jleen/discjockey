"""`dj catalog` (catalog_from_dir) and `dj rename` from the command line."""

import os
import shutil
import subprocess

import pytest

from conftest import console_script, make_flac

from discjockey import catalog, tagging
from discjockey.catalog.fromdir import catalog_from_dir
from discjockey.rename import execute, plan_rename

ALBUM = 'Classical/Composer/Album'
CATALOG = ('~r Composer\nPrelude\n* Sonata: No. 1\nI. Allegro\nII. Adagio\n'
           '\n~r Guest\nEncore/Bis\n')

REGENERATED = ('Prelude\n* Sonata - No. 1\nI. Allegro\nII. Adagio\n'
               '\n~r Guest\nEncore/Bis\n')


@pytest.fixture(autouse=True)
def need_flac():
    if not shutil.which('flac'):
        pytest.skip('flac not installed')


def published_album(tmp_path, text=CATALOG, path=ALBUM):
    """An album directory laid out exactly as `dj rename` would leave it."""
    album = catalog.parse(text, path)
    album_dir = tmp_path / 'music' / path
    album_dir.mkdir(parents=True)
    for i, _ in enumerate(album.tracks):
        make_flac(album_dir / f'{i:02} junk.flac', freq=300.0 + 40 * i)
    execute(plan_rename(album, tmp_path / 'music', []), [])
    return album_dir


def test_catalog_from_dir_round_trips(tmp_path):
    album_dir = published_album(tmp_path)
    text, warnings = catalog_from_dir(album_dir, ALBUM)
    assert warnings == []
    # Track titles lost ':' and '/' in filenames but come back from TITLE
    # tags; set names exist only as playlist filenames, so theirs stay lost.
    # "~r Composer" is implied by the path.
    assert text == REGENERATED


def test_catalog_from_dir_without_tags_or_playlists(tmp_path):
    album_dir = tmp_path / 'music' / ALBUM
    album_dir.mkdir(parents=True)
    for name in ['1.0 Intro.flac', '2.1 Part A.flac', '2.2 Part B.flac',
                 'Bonus.flac']:
        make_flac(album_dir / name)
    text, warnings = catalog_from_dir(album_dir, ALBUM)
    assert text == 'Intro\n* Set 2\nPart A\nPart B\n\nBonus\n'
    assert any('called it "Set 2"' in w for w in warnings)
    assert any('does not reproduce' in w for w in warnings)


def test_two_level_album(tmp_path):
    album_dir = published_album(tmp_path, 'Song\nOther\n', 'Arbitrary/Odd')
    text, warnings = catalog_from_dir(album_dir, 'Arbitrary/Odd')
    assert (text, warnings) == ('Song\nOther\n', [])


def env_for(tmp_path):
    return dict(os.environ, DJ_CONFIG=str(tmp_path / 'none.toml'),
                DJ_PATHS_MUSIC=str(tmp_path / 'music'),
                DJ_PATHS_CATALOG=str(tmp_path / 'catalog'))


def dj(tmp_path, *args):
    return subprocess.run([console_script('dj'), *args], text=True,
                          capture_output=True, env=env_for(tmp_path))


def test_dj_catalog_writes_and_refuses_to_overwrite(tmp_path):
    published_album(tmp_path)
    r = dj(tmp_path, 'catalog', ALBUM, '--stdout')
    assert r.returncode == 0 and r.stdout == REGENERATED
    assert not (tmp_path / 'catalog').exists()

    r = dj(tmp_path, 'catalog', ALBUM)
    assert r.returncode == 0, r.stderr
    dest = tmp_path / 'catalog' / ALBUM
    assert dest.read_text() == REGENERATED
    r = dj(tmp_path, 'catalog', ALBUM)
    assert r.returncode == 1 and 'already exists' in r.stderr
    assert dj(tmp_path, 'catalog', ALBUM, '--force').returncode == 0


def test_dj_rename_dry_run_then_real(tmp_path):
    album_dir = published_album(tmp_path)
    dest = tmp_path / 'catalog' / ALBUM
    dest.parent.mkdir(parents=True)
    dest.write_text(CATALOG.replace('Prelude', 'Overture'))
    before = sorted(p.name for p in album_dir.iterdir())

    r = dj(tmp_path, 'rename', ALBUM, '--dry-run')
    assert r.returncode == 0, r.stderr
    assert '-> 1.0 Overture.flac' in r.stdout and 'dry run' in r.stdout
    assert sorted(p.name for p in album_dir.iterdir()) == before

    r = dj(tmp_path, 'rename', ALBUM)
    assert r.returncode == 0, r.stderr
    assert (album_dir / '1.0 Overture.flac').exists()
    assert tagging.read_tags(album_dir / '1.0 Overture.flac')['TITLE'] == \
        ['Overture']

    r = dj(tmp_path, 'rename', ALBUM)
    assert r.returncode == 0 and 'already matches' in r.stdout
    r = dj(tmp_path, 'rename', ALBUM, '--rollback')
    assert r.returncode == 1 and 'no interrupted rename' in r.stderr


def test_dj_rename_count_mismatch(tmp_path):
    published_album(tmp_path)
    dest = tmp_path / 'catalog' / ALBUM
    dest.parent.mkdir(parents=True)
    dest.write_text('Only one\n')
    r = dj(tmp_path, 'rename', ALBUM)
    assert r.returncode == 1 and 'lists 1 track' in r.stderr
