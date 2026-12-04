"""Publishing a staged disc into the music library.

For each catalog track on the disc: copy the staged FLAC to a local temp
file, apply the catalog's tags, then copy it into the album directory under
a hidden temporary name, fsync, and rename it into place. Playlists are
replaced the same way. Everything is checked before anything is written.

Idempotent: a destination file with the same audio (STREAMINFO MD5) is left
in place (re-tagged if the catalog changed). A destination file with
*different* audio is a conflict, and nothing is written.

Rip results (ok/suspect, skips, repairs) are recorded in `.dj-rip.json` in
the album directory, so suspect tracks stay visible after staging is
cleaned up. transcode ignores dotfiles.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from discjockey import catalog, tagging
from discjockey.fsutil import atomic_copy, atomic_write_text, clean_temp_files
from discjockey.ripper.staging import StagedDisc, now

RIP_INFO = '.dj-rip.json'


class PublishError(Exception):
    pass


@dataclass
class PublishResult:
    copied: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    retagged: list[str] = field(default_factory=list)
    playlists: list[str] = field(default_factory=list)
    suspect: list[str] = field(default_factory=list)


def read_rip_info(album_dir) -> dict:
    path = Path(album_dir) / RIP_INFO
    if not path.exists():
        return {}
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_rip_info(album_dir, info: dict):
    atomic_write_text(Path(album_dir) / RIP_INFO,
                      json.dumps(info, indent=2, sort_keys=True,
                                 ensure_ascii=False) + '\n')


def write_playlists(album: catalog.Album, album_dir) -> list[str]:
    """Write playlists that are missing or out of date. Returns names
    written. Unchanged playlists are not touched (their mtime matters to
    transcode)."""
    written = []
    for playlist in album.playlists:
        path = Path(album_dir) / playlist.filename
        content = playlist.content()
        if path.exists():
            try:
                if path.read_text(encoding='utf-8') == content:
                    continue
            except (OSError, UnicodeDecodeError):
                pass
        atomic_write_text(path, content)
        written.append(playlist.filename)
    return written


def plan_disc(album: catalog.Album, disc_number: int, staged: StagedDisc,
              album_dir: Path):
    """Check everything up front. Returns [(Track, staged path, dest)]."""
    disc = album.discs[disc_number - 1]
    plan, missing, conflicts = [], [], []
    for track in disc.tracks:
        src = staged.flac_path(track.disc_position)
        if not staged.is_done(track.disc_position):
            missing.append(track.disc_position)
            continue
        dest = album_dir / track.filename
        if dest.exists():
            try:
                same = tagging.audio_md5(dest) == tagging.audio_md5(src)
            except tagging.TagError:
                same = False
            if not same:
                conflicts.append(track.filename)
        plan.append((track, src, dest))
    if missing:
        raise PublishError(f'Disc {disc_number}: track(s) '
                           f'{", ".join(map(str, missing))} are not staged')
    if conflicts:
        raise PublishError(
            f'{album_dir} already has different audio in: '
            + '; '.join(conflicts)
            + '. Nothing was written. Move those files aside (or fix the '
            'catalog) and run again.')
    return plan


def publish_disc(album: catalog.Album, disc_number: int, staged: StagedDisc,
                 music_root, preserve, progress=None,
                 checkpoint=None) -> PublishResult:
    """`progress` (optional) gets .start(files, total_bytes),
    .file(name, index), .bytes(n) and .done()."""
    checkpoint = checkpoint or (lambda point, name: None)
    album_dir = Path(music_root) / album.path
    album_dir.mkdir(parents=True, exist_ok=True)
    clean_temp_files(album_dir)

    plan = plan_disc(album, disc_number, staged, album_dir)
    result = PublishResult()
    rip_info = read_rip_info(album_dir)
    if progress:
        progress.start(len(plan), sum(src.stat().st_size
                                      for _, src, dest in plan
                                      if not dest.exists()))

    for i, (track, src, dest) in enumerate(plan, 1):
        if progress:
            progress.file(track.filename, i)
        tags = track.tags()
        if dest.exists():
            if tagging.write_tags(dest, tags, preserve):
                result.retagged.append(track.filename)
            else:
                result.unchanged.append(track.filename)
        else:
            tmp = staged.partial_path(track.disc_position, 'tagged.flac')
            try:
                shutil.copyfile(src, tmp)
                tagging.write_tags(tmp, tags, preserve)
                checkpoint('tagged', track.filename)
                atomic_copy(tmp, dest,
                            progress.bytes if progress else None)
                checkpoint('copied', track.filename)
            finally:
                if tmp.exists():
                    tmp.unlink()
            result.copied.append(track.filename)
        st = staged.track_state(track.disc_position)
        rip_info[track.filename] = {
            'status': st['status'], 'skips': st.get('skips', 0),
            'repairs': st.get('repairs', 0), 'attempts': st.get('attempts', 1),
            'discid': staged.discid, 'disc': disc_number,
            'track': track.disc_position, 'ripped': st.get('finished'),
            'engine': staged.state.get('engine')}
        if st['status'] == 'suspect':
            result.suspect.append(track.filename)

    if progress:
        progress.done()
    result.playlists = write_playlists(album, album_dir)
    checkpoint('playlists', None)
    write_rip_info(album_dir, rip_info)
    staged.set(published=now(), album=album.path, disc_number=disc_number)
    return result


def disc_is_published(album: catalog.Album, disc_number: int,
                      music_root) -> bool:
    album_dir = Path(music_root) / album.path
    return all((album_dir / t.filename).exists()
               for t in album.discs[disc_number - 1].tracks)


def album_suspects(album: catalog.Album, music_root) -> list[str]:
    info = read_rip_info(Path(music_root) / album.path)
    names = {t.filename for t in album.tracks}
    return sorted(n for n, v in info.items()
                  if n in names and v.get('status') == 'suspect')
