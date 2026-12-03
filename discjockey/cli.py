"""The `dj` command line (everything except `dj transcode` and the
not-yet-replaced legacy commands, which dj.py dispatches directly)."""

from __future__ import annotations

import argparse
import sys

from discjockey.config import Config, ConfigError

LEGACY_COMMANDS = {
    'legacy-ident': 'The old ident, for comparison (until cutover)',
    'legacy-intake': 'The old intake, for comparison (until cutover)',
    'legacy-rip': 'The old rip, for comparison (until cutover)',
    'legacy-rename': 'The old rename, for comparison (until cutover)',
    'legacy-catalog': 'The old catalog command, for comparison',
}


def common_options(default):
    """Global options, accepted before or after the command name."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--config', metavar='PATH', default=default,
                        help='config file (default $DJ_CONFIG or '
                             '~/.config/discjockey/config.toml)')
    common.add_argument('--set', metavar='KEY=VALUE', action='append',
                        default=default, help='override a setting, e.g. '
                        '--set paths.music=/Volumes/Music')
    common.add_argument('--music', metavar='DIR', default=default,
                        help='shorthand for --set paths.music=DIR')
    common.add_argument('--catalog', metavar='DIR', default=default,
                        help='shorthand for --set paths.catalog=DIR')
    return common


def build_parser():
    parser = argparse.ArgumentParser(
        prog='dj', description='Manage the music collection.',
        parents=[common_options(None)],
        epilog='Legacy commands (until replaced): ' + ', '.join(
            sorted(LEGACY_COMMANDS)) + '. Also: dj transcode (own flags), '
            'dj beautify (stdin filter).')
    sub_common = common_options(argparse.SUPPRESS)
    sub = parser.add_subparsers(dest='command', metavar='COMMAND')

    p = sub.add_parser('config', parents=[sub_common], help='show or migrate configuration')
    csub = p.add_subparsers(dest='config_command', metavar='ACTION')
    csub.add_parser('show', parents=[sub_common], help='effective settings and where each '
                    'came from')
    csub.add_parser('path', parents=[sub_common], help='print the config file path')
    m = csub.add_parser('migrate', parents=[sub_common], help='convert a legacy ~/.djrc')
    m.add_argument('--djrc', metavar='PATH',
                   help='legacy file (default $DJRC or ~/.djrc)')
    m.add_argument('--write', action='store_true',
                   help='write to the config path (refuses to overwrite)')

    sub.add_parser('doctor', parents=[sub_common], help='check this machine is ready to rip')

    r = sub.add_parser('rip', parents=[sub_common],
                       help='rip an album described by a catalog file into '
                            'the library')
    r.add_argument('album', help='album path, e.g. Rock/Artist/Album')
    r.add_argument('--allow-wrong-length', action='store_true',
                   help='rip even if the disc has a different number of '
                        'tracks than the catalog says')
    r.add_argument('--no-eject', dest='eject', action='store_false')

    rn = sub.add_parser('rename', parents=[sub_common],
                        help='rename and retag an album to match its '
                             'catalog (safely)')
    rn.add_argument('album')
    rn.add_argument('-n', '--dry-run', action='store_true',
                    help='show what would change')
    rn.add_argument('--rollback', action='store_true',
                    help='undo an interrupted rename')
    rn.add_argument('--verify', action='store_true',
                    help='fully decode every file first (slow over SMB)')
    rn.add_argument('--extension', default='.flac')

    c = sub.add_parser('catalog', parents=[sub_common],
                       help='create a catalog file from an album directory')
    c.add_argument('album')
    c.add_argument('--force', action='store_true',
                   help='replace an existing catalog file')
    c.add_argument('--stdout', action='store_true',
                   help='print it instead of writing it')
    c.add_argument('--extension', default='.flac')

    def lookup_options(p):
        p.add_argument('--offline', action='store_true',
                       help="don't ask MusicBrainz (CD-TEXT and "
                            'placeholders only)')
        p.add_argument('--no-meta', dest='meta', action='store_false',
                       help='leave ~r/~a lines out of the draft')

    i = sub.add_parser('ident', parents=[sub_common],
                       help='identify the disc in the drive; with ALBUM, '
                            'write a draft catalog for it')
    i.add_argument('album', nargs='?',
                   help='write the draft to this catalog path (without it: '
                        'just print the draft, write nothing)')
    i.add_argument('discs', nargs='?', type=int, default=1,
                   help='number of discs (default 1)')
    i.add_argument('--force', action='store_true',
                   help='replace an existing catalog file')
    lookup_options(i)

    it = sub.add_parser('intake', parents=[sub_common],
                        help='identify and rip each disc, edit the draft '
                             'catalog, publish')
    it.add_argument('album')
    it.add_argument('discs', nargs='?', type=int, default=1,
                    help='number of discs (default 1)')
    lookup_options(it)

    st = sub.add_parser('stage', parents=[sub_common],
                        help='rip the inserted disc into local staging')
    st.add_argument('--tracks', metavar='LIST',
                    help='only these tracks, e.g. 1,3-5 (default: all)')
    st.add_argument('--no-eject', dest='eject', action='store_false',
                    help="don't eject the disc when done")

    sub.add_parser('eject', parents=[sub_common],
                   help='eject the disc')

    sub.add_parser('status', parents=[sub_common],
                   help='list discs in local staging')

    a = sub.add_parser('audit', parents=[sub_common], help='check catalogs against the parser '
                       'and the music library')
    a.add_argument('paths', nargs='*', metavar='PATH',
                   help='catalog files or subtrees, relative to the catalog '
                        'root (default: everything)')
    a.add_argument('--extension', default='.flac')
    a.add_argument('--no-music', action='store_true',
                   help='only check parsing, not album directories')
    a.add_argument('-v', '--verbose', action='store_true',
                   help='also list OK albums and albums not yet ripped')
    return parser


def load_config(args) -> Config:
    overrides = {}
    for item in args.set or []:
        if '=' not in item:
            raise ConfigError(f'--set expects KEY=VALUE, got {item!r}')
        key, value = item.split('=', 1)
        overrides[key.strip()] = value
    if args.music:
        overrides['paths.music'] = args.music
    if args.catalog:
        overrides['paths.catalog'] = args.catalog
    return Config.load(args.config, overrides)


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    try:
        config = load_config(args)
        return dispatch(args, config, parser)
    except ConfigError as e:
        print(f'dj: config error: {e}', file=sys.stderr)
        return 2


def dispatch(args, config, parser) -> int:
    from discjockey import config as cfg

    if args.command == 'config':
        if args.config_command == 'path':
            print(config.path)
        elif args.config_command == 'migrate':
            djrc = (cfg.Path(args.djrc) if args.djrc
                    else cfg.legacy_djrc_path())
            if not djrc.exists():
                print(f'dj: {djrc} not found', file=sys.stderr)
                return 1
            text = cfg.migrate_djrc(djrc)
            if args.write:
                if config.path.exists():
                    print(f'dj: {config.path} already exists; not '
                          'overwriting. The migrated config is:\n',
                          file=sys.stderr)
                    print(text)
                    return 1
                config.path.parent.mkdir(parents=True, exist_ok=True)
                config.path.write_text(text, encoding='utf-8')
                print(f'Wrote {config.path}. Review it, then run '
                      '`dj doctor`.')
            else:
                print(text)
        else:
            print(cfg.show(config))
        return 0

    if args.command == 'doctor':
        from discjockey.doctor import doctor
        return doctor(config)

    if args.command == 'audit':
        from discjockey.audit import audit
        music = None if args.no_music else config.get('paths.music')
        return audit(config.require('paths.catalog'), music, args.paths,
                     extension=args.extension, verbose=args.verbose)

    if args.command == 'rip':
        from discjockey.ripper.album import rip_album
        return rip_album(config, args.album.strip('/'),
                         allow_wrong_length=args.allow_wrong_length,
                         eject=args.eject)

    if args.command == 'rename':
        from discjockey.library_commands import rename
        return rename(config, args.album.strip('/'), dry_run=args.dry_run,
                      undo=args.rollback, verify=args.verify,
                      extension=args.extension)

    if args.command == 'catalog':
        from discjockey.library_commands import make_catalog
        return make_catalog(config, args.album.strip('/'), force=args.force,
                            to_stdout=args.stdout, extension=args.extension)

    if args.command == 'ident':
        from discjockey import intake
        if args.discs < 1:
            parser.error('discs must be at least 1')
        if not args.album:
            return intake.peek(config, offline=args.offline, meta=args.meta)
        return intake.ident(config, args.album.strip('/'), args.discs,
                            force=args.force, offline=args.offline,
                            meta=args.meta)

    if args.command == 'intake':
        from discjockey import intake
        if args.discs < 1:
            parser.error('discs must be at least 1')
        return intake.intake(config, args.album.strip('/'), args.discs,
                             offline=args.offline, meta=args.meta)

    if args.command == 'eject':
        from discjockey import tools
        from discjockey.ripper.drive import DriveError, open_drive
        try:
            open_drive(config).eject()
        except (DriveError, tools.ToolError, OSError) as e:
            print(f'dj: could not eject: {e}', file=sys.stderr)
            return 1
        return 0

    if args.command == 'stage':
        from discjockey.ripper.commands import stage
        return stage(config, tracks=args.tracks, eject=args.eject)

    if args.command == 'status':
        from discjockey.ripper.commands import status
        return status(config)

    parser.error(f'unknown command {args.command}')
