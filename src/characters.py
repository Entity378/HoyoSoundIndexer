# ZZZ combat VO hangs off anonymous containers, so there a character survives only as the bank it ships in.

import re
from collections import Counter, defaultdict
from typing import NamedTuple

from src.hashing import fnv1_32
from src.model import Kind, NameMatch
from src.vocabulary import (
    CHARACTER_GROUP_NAME,
    CHARACTER_SLOT_PATTERNS,
    EVENT_VERB_WORDS,
    GI_VO_ACTIONS,
    HSR_VO_ACTIONS,
    HSR_VO_HEADS,
    SPEAKER_FOLDER_PREFIX,
    ZZZ_VO_ACTIONS,
)

# The synthetic Character tag gets its id hashed off its name, the way a real sync would.
CHARACTER_GROUP_ID = fnv1_32(f"HSI_{CHARACTER_GROUP_NAME}")
# A node defined in more banks than this is shared plumbing, not one character's subtree.
_MAX_CHARACTER_BNKS = 8
_MAX_PARENT_WALK = 32
# The slot also catches action words like ParryAid, which unlike names recur in other events' tails.
# A word stays a character while its tail count is at most this ratio of its slot count.
_MAX_TAIL_RATIO = 2
# A spelling that only starts an avatar's spellings is that avatar (marionette), from this length on.
_MIN_GUESS_LENGTH = 5
# A voice folder this share of the voiced avatars has is part of every avatar's set: GI's gameplay, ZZZ's galgame.
_COMMON_FOLDER_SHARE = 0.9

_ACTIONS = ZZZ_VO_ACTIONS + HSR_VO_ACTIONS + GI_VO_ACTIONS
_LABEL_BY_ACTION = dict(_ACTIONS)
_ORDER_BY_ACTION = {action: order for order, (action, _) in enumerate(_ACTIONS)}
# Longest first, so attackbranch_a_charge wins over attackbranch_a.
_SLOT_ACTIONS = sorted((action for action, _ in ZZZ_VO_ACTIONS), key=len, reverse=True)


def _actions_by_first_word(table):
    # The lookup runs on every voice file, 338k of them on GI.
    actions = defaultdict(list)
    for action, _ in table:
        words = action.split("_")
        actions[words[0]].append(words)
    return dict(actions)


_HSR_EVENT_ACTIONS = _actions_by_first_word(HSR_VO_ACTIONS)
_GI_FILE_ACTIONS = _actions_by_first_word(GI_VO_ACTIONS)


class CharacterSlot(NamedTuple):
    codename: str
    # The codename as the event spells it, and what follows it in lowercase.
    spelling: str
    suffix: str


class VoiceFile(NamedTuple):
    stem: str
    category: str
    speaker: str
    # The word before the take number, which in an NPC folder tells who speaks.
    file_speaker: str


def parse_voice_file(name):
    path_parts = re.split(r"[\\/]", name)
    stem = path_parts[-1]
    if stem.lower().endswith(".wem"):
        stem = stem[:-4]
    words = stem.split("_")
    speaker_position = len(words) - 1
    while speaker_position >= 0 and not words[speaker_position].isdigit():
        speaker_position -= 1
    while speaker_position > 0 and words[speaker_position].isdigit():
        speaker_position -= 1
    category = file_speaker = ""
    word = words[speaker_position]
    if speaker_position >= 1 and word.isascii() and word.isalnum() and word[0].isalpha():
        category, file_speaker = words[0].lower(), word
    speaker = file_speaker
    # HSR files have no Vo_ folder and say it all in the name, as in chapter4_67_mar7th_128.
    voice_folders = []
    for folder in path_parts[:-1]:
        if folder.lower().startswith(SPEAKER_FOLDER_PREFIX) and len(folder) > len(SPEAKER_FOLDER_PREFIX):
            voice_folders.append(folder[len(SPEAKER_FOLDER_PREFIX):])
    if voice_folders:
        category = voice_folders[0]
        speaker = voice_folders[-1] if len(voice_folders) > 1 else ""
    return VoiceFile(stem, category, speaker, file_speaker)


def normalize_character(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def character_slot(event_name):
    name = event_name.lower()
    for pattern in CHARACTER_SLOT_PATTERNS:
        hit = pattern.match(name)
        if hit:
            return CharacterSlot(hit.group(1), event_name[hit.start(1):hit.end(1)], name[hit.end():])
    return None


def _capital_count(text):
    return sum(letter.isupper() for letter in text)


def slot_codenames(matches):
    slot_counts, tail_counts = Counter(), Counter()
    spelling_by_codename = {}
    for match in matches:
        slot = character_slot(match.name) if match.kind in Kind.EVENTS else None
        if slot is None:
            continue
        slot_counts[slot.codename] += 1
        tail_counts.update(slot.suffix.split("_"))
        best_spelling = spelling_by_codename.get(slot.codename, slot.codename)
        if _capital_count(slot.spelling) > _capital_count(best_spelling):
            spelling_by_codename[slot.codename] = slot.spelling
    codenames = {}
    for codename, slot_count in slot_counts.items():
        if tail_counts[codename] <= _MAX_TAIL_RATIO * slot_count:
            codenames[codename] = spelling_by_codename.get(codename, codename)
    return codenames


def label_characters(index, matches, roster=None, saved_names=None, saved_codenames=None):
    # Without the online roster an export brings back the names it saved, and nothing is guessed.
    slot_spellings = slot_codenames(matches)
    spelling_counts, folders_by_speaker = defaultdict(Counter), defaultdict(set)
    for match in matches:
        if match.kind == Kind.EXTERNAL:
            voice_file = parse_voice_file(match.name)
            if voice_file.speaker:
                speaker = normalize_character(voice_file.speaker)
                spelling_counts[speaker][voice_file.speaker] += 1
                folders_by_speaker[speaker].add(voice_file.category.lower())
    # The shown spelling has the most capitals, then the most uses, so an export reloaded in another order agrees.
    speaker_spellings = {}
    for speaker, counts in spelling_counts.items():
        speaker_spellings[speaker] = max(counts, key=lambda spelling: (_capital_count(spelling), counts[spelling], spelling))
    known_names = roster or saved_names or {}
    shown_names = _shown_names(index, matches, slot_spellings, speaker_spellings, folders_by_speaker,
                               known_names, roster or {})
    index.shown_name_by_spelling = shown_names

    voiced_names = {shown_names[spelling] for spelling in list(slot_spellings) + list(speaker_spellings)}
    for codename, name in (roster or saved_codenames or {}).items():
        shown_name = shown_names.get(codename, name)
        name_words = shown_name.split()
        is_last_word = len(name_words) > 1 and normalize_character(name_words[-1]) == codename
        # A last-word codename needs a voiced character, or GI's Test Character would own every "character".
        if not is_last_word or shown_name in voiced_names:
            index.avatar_by_codename[codename] = shown_name
        # A first name alone belongs to others too: a bare sara speaks for Mondstadt's waitress, never Kujou Sara.
        if not is_last_word:
            index.avatar_by_file_speaker[codename] = shown_name
    # Anywhere in a voice path only voice spellings and full names count, since there summer is a season.
    avatars = set(index.avatar_by_codename.values())
    for avatar in sorted(avatars):
        index.avatar_by_voice_name[normalize_character(avatar)] = avatar
    for speaker in speaker_spellings:
        if shown_names[speaker] in avatars:
            index.avatar_by_voice_name[speaker] = shown_names[speaker]

    event_name_by_id = {match.hash_id: match.name for match in matches if match.kind in Kind.EVENTS}
    codenames_by_bnk_id = defaultdict(set)
    for event_id, bnk_ids in index.bnk_ids_by_event_id.items():
        slot = character_slot(event_name_by_id.get(event_id, ""))
        if slot and slot.codename in slot_spellings:
            for bnk_id in bnk_ids:
                codenames_by_bnk_id[bnk_id].add(slot.codename)
    # A bank naming two characters names neither: it is shared content.
    codename_by_bnk_id = {}
    for bnk_id, codenames in codenames_by_bnk_id.items():
        if len(codenames) == 1:
            codename_by_bnk_id[bnk_id] = codenames.pop()
    if not codename_by_bnk_id:
        return []

    node_ids_by_wem_id = defaultdict(set)
    for node_id, wem_ids in index.wem_ids_by_node_id.items():
        for wem_id in wem_ids:
            node_ids_by_wem_id[wem_id].add(node_id)
    character_by_value_id = {}
    for wem_id, node_ids in node_ids_by_wem_id.items():
        for node_id in node_ids:
            codename = _codename_above(index, codename_by_bnk_id, node_id)
            if codename:
                character = shown_names[codename]
                value_id = fnv1_32(character)
                character_by_value_id[value_id] = character
                index.character_by_wem_id[wem_id] = character
                index.tags_by_wem_id.setdefault(wem_id, set()).add((CHARACTER_GROUP_ID, value_id))
                break
    if not character_by_value_id:
        return []
    index.value_ids_by_group_id[CHARACTER_GROUP_ID] = set(character_by_value_id)
    index.add_sync(CHARACTER_GROUP_ID, Kind.SWITCH_GROUP)
    # Rows already naming a value are respelled to it, so every view agrees.
    named_ids = set()
    for match in matches:
        if match.hash_id in character_by_value_id:
            match.name = character_by_value_id[match.hash_id]
            named_ids.add(match.hash_id)
    character_matches = [NameMatch(CHARACTER_GROUP_NAME, Kind.SWITCH_GROUP, [], CHARACTER_GROUP_ID)]
    for value_id, character in character_by_value_id.items():
        index.add_sync(value_id, Kind.SWITCH)
        if value_id not in named_ids:
            character_matches.append(NameMatch(character, Kind.SWITCH, [], value_id))
    return character_matches


def _shown_names(index, matches, slot_spellings, speaker_spellings, folders_by_speaker, known_names, roster):
    # Every spelling met -> the name shown for it, a known name winning: only the roster knows unagi is miyabi.
    # The avatar switch group is the one whose value names overlap the event codenames most.
    value_name_by_id = {match.hash_id: match.name for match in matches if match.kind in Kind.VALUES}
    avatar_values, best_overlap = {}, 0
    for value_ids in index.value_ids_by_group_id.values():
        value_names = [value_name_by_id[value_id] for value_id in value_ids if value_id in value_name_by_id]
        spelling_by_value = {name.lower(): name for name in value_names}
        overlap = len(spelling_by_value.keys() & slot_spellings.keys())
        if overlap > best_overlap:
            avatar_values, best_overlap = spelling_by_value, overlap
    if best_overlap * 2 < len(slot_spellings):
        avatar_values = {}

    shown_names = {}
    for codename, spelling in slot_spellings.items():
        longer_values = [value for value in avatar_values if value.startswith(codename) and value != codename]
        if codename in known_names:
            shown_names[codename] = known_names[codename]
        elif codename in avatar_values:
            shown_names[codename] = spelling
        elif len(longer_values) == 1:
            # A strict prefix of one switch value (jane of JaneDoe) is the same avatar.
            # The event names spell a character consistently, a switch value whatever candidate cracked it.
            shown_names[codename] = slot_spellings.get(longer_values[0], avatar_values[longer_values[0]])
        else:
            shown_names[codename] = _prefix_owner(roster, codename) or spelling
    # A slot word the tail count refused is still a character when the roster knows it, as Trigger is.
    for match in matches:
        slot = character_slot(match.name) if match.kind in Kind.EVENTS else None
        if slot and slot.codename in known_names:
            shown_names[slot.codename] = known_names[slot.codename]

    folders_by_avatar = defaultdict(set)
    for speaker, folders in folders_by_speaker.items():
        if speaker in roster:
            folders_by_avatar[roster[speaker]] |= folders
    avatar_counts = Counter()
    for folders in folders_by_avatar.values():
        avatar_counts.update(folders)
    min_avatar_count = _COMMON_FOLDER_SHARE * len(folders_by_avatar)
    common_folders = {folder for folder, avatar_count in avatar_counts.items() if avatar_count >= min_avatar_count}
    for speaker, spelling in speaker_spellings.items():
        if speaker in shown_names:
            continue
        shown_name = known_names.get(speaker) or _prefix_owner(roster, speaker)
        if not shown_name:
            # The game misspelt the folder: GI's Emilie fights as VO_gameplay\VO_emelie, ZZZ's Orphie & Magus as vo_bruxas.
            # So the speaker must hold a folder nearly every avatar has and this one lacks.
            misspelt_owner = _misspelt_owner(roster, speaker)
            missing_folders = common_folders - folders_by_avatar.get(misspelt_owner, set())
            if missing_folders & folders_by_speaker[speaker]:
                shown_name = misspelt_owner
        shown_names[speaker] = shown_name or spelling
    return shown_names


def _prefix_owner(roster, spelling):
    if len(spelling) < _MIN_GUESS_LENGTH:
        return None
    owners = {name for codename, name in roster.items() if codename != spelling and codename.startswith(spelling)}
    return owners.pop() if len(owners) == 1 else None


def _misspelt_owner(roster, spelling):
    if len(spelling) < _MIN_GUESS_LENGTH:
        return None
    owners = set()
    for codename, name in roster.items():
        if len(codename) >= _MIN_GUESS_LENGTH and _is_one_edit(spelling, codename):
            owners.add(name)
    return owners.pop() if len(owners) == 1 else None


def _is_one_edit(first, second):
    if len(first) == len(second):
        return sum(a != b for a, b in zip(first, second)) == 1
    shorter, longer = sorted((first, second), key=len)
    if len(longer) - len(shorter) != 1:
        return False
    return any(shorter == longer[:i] + longer[i + 1:] for i in range(len(longer)))


def _codename_above(index, codename_by_bnk_id, node_id):
    for _ in range(_MAX_PARENT_WALK):
        bnk_ids = index.bnk_ids_by_container_id.get(node_id, ())
        if len(bnk_ids) <= _MAX_CHARACTER_BNKS:
            codenames = {codename_by_bnk_id[bnk_id] for bnk_id in bnk_ids if bnk_id in codename_by_bnk_id}
            if len(codenames) == 1:
                return codenames.pop()
        parent_ids = index.parent_ids_by_node_id.get(node_id)
        if not parent_ids:
            return None
        node_id = next(iter(parent_ids))
    return None


def characters_of_match(index, match):
    characters = []
    if match.kind == Kind.EXTERNAL:
        voice_file = parse_voice_file(match.name)
        if voice_file.speaker:
            characters.append(index.shown_name_by_spelling.get(normalize_character(voice_file.speaker), voice_file.speaker))
        # An NPC folder's line names its speaker before the take number, at times by codename (liuyun, Xianyun).
        characters.append(index.avatar_by_file_speaker.get(voice_file.file_speaker.lower()))
        avatar_by_word = index.avatar_by_voice_name
    else:
        slot = character_slot(match.name) if match.kind in Kind.ALL_EVENTS else None
        if slot:
            characters.append(index.shown_name_by_spelling.get(slot.codename))
        avatar_by_word = index.avatar_by_codename
    for word in re.split(r"[^a-z0-9]+", match.name.lower()):
        # Each word also without its trailing digits (Kazuha02, tingyun1).
        characters.append(avatar_by_word.get(word))
        characters.append(avatar_by_word.get(word.rstrip("0123456789")))
    if match.kind in Kind.EVENTS:
        owners = {index.character_by_wem_id.get(wem_id) for wem_id in match.wem_ids}
        if len(owners) == 1:
            characters.append(owners.pop())
    unique_characters = []
    for character in characters:
        if character and character not in unique_characters:
            unique_characters.append(character)
    return tuple(unique_characters)


def action_of_match(match):
    if match.kind == Kind.EXTERNAL:
        voice_file = parse_voice_file(match.name)
        return _known_action(voice_file.stem.lower().split("_"), _GI_FILE_ACTIONS) or voice_file.category
    if match.kind not in Kind.ALL_EVENTS:
        return match.kind.lower()
    slot = character_slot(match.name)
    if slot:
        for action in _SLOT_ACTIONS:
            if slot.suffix == action or slot.suffix.startswith(f"{action}_"):
                return action
        return slot.suffix.split("_")[0]
    name = match.name.lower()
    for head in HSR_VO_HEADS:
        if name.startswith(head):
            words = name[len(head):].split("_")
            while len(words) > 1 and words[-1].isdigit():
                words.pop()
            # The avatar comes last, before the take number, so an unknown action is what sits before it.
            return _known_action(words, _HSR_EVENT_ACTIONS) or "_".join(words[:-1]) or words[0]
    for word in name.split("_"):
        if word and word not in EVENT_VERB_WORDS:
            return word
    return ""


def _known_action(words, actions_by_first_word):
    longest = []
    for i, word in enumerate(words):
        for action_words in actions_by_first_word.get(word, ()):
            if len(action_words) > len(longest) and words[i:i + len(action_words)] == action_words:
                longest = action_words
    return "_".join(longest)


def action_label(action):
    label = _LABEL_BY_ACTION.get(action)
    return f"{label}  ({action})" if label else action


def action_sort_key(action):
    return _ORDER_BY_ACTION.get(action, len(_ORDER_BY_ACTION)), action
