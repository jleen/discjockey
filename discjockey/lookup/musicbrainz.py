"""MusicBrainz disc lookup over its JSON web service, with timeouts and
retries (the old code, via musicbrainzngs, could hang forever).

One request per disc: /ws/2/discid/<id>?toc=...  MusicBrainz answers with
the releases containing that exact disc ID, or (if there are none) with
releases whose table of contents matches closely, or with a CD stub.
"""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from discjockey.lookup import Lookup, LookupFailed

DEFAULT_URL = 'https://musicbrainz.org/ws/2'
USER_AGENT = ('SaturnValleyDiscJockey/2.0 '
              '( https://github.com/jleen/discjockey )')
TIMEOUT = 15
RETRIES = 4                 # after the first attempt; backoff 1, 2, 4, 8 s
RETRY_STATUS = {429, 500, 502, 503, 504}


class NotFound(Exception):
    pass


def http_get(url, timeout=TIMEOUT):
    """Returns parsed JSON. Raises NotFound for 404, urllib errors else."""
    req = urllib.request.Request(url, headers={
        'User-Agent': USER_AGENT, 'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NotFound() from e
        raise


def fetch_with_retries(url, get=http_get, retries=RETRIES, sleep=time.sleep):
    delay = 1
    for attempt in range(retries + 1):
        try:
            return get(url)
        except NotFound:
            return None
        except urllib.error.HTTPError as e:
            if e.code not in RETRY_STATUS:
                raise LookupFailed(f'MusicBrainz said {e.code} {e.reason}')
            problem = f'{e.code} {e.reason}'
        except (urllib.error.URLError, socket.timeout, TimeoutError,
                ConnectionError, json.JSONDecodeError) as e:
            problem = str(getattr(e, 'reason', None) or e) or type(e).__name__
        if attempt == retries:
            raise LookupFailed(f'unreachable after {retries + 1} tries '
                               f'({problem})')
        sleep(delay)
        delay *= 2


def lookup_url(toc, base=DEFAULT_URL):
    query = urllib.parse.urlencode({
        'toc': toc.musicbrainz_toc, 'inc': 'recordings artist-credits',
        'fmt': 'json'})
    return f'{base.rstrip("/")}/discid/{toc.discid}?{query}'


def credit(artist_credit):
    if not artist_credit:
        return None
    return ''.join(c.get('name', '') + c.get('joinphrase', '')
                   for c in artist_credit).strip() or None


def _titles(medium):
    tracks = sorted(medium.get('tracks') or [],
                    key=lambda t: int(t.get('position', 0)))
    return [t.get('title') or (t.get('recording') or {}).get('title')
            or f'Track {t.get("position")}' for t in tracks]


def parse_response(data, toc) -> Lookup | None:
    if data is None:
        return None
    if 'releases' not in data and 'tracks' in data:          # CD stub
        return Lookup('cdstub', [t.get('title') or '' for t in data['tracks']],
                      artist=data.get('artist') or None,
                      title=data.get('title') or None,
                      notes=['Only a CD stub (unreviewed user submission) '
                             'was found'])
    releases = data.get('releases') or []
    exact = data.get('id') == toc.discid
    for release in releases:
        media = release.get('media') or []
        medium = None
        if exact:
            medium = next((m for m in media
                           if any(d.get('id') == toc.discid
                                  for d in m.get('discs') or [])), None)
        if medium is None:
            medium = next((m for m in media
                           if m.get('track-count') == len(toc)
                           and 'CD' in (m.get('format') or 'CD')), None)
        if medium is None:
            continue
        found = Lookup('musicbrainz' if exact else 'musicbrainz-toc',
                       _titles(medium),
                       artist=credit(release.get('artist-credit')),
                       title=release.get('title'),
                       release=release.get('id'),
                       medium=medium.get('position'), media=len(media))
        if not exact:
            found.notes.append('No exact disc ID match; picked a release '
                               'with a matching table of contents. Check it.')
        if len(releases) > 1:
            found.notes.append(f'{len(releases)} releases match; used the '
                               f'first ({release.get("id")})')
        return found
    return None


def make_lookup(base=DEFAULT_URL, get=http_get, sleep=time.sleep):
    def lookup(toc):
        return parse_response(
            fetch_with_retries(lookup_url(toc, base), get, sleep=sleep), toc)
    return lookup
