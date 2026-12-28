import json
from pathlib import Path

from src.config import APP_NAME
from src.games import detect_game_from_path
from src.model import Kind, NameMatch
from src.wwise.hirc import ACTION_TYPE_NAMES

EXPORT_SECTIONS = (
    ("events", None),
    ("banks", Kind.BNK),
    ("direct_wems", Kind.DIRECT_WEM),
    ("externals", Kind.EXTERNAL),
    ("game_syncs", None),
)


def merge_unique(*text_lists):
    # In order, since of two spellings of a name the first one wins.
    merged = []
    seen = set()
    for texts in text_lists:
        for text in texts:
            if text not in seen:
                seen.add(text)
                merged.append(text)
    return merged


def read_names_file(path):
    # Of an export only the unmatched names come back: its rows are restored by id, not re-hashed.
    # Re-hashing 326k voice paths at 32 bits would only add false collisions.
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    document = None
    if Path(path).suffix.lower() == ".json":
        try:
            document = json.loads(text)
        except ValueError:
            pass
    if isinstance(document, list):
        return [name for name in document if isinstance(name, str) and name], None
    if isinstance(document, dict) and any(isinstance(document.get(section), list) for section, _ in EXPORT_SECTIONS):
        return document.get("unmatched_names", []), ExportedNames(document)
    names = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            names.append(line)
    return names, None


class ExportedNames:
    def __init__(self, document):
        self.document = document

    def rows(self):
        # A json of another tool may hold bare names or incomplete rows under the same keys.
        for section, section_kind in EXPORT_SECTIONS:
            for row in self.document.get(section, []):
                if not isinstance(row, dict):
                    continue
                kind = section_kind or row.get("type") or row.get("kind")
                if row.get("name") and kind and isinstance(row.get("id"), int):
                    yield row["name"], kind, row["id"]

    def matches(self, index):
        # Rows are rebuilt from their saved ids, since labels like GI's music segments are not name hashes.
        # Music branches are rebuilt from the restored state names instead, and absent_names gives the events with no bank.
        matches = []
        for name, kind, hash_id in self.rows():
            if kind in (Kind.MUSIC_BRANCH, Kind.ABSENT_EVENT):
                continue
            if kind == Kind.BNK:
                wem_ids = []
                is_known = hash_id in index.bnk_ids
            elif kind == Kind.DIRECT_WEM:
                wem_ids = [hash_id]
                is_known = hash_id in index.locations_by_wem_id
            elif kind == Kind.EXTERNAL:
                wem_ids = [hash_id]
                is_known = hash_id in index.locations_by_external_id
            else:
                wem_ids = index.wem_ids_of_object(hash_id)
                is_known = hash_id in index.object_ids or hash_id in index.kind_by_sync_id
            # The game may have dropped it since the export.
            if is_known:
                matches.append(NameMatch(name, kind, wem_ids, hash_id))
        return matches

    def absent_names(self, scan_root):
        # No bank here holds another game's events either, so only an export of the game scanned brings them back.
        if detect_game_from_path(self.document.get("scan_folder")) != detect_game_from_path(str(scan_root)):
            return []
        return [row["name"] for row in self.document.get("absent_events", [])]


def export_txt(matches, out_path):
    names = {match.name for match in matches if match.kind in Kind.EVENTS}
    Path(out_path).write_text("\n".join(sorted(names)) + "\n", encoding="utf-8")
    return len(names)


def export_json(matches, unmatched, index, scan_root, names_file, out_path):
    events, absent_events, bnks, direct_wems, externals, game_syncs = [], [], [], [], [], []
    used_wem_ids = set()
    for match in sorted(matches, key=lambda match: match.name.lower()):
        row = {"name": match.name, "id": match.hash_id}
        if match.kind in Kind.EVENTS:
            action_types = set()
            for action_id in index.action_ids_by_event_id.get(match.hash_id, ()):
                action = index.actions_by_id.get(action_id)
                if action:
                    action_types.add(ACTION_TYPE_NAMES.get(action.type, f"type_{action.type}"))
            row["type"] = match.kind
            row["banks"] = sorted(index.bnk_ids_by_event_id.get(match.hash_id, ()))
            row["action_types"] = sorted(action_types)
            row["wems"] = match.wem_ids
            events.append(row)
            used_wem_ids.update(match.wem_ids)
        elif match.kind == Kind.ABSENT_EVENT:
            absent_events.append(row)
        elif match.kind == Kind.BNK:
            bnks.append(row)
        elif match.kind == Kind.DIRECT_WEM:
            direct_wems.append(row)
            used_wem_ids.add(match.hash_id)
        elif match.kind == Kind.EXTERNAL:
            externals.append(row)
            used_wem_ids.add(match.hash_id)
        else:
            row["kind"] = match.kind
            game_syncs.append(row)

    wems = {}
    relative_paths = {}
    for wem_id in sorted(used_wem_ids):
        languages = set()
        sources = []
        for location in index.locations_of(wem_id):
            if location.file_path not in relative_paths:
                path = Path(location.file_path)
                if path.is_relative_to(scan_root):
                    path = path.relative_to(scan_root)
                relative_paths[location.file_path] = str(path)
            languages.add(location.language)
            sources.append({
                "file": relative_paths[location.file_path],
                "kind": location.kind,
                "bnk": location.bnk_id or None,
                "offset": location.offset,
                "size": location.size,
            })
        wems[str(wem_id)] = {"languages": sorted(languages), "sources": sources}

    document = {
        "tool": APP_NAME,
        "scan_folder": str(scan_root),
        "names_file": str(names_file),
        "stats": dict(sorted(index.stats.items())),
        "counts": {
            "events": len(events),
            "absent_events": len(absent_events),
            "banks": len(bnks),
            "direct_wems": len(direct_wems),
            "externals": len(externals),
            "game_syncs": len(game_syncs),
            "wems": len(used_wem_ids),
            "unmatched_names": len(unmatched),
        },
        "events": events,
        "absent_events": absent_events,
        "banks": bnks,
        "direct_wems": direct_wems,
        "externals": externals,
        "game_syncs": game_syncs,
        "avatar_names": dict(sorted(index.shown_name_by_spelling.items())),
        "avatar_codes": dict(sorted(index.avatar_by_codename.items())),
        "wems": wems,
        "unmatched_names": unmatched,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(document, f, indent=1, ensure_ascii=False)
    return len(events)
