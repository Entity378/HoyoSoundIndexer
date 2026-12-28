# The last unnamed syncs, cracked from the words of whatever touches them.
# Groups are often named like a touching event minus its verb, or like a sibling with a paired word.

import itertools
from collections import Counter, defaultdict

from src.hashing import fnv1_32
from src.model import NameMatch
from src.vocabulary import NAME_PAIRS, NAME_SKIP_TOKENS, NAME_VERBS

_MIN_WORD_LENGTH = 2
_MAX_WORD_LENGTH = 14
_MAX_COMMON_WORD_LENGTH = 12
_CONTEXT_WORDS = 25
_TRIPLE_WORDS = 14
_COMMON_PAIR_WORDS = 12
_COMMON_WORDS = 500


def crack_context_names(index, matches):
    name_by_id = {match.hash_id: match.name for match in matches}
    wanted_ids = {sync_id for sync_id in index.kind_by_sync_id if sync_id not in name_by_id}
    if not wanted_ids:
        return []
    event_ids_by_action_id = defaultdict(set)
    for event_id, action_ids in index.action_ids_by_event_id.items():
        for action_id in action_ids:
            event_ids_by_action_id[action_id].add(event_id)
    event_ids_by_sync_id = defaultdict(set)
    paired_ids_by_sync_id = defaultdict(set)
    sibling_ids_by_sync_id = defaultdict(set)
    for action_id, sync_ids in index.sync_ids_by_action_id.items():
        for sync_id in sync_ids:
            event_ids_by_sync_id[sync_id] |= event_ids_by_action_id.get(action_id, set())
            paired_ids_by_sync_id[sync_id].update(other_id for other_id in sync_ids if other_id != sync_id)
    selectors = []
    for trees_by_id in (index.music_trees_by_id, index.dialogue_trees_by_id):
        for tree in trees_by_id.values():
            member_ids = {group_id for group_id in tree.group_ids if group_id}
            for value_ids, _ in tree.leaves:
                member_ids.update(value_id for value_id in value_ids if value_id)
            selectors.append(member_ids)
    for container in index.switch_containers_by_id.values():
        value_ids = {value_id for value_id in container.node_ids_by_value_id if value_id}
        selectors.append({container.group_id} | value_ids)
    for member_ids in selectors:
        for member_id in member_ids:
            sibling_ids_by_sync_id[member_id] |= member_ids - {member_id}

    word_counts = Counter()
    for name in name_by_id.values():
        words = name.lower().split("_")
        word_counts.update(word for word in words if _MIN_WORD_LENGTH <= len(word) <= _MAX_COMMON_WORD_LENGTH)
    common_words = [word for word, _ in word_counts.most_common(_COMMON_WORDS)]

    # Two rounds, so what the first one names becomes context for the second.
    cracked_matches = []
    for _ in range(2):
        for match in cracked_matches:
            name_by_id[match.hash_id] = match.name
            wanted_ids.discard(match.hash_id)
        for sync_id in list(wanted_ids):
            related_ids = paired_ids_by_sync_id.get(sync_id, set()) | sibling_ids_by_sync_id.get(sync_id, set())
            # Two hops reach the sibling values of the same group.
            for related_id in list(related_ids):
                related_ids |= paired_ids_by_sync_id.get(related_id, set())
            related_ids.discard(sync_id)
            context_ids = list(event_ids_by_sync_id.get(sync_id, ())) + list(related_ids)
            context_names = [name_by_id[context_id] for context_id in context_ids if context_id in name_by_id]
            for candidate in _candidates(context_names, common_words):
                if fnv1_32(candidate) == sync_id:
                    cracked_matches.append(NameMatch(candidate, index.kind_by_sync_id[sync_id], [], sync_id))
                    break
    return cracked_matches


def _candidates(context_names, common_words):
    # Most plausible first, since the first candidate that hits wins.
    context_names = [name.lower() for name in context_names]
    for name in context_names:
        for verb in NAME_VERBS:
            if name.startswith(verb):
                name = name[len(verb):]
                break
        words = name.split("_")
        for start in range(len(words)):
            for end in range(start + 1, len(words) + 1):
                yield "_".join(words[start:end])
    for name in context_names:
        for first_half, second_half in NAME_PAIRS:
            for half, other_half in ((first_half, second_half), (second_half, first_half)):
                if name == half or name.endswith(f"_{half}"):
                    yield name[:-len(half)] + other_half

    context_words = []
    for name in context_names:
        for word in name.split("_"):
            is_telling = _MIN_WORD_LENGTH <= len(word) <= _MAX_WORD_LENGTH and word not in NAME_SKIP_TOKENS
            if is_telling and word not in context_words:
                context_words.append(word)
    context_words = context_words[:_CONTEXT_WORDS]
    yield from context_words
    for a, b in itertools.permutations(context_words, 2):
        yield f"{a}_{b}"
        yield a + b
    for a, b, c in itertools.permutations(context_words[:_TRIPLE_WORDS], 3):
        yield f"{a}_{b}_{c}"
        yield a + b + c
        yield f"{a}_{b}{c}"
    for word in context_words[:_COMMON_PAIR_WORDS]:
        for common_word in common_words:
            yield f"{word}_{common_word}"
            yield f"{common_word}_{word}"
            yield word + common_word
