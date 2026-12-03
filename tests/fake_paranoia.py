"""A stand-in for cdparanoia / cd-paranoia, for tests.

Speaks the same CLI subset the ripper uses (-d DEV, -V, -Q, -e, -w N OUT)
with output formats taken from real captures (tests/fixtures/captures).

Configured by environment:
  FAKE_PARANOIA_DISC   JSON file describing the disc; absent/"empty" means
                       no disc in the drive:
      {"engine": "cdparanoia" | "cd-paranoia",
       "tracks": [[number, begin_lsn, length_sectors], ...],
       "faults": {"3": [ {attempt 1 fault}, {attempt 2 fault}, ... ]}}
    A fault may contain:
      "skips": N         emit N skip events and zero out part of the audio
      "corrections": N   emit N correction events (audio unaffected)
      "exit": CODE       stop partway (at "at", default 0.5) with this status
      "sleep": SECONDS   per sector, to give tests time to interrupt
  FAKE_PARANOIA_STATE  directory for per-track attempt counters
  FAKE_PARANOIA_LOG    file to which each invocation's argv is appended
"""

import array
import json
import os
import struct
import sys
import time

FRAMES_PER_SECTOR = 588
WORDS_PER_SECTOR = 1176

CODES = {'wrote': -2, 'finished': -1, 'read': 0, 'verify': 1, 'jitter': 2,
         'correction': 3, 'scratch': 4, 'scratch repair': 5, 'skip': 6,
         'drift': 7, 'backoff': 8, 'overlap': 9, 'dropped': 10, 'duped': 11,
         'transport error': 12, 'cache error': 13}
LIBCDIO_CODES = dict(CODES, wrote=14, finished=15)

BANNER = {
    'cdparanoia': 'cdparanoia III release 10.2 (September 11, 2008)\n',
    'cd-paranoia': ('cdparanoia III release 10.2 libcdio 2.4.0 '
                    'aarch64-apple-darwin27.0.0\n'
                    '(C) 2001 Monty <monty@xiph.org> and Xiphophorus\n\n'
                    'Report bugs to bug-libcdio@gnu.org\n\n'
                    '405: Option not supported by drive\n'),
}


def pcm(track, sectors):
    """Deterministic stereo 16-bit audio for a track."""
    frames = sectors * FRAMES_PER_SECTOR
    data = array.array('h', bytes(frames * 4))
    seed = track * 7919
    for i in range(frames):
        v = ((seed + i * 37) % 4001) - 2000
        data[2 * i] = v
        data[2 * i + 1] = -v
    if sys.byteorder == 'big':
        data.byteswap()
    return data.tobytes()


def wav_header(nbytes):
    return (b'RIFF' + struct.pack('<I', 36 + nbytes) + b'WAVE'
            + b'fmt ' + struct.pack('<IHHIIHH', 16, 1, 2, 44100,
                                    44100 * 4, 4, 16)
            + b'data' + struct.pack('<I', nbytes))


def msf(sectors):
    m, rem = divmod(sectors, 75 * 60)
    s, f = divmod(rem, 75)
    return f'{m:02d}:{s:02d}.{f:02d}'


def load_disc():
    path = os.environ.get('FAKE_PARANOIA_DISC')
    if not path or not os.path.exists(path):
        return None
    with open(path) as f:
        disc = json.load(f)
    return None if disc.get('empty') else disc


def no_disc(engine):
    sys.stderr.write(BANNER[engine])
    if engine == 'cd-paranoia':
        sys.stderr.write('\nUnable find or access a CD-ROM drive with an '
                         'audio CD in it.\n')
    else:
        sys.stderr.write('\n004: Unable to read table of contents header\n\n'
                         'Unable to open disc.  Is there an audio CD in the '
                         'drive?\n')
    return 1


def query(disc):
    out = [BANNER[disc['engine']], '\n\nTable of contents (audio tracks '
           'only):\ntrack        length               begin        copy pre '
           'ch\n===========================================================\n']
    total = 0
    for n, begin, length in disc['tracks']:
        out.append(f'{n:3d}.  {length:7d} [{msf(length)}]  {begin:7d} '
                   f'[{msf(begin)}]    no   no  2\n')
        total += length
    out.append(f'TOTAL  {total:6d} [{msf(total)}]    (audio only) \n \n')
    sys.stderr.write(''.join(out))
    return 0


def next_attempt(track):
    state = os.environ.get('FAKE_PARANOIA_STATE')
    if not state:
        return 1
    path = os.path.join(state, f'track{track}.attempts')
    n = int(open(path).read()) + 1 if os.path.exists(path) else 1
    with open(path, 'w') as f:
        f.write(str(n))
    return n


def rip(disc, track, out_path):
    engine = disc['engine']
    codes = LIBCDIO_CODES if engine == 'cd-paranoia' else CODES
    tracks = {n: (begin, length) for n, begin, length in disc['tracks']}
    sys.stderr.write('Sending all callbacks to stderr for wrapper script\n')
    sys.stderr.write(BANNER[engine])
    if track not in tracks:
        sys.stderr.write(f'\nTrack #{track} does not exist.\n')
        return 1
    begin, length = tracks[track]
    attempt = next_attempt(track)
    faults = disc.get('faults', {}).get(str(track), [])
    fault = faults[attempt - 1] if attempt <= len(faults) else {}

    def event(name, sector):
        sys.stderr.write(f'##: {codes[name]} [{name}] @ '
                         f'{sector * WORDS_PER_SECTOR}\n')

    sys.stderr.write(f'\nRipping from sector {begin:7d} (track {track:2d} '
                     f'[0:00.00])\n\t  to sector {begin + length - 1:7d} '
                     f'(track {track:2d} [{msf(length - 1)}])\n\n'
                     f'outputting to {out_path}\n\n')
    audio = bytearray(pcm(track, length))
    skips = fault.get('skips', 0)
    if skips:
        audio[len(audio) // 3:len(audio) // 3 + 4 * 588 * skips] = \
            bytes(4 * 588 * skips)
    stop_at = (int(length * fault.get('at', 0.5))
               if 'exit' in fault else None)
    marks = {}
    for name in ('skip', 'correction'):
        for k in range(fault.get(name + 's', 0)):
            marks.setdefault(length * (k + 1) // (fault[name + 's'] + 1),
                             []).append(name)

    sector_bytes = FRAMES_PER_SECTOR * 4
    with open(out_path, 'wb') as out:
        out.write(wav_header(len(audio)))
        for i in range(length):
            if stop_at is not None and i == stop_at:
                out.flush()
                sys.stderr.write('\nUnable to read sector.\n')
                return fault['exit']
            if i % 16 == 0:
                event('read', begin + i)
            for name in marks.get(i, []):
                event(name, begin + i)
            out.write(audio[i * sector_bytes:(i + 1) * sector_bytes])
            event('wrote', begin + i)
            if fault.get('sleep'):
                out.flush()
                sys.stderr.flush()
                time.sleep(fault['sleep'])
    event('finished', begin + length)
    sys.stderr.write('\nDone.\n\n')
    return 0


def main(argv):
    if os.environ.get('FAKE_PARANOIA_LOG'):
        with open(os.environ['FAKE_PARANOIA_LOG'], 'a') as f:
            f.write(json.dumps(argv) + '\n')
    disc = load_disc()
    engine = (disc or {}).get('engine', 'cdparanoia')
    args = list(argv)
    if '-V' in args:
        sys.stderr.write(BANNER[engine])
        return 0
    if '-d' in args:
        i = args.index('-d')
        del args[i:i + 2]
    if '-Q' in args:
        return query(disc) if disc else no_disc(engine)
    if '-w' in args:
        i = args.index('-w')
        track, out_path = int(args[i + 1]), args[i + 2]
        if not disc:
            return no_disc(engine)
        return rip(disc, track, out_path)
    sys.stderr.write(f'fake_paranoia: unsupported arguments {argv}\n')
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
