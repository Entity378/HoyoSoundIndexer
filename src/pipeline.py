# The naming pass shared by the CLI and the GUI, where order matters.
# Dedupe keeps the first row of an id, and each cracker feeds on what the steps before it resolved.

import re
from typing import NamedTuple

from src.characters import label_characters, slot_codenames
from src.cracking.avatars import crack_avatar_events
from src.cracking.context import crack_context_names
from src.cracking.families import crack_event_families
from src.cracking.syncs import crack_sync_names
from src.harvest import harvest_local_state_names
from src.matching import (
    absent_event_matches, attach_sync_wems, dedupe_matches, match_names, match_online_labels, prune_unmatched,
)
from src.model import Kind, NameMatch
from src.music import music_branch_matches
from src.vocabulary import KNOWN_SYNC_NAMES
from src.voice.from_harvest import crack_vo_names
from src.voice.from_online import resolve_online_voices

_INNER_CAPITAL_RE = re.compile(r"(?<=[A-Za-z])[A-Z]")


# Raised between two steps once cancel() turns true.
class Cancelled(Exception):
    pass


class ResolveResult(NamedTuple):
    matches: list
    unmatched: list
    counts: dict


def _check(cancel):
    if cancel and cancel():
        raise Cancelled()


# export is the ExportedNames of the names file, and online the game's OnlineData.
# With crack off the harvest and the crackers are skipped, since a loaded export restores names by id.
def resolve_all_matches(index, names, scan_root, export=None, online=None, harvested_voice=None,
                        progress=None, cancel=None, crack=True):
    counts = {}
    if export is not None:
        names = export.absent_names(scan_root) + names
    matches, unmatched = match_names(names, index, progress=progress) if names else ([], [])
    _check(cancel)

    state_names = _state_candidates(scan_root, online, crack, counts, progress, cancel)
    _check(cancel)
    state_matches, unmatched_states = match_names(state_names, index, progress=progress)
    # A pool of a million names hits by chance the wems, which no game names by hash.
    # A third of it is words of 3 or 4 letters, too short for an event.
    matches.extend(m for m in state_matches
                   if m.kind != Kind.DIRECT_WEM and (m.kind not in Kind.EVENTS or len(m.name) > 4))
    if crack:
        if progress:
            progress(0, 1, "Cracking unnamed tags...")
        cracked = crack_sync_names(index, state_names, matches, progress=progress)
        matches.extend(cracked)
        counts["cracked_tags"] = len(cracked)
    _check(cancel)

    # Restored rows go first, since an export records a resolution that already happened.
    if export is not None:
        matches = export.matches(index) + matches

    voices = _voice_matches(index, online, harvested_voice, progress)
    if voices is not None:
        matches.extend(voices)
        counts["voices"] = len(voices)
    _check(cancel)

    if online is not None and online.id_names:
        labels = match_online_labels(online.id_names, index)
        matches.extend(labels)
        counts["labels"] = len(labels)

    # The online roster lists the avatars; without it an export brings back the names it saved.
    roster = online.roster if online is not None else {}
    saved_names = export.character_names() if export is not None and not roster else {}
    saved_codenames = export.avatar_codenames() if export is not None and not roster else {}

    if crack:
        family_matches = crack_event_families(index, matches, progress=progress, candidates=state_names)
        matches.extend(family_matches)
        counts["family_events"] = len(family_matches)
        _check(cancel)
        codenames = set(roster or saved_codenames) | set(slot_codenames(matches))
        avatar_matches = crack_avatar_events(index, matches, codenames, family_matches, progress=progress)
        renamed = {m.hash_id for m in avatar_matches}
        matches = [m for m in matches if m.kind not in Kind.EVENTS or m.hash_id not in renamed] + avatar_matches
        counts["avatar_events"] = len(avatar_matches)
        _check(cancel)
        if progress:
            progress(0, 1, "Cracking tags from context...")
        context_cracked = crack_context_names(index, matches)
        matches.extend(context_cracked)
        counts["context_tags"] = len(context_cracked)
        _check(cancel)

    branches = music_branch_matches(index, matches)
    matches.extend(branches)
    counts["music_branches"] = len(branches)

    matches.extend(label_characters(index, matches, roster, saved_names, saved_codenames))
    counts["characters"] = len(index.wem_characters)

    attach_sync_wems(index, matches)
    matches = dedupe_matches(matches)
    matches.extend(absent_event_matches(matches, unmatched + unmatched_states))
    return ResolveResult(matches, prune_unmatched(matches, unmatched), counts)


# The hashes ignore case and the first spelling of a name wins, so Walk goes before WaLK.
def _state_candidates(scan_root, online, crack, counts, progress, cancel):
    if not crack:
        return sorted(KNOWN_SYNC_NAMES)
    local = harvest_local_state_names(scan_root, progress=progress, cancel=cancel)
    counts["local_state_candidates"] = len(local)
    online_candidates = online.state_candidates if online is not None else []
    return sorted(set(local) | set(online_candidates) | set(KNOWN_SYNC_NAMES),
                  key=lambda name: (len(_INNER_CAPITAL_RE.findall(name)), name))


# The online paths win when the source lists them (GI, HSR), being verified and complete.
# ZZZ lists none, so ticking Online names must not throw the harvested voice data away.
def _voice_matches(index, online, harvested_voice, progress):
    if not index.external_locations:
        return None
    external_ids = index.external_locations.keys()
    if online is not None and online.voice_paths:
        resolved = resolve_online_voices(online.game, online.voice_paths, external_ids, progress=progress)
    elif harvested_voice is not None:
        resolved = crack_vo_names(harvested_voice.prefixes, harvested_voice.sources, external_ids,
                                  progress=progress)
    elif online is not None:
        resolved = {}
    else:
        return None
    return [NameMatch(name, Kind.EXTERNAL, [ext_id], ext_id) for ext_id, (name, _lang) in resolved.items()]
