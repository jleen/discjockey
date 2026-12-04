"""The publish progress meter."""

import io

from discjockey.ripper.ui import CopyMeter, fmt_bytes, fmt_seconds


class TTY(io.StringIO):
    def isatty(self):
        return True


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_formatting():
    assert fmt_bytes(512) == '512 B'
    assert fmt_bytes(1_500_000) == '1.5 MB'
    assert fmt_bytes(2_340_000_000) == '2.3 GB'
    assert fmt_seconds(75) == '1:15' and fmt_seconds(3725) == '1:02:05'


def test_live_bar_rate_and_eta():
    out, clock = TTY(), Clock()
    m = CopyMeter(out, clock)
    m.start(2, 40_000_000)
    m.file('1 One.flac', 1)
    clock.t += 2
    m.bytes(20_000_000)                       # 10 MB/s, 20 MB to go
    line = m.line()
    assert '50%' in line and '20.0 MB of 40.0 MB' in line
    assert '10.0 MB/s' in line and '0:02 left' in line
    assert 'file 1/2' in line
    clock.t += 0.01
    m.bytes(1)                                # throttled: no redraw
    assert out.getvalue().count('\r') == 2
    m.done()
    assert out.getvalue().endswith('\n')
    assert m.summary() == '20.0 MB in 0:02, 10.0 MB/s'


def test_not_a_tty_prints_one_line_per_file():
    out = io.StringIO()
    m = CopyMeter(out, Clock())
    m.start(2, 10)
    m.file('1 One.flac', 1)
    m.bytes(10)
    m.file('2 Two.flac', 2)
    m.done()
    assert out.getvalue() == '  [1/2] 1 One.flac\n  [2/2] 2 Two.flac\n'


def test_nothing_copied_has_no_summary():
    m = CopyMeter(io.StringIO(), Clock())
    m.start(3, 0)
    assert m.summary() is None
    assert '100%' in m.line()
