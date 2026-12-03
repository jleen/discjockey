import sys

# Commands still served by the legacy implementation (discjockey/legacy/).
# Each moves to the new CLI as its replacement lands.
LEGACY = ('legacy-ident', 'legacy-intake', 'legacy-catalog',
          'legacy-rename', 'legacy-rip')


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else None

    if cmd == 'transcode':
        # Frozen: dispatch exactly as the original dj.py did. transcode
        # parses the remaining arguments itself and imports nothing else.
        cmd, *sys.argv[1:] = sys.argv[1:]
        from . import transcode
        transcode.transcode()
        return

    if cmd == 'beautify':
        cmd, *sys.argv[1:] = sys.argv[1:]
        from . import beautify
        beautify.cosmetize()
        return

    if cmd in LEGACY:
        # The legacy modules parse sys.argv (minus the command) at import.
        cmd, *sys.argv[1:] = sys.argv[1:]
        if cmd == 'legacy-catalog':
            from .legacy import catalog
            catalog.catalog()
        elif cmd == 'legacy-ident':
            from .legacy import ident
            ident.ident()
        elif cmd == 'legacy-intake':
            from .legacy import fit
            fit.fit()
        elif cmd == 'legacy-rename':
            from .legacy import rip
            rip.rename()
        elif cmd == 'legacy-rip':
            from .legacy import rip
            rip.rip()
        return

    from .cli import main as cli_main
    sys.exit(cli_main(sys.argv[1:]))


if __name__ == '__main__':
    main()
