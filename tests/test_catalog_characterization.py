"""Characterization tests for catalog parsing and filename generation.

These pin the behaviour of the *legacy* rip.make_playlists / write_playlists
exactly as they are on main. The overhaul's new catalog module must produce
identical output for every case here (20 years of albums depend on it).
"""

import pytest

from conftest import check_golden

from discjockey.legacy import rip

CATALOGS = {
    'simple': """\
First Track
Second Track
Third Track
""",

    'sets': """\
Overture
* Symphony No. 5 in C minor, Op. 67
I. Allegro con brio
II. Andante con moto
III. Scherzo: Allegro
IV. Allegro

Interlude
* Piano Sonata No. 14
I. Adagio sostenuto
II. Allegretto
III. Presto agitato
""",

    'back_to_back_sets': """\
* First Set
A
B
* Second Set
C
D
""",

    'multi_disc_with_skips': """\
~r Some Artist
~a Some Album

One
Two
---
Four
~~~
Five
---
Seven
~~~
* Suite
Eight
Nine
""",

    'positional_metadata': """\
~g Jazz
~r Leader One
Tune A
Tune B
~r Leader Two
~a Different Album Title
Tune C
~g Fusion
Tune D
""",

    'bad_characters': """\
AC/DC: "Live?" * Remastered
Tëst Ünïcødé – en dash
  Leading and trailing spaces
* Set/With: Bad "Chars"?
Part*1
Part/2
""",

    'wide_numbering': '\n'.join(
        [f'Standalone {i}' for i in range(1, 4)]
        + ['* Big Set'] + [f'Movement {i}' for i in range(1, 13)]
        + [''] + [f'Tail {i}' for i in range(1, 9)]) + '\n',

    'many_standalone': '\n'.join(f'Track {i}' for i in range(1, 13)) + '\n',

    'crlf_and_no_trailing_newline': 'One\r\n* Set\r\nA\r\nB',

    'trailing_blank_lines': 'One\nTwo\n\n\n',
}

ALBUM_PATH = 'Genre/Collection/Album Name'


def serialize(value):
    if value is rip.DISC_DELIMITER:
        return '<DISC_DELIMITER>'
    if value is rip.SKIPPED_TRACK:
        return '<SKIPPED_TRACK>'
    if isinstance(value, dict):
        return {k: serialize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [serialize(v) for v in value]
    return value


@pytest.mark.parametrize('name', sorted(CATALOGS))
@pytest.mark.parametrize('extension', ['.flac', ''])
def test_make_playlists(name, extension, tmp_path):
    lines = CATALOGS[name].splitlines(keepends=True)
    playlists = rip.make_playlists('Album Name', lines, ALBUM_PATH, extension)

    album_dir = tmp_path / 'album'
    rip.write_playlists(playlists, str(album_dir))
    written = {p.name: p.read_text(encoding='utf-8')
               for p in sorted(album_dir.iterdir())}

    discs = rip.divide_tracks_by_disc(playlists[0]['tracks'])
    check_golden(f'catalog_{name}{extension or "_noext"}', {
        'playlists': serialize(playlists),
        'written': written,
        'disc_lengths': [len(d) for d in discs],
    })


def test_dissect_track_path():
    assert rip.dissect_track_path('Rock/Band/Album') == ('Rock', 'Band', 'Album')
    assert rip.dissect_track_path('Classical/Bach/Cantatas/Vol 1') == (
        'Classical', 'Cantatas', 'Vol 1')
    with pytest.raises(Exception):
        rip.dissect_track_path('Rock/Album')


def test_unknown_tilde_directive_is_ignored():
    """New `~xx value` directives must stay invisible to the legacy parser —
    this is what lets us extend the catalog format backward-compatibly."""
    base = ['One\n', 'Two\n']
    extended = ['~discid abc123-def\n', 'One\n', '~futurething 42\n', 'Two\n']
    assert (serialize(rip.make_playlists('X', base, ALBUM_PATH, '.flac'))
            == serialize(rip.make_playlists('X', extended, ALBUM_PATH,
                                            '.flac')))
