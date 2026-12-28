# The result list as plain data, free of Qt: rows, tags, id lookups and the filter.

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from src.characters import CHARACTER_GROUP_ID, action_of_match, characters_of_match, normalize_character
from src.model import Kind, NameMatch
from src.vocabulary import VO_EVENT_PATTERN

TYPE_BUCKETS = (
    ("all", "All"), ("vo", "Voice"), ("sfx", "SFX"), ("music", "Music"), ("bnk", "Bank"), ("sync", "State / other"),
)
# A group routing a wem on nearly all its values makes a wall of names, as ZZZ's 71 partners do.
# Past this share of a group's values the cell lists what does not select the wem.
_COLLAPSE_MIN_VALUES = 8
_COLLAPSE_SHARE = 0.75
_COLLAPSE_MAX_REST = 5
_MAX_ID_LOOKUPS = 100


def bucket_of_match(match):
    if match.kind in Kind.ALL_EVENTS:
        return "vo" if VO_EVENT_PATTERN.search(match.name.lower()) else "sfx"
    if match.kind == Kind.EXTERNAL:
        return "vo"
    if match.kind in (Kind.MUSIC_SEGMENT, Kind.MUSIC, Kind.MUSIC_BRANCH):
        return "music"
    if match.kind == Kind.BNK:
        return "bnk"
    return "sync"


def language_of_match(match):
    # The first path segment: GI separates with a backslash, HSR and ZZZ with a slash.
    if match.kind != Kind.EXTERNAL:
        return ""
    language = re.split(r"[\\/]", match.name, maxsplit=1)[0]
    return "" if language.lower().endswith(".wem") else language


class TagRenderer:
    # A tag is a (group id, value id) pair, rendered with the resolved names.

    def __init__(self, index, matches):
        self.index = index
        self.name_by_id = {}
        for match in matches:
            if match.hash_id not in self.name_by_id:
                self.name_by_id[match.hash_id] = match.name
        self.group_ids_by_value_id = defaultdict(set)
        for group_id, value_ids in index.value_ids_by_group_id.items():
            for value_id in value_ids:
                self.group_ids_by_value_id[value_id].add(group_id)

    def label(self, sync_id):
        return self.name_by_id.get(sync_id) or str(sync_id)

    def tags_of_match(self, match):
        if match.kind in Kind.GROUPS:
            value_ids = self.index.value_ids_by_group_id.get(match.hash_id, ())
            return [(match.hash_id, value_id) for value_id in sorted(value_ids)]
        if match.kind in Kind.VALUES:
            group_ids = self.group_ids_by_value_id.get(match.hash_id, ())
            return [(group_id, match.hash_id) for group_id in sorted(group_ids)]
        tags = set(self.index.tags_by_event_id.get(match.hash_id, ()))
        for wem_id in match.wem_ids:
            tags.update(self.index.tags_by_wem_id.get(wem_id, ()))
        return sorted(tags)

    def tags_of_wem(self, wem_id):
        return sorted(self.index.tags_by_wem_id.get(wem_id, ()))

    def render(self, tags, collapse=True):
        value_ids_by_group_id = {}
        for group_id, value_id in tags:
            value_ids = value_ids_by_group_id.setdefault(group_id, [])
            if value_id and value_id not in value_ids:
                value_ids.append(value_id)
        group_texts = []
        for group_id, value_ids in value_ids_by_group_id.items():
            group_texts.append(self._group_text(group_id, value_ids, collapse))
        return "; ".join(group_texts)

    def _group_text(self, group_id, value_ids, collapse):
        group_name = self.label(group_id)
        if not value_ids:
            return group_name
        known_ids = [known_id for known_id in self.index.value_ids_by_group_id.get(group_id, ()) if known_id]
        is_wall = len(known_ids) >= _COLLAPSE_MIN_VALUES and len(value_ids) >= len(known_ids) * _COLLAPSE_SHARE
        if not collapse or not is_wall:
            value_names = "|".join(self.label(value_id) for value_id in value_ids)
            return f"{group_name}={value_names}"
        picked_ids = set(value_ids)
        rest_ids = [known_id for known_id in known_ids if known_id not in picked_ids]
        if not rest_ids:
            return f"{group_name}=*"
        if len(rest_ids) <= _COLLAPSE_MAX_REST:
            rest_names = "|".join(self.label(rest_id) for rest_id in rest_ids)
            return f"{group_name}=* except {rest_names}"
        return f"{group_name}=* ({len(value_ids)} of {len(value_ids) + len(rest_ids)})"

    def match_text(self, match, tags):
        # A group row lists its own values, which are its content and never collapse.
        return self.render(tags, collapse=match.kind not in Kind.GROUPS)

    def wem_text(self, wem_id):
        return self.render(self.tags_of_wem(wem_id))

    def search_text(self, tags):
        # Every value is spelled out, and the raw ids are in too, so a number from another tool finds the same rows.
        if not tags:
            return ""
        ids = set()
        for group_id, value_id in tags:
            ids.add(str(group_id))
            if value_id:
                ids.add(str(value_id))
        ids_text = " ".join(sorted(ids))
        return f"{self.render(tags, collapse=False).lower()} {ids_text}"


@dataclass(eq=False, slots=True)
class ResultRow:
    match: NameMatch
    name_lower: str
    bucket: str
    language: str = ""
    characters: tuple = ()
    action: str = ""
    tag_text: str = ""
    tag_search: str = ""
    # The biggest copy of each wem added up, and the longest wem's milliseconds, -1 when none is known.
    size: int = 0
    duration: int = -1


@dataclass
class Selection:
    rows: list = field(default_factory=list)
    lookup_ids: list = field(default_factory=list)
    # A typed sync id nothing names.
    sync_rows: list = field(default_factory=list)


class ResultModel:
    def __init__(self, index, matches):
        self.index = index
        self.tags = TagRenderer(index, matches)
        self.size_by_wem_id = {wem_id: location.size for wem_id, location in index.biggest_location_by_wem_id().items()}
        self.rows = []
        # The rows of each bucket and character in list order, so a filter on either walks only those.
        self.rows_by_bucket = defaultdict(list)
        self.rows_by_character = defaultdict(list)
        for match in matches:
            tags = self.tags.tags_of_match(match)
            row = self._row(match)
            row.language = language_of_match(match)
            row.characters = characters_of_match(index, match)
            row.action = action_of_match(match)
            row.tag_text = self.tags.match_text(match, tags)
            row.tag_search = self.tags.search_text(tags)
            self.rows.append(row)
            self.rows_by_bucket[row.bucket].append(row)
            for character in row.characters:
                self.rows_by_character[character].append(row)
        self.wem_ids_by_character = defaultdict(set)
        for wem_id, character in index.character_by_wem_id.items():
            self.wem_ids_by_character[character].add(wem_id)
        self.wem_ids_by_bnk_id = defaultdict(set)
        for wem_id, locations in index.locations_by_wem_id.items():
            for location in locations:
                if location.bnk_id:
                    self.wem_ids_by_bnk_id[location.bnk_id].add(wem_id)
        known_ids = set(self.size_by_wem_id).union(self.wem_ids_by_bnk_id)
        self.id_texts = [(str(known_id), known_id) for known_id in known_ids]

    def _row(self, match):
        size = sum(self.size_by_wem_id.get(wem_id, 0) for wem_id in match.wem_ids)
        duration = max((self.index.duration_ms_by_wem_id.get(wem_id, -1) for wem_id in match.wem_ids), default=-1)
        return ResultRow(match, match.name.lower(), bucket_of_match(match), size=size, duration=duration)

    def filter(self, text, bucket="all", character="", languages=(), audio_only=False):
        text = text.strip().lower()
        # Only ASCII digits, since a superscript two passes isdigit() but int() refuses it.
        typed_id = int(text) if text.isascii() and text.isdigit() else None
        hit_ids = set()
        if typed_id is not None:
            hit_ids = {known_id for id_text, known_id in self.id_texts if text in id_text}
        if character:
            candidates = self.rows_by_character.get(character, ())
        elif bucket != "all":
            candidates = self.rows_by_bucket.get(bucket, ())
        else:
            candidates = self.rows
        selection = Selection(lookup_ids=sorted(hit_ids)[:_MAX_ID_LOOKUPS])
        for row in candidates:
            if bucket != "all" and row.bucket != bucket:
                continue
            if row.language and row.language not in languages:
                continue
            if audio_only and not row.match.wem_ids:
                continue
            if text and text not in row.name_lower and text not in row.tag_search:
                has_typed_id = typed_id is not None and text in str(row.match.hash_id)
                has_hit_wem = hit_ids and not hit_ids.isdisjoint(row.match.wem_ids)
                if not has_typed_id and not has_hit_wem:
                    continue
            selection.rows.append(row)
        if typed_id in self.index.kind_by_sync_id and typed_id not in self.tags.name_by_id:
            kind = self.index.kind_by_sync_id[typed_id]
            wem_ids = sorted(self.index.wem_ids_by_sync_id.get(typed_id, ()))
            match = NameMatch(f"({kind.lower()} {typed_id})", kind, wem_ids, typed_id)
            row = self._row(match)
            row.tag_text = self.tags.match_text(match, self.tags.tags_of_match(match))
            selection.sync_rows.append(row)
        return selection

    def tagged_row(self, character, rows):
        # The wems only the character's tag reaches, so the list really is everything of that character.
        covered_ids = set()
        for row in rows:
            covered_ids.update(row.match.wem_ids)
        rest_ids = sorted(self.wem_ids_by_character.get(character, set()) - covered_ids)
        if not rest_ids:
            return None
        name = "(wems tagged with the character, no event of their own)"
        return self._row(NameMatch(name, Kind.TAGGED, rest_ids, CHARACTER_GROUP_ID))

    def bucket_counts(self):
        return Counter(row.bucket for row in self.rows)

    def language_counts(self):
        return Counter(row.language for row in self.rows if row.language)

    def character_counts(self):
        return Counter({character: len(rows) for character, rows in self.rows_by_character.items()})

    def character_row_total(self):
        return sum(1 for row in self.rows if row.characters)

    def character_spellings(self):
        # Other names skip longer forms (normahollowell for Norma) but keep real ones (zhenzhen for Ye Shunguang).
        # The search text holds every spelling, so heizo finds Shikanoin Heizou.
        shown_name_by_spelling = dict(self.index.avatar_by_codename)
        shown_name_by_spelling.update(self.index.shown_name_by_spelling)
        other_names, spellings = defaultdict(set), defaultdict(set)
        for spelling, shown_name in shown_name_by_spelling.items():
            spellings[shown_name].add(spelling)
            if normalize_character(shown_name) not in spelling:
                other_names[shown_name].add(spelling)
        search_texts = {}
        for shown_name, name_spellings in spellings.items():
            search_texts[shown_name] = " ".join([shown_name.lower()] + sorted(name_spellings))
        return other_names, search_texts
