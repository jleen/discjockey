"""Finding external tools.

A `[tools]` entry in the config wins. Otherwise we look on PATH, then in the
usual package-manager locations (cron and launchd jobs run with a minimal
PATH, and Apple Silicon Homebrew lives in /opt/homebrew).
"""

from __future__ import annotations

import os
import platform
import shutil

MAC = platform.system() == 'Darwin'
LINUX = platform.system() == 'Linux'

EXTRA_DIRS = (['/opt/homebrew/bin', '/usr/local/bin'] if MAC
              else ['/usr/local/bin', '/usr/bin', '/bin'])

RIPPERS = ('cdparanoia', 'cd-paranoia')


class ToolError(Exception):
    pass


def find(name, config=None, extra_dirs=None):
    """Absolute path to tool `name`, or None if it can't be found."""
    override = config.tool(name) if config is not None else None
    if override:
        path = os.path.expanduser(override)
        if os.sep not in path:
            return shutil.which(path)
        return path if os.access(path, os.X_OK) else None
    found = shutil.which(name)
    if found:
        return found
    for d in (EXTRA_DIRS if extra_dirs is None else extra_dirs):
        candidate = os.path.join(d, name)
        if os.access(candidate, os.X_OK) and not os.path.isdir(candidate):
            return candidate
    return None


def require(name, config=None):
    path = find(name, config)
    if not path:
        override = config.tool(name) if config is not None else None
        if override:
            raise ToolError(f'{name}: configured path {override} is not an '
                            'executable')
        raise ToolError(f'{name} not found. {install_hint(name)}')
    return path


def ripper(config):
    """(engine name, path) for the configured CD ripper."""
    engine = config['rip.engine'] if config is not None else 'auto'
    candidates = RIPPERS if engine == 'auto' else (engine,)
    for name in candidates:
        path = find(name, config)
        if path:
            return name, path
    names = ' or '.join(candidates)
    raise ToolError(f'No CD ripper found ({names}). '
                    f'{install_hint(candidates[-1] if MAC else candidates[0])}')


BREW = {'cdparanoia': None, 'cd-paranoia': 'libcdio-paranoia',
        'cd-info': 'libcdio', 'flac': 'flac', 'metaflac': 'flac',
        'oggenc': 'vorbis-tools', 'oggdec': 'vorbis-tools',
        'ogginfo': 'vorbis-tools', 'lame': 'lame'}
APT = {'cdparanoia': 'cdparanoia', 'cd-paranoia': 'cd-paranoia',
       'cd-info': 'libcdio-utils', 'flac': 'flac', 'metaflac': 'flac',
       'oggenc': 'vorbis-tools', 'oggdec': 'vorbis-tools',
       'ogginfo': 'vorbis-tools', 'lame': 'lame', 'eject': 'eject',
       'file': 'file'}


def install_hint(name):
    if MAC:
        pkg = BREW.get(name)
        if name == 'cdparanoia':
            return 'On macOS, use libcdio\'s cd-paranoia: ' \
                   'brew install libcdio-paranoia'
        return f'Install with: brew install {pkg}' if pkg else ''
    pkg = APT.get(name)
    return f'Install with: sudo apt install {pkg}' if pkg else ''
