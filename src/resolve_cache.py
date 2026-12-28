# The last cracked resolve of each game, restored by id in a second or two instead of one or two minutes.

import hashlib
import sys
from array import array
from datetime import datetime
from pathlib import Path

from src.config import read_cache, write_cache
from src.harvest import local_name_files
from src.model import Kind
from src.names_io import ExportedNames
from src.pipeline import resolve_all_matches

CACHE_KIND = "names"
_CACHE_FORMAT = 1


class SavedResolve(ExportedNames):
    def rows(self):
        yield from self.document["rows"]

    def absent_names(self, scan_root):
        return [name for name, kind, _ in self.rows() if kind == Kind.ABSENT_EVENT]


def resolve_key(index, scan_root, names, names_file, online, harvested_voice):
    # Covers the game's ids, the name sources and the tool's own code, so any change cracks again.
    digest = hashlib.sha256()
    for ids in (
        index.bnk_ids,
        index.object_ids,
        index.kind_by_sync_id,
        index.locations_by_wem_id,
        index.locations_by_external_id,
    ):
        digest.update(array("Q", sorted(ids)).tobytes())
    _feed(digest, "names", names)
    stamps = []
    for path in local_name_files(scan_root):
        stat = path.stat()
        stamps.append(f"{path}={stat.st_size}={stat.st_mtime_ns}")
    _feed(digest, "local files", stamps)
    if names_file:
        stat = Path(names_file).stat()
        _feed(digest, "names file", [Path(names_file).resolve(), stat.st_size, stat.st_mtime_ns])
    if online is not None:
        _feed(digest, "voice paths", online.voice_paths)
        _feed(digest, "labels", [f"{object_id}={label}" for object_id, label in sorted(online.id_names.items())])
        _feed(digest, "state candidates", online.state_candidates)
        _feed(digest, "roster", [f"{codename}={name}" for codename, name in sorted(online.roster.items())])
    if harvested_voice is not None:
        _feed(digest, "voice prefixes", harvested_voice.prefixes)
        _feed(digest, "voice sources", harvested_voice.sources)

    # A new build may crack differently: the exe itself when frozen, else every module outside the GUI.
    if getattr(sys, "frozen", False):
        stat = Path(sys.executable).stat()
        code_stamps = [stat.st_size, stat.st_mtime_ns]
    else:
        source_folder = Path(__file__).resolve().parent
        code_stamps = []
        for path in sorted(source_folder.rglob("*.py")):
            if "gui" not in path.relative_to(source_folder).parts:
                code_stamps.append(hashlib.sha256(path.read_bytes()).hexdigest())
    _feed(digest, "code", code_stamps)
    return digest.hexdigest()


def _feed(digest, label, values):
    # Each list goes in with its label and length, so moving a name from one list to another changes the key.
    digest.update(f"\0{label}\0{len(values)}\0".encode())
    digest.update("\n".join(map(str, values)).encode("utf-8", "surrogatepass"))


def load_saved_resolve(game, key):
    document = read_cache(CACHE_KIND, game)
    if document is None or document.get("format") != _CACHE_FORMAT or document.get("key") != key:
        return None
    return SavedResolve(document)


def save_resolve(game, key, result, index):
    rows = [[match.name, match.kind, match.hash_id] for match in result.matches]
    document = {
        "format": _CACHE_FORMAT,
        "key": key,
        "saved": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "avatar_names": dict(sorted(index.shown_name_by_spelling.items())),
        "avatar_codes": dict(sorted(index.avatar_by_codename.items())),
        "unmatched": result.unmatched,
        "rows": rows,
    }
    return write_cache(CACHE_KIND, game, document)


def restore_resolve(index, saved, scan_root, progress=None, cancel=None):
    # The unmatched names go through the match again, so they stay listed for the export.
    names = saved.document["unmatched"]
    return resolve_all_matches(index, names, scan_root, export=saved, progress=progress, cancel=cancel, crack=False)
