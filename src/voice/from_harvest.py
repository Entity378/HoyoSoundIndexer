# Voice names rebuilt from the harvested folder prefixes and file names.
# The language head is calibrated on a sample, and a name is kept only when its hash is a real external.

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from src.hashing import fnv64_feed
from src.jsondoc import walk_strings
from src.vocabulary import SPEAKER_FOLDER_PREFIX, VO_CATEGORY_FOLDERS, VO_LANGUAGE_CANDIDATES, VO_SUFFIXES
from src.voice.paths import is_voice_file_path, voice_tail

_CALIBRATION_SOURCES = 4000
_CALIBRATION_MAX_PATHS = 16
_CRACK_MAX_PATHS = 48
_PROGRESS_EVERY_SOURCES = 2000
_PROGRESS_EVERY_FILES = 200


@dataclass
class HarvestedVoice:
    prefixes: list = field(default_factory=list)
    sources: list = field(default_factory=list)

    def to_json(self):
        return {"vo_prefixes": self.prefixes, "vo_sources": self.sources}

    @classmethod
    def from_json(cls, document):
        return cls(document.get("vo_prefixes", []), document.get("vo_sources", []))

    @classmethod
    def load(cls, path):
        return cls.from_json(json.loads(Path(path).read_text(encoding="utf-8")))

    def save(self, path):
        Path(path).write_text(json.dumps(self.to_json(), indent=1), encoding="utf-8")


def crack_voice_names(voice, external_ids, progress=None):
    # Returns {external id: hashed path without .wem}, keeping only real ids.
    source_count = len(voice.sources)
    if progress:
        progress(0, source_count, "Calibrating voice path rule...")
    prefixes_by_category, prefixes_by_speaker = defaultdict(list), defaultdict(list)
    for prefix in voice.prefixes:
        # VO_Galgame/Ver2_2/Vo_Belle/ is of the category vo_galgame and of the speaker belle.
        folders = [folder for folder in prefix.lower().split("/") if folder]
        speaker = ""
        for folder in folders[1:]:
            if folder.startswith(SPEAKER_FOLDER_PREFIX):
                speaker = folder[len(SPEAKER_FOLDER_PREFIX):]
        entry = (prefix.lower().rstrip("/"), speaker)
        prefixes_by_category[folders[0]].append(entry)
        if speaker:
            prefixes_by_speaker[speaker].append(entry)

    heads = [""]
    for language in VO_LANGUAGE_CANDIDATES:
        heads += [f"{language}/Ex/", f"{language}\\", f"{language}/", f"{language}/voice/"]
    state_by_head = {head: fnv64_feed(head.lower().encode()) for head in heads}
    hit_counts = Counter()
    for source in voice.sources[:_CALIBRATION_SOURCES]:
        for path in _candidate_paths(source, prefixes_by_category, prefixes_by_speaker, _CALIBRATION_MAX_PATHS):
            for suffix in VO_SUFFIXES:
                tail = voice_tail(path, suffix)
                for head, state in state_by_head.items():
                    if fnv64_feed(tail, state) in external_ids:
                        hit_counts[(head, suffix)] += 1
    rules = [rule for rule, _ in hit_counts.most_common()]
    if progress:
        shown_rules = []
        for head, suffix in rules[:4]:
            language = head.rstrip("/\\").replace("/Ex", "") or "(no language)"
            shown_rules.append(language + suffix)
        rules_text = ", ".join(shown_rules) or "none"
        progress(0, source_count, f"Voice rule: {rules_text}")

    name_by_external_id = {}
    if not rules:
        return name_by_external_id
    for i, source in enumerate(voice.sources):
        for path in _candidate_paths(source, prefixes_by_category, prefixes_by_speaker, _CRACK_MAX_PATHS):
            for head, suffix in rules:
                external_id = fnv64_feed(voice_tail(path, suffix), state_by_head[head])
                if external_id in external_ids and external_id not in name_by_external_id:
                    name_by_external_id[external_id] = head + path + suffix
        if progress and i % _PROGRESS_EVERY_SOURCES == 0:
            progress(i, source_count, f"Recovering voice names ({len(name_by_external_id)} found)")
    if progress:
        progress(source_count, source_count, f"Voice names: {len(name_by_external_id)} recovered")
    return name_by_external_id


def _candidate_paths(source, prefixes_by_category, prefixes_by_speaker, max_paths):
    leaf = source.lower()
    if "/" in leaf or "\\" in leaf:
        return [leaf]
    category_prefixes = []
    for start, category_folder in VO_CATEGORY_FOLDERS:
        if leaf.startswith(start):
            category_prefixes = prefixes_by_category.get(category_folder, [])
            break
    prefixes = [prefix for prefix, speaker in category_prefixes if speaker and speaker in leaf]
    if not prefixes and len(category_prefixes) <= max_paths:
        prefixes = [prefix for prefix, _ in category_prefixes]
    if not prefixes:
        for speaker, entries in prefixes_by_speaker.items():
            if speaker in leaf:
                prefixes.extend(prefix for prefix, _ in entries)
                if len(prefixes) >= max_paths:
                    break
    return [f"{prefix}/{leaf}" for prefix in prefixes[:max_paths]]


def import_voice_sources(path, progress=None):
    # For games with no plaintext paths in the client: every .wem string of any field of the config files.
    root = Path(path)
    files = sorted(root.rglob("*.json")) if root.is_dir() else [root]
    sources = set()
    for i, file in enumerate(files):
        try:
            document = json.loads(file.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        sources.update(text for text in walk_strings(document) if is_voice_file_path(text))
        if progress and i % _PROGRESS_EVERY_FILES == 0:
            progress(i, len(files), f"Importing voice paths ({len(sources)} found)")
    if progress:
        progress(len(files), len(files), f"Imported {len(sources)} voice paths")
    return sorted(sources)
