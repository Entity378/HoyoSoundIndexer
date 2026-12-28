import re
from typing import NamedTuple

from src.characters import label_characters, slot_codenames
from src.cracking.avatars import crack_avatar_events
from src.cracking.context import crack_context_names
from src.cracking.families import crack_event_families
from src.cracking.syncs import crack_sync_names
from src.harvest import harvest_local_names
from src.matching import (
    absent_event_matches,
    attach_sync_wems,
    dedupe_matches,
    match_names,
    match_online_labels,
)
from src.model import Kind, NameMatch
from src.music import music_branch_matches
from src.vocabulary import KNOWN_SYNC_NAMES
from src.voice.from_harvest import crack_voice_names
from src.voice.from_online import resolve_online_voices

_INNER_CAPITAL_RE = re.compile(r"(?<=[A-Za-z])[A-Z]")
# A third of the game's own names is words of 3 or 4 letters, too short for an event.
_MIN_LOCAL_EVENT_NAME = 5


class ResolveResult(NamedTuple):
    matches: list
    unmatched: list
    counts: dict


def resolve_all_matches(index, names, scan_root, export=None, online=None, harvested_voice=None,
                        progress=None, cancel=None, crack=True):
    # Order matters: the first row of an id is the one kept, and each cracker feeds on what the steps before it resolved.
    # With crack off the game's own names and the crackers are skipped; the result is None once cancel() turns true.
    counts = {}
    if export is not None:
        names = export.absent_names(scan_root) + names
    matches, unmatched = [], []
    if names:
        matches, unmatched = match_names(names, index, progress=progress)
    if cancel and cancel():
        return None

    local_names = set(KNOWN_SYNC_NAMES)
    if crack:
        harvested_names = harvest_local_names(scan_root, progress=progress, cancel=cancel)
        counts["local_state_candidates"] = len(harvested_names)
        local_names.update(harvested_names)
        if online is not None:
            local_names.update(online.state_candidates)
        if cancel and cancel():
            return None
    # The hashes ignore case and the first spelling of a name wins, so Walk goes before WaLK.
    local_names = sorted(local_names, key=lambda name: (len(_INNER_CAPITAL_RE.findall(name)), name))
    local_matches, unmatched_local_names = match_names(local_names, index, progress=progress)
    for match in local_matches:
        # A pool of a million names hits by chance the wems, which no game names by hash.
        if match.kind == Kind.DIRECT_WEM:
            continue
        if match.kind in Kind.EVENTS and len(match.name) < _MIN_LOCAL_EVENT_NAME:
            continue
        matches.append(match)
    if crack:
        if progress:
            progress(0, 1, "Cracking unnamed tags...")
        sync_matches = crack_sync_names(index, local_names, matches, progress=progress)
        matches.extend(sync_matches)
        counts["cracked_tags"] = len(sync_matches)
    if cancel and cancel():
        return None

    # Restored rows go first, since an export records a resolution that already happened.
    if export is not None:
        matches = export.matches(index) + matches

    # The online paths win when the source lists them (GI, HSR), being verified and complete.
    # ZZZ lists none, so ticking Online names must not throw the harvested voice data away.
    name_by_external_id = None
    external_ids = index.locations_by_external_id
    if external_ids and online is not None and online.voice_paths:
        name_by_external_id = resolve_online_voices(online.game, online.voice_paths, external_ids, progress=progress)
    elif external_ids and harvested_voice is not None:
        name_by_external_id = crack_voice_names(harvested_voice, external_ids, progress=progress)
    elif external_ids and online is not None:
        name_by_external_id = {}
    if name_by_external_id is not None:
        for external_id, name in name_by_external_id.items():
            matches.append(NameMatch(name, Kind.EXTERNAL, [external_id], external_id))
        counts["voices"] = len(name_by_external_id)
    if cancel and cancel():
        return None

    if online is not None and online.id_names:
        label_matches = match_online_labels(online.id_names, index)
        matches.extend(label_matches)
        counts["labels"] = len(label_matches)

    # The online roster lists the avatars; without it an export brings back the names it saved.
    roster = online.roster if online is not None else {}
    saved_names, saved_codenames = {}, {}
    if export is not None and not roster:
        saved_names = export.document.get("avatar_names", {})
        saved_codenames = export.document.get("avatar_codes", {})

    if crack:
        family_matches = crack_event_families(index, matches, local_names, progress=progress)
        matches.extend(family_matches)
        counts["family_events"] = len(family_matches)
        if cancel and cancel():
            return None
        codenames = set(roster or saved_codenames) | set(slot_codenames(matches))
        avatar_matches = crack_avatar_events(index, matches, codenames, family_matches, progress=progress)
        renamed_ids = {match.hash_id for match in avatar_matches}
        matches = [match for match in matches if match.kind not in Kind.EVENTS or match.hash_id not in renamed_ids]
        matches.extend(avatar_matches)
        counts["avatar_events"] = len(avatar_matches)
        if cancel and cancel():
            return None
        if progress:
            progress(0, 1, "Cracking tags from context...")
        context_matches = crack_context_names(index, matches)
        matches.extend(context_matches)
        counts["context_tags"] = len(context_matches)
        if cancel and cancel():
            return None

    branch_matches = music_branch_matches(index, matches)
    matches.extend(branch_matches)
    counts["music_branches"] = len(branch_matches)

    matches.extend(label_characters(index, matches, roster, saved_names, saved_codenames))
    counts["characters"] = len(index.character_by_wem_id)

    attach_sync_wems(index, matches)
    matches = dedupe_matches(matches)
    matches.extend(absent_event_matches(matches, unmatched + unmatched_local_names))
    resolved_names = {match.name for match in matches}
    unmatched = [name for name in unmatched if name not in resolved_names]
    return ResolveResult(matches, unmatched, counts)
