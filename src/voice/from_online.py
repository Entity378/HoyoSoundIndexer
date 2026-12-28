# Voice names from the full paths the online tables list, then from the paths they skip, extrapolated.

import re
from collections import defaultdict

from src.hashing import fnv64_feed
from src.vocabulary import VO_ONLINE_LANGUAGES, VO_SUFFIXES
from src.voice.paths import split_voice_path, voice_tail

_HEAD_SHAPES = {"GI": "{}\\", "SR": "{}/voice/", "ZZZ": "{}/Ex/"}
_HEAD_SAMPLE = 4000
_PROGRESS_EVERY_PATHS = 4000
_PROGRESS_EVERY_SPEAKERS = 200
_PROGRESS_EVERY_FAMILIES = 500
_TAKE_RE = re.compile(r"_(\d{2,3})(\.wem)?$", re.IGNORECASE)
# Takes are probed up to the highest one seen plus the margin, and at least up to the minimum.
_MIN_TAKES_PROBED = 15
_TAKE_PROBE_MARGIN = 4
_MAX_EXTRAPOLATED_CANDIDATES = 40_000_000


def _tails(text, suffixes):
    # Each tail as it is shown, and lowercase as it is hashed.
    return [(voice_tail(text, suffix).decode(), voice_tail(text.lower(), suffix)) for suffix in suffixes]


def resolve_online_voices(game, voice_paths, external_ids, progress=None):
    state_by_head = {}
    for language in VO_ONLINE_LANGUAGES[game]:
        head = _HEAD_SHAPES[game].format(language)
        state_by_head[head] = fnv64_feed(head.lower().encode())
    # Only HSR marks the protagonist's lines with a suffix.
    suffixes = VO_SUFFIXES if game == "SR" else ("",)

    # Only the heads that hit an external on an even sample of the paths, all of them when none hits.
    step = max(1, len(voice_paths) // _HEAD_SAMPLE)
    sample_tails = []
    for path in voice_paths[::step][:_HEAD_SAMPLE]:
        sample_tails += _tails(path, suffixes)
    live_heads = {}
    for head, state in state_by_head.items():
        if any(fnv64_feed(tail, state) in external_ids for _, tail in sample_tails):
            live_heads[head] = state
    live_heads = live_heads or state_by_head

    path_by_external_id = {}
    path_count = len(voice_paths)
    for i, path in enumerate(voice_paths):
        tails = _tails(path, suffixes)
        for head, state in live_heads.items():
            for shown_tail, tail in tails:
                external_id = fnv64_feed(tail, state)
                if external_id in external_ids and external_id not in path_by_external_id:
                    path_by_external_id[external_id] = head + shown_tail
        if progress and i % _PROGRESS_EVERY_PATHS == 0:
            progress(i, path_count, f"Resolving voice names ({len(path_by_external_id)} found)")

    listed_count = len(path_by_external_id)
    _extrapolate_paths(live_heads, suffixes, voice_paths, external_ids, path_by_external_id, progress)
    if progress:
        extrapolated_count = len(path_by_external_id) - listed_count
        message = f"Voice names: {len(path_by_external_id)} resolved ({extrapolated_count} extrapolated)"
        progress(path_count, path_count, message)
    return path_by_external_id


def _extrapolate_paths(live_heads, suffixes, voice_paths, external_ids, path_by_external_id, progress):
    # Every speaker's line pattern on every other speaker, and takes renumbered up to the family maximum.
    # A candidate is kept only when it hits an id actually present, so there are no false positives.
    missing_ids = set(external_ids).difference(path_by_external_id)
    if not missing_ids:
        return
    speaker_prefixes = {}
    patterns = set()
    # GI's two-digit takes and HSR's three-digit ids are kept apart by shape, since their caps differ.
    takes_by_family = defaultdict(lambda: defaultdict(set))
    highest_take = defaultdict(int)
    for path in voice_paths:
        folder, leaf = split_voice_path(path)
        speaker_folder = split_voice_path(folder)[1].lower()
        # The files of the folder VO_Heroine are vo_heroine_<pattern>.
        if speaker_folder.startswith("vo_") and len(speaker_folder) > 3 and leaf.lower().startswith(f"{speaker_folder}_"):
            cut = len(speaker_folder) + 1
            patterns.add(leaf[cut:])
            speaker_prefixes[folder] = path[:len(folder) + 1] + leaf[:cut]
        take = _TAKE_RE.search(path)
        if take:
            shape = (len(take.group(1)), take.group(2) or "")
            number = int(take.group(1))
            takes_by_family[path[:take.start()]][shape].add(number)
            highest_take[(folder, shape)] = max(highest_take[(folder, shape)], number)

    pattern_tails = []
    for pattern in sorted(patterns):
        pattern_tails += _tails(pattern, suffixes)
    take_tails = {}
    for _, shape in highest_take:
        digits, extension = shape
        if shape not in take_tails:
            take_tails[shape] = [_tails(f"_{number:0{digits}d}{extension}", suffixes) for number in range(10 ** digits)]

    def probe(path_start, state, tails):
        for shown_tail, tail in tails:
            external_id = fnv64_feed(tail, state)
            if external_id in missing_ids:
                missing_ids.discard(external_id)
                path_by_external_id[external_id] = path_start + shown_tail

    listed_count = len(path_by_external_id)
    candidates_left = _MAX_EXTRAPOLATED_CANDIDATES
    steps = len(live_heads) * (len(speaker_prefixes) + len(takes_by_family))
    done = 0
    for head, state in live_heads.items():
        for prefix in speaker_prefixes.values():
            if candidates_left <= 0 or not missing_ids:
                break
            candidates_left -= len(pattern_tails)
            probe(head + prefix, fnv64_feed(prefix.lower().encode(), state), pattern_tails)
            done += 1
            if progress and done % _PROGRESS_EVERY_SPEAKERS == 0:
                progress(done, steps, f"Extrapolating voice names ({len(path_by_external_id) - listed_count} found)")

        for family, takes_by_shape in takes_by_family.items():
            if candidates_left <= 0 or not missing_ids:
                break
            folder = split_voice_path(family)[0]
            untried_tails = []
            for shape, numbers in takes_by_shape.items():
                take_count = max(_MIN_TAKES_PROBED, highest_take[(folder, shape)] + _TAKE_PROBE_MARGIN)
                # The first of them is take zero, which no line has.
                for number, tails in enumerate(take_tails[shape][:take_count + 1]):
                    if number and number not in numbers:
                        untried_tails += tails
            candidates_left -= len(untried_tails)
            probe(head + family, fnv64_feed(family.lower().encode(), state), untried_tails)
            done += 1
            if progress and done % _PROGRESS_EVERY_FAMILIES == 0:
                progress(done, steps, f"Extrapolating voice names ({len(path_by_external_id) - listed_count} found)")
    if progress:
        progress(steps, steps, f"Extrapolated voice names: {len(path_by_external_id) - listed_count}")
