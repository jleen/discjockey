"""Shared test helpers.

Golden files live in tests/golden/. Regenerate them deliberately with
UPDATE_GOLDEN=1; a missing golden file is a test failure, not a silent pass.
"""

import json
import math
import os
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path

import pytest

GOLDEN_DIR = Path(__file__).parent / 'golden'
BIN_DIR = Path(sys.executable).parent


def check_golden(name, data):
    path = GOLDEN_DIR / f'{name}.json'
    text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + '\n'
    if os.environ.get('UPDATE_GOLDEN'):
        path.write_text(text, encoding='utf-8')
        return
    assert path.exists(), f'Missing golden file {path}; run with UPDATE_GOLDEN=1'
    expected = path.read_text(encoding='utf-8')
    assert json.loads(text) == json.loads(expected), (
        f'Output differs from {path}. If the change is intended, '
        're-run with UPDATE_GOLDEN=1 and review the diff.')


def console_script(name):
    """Path to an installed console script (e.g. `dj`) in the active venv."""
    for candidate in (BIN_DIR / name, BIN_DIR / f'{name}.exe'):
        if candidate.exists():
            return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    pytest.fail(f'Console script {name!r} not installed; run `uv sync`')


def require_tools(*tools):
    missing = [t for t in tools if not shutil.which(t)]
    if missing:
        pytest.skip(f'Missing tools: {", ".join(missing)}')


def write_wav(path, seconds=0.25, channels=2, rate=44100, freq=440.0):
    """Write a short sine-wave WAV. Deterministic for a given input."""
    frames = int(seconds * rate)
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        data = bytearray()
        for i in range(frames):
            sample = int(8000 * math.sin(2 * math.pi * freq * i / rate))
            data += struct.pack('<h', sample) * channels
        w.writeframes(bytes(data))


def make_flac(path, tags=None, **wav_args):
    wav = path.with_suffix('.tmp.wav')
    write_wav(wav, **wav_args)
    cmd = ['flac', '-s', '-f', str(wav), '-o', str(path)]
    for key, value in (tags or {}).items():
        cmd += ['-T', f'{key}={value}']
    subprocess.run(cmd, check=True)
    wav.unlink()


def make_ogg(path, tags=None, **wav_args):
    wav = path.with_suffix('.tmp.wav')
    write_wav(wav, **wav_args)
    cmd = ['oggenc', '-Q', str(wav), '-o', str(path)]
    for key, value in (tags or {}).items():
        cmd += ['-c', f'{key}={value}']
    subprocess.run(cmd, check=True)
    wav.unlink()
