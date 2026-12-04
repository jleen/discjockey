"""Local staging: ripped-but-unpublished discs, one directory per disc.

    <staging>/<discid>/
        disc.json          state (written atomically)
        01.flac 02.flac …  finished tracks (untagged; tags come at publish)
        *.partial.*        in-progress files; deleted on startup/interrupt

A track is done when disc.json records it *and* its FLAC exists. Every file
is written under a temporary name and renamed into place only once it's
complete and fsynced, so a crash, Ctrl-C or power loss can at worst lose
the track in progress.
"""

from __future__ import annotations

import datetime
import json
import os
from dataclasses import dataclass
from pathlib import Path

from discjockey.ripper.toc import Toc

STATE = 'disc.json'
PARTIAL = '.partial.'
VERSION = 1

OK, SUSPECT = 'ok', 'suspect'


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec='seconds')


def fsync_path(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write_text(path: Path, text: str):
    tmp = path.with_name(path.name + PARTIAL + 'tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    try:
        fsync_path(path.parent)
    except OSError:
        pass  # directory fsync isn't supported everywhere


@dataclass
class StagedDisc:
    dir: Path
    state: dict

    @property
    def discid(self) -> str:
        return self.state['discid']

    @property
    def toc(self) -> Toc:
        return Toc.from_json(self.state['toc'])

    def flac_path(self, track: int) -> Path:
        return self.dir / f'{track:02d}.flac'

    def partial_path(self, track: int, ext: str) -> Path:
        return self.dir / f'{track:02d}{PARTIAL}{ext}'

    def track_state(self, track: int) -> dict | None:
        return self.state['tracks'].get(str(track))

    def is_done(self, track: int) -> bool:
        st = self.track_state(track)
        return bool(st) and self.flac_path(track).is_file()

    def done_tracks(self):
        return [t.number for t in self.toc.tracks if self.is_done(t.number)]

    def pending(self, wanted):
        return [t for t in wanted if not self.is_done(t)]

    def record_track(self, track: int, **info):
        info.setdefault('finished', now())
        self.state['tracks'][str(track)] = info
        self.save()

    def set(self, **fields):
        self.state.update(fields)
        self.save()

    def save(self):
        atomic_write_text(self.dir / STATE,
                          json.dumps(self.state, indent=2, sort_keys=True)
                          + '\n')

    def clean_partials(self):
        for p in self.dir.iterdir():
            if PARTIAL in p.name:
                p.unlink()


class Staging:
    def __init__(self, root):
        self.root = Path(root)

    def disc(self, discid) -> StagedDisc | None:
        path = self.root / discid / STATE
        if not path.exists():
            return None
        with open(path, encoding='utf-8') as f:
            return StagedDisc(path.parent, json.load(f))

    def open(self, toc: Toc, engine: str) -> StagedDisc:
        """Get the staging dir for this disc, creating it if needed, and
        clear any partial files left by an interrupted run."""
        existing = self.disc(toc.discid)
        if existing:
            if existing.state['toc'] != toc.to_json():
                raise ValueError(f'Staged disc {toc.discid} has a different '
                                 'TOC; refusing to mix them')
            existing.clean_partials()
            return existing
        d = self.root / toc.discid
        d.mkdir(parents=True, exist_ok=True)
        disc = StagedDisc(d, {
            'version': VERSION, 'discid': toc.discid, 'toc': toc.to_json(),
            'engine': engine, 'created': now(), 'tracks': {},
        })
        disc.clean_partials()
        disc.save()
        return disc

    def find_bound(self, album_path, disc_number) -> StagedDisc | None:
        """The staged disc recorded as disc `disc_number` of an album."""
        matches = [d for d in self.discs()
                   if d.state.get('album') == album_path
                   and d.state.get('disc_number') == disc_number]
        matches.sort(key=lambda d: d.state.get('bound', ''))
        return matches[-1] if matches else None

    def gc(self, days) -> list[str]:
        """Delete discs that were published more than `days` days ago."""
        import shutil
        removed = []
        cutoff = datetime.datetime.now().astimezone() - \
            datetime.timedelta(days=days)
        for disc in self.discs():
            published = disc.state.get('published')
            if not published:
                continue
            try:
                when = datetime.datetime.fromisoformat(published)
            except ValueError:
                continue
            if when < cutoff:
                shutil.rmtree(disc.dir)
                removed.append(disc.discid)
        return removed

    def discs(self):
        if not self.root.is_dir():
            return []
        out = []
        for d in sorted(self.root.iterdir()):
            if (d / STATE).exists():
                out.append(self.disc(d.name))
        return out
