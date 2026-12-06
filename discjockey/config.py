"""Configuration: one TOML file per machine, with clear precedence.

    command-line flag  >  environment variable  >  config file  >  default

The config file is $DJ_CONFIG if set, else
$XDG_CONFIG_HOME/discjockey/config.toml (~/.config/discjockey/config.toml).
Environment variables are named DJ_<SECTION>_<KEY>, e.g. DJ_PATHS_MUSIC.
Nothing here runs at import time; call Config.load().

transcode does not use this module; it keeps its own flags.
"""

from __future__ import annotations

import configparser
import json
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ENV_PREFIX = 'DJ_'


class ConfigError(Exception):
    pass


def _xdg(var, fallback):
    value = os.environ.get(var)
    return Path(value) if value else Path.home() / fallback


def default_config_path() -> Path:
    return _xdg('XDG_CONFIG_HOME', '.config') / 'discjockey' / 'config.toml'


def default_staging_path() -> Path:
    return (_xdg('XDG_DATA_HOME', '.local/share') / 'discjockey'
            / 'staging')


@dataclass(frozen=True)
class Setting:
    key: str
    kind: str                  # 'path' | 'str' | 'int' | 'list'
    default: Any
    help: str
    choices: tuple = ()


SETTINGS = [
    Setting('paths.music', 'path', None,
            'Root of the FLAC master library (album dirs live here).'),
    Setting('paths.catalog', 'path', None,
            'Root of the catalog files (mirrors the music tree).'),
    Setting('paths.staging', 'path', default_staging_path,
            'Local directory for in-progress rips (not on the network).'),
    Setting('drive.device', 'str', None,
            'CD device. Linux default /dev/cdrom; found automatically on '
            'macOS.'),
    Setting('rip.engine', 'str', 'auto',
            'Ripper: cdparanoia, cd-paranoia (libcdio), or auto '
            '(cdparanoia if installed, else cd-paranoia).',
            choices=('auto', 'cdparanoia', 'cd-paranoia')),
    Setting('rip.retry_suspect', 'int', 2,
            'Times to re-rip a track that had skips before flagging it.'),
    Setting('rip.keep_staging_days', 'int', 14,
            'Days to keep a published disc in staging (for re-publishing).'),
    Setting('tags.preserve', 'list', ['REPLAYGAIN_*'],
            'Tags kept when retagging; everything else not managed by the '
            'catalog is cleared. Glob patterns allowed.'),
    Setting('lookup.musicbrainz_url', 'str', 'https://musicbrainz.org/ws/2',
            'MusicBrainz web service (change only for a mirror).'),
    Setting('editor.command', 'str', None,
            'Editor for catalog drafts. Default $VISUAL, $EDITOR, then vi.'),
]
SETTINGS_BY_KEY = {s.key: s for s in SETTINGS}

# [tools] is an open table: tools.<name> = path overrides PATH lookup.
TOOLS_SECTION = 'tools'


def _env_name(key: str) -> str:
    return ENV_PREFIX + key.upper().replace('.', '_').replace('-', '_')


@dataclass
class Config:
    values: dict[str, Any]
    sources: dict[str, str]
    path: Path
    file_found: bool
    warnings: list[str] = field(default_factory=list)

    def __getitem__(self, key):
        return self.values[key]

    def get(self, key, default=None):
        return self.values.get(key, default)

    def source(self, key) -> str:
        return self.sources.get(key, 'default')

    def tool(self, name) -> str | None:
        """Configured override for an external tool, if any."""
        return self.values.get(f'{TOOLS_SECTION}.{name}')

    def require(self, key):
        value = self.values.get(key)
        if value is None:
            raise ConfigError(
                f'{key} is not set. Set it in {self.path}, with '
                f'{_env_name(key)}, or on the command line.')
        return value

    @classmethod
    def load(cls, path=None, overrides=None, env=None) -> Config:
        """Load config. `overrides` maps dotted keys to command-line values
        (strings are coerced like environment variables)."""
        env = os.environ if env is None else env
        if path is None and env.get('DJ_CONFIG'):
            path = env['DJ_CONFIG']
        path = Path(path).expanduser() if path else default_config_path()

        values, sources, warnings = {}, {}, []
        for s in SETTINGS:
            values[s.key] = s.default() if callable(s.default) else s.default

        file_found = path.exists()
        if file_found:
            try:
                with open(path, 'rb') as f:
                    data = tomllib.load(f)
            except tomllib.TOMLDecodeError as e:
                raise ConfigError(f'{path}: {e}') from e
            for key, value in _flatten(data):
                setting = SETTINGS_BY_KEY.get(key)
                if setting is None and not key.startswith(
                        TOOLS_SECTION + '.'):
                    warnings.append(f'{path}: unknown setting {key!r}')
                    continue
                values[key] = _check(key, setting, value, str(path))
                sources[key] = str(path)

        tool_keys = [k for k in values if k.startswith(TOOLS_SECTION + '.')]
        for key in [s.key for s in SETTINGS] + tool_keys:
            name = _env_name(key)
            if name in env:
                setting = SETTINGS_BY_KEY.get(key)
                values[key] = _coerce(key, setting, env[name], name)
                sources[key] = f'${name}'
        # Tool overrides can also come purely from the environment.
        for name, raw in env.items():
            if name.startswith(_env_name(TOOLS_SECTION) + '_'):
                tool = name[len(_env_name(TOOLS_SECTION)) + 1:].lower() \
                    .replace('_', '-')
                key = f'{TOOLS_SECTION}.{tool}'
                if key not in sources:
                    values[key] = _coerce(key, None, raw, name)
                    sources[key] = f'${name}'

        for key, raw in (overrides or {}).items():
            if raw is None:
                continue
            setting = SETTINGS_BY_KEY.get(key)
            if setting is None and not key.startswith(TOOLS_SECTION + '.'):
                raise ConfigError(f'Unknown setting {key!r}')
            values[key] = (_coerce(key, setting, raw, 'command line')
                           if isinstance(raw, str)
                           else _check(key, setting, raw, 'command line'))
            sources[key] = 'command line'

        return cls(values, sources, path, file_found, warnings)


def _flatten(data, prefix=''):
    for k, v in data.items():
        key = f'{prefix}{k}'
        if isinstance(v, dict):
            yield from _flatten(v, key + '.')
        else:
            yield key, v


def _check(key, setting, value, origin):
    kind = setting.kind if setting else 'path'
    ok = {'path': str, 'str': str, 'int': int, 'list': list}[kind]
    if not isinstance(value, ok) or (kind == 'int' and
                                     isinstance(value, bool)):
        raise ConfigError(f'{origin}: {key} should be a {kind}, '
                          f'got {value!r}')
    if kind == 'list' and not all(isinstance(v, str) for v in value):
        raise ConfigError(f'{origin}: {key} should be a list of strings')
    if setting and setting.choices and value not in setting.choices:
        raise ConfigError(f'{origin}: {key} must be one of '
                          f'{", ".join(setting.choices)}; got {value!r}')
    if kind == 'path':
        value = str(Path(value).expanduser())
    return value


def _coerce(key, setting, raw: str, origin):
    kind = setting.kind if setting else 'path'
    if kind == 'int':
        try:
            value = int(raw)
        except ValueError:
            raise ConfigError(f'{origin}: {key} should be an integer, '
                              f'got {raw!r}') from None
    elif kind == 'list':
        value = [part.strip() for part in raw.split(',') if part.strip()]
    else:
        value = raw
    return _check(key, setting, value, origin)


def format_value(value) -> str:
    if value is None:
        return '(unset)'
    if isinstance(value, list):
        return ', '.join(value) if value else '(empty)'
    return str(value)


def show(config: Config) -> str:
    lines = [f'# Config file: {config.path}'
             + ('' if config.file_found else ' (not found; using defaults)')]
    keys = [s.key for s in SETTINGS] + sorted(
        k for k in config.values if k.startswith(TOOLS_SECTION + '.'))
    width = max(len(k) for k in keys)
    shown = {k: format_value(config.values[k]) for k in keys}
    vwidth = min(max(len(v) for v in shown.values()), 48)
    for key in keys:
        lines.append(f'{key:<{width}}  {shown[key]:<{vwidth}}  '
                     f'[{config.source(key)}]')
    for w in config.warnings:
        lines.append(f'warning: {w}')
    return '\n'.join(lines)


#
# Migration from the legacy ~/.djrc
#

def legacy_djrc_path(env=None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get('DJRC', os.path.expanduser('~/.djrc')))


def migrate_djrc(djrc: Path) -> str:
    """Translate a legacy .djrc (INI) into config.toml text."""
    ini = configparser.ConfigParser()
    ini.read(djrc)
    notes, sections = [], {}

    def put(section, key, value):
        sections.setdefault(section, {})[key] = value

    paths = ini['Paths'] if 'Paths' in ini else {}
    for name in ['music', 'catalog']:
        if name in paths:
            value = paths[name]
            if ':' in value:
                notes.append(f'Paths.{name} = {value!r} uses the old '
                             'host:share:dir syntax, which is no longer '
                             'supported. Set paths.{name} to the mount path.'
                             .replace('{name}', name))
            else:
                put('paths', name, value)
    if 'scratch' in paths:
        notes.append('Paths.scratch was only used by external rippers '
                     '(now winrip only); dropped.')

    binaries = ini['Binaries'] if 'Binaries' in ini else {}
    for key, value in binaries.items():
        if key == 'editor':
            put('editor', 'command', value)
        elif key == 'flac':
            put('tools', 'flac', value)
        elif key in ('rip', 'rip_args', 'ps1_eject'):
            notes.append(f'Binaries.{key} is for the Windows/external '
                         'ripper path (winrip); dropped.')
        elif key == 'discid':
            notes.append('Binaries.discid is no longer needed (the disc '
                         'ID is computed from the TOC); dropped.')
        elif key == 'metaflac':
            notes.append('Binaries.metaflac is no longer needed for '
                         'ripping (tags are written in Python); dropped.')
        elif key == 'lib':
            notes.append('Binaries.lib (LD_LIBRARY_PATH) is no longer '
                         'needed; dropped.')
        else:
            notes.append(f'Binaries.{key} is not recognized; dropped.')

    for section in ini.sections():
        if section not in ('Paths', 'Binaries'):
            notes.append(f'Section [{section}] is not recognized; dropped.')

    out = [f'# Migrated from {djrc}', '']
    for note in notes:
        out.append(f'# NOTE: {note}')
    if notes:
        out.append('')
    for section, items in sections.items():
        out.append(f'[{section}]')
        for key, value in items.items():
            out.append(f'{key} = {toml_value(value)}')
        out.append('')
    return '\n'.join(out)


def toml_value(value) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return '[' + ', '.join(toml_value(v) for v in value) + ']'
    # JSON string escapes are valid TOML basic-string escapes.
    return json.dumps(str(value), ensure_ascii=False)
