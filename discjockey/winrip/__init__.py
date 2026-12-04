"""winrip: the original rip and rename, kept for ripping on Windows.

Frozen at the overhaul's cutover: preserved, not maintained, not tested,
and imported by nothing else in the package. Cygwin, WSL and the
host:share:dir path syntax were removed; everything else is as it was,
including the ~/.djrc configuration, the external-ripper hook
([Binaries] rip / rip_args, [Paths] scratch) and ps1_eject.

    winrip ALBUM            rip an album described by a catalog file
    winrip --rename ALBUM   rename and retag an album to match its catalog

Run `winrip --help` for the flags.
"""
