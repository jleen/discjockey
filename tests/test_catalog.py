"""The new catalog module must be indistinguishable from the legacy parser."""

import json

import pytest
from hypothesis import given, settings, strategies as st

from conftest import GOLDEN_DIR
from test_catalog_characterization import ALBUM_PATH, CATALOGS, serialize

from discjockey import catalog
from discjockey.catalog import CatalogError, Skipped
from discjockey.legacy import rip


def as_legacy(album):
    """Convert a catalog.Album to the shape legacy make_playlists returns."""
    def track_dict(t):
        return {'track_name': t.name, 'track_num': t.track_num,
                'set_num': t.set_num, 'genre': t.genre, 'artist': t.artist,
                'album': t.album, 'title': t.title, 'set': t.set_name,
                'filename': t.filename}

    master_tracks = []
    for i, disc in enumerate(album.discs):
        if i > 0:
            master_tracks.append('<DISC_DELIMITER>')
        for entry in disc.entries:
            if isinstance(entry, Skipped):
                master_tracks.append('<SKIPPED_TRACK>')
            else:
                master_tracks.append(track_dict(entry))

    sets = []
    for p in album.playlists:
        tracks = (master_tracks if p.set_num == 0
                  else [track_dict(t) for t in p.tracks])
        sets.append({'set_name': p.name, 'set_num': p.set_num,
                     'tracks': tracks, 'filename': p.filename})
    return sets


def written(album):
    out = {}
    for p in album.playlists:
        out[p.filename] = p.content()
    return out


@pytest.mark.parametrize('name', sorted(CATALOGS))
@pytest.mark.parametrize('extension', ['.flac', ''])
def test_matches_golden(name, extension):
    golden = json.loads((GOLDEN_DIR / f'catalog_{name}{extension or "_noext"}'
                         '.json').read_text(encoding='utf-8'))
    album = catalog.parse(CATALOGS[name], ALBUM_PATH, name='Album Name',
                          extension=extension)
    assert as_legacy(album) == golden['playlists']
    assert written(album) == golden['written']
    assert [d.track_count for d in album.discs] == golden['disc_lengths']


TITLE_CHARS = st.characters(
    blacklist_categories=['Cs'], blacklist_characters='\n\r')

LINE = st.one_of(
    st.text(TITLE_CHARS, min_size=1, max_size=12),
    st.sampled_from(['', '   ', '~~~', '~~~ extra', '---', '--- x', '*',
                     '~g Jazz', '~r Someone', '~a Other Album', '~g  two',
                     '~zz unknown', '~~x y', 'A/B: "c"?*', 'Track',
                     ' mid\x85dle', '  padded  ']),
    st.text(TITLE_CHARS, max_size=8).map(lambda s: '* ' + s),
)


@settings(max_examples=3000, deadline=None)
@given(st.lists(LINE, max_size=40),
       st.sampled_from(['.flac', '']))
def test_differential_against_legacy(lines, extension):
    try:
        expected = serialize(rip.make_playlists(
            'Album Name', [line + '\n' for line in lines], ALBUM_PATH,
            extension))
    except ValueError:
        # Legacy crashes on a metadata line with no value.
        with pytest.raises(CatalogError):
            catalog.parse('\n'.join(lines), ALBUM_PATH, name='Album Name',
                          extension=extension)
        return
    album = catalog.parse('\n'.join(lines), ALBUM_PATH, name='Album Name',
                          extension=extension)
    assert as_legacy(album) == expected


def test_track_numbers_and_disc_positions():
    album = catalog.parse(CATALOGS['multi_disc_with_skips'], ALBUM_PATH)
    assert [d.track_count for d in album.discs] == [4, 3, 2]
    assert [(t.disc, t.disc_position, t.linear_num, t.title)
            for t in album.tracks] == [
        (1, 1, 1, 'One'), (1, 2, 2, 'Two'), (1, 4, 3, 'Four'),
        (2, 1, 4, 'Five'), (2, 3, 5, 'Seven'),
        (3, 1, 6, 'Eight'), (3, 2, 7, 'Nine')]
    assert album.tracks[0].tags() == {
        'GENRE': 'Genre', 'ARTIST': 'Some Artist', 'ALBUM': 'Some Album',
        'TITLE': 'One', 'TRACKNUMBER': '1'}


def test_unknown_directives_are_kept():
    album = catalog.parse('~discid abc-\nOne\n~~~\n~discid def-\nTwo\n',
                          ALBUM_PATH)
    assert album.directives == [(1, '~discid', 'abc-'), (2, '~discid', 'def-')]
    assert [t.title for t in album.tracks] == ['One', 'Two']


def test_metadata_without_value_is_an_error():
    with pytest.raises(CatalogError, match=r'cat:2: .*no value'):
        catalog.parse('One\n~g\n', ALBUM_PATH, source='cat')


def test_root_level_catalog_is_an_error():
    with pytest.raises(CatalogError, match='root of the catalog'):
        catalog.parse('One\n', 'Album')


def test_two_level_path_has_no_default_artist():
    album = catalog.parse('One\n* Set\nA\n', 'Arbitrary/Odd Thing')
    t = album.tracks[0]
    assert (t.genre, t.artist, t.album) == ('Arbitrary', None, 'Odd Thing')
    assert 'ARTIST' not in t.tags()
    assert t.tags()['ALBUM'] == 'Odd Thing'
    assert album.master.filename == '0.0 Odd Thing.m3u'
    assert [t.filename for t in album.tracks] == ['1.0 One.flac',
                                                  '2.1 A.flac']


def test_two_level_path_with_explicit_artist():
    album = catalog.parse('~r Weird Al\nOne\n', 'Arbitrary/Odd Thing')
    assert album.tracks[0].tags()['ARTIST'] == 'Weird Al'


def test_expected_files():
    album = catalog.parse(CATALOGS['sets'], ALBUM_PATH, name='Album Name')
    files = album.expected_files()
    assert '1.0 Overture.flac' in files
    assert '0.0 Album Name.m3u' in files
    assert len(files) == len(album.tracks) + len(album.playlists)
