# Unnamed state, switch and group ids, cracked from code-side concatenations like BGM_Combat.

from collections import defaultdict

from src.cracking.slots import fill_slot, iter_slots
from src.hashing import fnv1_32, fnv32_feed
from src.model import Kind, NameMatch
from src.vocabulary import GROUP_DOMAINS, GROUP_WRAPPERS, SYNC_TAILS, TAG_PREFIXES

# Beyond this many prefixes the per-group pass costs more than it finds.
_MAX_GROUP_PREFIXES = 12
_MAX_GROUP_VALUE_LENGTH = 40
_MAX_TEMPLATE_WORDS = 10
_TEMPLATE_MIN_FILLERS = 3


def crack_sync_names(index, candidates, matches, progress=None):
    # candidates is the harvested and online identifier pool, and the first name to hit an id keeps it.
    matched_ids = {match.hash_id for match in matches}
    wanted_ids = {sync_id for sync_id in index.kind_by_sync_id if sync_id not in matched_ids}
    if not wanted_ids:
        return []
    name_by_sync_id = {}

    def take(name):
        sync_id = fnv1_32(name)
        if sync_id in wanted_ids and sync_id not in name_by_sync_id:
            name_by_sync_id[sync_id] = name

    # Encoded once, since lower().encode() over a 700k pool costs more than the hashing.
    encoded_candidates = [(candidate, candidate.lower().encode()) for candidate in candidates]
    prefix_states = [(prefix, fnv32_feed(prefix.lower().encode())) for prefix in TAG_PREFIXES]
    for candidate, encoded in encoded_candidates:
        for prefix, state in prefix_states:
            sync_id = fnv32_feed(encoded, state)
            if sync_id in wanted_ids and sync_id not in name_by_sync_id:
                name_by_sync_id[sync_id] = prefix + candidate

    _crack_group_values(index, matches, encoded_candidates, wanted_ids, name_by_sync_id, progress)

    sync_names = {match.name for match in matches if match.hash_id in index.kind_by_sync_id}
    sync_names.update(name_by_sync_id.values())
    # A word seen in the slot of a crowded template is tried in the slot of every other template.
    words_by_template = defaultdict(set)
    for name in sorted(sync_names):
        if 1 <= name.count("_") < _MAX_TEMPLATE_WORDS:
            for head, word, tail in iter_slots(name):
                if word:
                    words_by_template[(head, tail)].add(word)
    fillers = set()
    for words in words_by_template.values():
        if len(words) >= _TEMPLATE_MIN_FILLERS:
            fillers |= words
    fillers = sorted(fillers)
    for (head, tail), words in words_by_template.items():
        for filler in fillers:
            if filler not in words:
                take(fill_slot(head, filler, tail))

    sync_names.update(name_by_sync_id.values())
    for name in sorted(sync_names):
        for tail_word in SYNC_TAILS:
            take(f"{name}_{tail_word}")
    return [NameMatch(name, index.kind_by_sync_id[sync_id], [], sync_id) for sync_id, name in name_by_sync_id.items()]


def _crack_group_values(index, matches, encoded_candidates, wanted_ids, name_by_sync_id, progress):
    # A prefix is tried only on its own group's values, so a 32-bit collision cannot name a stranger.
    group_name_by_id = {match.hash_id: match.name for match in matches if match.kind in Kind.GROUPS}
    unnamed_groups = []
    for group_id, value_ids in index.value_ids_by_group_id.items():
        unnamed_value_ids = value_ids & wanted_ids
        if group_id in group_name_by_id and unnamed_value_ids:
            unnamed_groups.append((group_name_by_id[group_id], unnamed_value_ids))
    unnamed_groups.sort(key=lambda group: len(group[1]), reverse=True)
    value_ids_by_prefix = {}
    for group_name, unnamed_value_ids in unnamed_groups:
        for prefix in sorted(_group_value_prefixes(group_name)):
            if prefix in value_ids_by_prefix:
                value_ids_by_prefix[prefix] |= unnamed_value_ids
            elif len(value_ids_by_prefix) < _MAX_GROUP_PREFIXES:
                value_ids_by_prefix[prefix] = set(unnamed_value_ids)

    # Only bare identifiers follow a group prefix, which halves the candidate pool.
    bare_candidates = []
    for candidate, encoded in encoded_candidates:
        if "_" not in candidate and len(candidate) <= _MAX_GROUP_VALUE_LENGTH:
            bare_candidates.append((candidate, encoded))
    for done, (prefix, value_ids) in enumerate(value_ids_by_prefix.items()):
        if progress:
            progress(done, len(value_ids_by_prefix), f"Cracking {prefix}* tags ({len(name_by_sync_id)} found)...")
        state = fnv32_feed(prefix.lower().encode())
        for candidate, encoded in bare_candidates:
            value_id = fnv32_feed(encoded, state)
            if value_id in value_ids and value_id not in name_by_sync_id:
                name_by_sync_id[value_id] = prefix + candidate


def _group_value_prefixes(group_name):
    # The values of SwitchGroup_AvatarSwitchAidAttackType are AidAttack_CommonAid, AidAttack_ParryAid and so on.
    # So a group's value prefixes come from its own name, peeled one wrapper at a time.
    for wrapper in GROUP_WRAPPERS:
        if group_name.lower().startswith(wrapper):
            group_name = group_name[len(wrapper):]
            break
    subjects = [group_name]
    if group_name.lower().endswith("type"):
        subjects.append(group_name[:-4])
    stems = set(subjects)
    for subject in subjects:
        for domain in GROUP_DOMAINS:
            if subject.lower().startswith(domain):
                stem = subject[len(domain):].strip("_")
                stems.add(stem)
                if stem.lower().endswith("type"):
                    stems.add(stem[:-4])
    return {f"{stem}_" for stem in stems if len(stem) > 2}
