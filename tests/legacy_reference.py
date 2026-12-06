"""A frozen copy of the pure catalog functions from the original rip.py,
kept as the reference the new catalog module is tested against (the
original now lives, unmaintained, in discjockey/winrip/). Do not edit:
these tests exist to prove the new code names files exactly as this did.
"""


import os
import unicodedata
import uuid


playlist_extension = '.m3u'

DISC_DELIMITER = uuid.uuid4()
SKIPPED_TRACK = uuid.uuid4()


def make_set_filename(name, num, max_track, max_set):
    return (make_track_filename(name, 0, num, max_track, max_set)
            + playlist_extension)


def make_track_filename(name, track_num, set_num, max_track, max_set):
    slen = '%d' % len('%d' % max_set)
    tlen = '%d' % len('%d' % max_track)
    if max_track == 0:
        return ('%0' + slen + 'd %s') % (set_num, name)
    else:
        fmt = '%0' + slen + 'd.%0' + tlen + 'd %s'
        return fmt % (set_num, track_num, name)


def sanitize_filename(filename):
    """Given a candidate filename, replace all bad characters with wholesome
    characters."""

    filename = filename.replace('"', "'")
    filename = filename.replace('/', ' - ')
    filename = filename.replace(':', ' -')
    filename = filename.replace('?', '~')
    filename = filename.replace('*', '-')

    return filename


def make_playlists(master_name, track_list, album_path, track_extension):
    """Given an album spec, returns a data structure containing all
    the playlists to generate, including the master playlist containing all
    tracks."""

    set_name = None
    track_num = 0
    set_num = 0

    master_set = {
        'set_name': master_name,
        'set_num': 0,
        'tracks': []
    }
    sets = [master_set]
    max_track = 0

    current_set = None

    # Get some default metadata from the album pathname.
    (genre, artist, album) = dissect_track_path(album_path)

    # Generate an array of all track data.  Each entry is either DISC_DELIMITER
    # or a list [name, track number within its set, set number].  Also generate
    # a separate array (in the same format) for each individual sub-playlist.
    for line in track_list:
        line = line.strip()

        if line.startswith('~~~'):
            # We care about disc boundaries because we want to use the track
            # count as a way to detect if the wrong disc is inserted.
            master_set['tracks'].append(DISC_DELIMITER)

        elif line.startswith('---'):
            # We need to remember if the catalog entry tells us to skip a
            # track,
            # so we won't rip it.
            # TODO(jleen): Should we also end the current trackset?
            master_set['tracks'].append(SKIPPED_TRACK)

        elif line.startswith('*'):
            # This is the beginning of a new trackset.
            set_name = sanitize_filename(line[1:].strip())
            set_num += 1
            track_num = 0
            current_set = {
                'set_name': set_name,
                'set_num': set_num,
                'tracks': []
            }
            sets.append(current_set)

        elif line.startswith('~'):
            # Metadata!
            [code, value] = line.split(' ', 1)
            if code == '~g':
                genre = value
            if code == '~a':
                album = value
            if code == '~r':
                artist = value

        elif line == "":
            # Blank line.  End the current trackset, if we were working on one.
            set_name = None
            current_set = None

        else:
            # A track entry.  Add it to the master trackset, and also the
            # current trackset if we're working on one.
            track_name = sanitize_filename(line)
            if current_set is None:
                track_num = 0
                set_num += 1
            else:
                track_num += 1
                max_track = max(max_track, track_num)

            track = {
                'track_name': track_name,
                'track_num': track_num,
                'set_num': set_num,
                'genre': genre,
                'artist': artist,
                'album': album,
                'title': line,
                'set': set_name
            }
            master_set['tracks'].append(track)
            if current_set is not None:
                current_set['tracks'].append(track)

    max_set = set_num

    # Generate a filename for each playlist.  We couldn't do this earlier,
    # because we need the track count for each set in order to determine the
    # number of leading zeroes in the numerical part of the filename.
    for trackset in sets:
        trackset['filename'] = make_set_filename(
                trackset['set_name'], trackset['set_num'], max_track, max_set)

    # Generate a filename for each track by combining its set and track number
    # with its name.  Again, we couldn't do this earlier, because we need the
    # track count.
    #
    # We take advantage of the fact that the non-master tracksets consist of
    # references to the same data structures that are also in the master
    # trackset, so we only have to traverse the master trackset.
    for track in master_set['tracks']:
        if not is_metatrack(track):
            track['filename'] = make_track_filename(
                    track['track_name'], track['track_num'],
                    track['set_num'], max_track, max_set) + track_extension

    return sets


def is_metatrack(track_name):
    return track_name == DISC_DELIMITER or track_name == SKIPPED_TRACK


def write_playlists(playlists, album_path='', dry_run=False, rename=False):
    if not dry_run and not rename and album_path:
        os.makedirs(album_path)
    for playlist in playlists:
        path = os.path.join(album_path, playlist['filename'])
        if not dry_run:
            if rename and os.path.exists(path):
                os.remove(path)
            with open(path, 'w', encoding='UTF-8') as f:
                for track in playlist['tracks']:
                    if not is_metatrack(track):
                        f.write(track['filename'] + '\n')
        else:
            print(f'Would write playlist {path} with tracks:')
            for track in playlist['tracks']:
                if not is_metatrack(track):
                    print(f'   {track["filename"]}')


def divide_tracks_by_disc(tracks):
    track_sets = []
    current_tracks = []
    for track in tracks:
        if track == DISC_DELIMITER:
            track_sets.append(current_tracks)
            current_tracks = []
        else:
            current_tracks.append(track)
    track_sets.append(current_tracks)
    return track_sets


def dissect_track_path(track_path):
    comps = track_path.split(os.path.sep)
    if len(comps) < 3:
        raise Exception(
                'Album path %s should be Genre/Collection/Album or deeper'
                % track_path)
    return comps[0], comps[-2], comps[-1]
