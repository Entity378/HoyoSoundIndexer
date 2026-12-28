# Unnamed events cracked around the codenames their names spell, like HSR's ev_vo_avatar_<action>_<avatar>.
# A family several avatars share is refilled with every codename, and the edits linking named events are replayed.

from collections import Counter, defaultdict

from src.cracking.slots import fill_slot, iter_slots
from src.hashing import fnv1_32, fnv32_feed
from src.matching import event_match
from src.model import Kind

_ROUNDS = 3
# Measured against decoy ids: these floors named none on HSR, and fewer than one a run on GI and ZZZ.
_FAMILY_MIN_CODENAMES = 4
_LEARNED_CODENAME_MIN_FAMILIES = 3
_LEARNED_CODENAME_MIN_LENGTH = 3
_EDIT_MIN_PAIRS = 10
_EDIT_MIN_HITS = 3
_MAX_EDITS = 20
# Some battle lines number their takes before the codename: ev_vo_avatar_skill_maze_01_danhengil.
_TAKES_BEFORE_CODENAME = ("01", "02", "03")


def crack_avatar_events(index, matches, codenames, family_matches=(), progress=None):
    # An event of family_matches may take a new name, since a family refill hits by chance more than these rules.
    name_by_event_id = {match.hash_id: match.name.lower() for match in matches if match.kind in Kind.EVENTS}
    unnamed_ids = index.event_ids().difference(name_by_event_id)
    unnamed_ids.update(match.hash_id for match in family_matches)
    codenames = set(codenames)
    if not unnamed_ids or not codenames:
        return []
    names = set(name_by_event_id.values())
    cracked_name_by_id = {}
    for round_number in range(_ROUNDS):
        if progress:
            progress(round_number, _ROUNDS, f"Cracking avatar events ({len(cracked_name_by_id)} found)...")
        # A word filling the codename slot of several strong families is a codename too, like HSR's playerboy.
        strong_families = _strong_families(names, codenames)
        family_counts = Counter()
        for name in names:
            for head, word, tail in iter_slots(name):
                if (head, tail) in strong_families and word not in codenames:
                    family_counts[word] += 1
        for word, family_count in family_counts.items():
            is_long_enough = len(word) >= _LEARNED_CODENAME_MIN_LENGTH
            if family_count >= _LEARNED_CODENAME_MIN_FAMILIES and is_long_enough and not word.isdigit():
                codenames.add(word)

        found = _replay_edits(names, codenames, unnamed_ids)
        found.update(_refill_families(names, codenames, unnamed_ids))
        if not found:
            break
        cracked_name_by_id.update(found)
        names.update(found.values())
        unnamed_ids.difference_update(found)
    return [event_match(index, name, event_id) for event_id, name in sorted(cracked_name_by_id.items())]


def _strong_families(names, codenames):
    codenames_by_family = defaultdict(set)
    for name in names:
        for head, word, tail in iter_slots(name):
            if word in codenames:
                codenames_by_family[(head, tail)].add(word)
    return {family: members for family, members in codenames_by_family.items() if len(members) >= _FAMILY_MIN_CODENAMES}


def _refill_families(names, codenames, unnamed_ids):
    found = {}
    for (head, tail), members in sorted(_strong_families(names, codenames).items()):
        encoded_head = f"{head}_".encode() if head else b""
        encoded_tail = f"_{tail}".encode() if tail else b""
        state = fnv32_feed(encoded_head)
        for codename in sorted(codenames - members):
            event_id = fnv32_feed(codename.encode() + encoded_tail, state)
            if event_id in unnamed_ids and event_id not in found:
                found[event_id] = fill_slot(head, codename, tail)
    return found


def _replay_edits(names, codenames, unnamed_ids):
    # Two named events one word apart, like ev_archive_vo_avatar_die_kafka and ev_vo_avatar_die_kafka, teach an edit.
    pair_counts = Counter()
    for name in names:
        words = name.split("_")
        for position, word in enumerate(words):
            if not word.isdigit() and "_".join(words[:position] + words[position + 1:]) in names:
                pair_counts[(word, position)] += 1
    edits = [edit for edit, pair_count in pair_counts.items() if pair_count >= _EDIT_MIN_PAIRS]
    edits.sort(key=lambda edit: (-pair_counts[edit], edit))

    found_by_edit = defaultdict(dict)
    for name in sorted(names):
        words = name.split("_")
        variants = [words]
        if len(words) > 2 and words[-1].isdigit():
            variants.append(words[:-1])
        elif len(words) > 2 and words[-1] in codenames:
            variants += [words[:-1] + [take, words[-1]] for take in _TAKES_BEFORE_CODENAME]
        for variant in variants:
            # A change of take alone goes under no edit.
            for edit in [None] + edits[:_MAX_EDITS]:
                edited_words = _edited(variant, edit) if edit else variant
                if edited_words is None:
                    continue
                candidate = "_".join(edited_words)
                event_id = fnv1_32(candidate)
                if event_id in unnamed_ids and candidate not in names and event_id not in found_by_edit[edit]:
                    found_by_edit[edit][event_id] = candidate
    found = {}
    for candidate_by_event_id in found_by_edit.values():
        if len(candidate_by_event_id) < _EDIT_MIN_HITS:
            continue
        for event_id, candidate in candidate_by_event_id.items():
            if event_id not in found:
                found[event_id] = candidate
    return found


def _edited(words, edit):
    # The edit's word deleted where it stands, else inserted there; None past the end of the name or after its twin.
    word, position = edit
    if position < len(words) and words[position] == word:
        return words[:position] + words[position + 1:]
    if position <= len(words) and words[position - 1:position] != [word]:
        return words[:position] + [word] + words[position:]
    return None
