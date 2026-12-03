"""`dj rename` and `dj catalog`."""

from __future__ import annotations

import sys
from pathlib import Path

from discjockey import catalog, tools
from discjockey.catalog.fromdir import catalog_from_dir
from discjockey.config import ConfigError
from discjockey.rename import (JOURNAL, RenameError, execute, plan_rename,
                               roll_forward, rollback)
from discjockey.tagging import TagError


def rename(config, album_path, dry_run=False, undo=False, verify=False,
           extension='.flac', out=sys.stdout) -> int:
    err = sys.stderr
    try:
        music_root = config.require('paths.music')
        catalog_root = config.require('paths.catalog')
    except ConfigError as e:
        print(f'dj: {e}', file=err)
        return 2
    album_dir = Path(music_root) / album_path
    preserve = config['tags.preserve']
    try:
        if (album_dir / JOURNAL).exists():
            if undo:
                rollback(album_dir)
                print('Rolled back the interrupted rename: old names, tags '
                      'and playlists restored.', file=out)
                return 0
            if dry_run:
                print('An earlier rename was interrupted; running '
                      '`dj rename` will finish it first.', file=out)
                return 0
            print('Finishing an interrupted rename…', file=out)
            roll_forward(album_dir)
        elif undo:
            print('dj: there is no interrupted rename to roll back',
                  file=err)
            return 1

        album = catalog.parse_file(catalog_root, album_path,
                                   extension=extension)
        flac = tools.require('flac', config) if verify else None
        plan = plan_rename(album, music_root, preserve, extension=extension,
                           verify=verify, flac=flac)
        if plan.empty:
            print(f'{album_path} already matches its catalog.', file=out)
            return 0
        for line in plan.describe():
            print(line, file=out)
        if dry_run:
            print('\n(dry run: nothing changed)', file=out)
            return 0
        execute(plan, preserve)
        print(f'\nDone: {len(plan.moves)} renamed, {len(plan.retag)} '
              f'retagged, {len(plan.write_playlists)} playlists written.',
              file=out)
        return 0
    except (RenameError, catalog.CatalogError, TagError, OSError,
            tools.ToolError) as e:
        print(f'dj: {e}', file=err)
        if (album_dir / JOURNAL).exists():
            print('The rename was interrupted partway. Run `dj rename` '
                  'again to finish it, or `dj rename --rollback` to undo '
                  'it. Either way the files keep their order.', file=err)
        return 1


def make_catalog(config, album_path, force=False, to_stdout=False,
                 extension='.flac', out=sys.stdout) -> int:
    err = sys.stderr
    try:
        music_root = config.require('paths.music')
        catalog_root = config.require('paths.catalog')
    except ConfigError as e:
        print(f'dj: {e}', file=err)
        return 2
    album_dir = Path(music_root) / album_path
    if not album_dir.is_dir():
        print(f'dj: {album_dir} is not a directory', file=err)
        return 1
    try:
        text, warnings = catalog_from_dir(album_dir, album_path, extension)
    except catalog.CatalogError as e:
        print(f'dj: {e}', file=err)
        return 1
    for w in warnings:
        print(f'warning: {w}', file=err)
    if to_stdout:
        out.write(text)
        return 0
    dest = Path(catalog_root) / album_path
    if dest.exists() and not force:
        print(f'dj: {dest} already exists (use --force to replace it, or '
              '--stdout to just print)', file=err)
        return 1
    dest.parent.mkdir(parents=True, exist_ok=True)
    from discjockey.fsutil import atomic_write_text
    atomic_write_text(dest, text)
    print(f'Wrote {dest}', file=out)
    return 0
