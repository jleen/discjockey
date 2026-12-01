"""transcode.py is frozen: it works, and the overhaul must not touch it.

If this test fails, someone edited transcode.py. That should only ever happen
as a deliberate, reviewed decision — in which case update the hash here in the
same commit, and say why in the commit message.
"""

import hashlib
from pathlib import Path

TRANSCODE = Path(__file__).parent.parent / 'discjockey' / 'transcode.py'
FROZEN_SHA256 = '5b1313d5da81b7ffb6fe63569d30354c9d97fa6bc65ea7d48b778f0381018fba'


def test_transcode_is_unchanged():
    digest = hashlib.sha256(TRANSCODE.read_bytes()).hexdigest()
    assert digest == FROZEN_SHA256, 'discjockey/transcode.py has been modified'


def test_transcode_imports_nothing_from_package():
    """transcode must stay independent of the rest of discjockey."""
    source = TRANSCODE.read_text(encoding='utf-8')
    assert 'from discjockey' not in source
    assert 'from .' not in source
    assert 'import discjockey' not in source
