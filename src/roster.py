# The avatar roster: every spelling of a character -> the name players see.
# Field names are obfuscated and rotate every patch, so each row value is judged by its shape.

import re
from collections import Counter, defaultdict

from src.characters import normalize_character

_CODE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]{2,23}$")
# A resolved text longer than this is a description, not a name.
_MAX_NAME_LENGTH = 40
# Integers below this are ids, levels and counts, never text hashes.
_MIN_TEXT_KEY = 1 << 16
# From this length the last word of a display name is the given name the voice folders use (heizou).
_MIN_GIVEN_NAME_LENGTH = 5
_TEXT_MARKUP_RE = re.compile(r"<[^>]*>")
_FILE_EXTENSION_RE = re.compile(r"\.[A-Za-z0-9]{1,5}$")
_VALUE_PARTS_RE = re.compile(r"[|/\\\s,;]+")


def avatar_roster(rows, texts):
    # A row names one avatar: its code names claim first, then its normalized names, then its given name.
    code_claims, name_claims, given_name_claims = defaultdict(list), defaultdict(list), defaultdict(list)
    avatar_count = 0
    for values in rows:
        names = []
        code_counts = Counter()
        for value in values:
            name = _shown_name(value, texts)
            if name:
                names.append(name)
            if isinstance(value, str):
                code_counts.update(_code_words(value))
        if not names:
            continue
        avatar_count += 1
        # The shortest name the row resolves to is shown, Miyabi and not Hoshimi Miyabi.
        shown_name = min(names, key=lambda name: (len(name), name))
        for code, count in code_counts.items():
            code_claims[code].append((shown_name, count))
        for spelling in {normalize_character(name) for name in names}:
            name_claims[spelling].append(shown_name)
        words = shown_name.split()
        given_name = normalize_character(words[-1])
        if len(words) > 1 and len(given_name) >= _MIN_GIVEN_NAME_LENGTH and given_name.isalpha():
            given_name_claims[given_name].append(shown_name)

    roster = {}
    for code, claims in code_claims.items():
        owner = _code_owner(claims, avatar_count)
        if owner:
            roster[code] = owner
    for claims_by_spelling in (name_claims, given_name_claims):
        for spelling, claimants in claims_by_spelling.items():
            if spelling and spelling not in roster and len(set(claimants)) == 1:
                roster[spelling] = claimants[0]
    return roster


def _shown_name(value, texts):
    # Placeholders like {NICKNAME}, line breaks and description-length texts are not names.
    if isinstance(value, int) and abs(value) < _MIN_TEXT_KEY:
        return None
    text = _TEXT_MARKUP_RE.sub("", texts.get(str(value), "")).strip()
    if len(text) > _MAX_NAME_LENGTH or "{" in text or "\n" in text or "\\n" in text:
        return None
    return text


def _code_words(value):
    # The value itself when it is one bare word, else the last word of each part (UI_AvatarIcon_Heizo).
    codes = []
    for part in _VALUE_PARTS_RE.split(value):
        part = _FILE_EXTENSION_RE.sub("", part)
        word = part if _CODE_RE.match(part) else part.split("_")[-1]
        # All capitals is an enum like WEAPON_BOW, not a codename.
        if _CODE_RE.match(word) and not word.isupper():
            codes.append(word.lower())
    return codes


def _code_owner(claims, avatar_count):
    if len({shown_name for shown_name, _ in claims}) == 1:
        return claims[0][0]
    # A word most rows carry, or one no row repeats (Knight, Ice), belongs to nobody.
    highest_count = max(count for _, count in claims)
    if highest_count < 2 or len(claims) * 2 > avatar_count:
        return None
    # Test rows reuse a real avatar's icons but come after it, so the first row repeating a code most wins.
    for shown_name, count in claims:
        if count == highest_count:
            return shown_name
