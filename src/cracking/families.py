# Unnamed events cracked from their families, like play_vo_char_<agent>_<action>.
# Each slot is refilled with its family's fillers, and missing suffixes are probed in the candidate pool.

from collections import Counter, defaultdict

from src.cracking.slots import fill_slot, iter_slots
from src.hashing import fnv1_32, fnv32_feed
from src.matching import event_match
from src.model import Kind
from src.vocabulary import KNOWN_EVENT_TEMPLATES

_MAX_TEMPLATE_WORDS = 12
_MAX_FILLER_LENGTH = 24
_MIN_FILLERS = 4
_MAX_FILLERS = 6000
_MIN_SHARED_VALUES = 4
_MIN_SHARED_VALUES_SHARE = 0.5
# Probing costs one pass over the candidates per prefix and filler, so only the strongest are probed.
_STRONG_TEMPLATE_FILLERS = 8
_PROBED_PREFIXES = 5
_PROBED_FILLERS = 4
_MAX_SUFFIX_LENGTH = 32
_PROGRESS_EVERY_TEMPLATES = 2000


def crack_event_families(index, matches, candidates, progress=None):
    name_by_event_id = {match.hash_id: match.name for match in matches if match.kind in Kind.EVENTS}
    unnamed_ids = index.event_ids().difference(name_by_event_id)
    if not unnamed_ids or not name_by_event_id:
        return []
    value_names = set()
    for match in matches:
        if match.kind in Kind.VALUES and "_" not in match.name and len(match.name) <= _MAX_FILLER_LENGTH:
            value_names.add(match.name.lower())
    neighbours = _EventNeighbours(index)

    cracked_matches = []
    # Two rounds: the second rebuilds the templates around what the first found, probed suffixes included.
    for round_number in range(2):
        words_by_template = defaultdict(set)
        for name in sorted(set(name_by_event_id.values())):
            if 1 <= name.count("_") < _MAX_TEMPLATE_WORDS:
                for prefix, word, suffix in iter_slots(name):
                    if word and len(word) <= _MAX_FILLER_LENGTH:
                        words_by_template[(prefix, suffix)].add(word)
        for template in KNOWN_EVENT_TEMPLATES:
            if template not in words_by_template:
                words_by_template[template] = set()

        words_by_prefix = defaultdict(set)
        for (prefix, _), words in words_by_template.items():
            if len(words) >= _MIN_FILLERS:
                words_by_prefix[prefix] |= words
        fillers_by_prefix = {}
        for prefix, words in words_by_prefix.items():
            # A slot mostly filled with switch or state values takes all of them, reaching agents with no event yet.
            shared_count = len(words & value_names)
            if shared_count >= _MIN_SHARED_VALUES and shared_count >= len(words) * _MIN_SHARED_VALUES_SHARE:
                words |= value_names
            fillers_by_prefix[prefix] = sorted(words)

        if round_number == 0:
            for template in _probe_templates(words_by_template, unnamed_ids, candidates, progress):
                if template not in words_by_template:
                    words_by_template[template] = set()

        round_matches = []
        families_by_event_id = _refill_templates(words_by_template, fillers_by_prefix, unnamed_ids, progress)
        for event_id, family_by_name in families_by_event_id.items():
            name = neighbours.best_name(event_id, family_by_name, name_by_event_id)
            round_matches.append(event_match(index, name, event_id))
        for match in round_matches:
            name_by_event_id[match.hash_id] = match.name
            unnamed_ids.discard(match.hash_id)
        cracked_matches += round_matches
    return cracked_matches


def _probe_templates(words_by_template, unnamed_ids, candidates, progress):
    # Refilling never finds an action no member has a named event for, like ZZZ's battleswitch lines.
    # So the tails of the candidates are tried as suffixes of the prefixes whose slot refills across many suffixes.
    strength_by_prefix = defaultdict(int)
    suffixes_by_prefix = defaultdict(set)
    for (prefix, suffix), words in words_by_template.items():
        suffixes_by_prefix[prefix].add(suffix)
        if len(words) >= _STRONG_TEMPLATE_FILLERS:
            strength_by_prefix[prefix] += len(words)
    strongest_prefixes = sorted(strength_by_prefix, key=strength_by_prefix.get, reverse=True)
    probes = []
    for rank, prefix in enumerate(strongest_prefixes[:_PROBED_PREFIXES]):
        if "_" not in prefix:
            continue
        filler_counts = Counter()
        for suffix in suffixes_by_prefix[prefix]:
            filler_counts.update(words_by_template[(prefix, suffix)])
        # The strongest family is probed with every filler, since a suffix few agents share is never in a sample.
        if rank == 0:
            probed_fillers = sorted(filler_counts)
        else:
            ranked_fillers = sorted(filler_counts, key=lambda filler: (-filler_counts[filler], filler))
            probed_fillers = ranked_fillers[:_PROBED_FILLERS]
        if len(probed_fillers) >= 2:
            probes.append((prefix, probed_fillers, list(filler_counts)))
    if not probes:
        return []

    tails = set()
    for candidate in candidates:
        words = candidate.lower().split("_")
        for start in range(len(words)):
            tail = "_".join(words[start:])
            if 2 < len(tail) <= _MAX_SUFFIX_LENGTH and not any(letter.isdigit() for letter in tail):
                tails.add(tail)
    encoded_tails = [(tail, tail.encode()) for tail in tails]

    templates = []
    probe_count = sum(len(probed_fillers) for _, probed_fillers, _ in probes)
    done = 0
    for prefix, probed_fillers, fillers in probes:
        hit_tails = set()
        for filler in probed_fillers:
            done += 1
            if progress:
                progress(done, probe_count, f"Probing {prefix}_{filler}_* for new suffixes...")
            state = fnv32_feed(f"{prefix}_{filler}_".encode())
            for tail, encoded in encoded_tails:
                if fnv32_feed(encoded, state) in unnamed_ids:
                    hit_tails.add(tail)

        new_suffixes = set()
        # Two fillers must agree on a tail, or a collision invented it.
        for tail in hit_tails:
            agreeing_count = sum(1 for filler in fillers if fnv1_32(f"{prefix}_{filler}_{tail}") in unnamed_ids)
            if agreeing_count >= 2:
                new_suffixes.add(tail)
        # Refilling never shortens a tail, so the truncations of each suffix are tried on the fillers owning it.
        for suffix in suffixes_by_prefix[prefix]:
            owners = words_by_template[(prefix, suffix)]
            words = suffix.split("_")
            for end in range(1, len(words)):
                stem = "_".join(words[:end])
                if stem in suffixes_by_prefix[prefix]:
                    continue
                if any(fnv1_32(f"{prefix}_{owner}_{stem}") in unnamed_ids for owner in owners):
                    new_suffixes.add(stem)
        templates += [(prefix, suffix) for suffix in sorted(new_suffixes)]
    return templates


def _refill_templates(words_by_template, fillers_by_prefix, unnamed_ids, progress):
    # Returns the names that hit each event id with the family of each, several names being a 32-bit collision.
    families_by_event_id = {}
    for done, ((prefix, suffix), words) in enumerate(words_by_template.items(), 1):
        fillers = fillers_by_prefix.get(prefix, ())
        if not fillers or len(fillers) > _MAX_FILLERS or "_" not in prefix:
            continue
        state = fnv32_feed(f"{prefix}_".encode())
        encoded_suffix = f"_{suffix}".encode() if suffix else b""
        for filler in fillers:
            if filler in words:
                continue
            event_id = fnv32_feed(filler.encode() + encoded_suffix, state)
            if event_id not in unnamed_ids:
                continue
            family_by_name = families_by_event_id.setdefault(event_id, {})
            name = fill_slot(prefix, filler, suffix)
            # Every template splitting the same name at another slot produces it again.
            if name not in family_by_name:
                family_by_name[name] = f"{prefix}_{filler}_"
        if progress and done % _PROGRESS_EVERY_TEMPLATES == 0:
            progress(done, len(words_by_template), f"Cracking event families ({len(families_by_event_id)} found)...")
    return families_by_event_id


class _EventNeighbours:
    # Settles a 32-bit collision with the name whose family the events around the target share.
    # ZZZ event 3350544055 sits among nassellaria's foley, so it is not zhenzhen's skill event.

    def __init__(self, index):
        self.index = index
        self.event_ids_by_target_id = defaultdict(set)
        for event_id in index.action_ids_by_event_id:
            for target_id in index.target_ids_of_event(event_id):
                self.event_ids_by_target_id[target_id].add(event_id)
        self.child_ids_by_parent_id = defaultdict(set)
        for node_id, parent_ids in index.parent_ids_by_node_id.items():
            for parent_id in parent_ids:
                self.child_ids_by_parent_id[parent_id].add(node_id)

    def best_name(self, event_id, family_by_name, name_by_event_id):
        names = list(family_by_name)
        if len(names) == 1:
            return names[0]
        target_ids = self.index.target_ids_of_event(event_id)
        node_ids = set(target_ids)
        for target_id in target_ids:
            for parent_id in self.index.parent_ids_by_node_id.get(target_id, ()):
                node_ids |= self.child_ids_by_parent_id[parent_id]
        around_ids = set()
        for node_id in node_ids:
            around_ids.update(self.event_ids_by_target_id.get(node_id, ()))
        around_ids.discard(event_id)
        around_names = [name_by_event_id[around_id].lower() for around_id in around_ids if around_id in name_by_event_id]

        best_name, best_count = names[0], 0
        for name, family in family_by_name.items():
            relative_count = sum(1 for around_name in around_names if around_name.startswith(family))
            if relative_count > best_count:
                best_name, best_count = name, relative_count
        return best_name
