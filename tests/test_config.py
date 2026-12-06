import pytest

from discjockey.config import Config, ConfigError, migrate_djrc, show


def write(tmp_path, text):
    path = tmp_path / 'config.toml'
    path.write_text(text, encoding='utf-8')
    return path


def test_defaults_when_no_file(tmp_path):
    c = Config.load(tmp_path / 'missing.toml', env={})
    assert not c.file_found
    assert c['rip.engine'] == 'auto'
    assert c['paths.music'] is None
    assert c.source('rip.engine') == 'default'


def test_precedence_cli_over_env_over_file(tmp_path):
    path = write(tmp_path, '[paths]\nmusic = "/file/music"\n'
                           'catalog = "/file/catalog"\n'
                           '[rip]\nretry_suspect = 5\n')
    env = {'DJ_PATHS_MUSIC': '/env/music', 'DJ_RIP_RETRY_SUSPECT': '7'}
    c = Config.load(path, overrides={'paths.music': '/cli/music'}, env=env)
    assert c['paths.music'] == '/cli/music'
    assert c.source('paths.music') == 'command line'
    assert c['rip.retry_suspect'] == 7
    assert c.source('rip.retry_suspect') == '$DJ_RIP_RETRY_SUSPECT'
    assert c['paths.catalog'] == '/file/catalog'
    assert c.source('paths.catalog') == str(path)


def test_dj_config_env_selects_file(tmp_path):
    path = write(tmp_path, '[paths]\nmusic = "/m"\n')
    c = Config.load(env={'DJ_CONFIG': str(path)})
    assert c['paths.music'] == '/m'


def test_paths_expand_user(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', '/home/someone')
    path = write(tmp_path, '[paths]\ncatalog = "~/Catalog"\n')
    assert Config.load(path, env={})['paths.catalog'] == \
        '/home/someone/Catalog'


def test_lists_from_env_are_comma_separated(tmp_path):
    c = Config.load(tmp_path / 'x', env={
        'DJ_TAGS_PRESERVE': 'REPLAYGAIN_*, ENCODER'})
    assert c['tags.preserve'] == ['REPLAYGAIN_*', 'ENCODER']


def test_tools_table_and_env(tmp_path):
    path = write(tmp_path, '[tools]\nflac = "/opt/flac"\n')
    c = Config.load(path, env={'DJ_TOOLS_CD_PARANOIA': '/x/cd-paranoia'})
    assert c.tool('flac') == '/opt/flac'
    assert c.tool('cd-paranoia') == '/x/cd-paranoia'
    assert c.tool('eject') is None


def test_unknown_key_warns(tmp_path):
    path = write(tmp_path, '[paths]\nmusik = "/typo"\n')
    c = Config.load(path, env={})
    assert any('musik' in w for w in c.warnings)


@pytest.mark.parametrize('text, match', [
    ('[rip]\nretry_suspect = "two"\n', 'should be a int'),
    ('[rip]\nengine = "whipper"\n', 'must be one of'),
    ('[paths\n', 'config.toml'),
])
def test_bad_values_are_errors(tmp_path, text, match):
    with pytest.raises(ConfigError, match=match):
        Config.load(write(tmp_path, text), env={})


def test_bad_env_value_is_error(tmp_path):
    with pytest.raises(ConfigError, match='DJ_RIP_RETRY_SUSPECT'):
        Config.load(tmp_path / 'x', env={'DJ_RIP_RETRY_SUSPECT': 'lots'})


def test_unknown_cli_override_is_error(tmp_path):
    with pytest.raises(ConfigError, match='Unknown setting'):
        Config.load(tmp_path / 'x', overrides={'paths.musik': '/x'}, env={})


def test_require(tmp_path):
    c = Config.load(tmp_path / 'x', env={})
    with pytest.raises(ConfigError, match='DJ_PATHS_CATALOG'):
        c.require('paths.catalog')


def test_show_mentions_sources(tmp_path):
    path = write(tmp_path, '[paths]\nmusic = "/m"\n')
    text = show(Config.load(path, env={}))
    assert f'[{path}]' in text
    assert 'rip.engine' in text and '[default]' in text


def test_migrate_djrc(tmp_path):
    djrc = tmp_path / '.djrc'
    djrc.write_text(
        '[Paths]\ncatalog = /home/me/Catalog\nmusic = server:Music:FLAC\n'
        'scratch = /tmp/x\n'
        '[Binaries]\neditor = vim\ndiscid = /usr/bin/cd-discid\n'
        'flac = /opt/bin/flac\nmetaflac = /opt/bin/metaflac\nlib = /opt/lib\n'
        'rip = wrip.exe\n', encoding='utf-8')
    text = migrate_djrc(djrc)
    migrated = write(tmp_path, text)
    c = Config.load(migrated, env={})
    assert c['paths.catalog'] == '/home/me/Catalog'
    assert c['paths.music'] is None          # old host:share:dir syntax
    assert 'host:share:dir' in text
    assert c['editor.command'] == 'vim'
    assert c.tool('flac') == '/opt/bin/flac'
    assert not c.warnings
    for dropped in ['scratch', 'discid', 'metaflac', 'lib', 'rip']:
        assert dropped in text
