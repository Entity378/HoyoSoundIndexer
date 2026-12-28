from collections import Counter

from src.hashing import fnv1_32, fnv1_64, fnv64_feed
from src.model import Kind, NameMatch
from src.vocabulary import EVENT_VERB_WORDS

_PROGRESS_EVERY_NAMES = 2000
# The named events that must open with the same two words for an unmatched name to read as an event.
_ABSENT_EVENT_MIN_FAMILY = 3


def match_names(names, index, progress=None):
    matches = []
    unmatched = []
    for i, name in enumerate(names):
        match_count = len(matches)
        name_hash = fnv1_32(name)
        if name_hash in index.action_ids_by_event_id or name_hash in index.node_ids_by_dialogue_event_id:
            matches.append(event_match(index, name, name_hash))
        if name_hash in index.bnk_ids:
            matches.append(NameMatch(name, Kind.BNK, [], name_hash))
        if name_hash in index.locations_by_wem_id:
            matches.append(NameMatch(name, Kind.DIRECT_WEM, [name_hash], name_hash))
        external_id = fnv1_64(name)
        if external_id not in index.locations_by_external_id and not name.lower().endswith(".wem"):
            # An exported voice name is its path without the extension.
            external_id = fnv64_feed(b".wem", external_id)
        if external_id in index.locations_by_external_id:
            matches.append(NameMatch(name, Kind.EXTERNAL, [external_id], external_id))
        # Syncs and named objects are tried only for names nothing else claimed.
        if len(matches) == match_count:
            kind = index.kind_by_sync_id.get(name_hash) or index.kind_by_named_object_id.get(name_hash)
            if kind:
                matches.append(NameMatch(name, kind, [], name_hash))
            else:
                unmatched.append(name)
        if progress and i % _PROGRESS_EVERY_NAMES == 0:
            progress(i, len(names), "Matching names...")
    return matches, unmatched


def event_match(index, name, event_id):
    kind = Kind.EVENT if event_id in index.action_ids_by_event_id else Kind.DIALOGUE_EVENT
    return NameMatch(name, kind, index.wem_ids_of_object(event_id), event_id)


def match_online_labels(id_names, index):
    # Online id tables name objects whose id is not a name hash, like GI's music segments.
    matches = []
    for key, entry in id_names.items():
        if not key.isdecimal():
            continue
        object_id = int(key)
        if object_id not in index.action_ids_by_event_id and object_id not in index.object_ids:
            continue
        name, category = entry
        matches.append(NameMatch(name, category, index.wem_ids_of_object(object_id), object_id))
    return matches


def absent_event_matches(matches, unmatched):
    # Events the game's files name though no bank holds them, like HSR's Ev_sfx_avatar_MazeSkill_Tribbie.
    # A harvest also reads random text as names (EV_xh2), and no family of real events opens like that.
    family_sizes = Counter()
    for match in matches:
        if match.kind in Kind.EVENTS:
            family_sizes[_opening_words(match.name)] += 1
    name_by_hash = {}
    for name in unmatched:
        opening = _opening_words(name)
        if opening[0] not in EVENT_VERB_WORDS or family_sizes[opening] < _ABSENT_EVENT_MIN_FAMILY:
            continue
        # A name cut at a runtime slot stops at its family or at an underscore, as Ev_vo_monster_Appear_ does.
        if name.count("_") < 2 or name.endswith("_"):
            continue
        name_hash = fnv1_32(name)
        if name_hash not in name_by_hash:
            name_by_hash[name_hash] = name
    return [NameMatch(name, Kind.ABSENT_EVENT, [], name_hash) for name_hash, name in name_by_hash.items()]


def _opening_words(name):
    return tuple(name.lower().split("_")[:2])


def attach_sync_wems(index, matches):
    # State rows get the wems their id selects, so searching a state lands on a playable row.
    for match in matches:
        if not match.wem_ids and match.kind in Kind.SYNCS and match.hash_id in index.wem_ids_by_sync_id:
            match.wem_ids = sorted(index.wem_ids_by_sync_id[match.hash_id])


def dedupe_matches(matches):
    # The first row of a (kind, id) wins, so the order the pipeline appends in decides the name kept.
    seen = set()
    unique_matches = []
    for match in matches:
        key = (match.kind, match.hash_id)
        if key not in seen:
            seen.add(key)
            unique_matches.append(match)
    return unique_matches
