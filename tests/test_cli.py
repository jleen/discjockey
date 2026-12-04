import importlib.util
import io
import os
import subprocess

import pytest

from conftest import console_script

from discjockey import cli, dj, doctor, tools
from discjockey.config import Config


def run_dj(*args, env=None, **kwargs):
    return subprocess.run([console_script('dj'), *args], capture_output=True,
                          text=True, env=env, **kwargs)


def test_help():
    r = run_dj('--help')
    assert r.returncode == 0
    for word in ['config', 'doctor', 'audit', 'transcode']:
        assert word in r.stdout


def test_winrip_is_kept_but_isolated():
    """winrip is frozen and untested: just check it still compiles and that
    nothing else in the package imports it."""
    import pathlib
    import py_compile
    pkg = pathlib.Path(dj.__file__).parent
    for f in (pkg / 'winrip').glob('*.py'):
        py_compile.compile(str(f), doraise=True)
    import re
    imports = re.compile(r'^\s*(from|import)\s+\S*winrip', re.M)
    for f in pkg.rglob('*.py'):
        if 'winrip' not in f.parts:
            assert not imports.search(f.read_text(encoding='utf-8')), f


def test_config_show_and_bad_config(tmp_path):
    cfg = tmp_path / 'c.toml'
    cfg.write_text('[paths]\nmusic = "/m"\n')
    env = dict(os.environ, DJ_CONFIG=str(cfg))
    r = run_dj('config', 'show', env=env)
    assert r.returncode == 0 and '/m' in r.stdout

    cfg.write_text('[rip]\nengine = 3\n')
    r = run_dj('config', 'show', env=env)
    assert r.returncode == 2 and 'config error' in r.stderr


def test_migrate_write_refuses_overwrite(tmp_path):
    djrc = tmp_path / 'djrc'
    djrc.write_text('[Paths]\ncatalog = /c\nmusic = /m\n')
    cfg = tmp_path / 'new' / 'config.toml'
    env = dict(os.environ, DJ_CONFIG=str(cfg))
    r = run_dj('config', 'migrate', '--djrc', str(djrc), '--write', env=env)
    assert r.returncode == 0, r.stderr
    assert 'catalog = "/c"' in cfg.read_text()
    r = run_dj('config', 'migrate', '--djrc', str(djrc), '--write', env=env)
    assert r.returncode == 1 and 'not overwriting' in r.stderr


def test_audit_requires_catalog(tmp_path):
    env = dict(os.environ, DJ_CONFIG=str(tmp_path / 'none.toml'))
    env.pop('DJ_PATHS_CATALOG', None)
    r = run_dj('audit', env=env)
    assert r.returncode == 2 and 'paths.catalog is not set' in r.stderr


def make_exe(directory, name, script='#!/bin/sh\nexit 0\n'):
    path = directory / name
    path.write_text(script)
    path.chmod(0o755)
    return path


def test_tool_lookup_order(tmp_path, monkeypatch):
    bin1, bin2 = tmp_path / 'bin1', tmp_path / 'bin2'
    bin1.mkdir(), bin2.mkdir()
    make_exe(bin2, 'cd-paranoia')
    monkeypatch.setenv('PATH', str(bin1))
    monkeypatch.setattr(tools, 'EXTRA_DIRS', [])
    cfg = Config.load(tmp_path / 'none.toml', env={})
    assert tools.find('cd-paranoia', cfg, extra_dirs=[]) is None
    assert tools.find('cd-paranoia', cfg, extra_dirs=[str(bin2)]) == \
        str(bin2 / 'cd-paranoia')
    monkeypatch.setenv('PATH', str(bin2))
    assert tools.ripper(cfg) == ('cd-paranoia', str(bin2 / 'cd-paranoia'))
    make_exe(bin2, 'cdparanoia')
    assert tools.ripper(cfg)[0] == 'cdparanoia'

    pinned = Config.load(tmp_path / 'none.toml',
                         overrides={'rip.engine': 'cd-paranoia'}, env={})
    assert tools.ripper(pinned)[0] == 'cd-paranoia'

    override = Config.load(tmp_path / 'none.toml', env={
        'DJ_TOOLS_FLAC': str(tmp_path / 'nope')})
    assert tools.find('flac', override) is None
    with pytest.raises(tools.ToolError, match='not an executable'):
        tools.require('flac', override)


def test_doctor_reports_and_fails_without_paths(tmp_path, monkeypatch):
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    make_exe(bindir, 'cdparanoia',
             '#!/bin/sh\necho "cdparanoia III release 10.2" >&2\n')
    make_exe(bindir, 'flac', '#!/bin/sh\necho "flac 1.4.3"\n')
    monkeypatch.setenv('PATH', str(bindir))
    monkeypatch.setattr(tools, 'EXTRA_DIRS', [])
    cfg = Config.load(tmp_path / 'none.toml', env={}, overrides={
        'paths.staging': str(tmp_path / 'staging')})
    out = io.StringIO()
    code = doctor.doctor(cfg, out=out)
    text = out.getvalue()
    assert code == 1
    assert 'paths.music: not set' in text
    assert 'cdparanoia III release 10.2' in text
    assert 'flac 1.4.3' in text

    (tmp_path / 'music').mkdir(), (tmp_path / 'catalog').mkdir()
    cfg = Config.load(tmp_path / 'none.toml', env={}, overrides={
        'paths.staging': str(tmp_path / 'staging'),
        'paths.music': str(tmp_path / 'music'),
        'paths.catalog': str(tmp_path / 'catalog')})
    checks = {c.label: c for c in doctor.run_checks(cfg)}
    assert checks['paths.music'].status == doctor.OK
    assert checks['ripper'].status == doctor.OK


def test_global_options_before_or_after_command(tmp_path):
    env = dict(os.environ, DJ_CONFIG=str(tmp_path / 'none.toml'))
    for args in [('--music', '/mm', 'config', 'show'),
                 ('config', 'show', '--music', '/mm'),
                 ('config', '--set', 'paths.music=/mm', 'show')]:
        r = run_dj(*args, env=env)
        assert r.returncode == 0, (args, r.stderr)
        assert '/mm' in r.stdout and '[command line]' in r.stdout, args
