"""End-to-end golden test for `dj transcode`.

Builds a small master library, runs transcode the way the production cron
does (first pass master -> ogg cache, second pass ogg cache -> per-sigil
cache), and compares a structural manifest of the result to a golden file.
A repeat run must change nothing.

The manifest records, for every cache entry: whether it's a hard link to a
source file (and which), a transcoded Ogg (channels, rate, tags — not bytes,
which vary by encoder version), a playlist (its lines), or a plain file
(sha256).
"""

import hashlib
import os
import subprocess

import pytest

from conftest import check_golden, console_script, make_flac, make_ogg, \
    require_tools

pytestmark = pytest.mark.usefixtures('transcode_tools')

SKIP_CRUFT = []
for d in ['.AppleDouble', '.DS_Store', '.fseventsd', '.Spotlight-V100',
          '.Trashes', '@eadir', '.djcache', '#recycle']:
    SKIP_CRUFT += ['--skip_dir', d]

TOOL_FLAGS = ['--ogg_bin=oggenc', '--oggdec_bin=oggdec',
              '--ogginfo_bin=ogginfo', '--flac_bin=flac', '--lame_bin=lame',
              '--file_bin=file', '--metaflac_bin=metaflac']

KEEP_SIGILS = []
for s in ['.nanobit', '.nanobot', '.mareep', '.dad']:
    KEEP_SIGILS += ['--keep_sigil', s]


@pytest.fixture
def transcode_tools():
    require_tools('flac', 'metaflac', 'oggenc', 'oggdec', 'ogginfo', 'file')


def tags(genre, artist, album, title, n):
    return {'GENRE': genre, 'ARTIST': artist, 'ALBUM': album,
            'TITLE': title, 'TRACKNUMBER': str(n)}


def build_master(root):
    goldberg = root / 'Classical' / 'Bach' / 'Goldberg Variations'
    goldberg.mkdir(parents=True)
    make_flac(goldberg / '1 Aria.flac', channels=1,
              tags=tags('Classical', 'Bach', 'Goldberg Variations', 'Aria', 1))
    make_flac(goldberg / '2 Variatio 1.flac', freq=550.0,
              tags=tags('Classical', 'Bach', 'Goldberg Variations',
                        'Variatio 1', 2))
    (goldberg / '0 Goldberg Variations.m3u').write_text(
        '1 Aria.flac\n2 Variatio 1.flac\n', encoding='utf-8')
    (goldberg / '.nanobit').write_text('')

    album = root / 'Rock' / 'Sigur Rós' / 'Ágætis byrjun'
    album.mkdir(parents=True)
    make_ogg(album / '01 Svefn-g-englar.ogg', freq=330.0,
             tags={'TITLE': 'Svefn-g-englar'})
    (album / '02 Starálfur.mp3').write_bytes(b'not really an mp3')
    (album / 'cover.jpg').write_bytes(b'not really a jpeg')
    (album / '.DS_Store').write_bytes(b'cruft')

    mixed = root / 'Rock' / 'Various' / 'Mixed Bag'
    mixed.mkdir(parents=True)
    make_flac(mixed / '1 Lossless.flac', freq=660.0,
              tags=tags('Rock', 'Various', 'Mixed Bag', 'Lossless', 1))
    (mixed / '2 Lossy.m4a').write_bytes(b'not really an m4a')
    (mixed / '.mareep').write_text('')

    playlists = root / 'Playlists'
    playlists.mkdir()
    (playlists / 'Favorites.m3u').write_text(
        '../Classical/Bach/Goldberg Variations/1 Aria.flac\n'
        '../Rock/Sigur Rós/Ágætis byrjun/01 Svefn-g-englar.ogg\n',
        encoding='utf-8')

    for cruft in ['.AppleDouble', '@eadir', '#recycle']:
        (root / 'Rock' / cruft).mkdir()
        (root / 'Rock' / cruft / 'junk.flac').write_bytes(b'junk')


def seed_stale_cache(cache):
    """Things transcode should clean up."""
    stale_dir = cache / 'Gone Genre' / 'Gone Album'
    stale_dir.mkdir(parents=True)
    (stale_dir / '1 Gone.ogg').write_bytes(b'stale')
    album = cache / 'Rock' / 'Sigur Rós' / 'Ágætis byrjun'
    album.mkdir(parents=True)
    (album / '99 Stale.ogg').write_bytes(b'stale')


def manifest(cache, sources):
    """Describe a cache tree. `sources` maps inode -> label for hard links."""
    from mutagen.oggvorbis import OggVorbis

    out = {}
    for dirpath, dirnames, filenames in os.walk(cache):
        dirnames.sort()
        rel_dir = os.path.relpath(dirpath, cache)
        if not filenames and not dirnames:
            out[rel_dir + '/'] = 'empty dir'
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            rel = os.path.normpath(os.path.join(rel_dir, name))
            st = os.lstat(path)
            if os.path.islink(path):
                out[rel] = {'symlink': os.readlink(path)}
            elif st.st_ino in sources:
                out[rel] = {'hardlink': sources[st.st_ino]}
            elif name.endswith('.m3u'):
                with open(path, encoding='utf-8') as f:
                    out[rel] = {'m3u': f.read().splitlines()}
            elif name.endswith('.ogg'):
                ogg = OggVorbis(path)
                out[rel] = {
                    'ogg': {'channels': ogg.info.channels,
                            'rate': ogg.info.sample_rate,
                            'tags': {k.lower(): v for k, v in
                                     sorted(ogg.tags.items())}}}
            else:
                with open(path, 'rb') as f:
                    out[rel] = {'sha256': hashlib.sha256(f.read()).hexdigest()}
    return out


def inode_labels(*roots):
    labels = {}
    for label, root in roots:
        for dirpath, _, filenames in os.walk(root):
            for name in filenames:
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, root)
                labels[os.lstat(path).st_ino] = f'{label}/{rel}'
    return labels


def snapshot_stat(root):
    """(inode, mtime_ns, size) for every entry, to prove a re-run is a no-op."""
    snap = {}
    for dirpath, _, filenames in os.walk(root):
        for name in filenames:
            path = os.path.join(dirpath, name)
            st = os.lstat(path)
            snap[os.path.relpath(path, root)] = (
                st.st_ino, st.st_mtime_ns, st.st_size)
    return snap


def run_dj_transcode(*args):
    result = subprocess.run([console_script('dj'), 'transcode', *args],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result


def first_pass(music, cache):
    return run_dj_transcode(*TOOL_FLAGS, '--music', str(music),
                            '--cache', str(cache), *SKIP_CRUFT,
                            *KEEP_SIGILS, '--ogg_quality', '5')


def sigil_pass(ogg_cache, cache_root, sigil):
    return run_dj_transcode('--music', str(ogg_cache),
                            '--cache', str(cache_root / sigil),
                            '--sigil', f'.{sigil}')


def test_transcode_golden(tmp_path):
    music = tmp_path / 'music'
    ogg_cache = tmp_path / 'ogg'
    cache_root = tmp_path / 'sigils'
    build_master(music)
    seed_stale_cache(ogg_cache)

    first = first_pass(music, ogg_cache)
    for sigil in ['nanobit', 'mareep', 'dad']:
        sigil_pass(ogg_cache, cache_root, sigil)

    labels = inode_labels(('music', music), ('ogg', ogg_cache))
    result = {
        'first_pass_stdout': sorted(first.stdout.splitlines()),
        'ogg_cache': manifest(ogg_cache, inode_labels(('music', music))),
        'sigil_caches': {
            sigil: manifest(cache_root / sigil, labels)
            for sigil in ['nanobit', 'mareep', 'dad']
            if (cache_root / sigil).exists()},
    }
    check_golden('transcode', result)

    # A second run over an up-to-date cache must change nothing at all.
    before = (snapshot_stat(ogg_cache), snapshot_stat(cache_root))
    rerun = first_pass(music, ogg_cache)
    for sigil in ['nanobit', 'mareep', 'dad']:
        sigil_pass(ogg_cache, cache_root, sigil)
    assert 'Transcoding' not in rerun.stdout
    assert (snapshot_stat(ogg_cache), snapshot_stat(cache_root)) == before
