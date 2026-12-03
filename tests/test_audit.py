import io

from discjockey import catalog
from discjockey.audit import audit, audit_one

CATALOG = '~r Artist\n\nOne\n* Suite\nA\nB\n'
ALBUM = 'Rock/Artist/Album'


def setup(tmp_path, text=CATALOG, album_files=None):
    cat_root = tmp_path / 'catalog'
    music_root = tmp_path / 'music'
    (cat_root / ALBUM).parent.mkdir(parents=True)
    (cat_root / ALBUM).write_text(text, encoding='utf-8')
    if album_files is not None:
        (music_root / ALBUM).mkdir(parents=True)
        for f in album_files:
            (music_root / ALBUM / f).write_bytes(b'')
    return str(cat_root), str(music_root)


def expected():
    return catalog.parse(CATALOG, ALBUM).expected_files()


def test_ok(tmp_path):
    cat, music = setup(tmp_path, album_files=expected() + ['.DS_Store',
                                                          'cover.jpg'])
    assert audit_one(cat, music, ALBUM, '.flac').status == 'ok'


def test_missing_and_unexpected(tmp_path):
    files = expected()
    files.remove('1.0 One.flac')
    cat, music = setup(tmp_path, album_files=files + ['9.0 Stray.flac'])
    r = audit_one(cat, music, ALBUM, '.flac')
    assert r.status == 'differs'
    assert r.detail == ['missing: 1.0 One.flac', 'unexpected: 9.0 Stray.flac']


def test_unicode_normalization_is_not_a_difference(tmp_path):
    text = 'Café\n'
    files = [f.replace('é', 'é')
             for f in catalog.parse(text, ALBUM).expected_files()]
    cat, music = setup(tmp_path, text, album_files=files)
    assert audit_one(cat, music, ALBUM, '.flac').status == 'ok'


def test_no_album_dir(tmp_path):
    cat, music = setup(tmp_path)
    assert audit_one(cat, music, ALBUM, '.flac').status == 'no-album'


def test_both_parsers_reject(tmp_path):
    cat, music = setup(tmp_path, 'One\n~g\n')
    assert audit_one(cat, music, ALBUM, '.flac').status == 'unparseable'


def test_unreadable(tmp_path):
    cat, music = setup(tmp_path)
    (tmp_path / 'catalog' / ALBUM).write_bytes(b'\xff\xfe bad')
    assert audit_one(cat, music, ALBUM, '.flac').status == 'unreadable'


def test_report_and_exit_code(tmp_path):
    cat, music = setup(tmp_path, album_files=expected())
    (tmp_path / 'catalog' / 'Rock' / 'Artist' / '.hidden').write_text('x')
    out = io.StringIO()
    assert audit(cat, music, out=out) == 0
    assert 'Checked 1 catalog files: 1 ok.' in out.getvalue()


def test_two_level_catalog_is_audited(tmp_path):
    cat_root, music_root = tmp_path / 'catalog', tmp_path / 'music'
    (cat_root / 'Arbitrary').mkdir(parents=True)
    (cat_root / 'Arbitrary' / 'Odd').write_text('One\n', encoding='utf-8')
    (music_root / 'Arbitrary' / 'Odd').mkdir(parents=True)
    for f in ['1 One.flac', '0 Odd.m3u']:
        (music_root / 'Arbitrary' / 'Odd' / f).write_bytes(b'')
    assert audit_one(str(cat_root), str(music_root), 'Arbitrary/Odd',
                     '.flac').status == 'ok'
    (cat_root / 'Loose').write_text('One\n', encoding='utf-8')
    assert audit_one(str(cat_root), str(music_root), 'Loose',
                     '.flac').status == 'unparseable'
