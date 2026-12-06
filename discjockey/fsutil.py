"""Small filesystem helpers for crash-safe writes.

The pattern everywhere: write to a temporary name in the same directory,
flush and fsync, then rename over the final name. A rename within one
directory is atomic, also on SMB, so readers (and transcode) only ever see
complete files.

Temporary files in the music library are dotfiles starting with `.dj-`:
transcode ignores dotfiles, and the prefix lets us clean up our own
leftovers without touching anything else.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

TEMP_PREFIX = '.dj-'
COPY_CHUNK = 1024 * 1024


def fsync_path(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def fsync_dir(path):
    try:
        fsync_path(path)
    except OSError:
        pass  # not supported on every filesystem (e.g. some SMB mounts)


def temp_name(final: Path, tag='partial') -> Path:
    return final.with_name(f'{TEMP_PREFIX}{tag}-{final.name}')


def atomic_write_text(path, text, tmp=None):
    path = Path(path)
    tmp = Path(tmp) if tmp else temp_name(path)
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        _unlink_quietly(tmp)
        raise
    fsync_dir(path.parent)


def atomic_copy(src, dest, on_bytes=None):
    """Copy src to dest via a temporary name; dest appears complete or not
    at all. `on_bytes(n)` is called after each chunk is written."""
    dest = Path(dest)
    tmp = temp_name(dest)
    try:
        with open(src, 'rb') as fin, open(tmp, 'wb') as fout:
            while chunk := fin.read(COPY_CHUNK):
                fout.write(chunk)
                if on_bytes:
                    on_bytes(len(chunk))
            fout.flush()
            os.fsync(fout.fileno())
        os.replace(tmp, dest)
    except BaseException:
        _unlink_quietly(tmp)
        raise
    fsync_dir(dest.parent)


def clean_temp_files(directory) -> list[str]:
    """Remove our leftover temp files from a directory. Returns names."""
    removed = []
    try:
        names = os.listdir(directory)
    except FileNotFoundError:
        return removed
    for name in names:
        if name.startswith(TEMP_PREFIX + 'partial-'):
            _unlink_quietly(os.path.join(directory, name))
            removed.append(name)
    return removed


def _unlink_quietly(path):
    try:
        os.unlink(path)
    except OSError:
        pass
