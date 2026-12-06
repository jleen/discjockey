"""`dj rename`: make an album directory match its catalog, safely.

The album's FLACs, in sorted order, are matched one-to-one with the
catalog's tracks (that's what makes the order-preserving names work). The
whole change is planned and validated before anything is touched:

  * file count must match the catalog's track count
  * every file must be a readable FLAC (optionally fully decoded: --verify)

Then a journal (.dj-rename.json) is written to the album directory, and:

  1. tags are updated (tags don't affect sort order, so a half-finished
     tag pass changes nothing about which file is which)
  2. every file that changes name moves to a temporary name, then
  3. from its temporary name to its new name (so any renumbering works)
  4. playlists are replaced atomically; stale numbered playlists removed
  5. the journal is deleted

Each step is idempotent and works out where every file is from the journal,
so an interrupted rename finishes when you run `dj rename` again, and
`dj rename --rollback` restores the old names, tags and playlists.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from discjockey import catalog, tagging
from discjockey.fsutil import atomic_write_text, fsync_dir
from discjockey.publish import RIP_INFO, read_rip_info, write_rip_info
from discjockey.ripper.staging import now

JOURNAL = '.dj-rename.json'
OUR_PLAYLIST = re.compile(r'^\d+(\.\d+)? .+\.m3u$')


class RenameError(Exception):
    pass


def nfc(s):
    return unicodedata.normalize('NFC', s)


@dataclass
class Plan:
    album_dir: Path
    moves: list[dict] = field(default_factory=list)     # old, tmp, new
    tags: dict[str, dict] = field(default_factory=dict)  # current name ->
    old_tags: dict[str, dict] = field(default_factory=dict)
    retag: list[str] = field(default_factory=list)
    write_playlists: dict[str, str] = field(default_factory=dict)
    delete_playlists: list[str] = field(default_factory=list)
    old_playlists: dict[str, str] = field(default_factory=dict)

    @property
    def empty(self):
        return not (self.moves or self.retag or self.write_playlists
                    or self.delete_playlists)

    def describe(self) -> list[str]:
        lines = []
        for m in self.moves:
            lines.append(f'rename  {m["old"]}\n     -> {m["new"]}')
        for name in self.retag:
            lines.append(f'retag   {name}')
        for name in self.write_playlists:
            lines.append(f'write   {name}')
        for name in self.delete_playlists:
            lines.append(f'delete  {name}')
        return lines


def album_files(album_dir: Path, extension):
    return sorted(f for f in os.listdir(album_dir)
                  if f.endswith(extension) and not f.startswith('.')
                  and (album_dir / f).is_file())


def plan_rename(album: catalog.Album, music_root, preserve,
                extension='.flac', verify=False, flac=None) -> Plan:
    album_dir = Path(music_root) / album.path
    if not album_dir.is_dir():
        raise RenameError(f'{album_dir} does not exist')
    if (album_dir / JOURNAL).exists():
        raise RenameError('An earlier rename of this album was interrupted. '
                          'Run `dj rename` again to finish it, or '
                          '`dj rename --rollback` to undo it.')
    files = album_files(album_dir, extension)
    tracks = album.tracks
    if len(files) != len(tracks):
        raise RenameError(
            f'The catalog lists {len(tracks)} tracks but {album_dir} has '
            f'{len(files)} {extension} files. Nothing was changed.')

    bad = []
    for name in files:
        try:
            tagging.open_flac(album_dir / name)
        except tagging.TagError as e:
            bad.append(str(e))
            continue
        if verify:
            p = subprocess.run([flac, '-t', '-s', str(album_dir / name)],
                               capture_output=True, text=True,
                               errors='replace')
            if p.returncode != 0:
                bad.append(f'{name}: fails flac -t ({p.stderr.strip()})')
    if bad:
        raise RenameError('Some files are not valid FLACs; nothing was '
                          'changed:\n  ' + '\n  '.join(bad))

    plan = Plan(album_dir)
    new_names = [t.filename for t in tracks]
    if len(set(map(nfc, new_names))) != len(new_names):
        raise RenameError('The catalog produces duplicate filenames')

    for i, (old, track) in enumerate(zip(files, tracks)):
        tags = track.tags()
        plan.tags[old] = tags
        current = tagging.read_tags(album_dir / old)
        plan.old_tags[old] = current
        if tagging.needs_update(album_dir / old, tags, preserve):
            plan.retag.append(track.filename)
        if nfc(old) != nfc(track.filename):
            plan.moves.append({'old': old, 'new': track.filename,
                               'tmp': f'.dj-rename-{i:04d}{extension}'})

    existing = [f for f in os.listdir(album_dir) if f.endswith('.m3u')
                and not f.startswith('.')]
    for name in existing:
        try:
            plan.old_playlists[name] = (album_dir / name).read_text(
                encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            plan.old_playlists[name] = None
    wanted = {p.filename: p.content() for p in album.playlists}
    by_nfc = {nfc(n): n for n in existing}
    for name, content in wanted.items():
        current = by_nfc.get(nfc(name))
        if current is None or plan.old_playlists.get(current) != content \
                or current != name:
            plan.write_playlists[name] = content
    wanted_nfc = {nfc(n) for n in wanted}
    plan.delete_playlists = sorted(
        n for n in existing
        if nfc(n) not in wanted_nfc and OUR_PLAYLIST.match(n))
    # A playlist being rewritten under a differently-normalized name must
    # have its old spelling removed too.
    plan.delete_playlists += sorted(
        by_nfc[nfc(n)] for n in plan.write_playlists
        if nfc(n) in by_nfc and by_nfc[nfc(n)] != n)
    return plan


def _journal(plan: Plan, preserve) -> dict:
    return {
        'version': 1, 'created': now(), 'phase': 'tags',
        'preserve': list(preserve),
        'moves': plan.moves, 'tags': plan.tags, 'old_tags': plan.old_tags,
        'write_playlists': plan.write_playlists,
        'delete_playlists': plan.delete_playlists,
        'old_playlists': plan.old_playlists,
    }


def execute(plan: Plan, preserve, checkpoint=None):
    if plan.empty:
        return
    atomic_write_text(plan.album_dir / JOURNAL,
                      json.dumps(_journal(plan, preserve), indent=2,
                                 ensure_ascii=False))
    roll_forward(plan.album_dir, checkpoint)


PHASES = ('tags', 'stash', 'place', 'finish')


def _load(album_dir: Path) -> dict:
    with open(album_dir / JOURNAL, encoding='utf-8') as f:
        return json.load(f)


def _save(album_dir: Path, j: dict):
    atomic_write_text(album_dir / JOURNAL,
                      json.dumps(j, indent=2, ensure_ascii=False))


def _advance(album_dir, j, phase):
    j['phase'] = phase
    _save(album_dir, j)


def roll_forward(album_dir: Path, checkpoint=None):
    """Finish an interrupted (or just-started) rename.

    The journal's phase says where every file can be: during 'tags' and
    'stash', each moving file is at its old or temporary name; during
    'place', at its temporary or new name. Names can overlap (A->B while
    B->C), so the phase is what keeps this unambiguous.
    """
    checkpoint = checkpoint or (lambda point, name: None)
    j = _load(album_dir)
    phase = j.get('phase', 'tags')

    if phase == 'tags':
        for old, tags in j['tags'].items():
            tagging.write_tags(album_dir / old, tags, j['preserve'])
            checkpoint('tagged', old)
        phase = 'stash'
        _advance(album_dir, j, phase)

    if phase == 'stash':
        for m in j['moves']:
            old, tmp = album_dir / m['old'], album_dir / m['tmp']
            if old.exists() and not tmp.exists():
                os.rename(old, tmp)
                checkpoint('stashed', m['old'])
        fsync_dir(album_dir)
        phase = 'place'
        _advance(album_dir, j, phase)

    if phase == 'place':
        for m in j['moves']:
            tmp, new = album_dir / m['tmp'], album_dir / m['new']
            if tmp.exists():
                if new.exists():
                    raise RenameError(f'{m["new"]} already exists; refusing '
                                      'to overwrite it')
                os.rename(tmp, new)
                checkpoint('placed', m['new'])
        fsync_dir(album_dir)
        phase = 'finish'
        _advance(album_dir, j, phase)

    for name, content in j['write_playlists'].items():
        atomic_write_text(album_dir / name, content)
    for name in j['delete_playlists']:
        try:
            (album_dir / name).unlink()
        except FileNotFoundError:
            pass
    checkpoint('playlists', None)

    _remap_rip_info(album_dir, {m['old']: m['new'] for m in j['moves']},
                    j)
    (album_dir / JOURNAL).unlink()
    fsync_dir(album_dir)


def rollback(album_dir: Path):
    """Undo an interrupted rename: old names, old tags, old playlists."""
    j = _load(album_dir)
    phase = j.get('phase', 'tags')
    if phase in ('place', 'finish'):
        # Placed files sit at their new names; move them back out of the
        # way first (new names never belong to non-moving files).
        for m in j['moves']:
            new, tmp = album_dir / m['new'], album_dir / m['tmp']
            if new.exists() and not tmp.exists():
                os.rename(new, tmp)
        j['phase'] = 'stash'
        _save(album_dir, j)
    for m in j['moves']:
        tmp, old = album_dir / m['tmp'], album_dir / m['old']
        if tmp.exists() and not old.exists():
            os.rename(tmp, old)
    fsync_dir(album_dir)
    j['phase'] = 'tags'
    _save(album_dir, j)
    for old, tags in j['old_tags'].items():
        if (album_dir / old).exists():
            _set_exact_tags(album_dir / old, tags)
    for name in j['write_playlists']:
        if name not in j['old_playlists']:
            try:
                (album_dir / name).unlink()
            except FileNotFoundError:
                pass
    for name, content in j['old_playlists'].items():
        if content is not None:
            atomic_write_text(album_dir / name, content)
    if j.get('rip_info_remapped'):
        _remap_rip_info(album_dir, {m['new']: m['old'] for m in j['moves']},
                        None)
    (album_dir / JOURNAL).unlink()
    fsync_dir(album_dir)


def _set_exact_tags(path, tags: dict[str, list[str]]):
    f = tagging.open_flac(path)
    if f.tags is None:
        f.add_tags()
    f.tags.clear()
    for key, values in tags.items():
        for value in values:
            f.tags.append((key, value))
    f.save()


def _remap_rip_info(album_dir, mapping, journal):
    """Rename keys in .dj-rip.json. With a journal, record that it was done
    (so a resumed rename doesn't apply the mapping twice)."""
    if journal is not None:
        if journal.get('rip_info_remapped'):
            return
    if mapping and (Path(album_dir) / RIP_INFO).exists():
        info = read_rip_info(album_dir)
        remapped = {mapping.get(k, k): v for k, v in info.items()}
        if remapped != info:
            write_rip_info(album_dir, remapped)
    if journal is not None:
        journal['rip_info_remapped'] = True
        _save(Path(album_dir), journal)
