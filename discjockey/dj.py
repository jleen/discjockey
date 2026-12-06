import sys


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

    from .cli import main as cli_main
    sys.exit(cli_main(sys.argv[1:]))


if __name__ == '__main__':
    main()
