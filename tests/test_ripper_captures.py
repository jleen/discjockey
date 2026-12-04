"""The TOC and event parsers, checked against real captured drive output."""

import gzip
import io
import tarfile
from pathlib import Path

import pytest

from discjockey.ripper.paranoia import Paranoia
from discjockey.ripper.toc import parse_query

CAPTURES = Path(__file__).parent / 'fixtures' / 'captures'
DISCID = 'Nq9LsG2KBN6EZ6dYygvaGvso7uY-'

LINUX_T1 = 'tazmily-normal-20261202-194903'
LINUX_T19 = 'tazmily-normal-20261202-211844'
MAC_T19 = 'Emolgabook-cd-paranoia-normal-20261202-214319'


def capture_file(capture, name):
    with tarfile.open(CAPTURES / f'{capture}.tar.gz') as tar:
        names = tar.getnames()
        for candidate in (f'{capture}/{name}', f'{capture}/{name}.gz'):
            if candidate in names:
                data = tar.extractfile(candidate).read()
                if candidate.endswith('.gz'):
                    data = gzip.decompress(data)
                return data.decode('utf-8', errors='replace')
    raise FileNotFoundError(name)


@pytest.mark.parametrize('capture, name', [
    (LINUX_T1, 'disc_cdparanoia_Q.stderr'),
    (MAC_T19, 'disc_paranoia_Q.stderr'),
])
def test_toc_and_discid_from_real_query_output(capture, name):
    toc = parse_query(capture_file(capture, name))
    assert (toc.first, toc.last, len(toc)) == (1, 19, 19)
    assert toc.track(1).begin == 33 and toc.track(1).length == 6467
    assert toc.track(19).length == 19537
    assert toc.discid == DISCID


def replay_ripper(tmp_path, stderr_text, returncode=0):
    log = tmp_path / 'replay.stderr'
    log.write_text(stderr_text)
    script = tmp_path / 'replay-paranoia'
    script.write_text(f'#!/bin/sh\ncat "{log}" >&2\nexit {returncode}\n')
    script.chmod(0o755)
    return Paranoia(str(script))


@pytest.mark.parametrize('capture, track, sectors, expected', [
    (LINUX_T1, 1, 6467, {'read': 540, 'verify': 36, 'overlap': 3,
                         'wrote': 6467, 'finished': 1}),
    (LINUX_T19, 19, 19537, {'read': 1504, 'verify': 122, 'correction': 48,
                            'overlap': 29, 'wrote': 19537, 'finished': 1}),
    (MAC_T19, 19, 19537, {'read': 5858, 'verify': 1122, 'jitter': 2,
                          'overlap': 217, 'wrote': 19537, 'finished': 1}),
])
def test_events_from_real_rips(tmp_path, capture, track, sectors, expected):
    paranoia = replay_ripper(tmp_path, capture_file(capture, 'rip_e.stderr'))
    seen = []
    result = paranoia.rip(track, sectors, tmp_path / 'out.wav',
                          progress=lambda r: seen.append(r.written))
    assert dict(result.events) == expected
    assert result.complete and not result.suspect
    assert result.problem() is None
    assert seen == sorted(seen) and seen[-1] == sectors
    assert result.repairs == expected.get('correction', 0)


def test_signal_death_from_real_capture_is_a_failure(tmp_path):
    paranoia = replay_ripper(tmp_path, capture_file(LINUX_T1, 'sigint.stderr'),
                             returncode=130)
    result = paranoia.rip(1, 6467, tmp_path / 'out.wav')
    assert not result.complete
    assert 'exited with status 130' in result.problem()


def test_bad_track_message_is_reported(tmp_path):
    paranoia = replay_ripper(
        tmp_path, capture_file(LINUX_T1, 'bad_track.stderr'), returncode=1)
    result = paranoia.rip(99, 100, tmp_path / 'out.wav')
    assert 'Track #99 does not exist.' in result.problem()
