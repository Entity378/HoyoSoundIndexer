# Wem durations from the header of each wem's biggest copy, cached per game along with the copy's size.
# Reading GI's 430k headers from a cold disk took 45 s, where the cache takes 0.3 s.

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

from src.config import read_cache, write_cache
from src.wwise.wem import HEADER_BYTES, wem_duration_ms

CACHE_KIND = "durations"
# A cold read waits on the disk, which serves a few parallel reads faster.
_READ_WORKERS = 4
_CACHE_FORMAT = 1
# What a wem without a duration is kept as, so it is not read again on the next scan.
_NO_DURATION = -1


def read_durations(index, game, progress=None, cancel=None):
    cached = {}
    document = read_cache(CACHE_KIND, game)
    if document is not None and document.get("format") == _CACHE_FORMAT:
        flat = document["wems"]
        for wem_id, size, duration_ms in zip(flat[::3], flat[1::3], flat[2::3]):
            cached[wem_id] = (size, duration_ms)

    locations = index.biggest_location_by_wem_id()
    durations = {}
    unread_by_path = defaultdict(list)
    for wem_id, location in locations.items():
        size, duration_ms = cached.get(wem_id, (None, None))
        if size == location.size:
            durations[wem_id] = duration_ms
        else:
            unread_by_path[location.file_path].append((location.offset, location.size, wem_id))

    if unread_by_path:
        unread_count = len(locations) - len(durations)
        read_count = 0
        with ThreadPoolExecutor(_READ_WORKERS) as pool:
            futures = [pool.submit(_read_file_durations, path, entries, cancel) for path, entries in unread_by_path.items()]
            for future in as_completed(futures):
                file_durations = future.result()
                durations.update(file_durations)
                read_count += len(file_durations)
                if progress:
                    message = f"Reading wem durations ({read_count:,} of {unread_count:,})..."
                    progress(read_count, unread_count, message)
        if not (cancel and cancel()):
            flat = []
            for wem_id, location in locations.items():
                if wem_id in durations:
                    flat += (wem_id, location.size, durations[wem_id])
            write_cache(CACHE_KIND, game, {"format": _CACHE_FORMAT, "wems": flat})
    return {wem_id: duration_ms for wem_id, duration_ms in durations.items() if duration_ms != _NO_DURATION}


def _read_file_durations(path, entries, cancel):
    durations = {}
    try:
        with open(path, "rb", buffering=0) as f:
            for offset, size, wem_id in sorted(entries):
                if cancel and cancel():
                    break
                f.seek(offset)
                duration_ms = wem_duration_ms(f.read(min(size, HEADER_BYTES)))
                durations[wem_id] = _NO_DURATION if duration_ms is None else duration_ms
    except OSError:
        pass
    return durations
