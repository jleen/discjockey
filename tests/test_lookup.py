"""Disc identification: MusicBrainz parsing and retries, CD-TEXT, drafts."""

import io
import socket
import urllib.error

import pytest

from discjockey import catalog
from discjockey.lookup import Lookup, LookupFailed, identify
from discjockey.lookup import cdtext, musicbrainz as mb
from discjockey.lookup.draft import draft
from discjockey.ripper.toc import Toc, TocTrack


def make_toc(lengths, start=0):
    tracks, pos = [], start
    for i, n in enumerate(lengths, 1):
        tracks.append(TocTrack(i, pos, n))
        pos += n
    return Toc(tuple(tracks))


TOC = make_toc([15000, 20000, 18000])
OTHER = make_toc([10000, 10000])


def release(rid, title, discs_media, artist=('Artist', '')):
    return {
        'id': rid, 'title': title,
        'artist-credit': [{'name': artist[0], 'joinphrase': artist[1]},
                          {'name': 'Friend', 'joinphrase': ''}]
        if artist[1] else [{'name': artist[0], 'joinphrase': ''}],
        'media': [{'position': pos, 'format': 'CD',
                   'track-count': len(titles),
                   'discs': [{'id': did}],
                   'tracks': [{'position': i, 'number': str(i),
                               'title': t, 'recording': {'title': 'rec ' + t}}
                              for i, t in enumerate(titles, 1)]}
                  for pos, (did, titles) in enumerate(discs_media, 1)]}


def test_exact_match_picks_the_right_medium():
    data = {'id': TOC.discid, 'releases': [release(
        'rel-1', 'Box', [('other-id', ['x', 'y']),
                         (TOC.discid, ['A', 'B', 'C'])],
        artist=('Artist', ' & '))]}
    found = mb.parse_response(data, TOC)
    assert found.source == 'musicbrainz'
    assert found.tracks == ['A', 'B', 'C']      # track titles, not recording
    assert (found.artist, found.title) == ('Artist & Friend', 'Box')
    assert (found.release, found.medium, found.media) == ('rel-1', 2, 2)
    assert found.notes == []


def test_toc_match_uses_track_count_and_says_so():
    data = {'releases': [release('r', 'Album', [('zzz', ['1', '2']),
                                                ('yyy', ['a', 'b', 'c'])]),
                         release('r2', 'Again', [('q', ['a', 'b', 'c'])])]}
    found = mb.parse_response(data, TOC)
    assert found.source == 'musicbrainz-toc' and found.tracks == ['a', 'b', 'c']
    assert any('No exact disc ID match' in n for n in found.notes)
    assert any('2 releases match' in n for n in found.notes)


def test_cdstub_and_nothing():
    stub = {'id': TOC.discid, 'title': 'Stub', 'artist': 'Someone',
            'tracks': [{'title': 'one'}, {'title': 'two'}, {'title': ''}]}
    found = mb.parse_response(stub, TOC)
    assert found.source == 'cdstub' and found.tracks == ['one', 'two', '']
    assert mb.parse_response(None, TOC) is None
    assert mb.parse_response({'releases': []}, TOC) is None


def test_url_has_disc_id_and_toc():
    url = mb.lookup_url(TOC, 'https://mb.example/ws/2/')
    assert url.startswith(f'https://mb.example/ws/2/discid/{TOC.discid}?')
    assert 'toc=1+3+53150+150+15150+35150' in url
    assert 'inc=recordings+artist-credits' in url


def http_error(code):
    return urllib.error.HTTPError('u', code, 'Oops', {}, io.BytesIO(b''))


def test_retries_then_succeeds_and_backs_off():
    calls, sleeps = [], []
    script = [urllib.error.URLError('down'), socket.timeout('slow'),
              http_error(503), {'ok': 1}]

    def get(url):
        calls.append(url)
        r = script.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    assert mb.fetch_with_retries('u', get, sleep=sleeps.append) == {'ok': 1}
    assert sleeps == [1, 2, 4] and len(calls) == 4


def test_gives_up_and_404_is_not_found():
    def down(url):
        raise urllib.error.URLError('Name or service not known')
    with pytest.raises(LookupFailed, match='unreachable after 5 tries'):
        mb.fetch_with_retries('u', down, sleep=lambda s: None)

    def missing(url):
        raise mb.NotFound()
    assert mb.fetch_with_retries('u', missing, sleep=None) is None

    def bad(url):
        raise http_error(400)
    with pytest.raises(LookupFailed, match='400'):
        mb.fetch_with_retries('u', bad, sleep=None)


CD_INFO = """\
CD-ROM Track List (1 - 3)
  #: MSF       LSN    Type   Green? Copy? Channels Premphasis?
  1: 00:02:00  000000 audio  false  no    2        no
170: 11:48:50  053150 leadout (119 MB raw, 117 MB formatted)

Language 0 'English':

CD-TEXT for Disc:
\tTITLE: Disc Title
\tPERFORMER: The Band
\tGENRE_CODE: 0 (Not Used)
CD-TEXT for Track  1:
\tTITLE: Song One
\tPERFORMER: The Band
CD-TEXT for Track  2:
\tTITLE: Song Two
CD-TEXT for Track  3:
\tTITLE: Song Three

Language 1 'Japanese':

CD-TEXT for Disc:
\tTITLE: Other
CD-TEXT for Track  1:
\tTITLE: Other One
"""


def test_cdtext_first_language_only():
    found = cdtext.parse_cd_info(CD_INFO)
    assert found.tracks == ['Song One', 'Song Two', 'Song Three']
    assert (found.artist, found.title) == ('The Band', 'Disc Title')
    assert cdtext.parse_cd_info('CD-ROM Track List (1 - 3)\n') is None


def test_cdtext_retries_without_new_flags():
    calls = []

    class P:
        def __init__(self, rc, out):
            self.returncode, self.stdout = rc, out

    def run(cmd, **kw):
        calls.append(cmd)
        return P(1, '') if '--no-header' in cmd else P(0, CD_INFO)
    found = cdtext.make_lookup('/bin/cd-info', '/dev/sr0', run)(TOC)
    assert found.source == 'cdtext'
    assert calls[1] == ['/bin/cd-info', '-C', '/dev/sr0']
    with pytest.raises(LookupFailed, match='cd-info not installed'):
        cdtext.make_lookup(None)(TOC)


def test_identify_falls_through_in_order():
    def down(toc):
        raise LookupFailed('unreachable')

    def short(toc):
        return Lookup('cdtext', ['only one'])
    found = identify(TOC, musicbrainz=down, cdtext=short)
    assert found.source == 'cdtext'
    assert found.tracks == ['only one', 'Track 2', 'Track 3']
    assert found.notes[0] == 'MusicBrainz: unreachable'
    assert 'CD-TEXT listed 1 tracks but the disc has 3' in found.notes[-1]

    found = identify(TOC, musicbrainz=lambda t: None, cdtext=lambda t: None)
    assert found.source == 'none'
    assert found.tracks == ['Track 1', 'Track 2', 'Track 3']
    assert found.notes == ['MusicBrainz: nothing found for this disc',
                           'CD-TEXT: nothing found for this disc',
                           'Using numbered placeholder titles']

    found = identify(TOC, musicbrainz=down, cdtext=None, offline=True)
    assert found.notes == ['Using numbered placeholder titles']


def test_draft_multi_disc_and_markup_titles():
    d1 = Lookup('musicbrainz', ['*69', '~Intro~', '  Spaced   out '],
                artist='Band', title='Album')
    d2 = Lookup('musicbrainz', ['x', ''], artist='Band', title='Album II')
    text = draft([(TOC, d1), (OTHER, d2)])
    assert text == (f'~discid {TOC.discid}\n~r Band\n~a Album\n\n'
                    '69\nIntro~\nSpaced out\n'
                    f'~~~\n~discid {OTHER.discid}\n~a Album II\n\nx\nTrack 2\n')
    assert any('removed a leading "*"' in n for n in d1.notes)
    album = catalog.parse(text, 'Rock/Band/Album')
    assert [d.track_count for d in album.discs] == [3, 2]
    assert album.directives == [(1, '~discid', TOC.discid),
                                (2, '~discid', OTHER.discid)]
    assert album.tracks[3].album == 'Album II'
    assert draft([(TOC, d1)], meta=False).startswith(
        f'~discid {TOC.discid}\n69\n')


def test_legacy_parser_reads_drafts_the_same_way():
    """A draft with ~discid lines means the same to the legacy code."""
    from test_catalog_characterization import serialize
    from discjockey.legacy import rip as legacy
    d1 = Lookup('musicbrainz', ['a', 'b', 'c'], artist='Band', title='Al')
    d2 = Lookup('musicbrainz', ['d', 'e'], artist='Band', title='Al')
    text = draft([(TOC, d1), (OTHER, d2)])
    bare = ''.join(l for l in text.splitlines(True)
                   if not l.startswith('~discid'))
    path = 'Rock/Band/Album'
    assert serialize(legacy.make_playlists('Album', text.splitlines(True),
                                           path, '.flac')) == \
        serialize(legacy.make_playlists('Album', bare.splitlines(True),
                                        path, '.flac'))
