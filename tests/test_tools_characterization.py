"""Characterization tests for beautify, largo and decamp as they are on main."""

import hashlib
import os
import subprocess
import zipfile

import pytest

from conftest import check_golden, console_script

from discjockey import beautify

BEAUTIFY_INPUTS = {
    'composer_prefix_and_sets': [
        'Beethoven - Symphony No. 5 in C minor, Op. 67: I. Allegro con brio',
        'Beethoven - Symphony No. 5 in C minor, Op. 67: II. Andante con moto',
        'Beethoven - Symphony No. 5 in C minor, Op. 67: III. Scherzo',
        'Beethoven - Egmont Overture',
        'Beethoven - Piano Sonata No. 14 in C-sharp minor: 1. Adagio',
        'Beethoven - Piano Sonata No. 14 in C-sharp minor: 2. Allegretto',
    ],
    'no_structure': ['Alpha', 'Beta', 'Gamma'],
    'with_disc_delimiter': [
        'Mahler: Symphony No. 2 - I. Allegro maestoso',
        'Mahler: Symphony No. 2 - II. Andante moderato',
        '~~~',
        'Mahler: Symphony No. 2 - III. In ruhig fliessender Bewegung',
        'Mahler: Symphony No. 2 - IV. Urlicht',
    ],
}


@pytest.mark.parametrize('name', sorted(BEAUTIFY_INPUTS))
def test_beautify(name):
    tracks = BEAUTIFY_INPUTS[name]
    check_golden(f'beautify_{name}', {
        'beautify': beautify.beautify(list(tracks)),
        'sets': beautify.sets(list(tracks)),
    })


def test_dj_beautify_cli():
    stdin = '~r Artist\n~a Album\n\n' + '\n'.join(
        BEAUTIFY_INPUTS['composer_prefix_and_sets']) + '\n'
    result = subprocess.run([console_script('dj'), 'beautify'], input=stdin,
                            capture_output=True, text=True, check=True)
    check_golden('beautify_cli', result.stdout.splitlines())


def tree(root):
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root)
            with open(path, 'rb') as f:
                data = f.read()
            if name.endswith('.m3u'):
                out[rel] = data.decode('utf-8').splitlines()
            else:
                out[rel] = hashlib.sha256(data).hexdigest()[:16]
    return out


def make_zip(path, names):
    with zipfile.ZipFile(path, 'w') as z:
        for name in names:
            z.writestr(name, f'contents of {name}')


def test_largo(tmp_path):
    zpath = tmp_path / 'download.zip'
    make_zip(zpath, [
        'Some Album/01 - Suite in D: I. Prelude.flac',
        'Some Album/02 - Suite in D: II. Allemande.flac',
        'Some Album/03 - Suite in D: III. Courante.flac',
        'Some Album/04 - Encore.flac',
        'Some Album/cover.jpg',
    ])
    out = tmp_path / 'out'
    out.mkdir()
    dry = subprocess.run([console_script('largo'), '-n', str(zpath)], cwd=out,
                         capture_output=True, text=True, check=True)
    assert list(out.iterdir()) == []
    subprocess.run([console_script('largo'), str(zpath)], cwd=out,
                   capture_output=True, text=True, check=True)
    check_golden('largo', {'dry_run': dry.stdout.splitlines(),
                           'tree': tree(out)})


def test_decamp(tmp_path):
    zpath = tmp_path / 'download.zip'
    make_zip(zpath, [
        'Main Artist - Split - Album - 01 First.flac',
        'Main Artist - Split - Album - 02 Second.flac',
        'Guest - Split - Album - 03 Third.flac',
        'cover.jpg',
    ])
    out = tmp_path / 'out'
    out.mkdir()
    subprocess.run([console_script('decamp'), str(zpath)], cwd=out,
                   capture_output=True, text=True, check=True)
    check_golden('decamp', tree(out))
