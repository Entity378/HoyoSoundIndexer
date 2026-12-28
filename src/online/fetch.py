import io
import re
import tarfile
from concurrent.futures import ThreadPoolExecutor

from src.harvest import IDENTIFIER_RE, name_pattern
from src.hashing import fnv1_32
from src.jsondoc import table_rows, walk_scalars, walk_strings
from src.model import Kind
from src.online.http import gitea_file_names, gitea_raw, gitlab_archive, parse_json, source_raw
from src.roster import avatar_roster
from src.voice.paths import is_voice_file_path

_AUDIO_NAME_RE = re.compile(r"^[A-Za-z][\w]{2,}$")
# Integers above this in the GI audio tables are object ids, below it counts and flags.
_AUDIO_ID_MIN = 0xFFFF
_WWISE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,}$")
_TABLE_DOWNLOADS = 6
_PROGRESS_EVERY_VOICE_FILES = 500
_PROGRESS_EVERY_AUDIO_FILES = 100
_PROGRESS_EVERY_TABLES = 25


def _iter_archive(archive_bytes):
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as archive:
        members = [member for member in archive.getmembers() if member.isfile()]
        for i, member in enumerate(members):
            yield i, len(members), member.name, archive.extractfile(member).read()


def fetch_voice_paths(game, source, progress=None):
    # GI lists every path in its voice archive, HSR in the VoicePath field of its voice tables.
    paths = set()
    if source.get("voice_subtree"):
        if progress:
            progress(0, 1, f"Downloading {game} voice archive...")
        for i, file_count, _, data in _iter_archive(gitlab_archive(source, source["voice_subtree"])):
            try:
                document = parse_json(data)
            except ValueError:
                continue
            paths.update(text for text in walk_strings(document) if is_voice_file_path(text))
            if progress and i % _PROGRESS_EVERY_VOICE_FILES == 0:
                progress(i, file_count, f"Reading voice data ({len(paths)} paths)")
        return paths
    for relative_path in source.get("voice_files", []):
        if progress:
            progress(0, 1, f"Downloading {relative_path}...")
        for row in table_rows(parse_json(source_raw(source, relative_path))):
            if row.get("VoicePath"):
                paths.add(row["VoicePath"])
    return paths


def fetch_audio_labels(source, progress=None):
    # Id -> name pairs are the only handle on objects whose id is not a name hash, like GI's music segments.
    if progress:
        progress(0, 1, "Downloading audio metadata...")
    subtree = source["audio_subtree"]
    names = set()
    id_names = {}
    for i, file_count, path, data in _iter_archive(gitlab_archive(source, subtree)):
        try:
            document = parse_json(data)
        except ValueError:
            continue
        category = path.split(f"/{subtree}/")[1].split("/")[0]
        _collect_audio_labels(document, names, id_names, category)
        if progress and i % _PROGRESS_EVERY_AUDIO_FILES == 0:
            progress(i, file_count, f"Reading audio metadata ({len(names)} names, {len(id_names)} labels)")
    return names, id_names


def _collect_audio_labels(node, names, id_names, category):
    # An object holding exactly one name and one id labels that id, in the category of its folder.
    children = []
    if isinstance(node, dict):
        children = list(node.values())
        node_names = [value for value in children if isinstance(value, str) and _AUDIO_NAME_RE.match(value)]
        node_ids = [value for value in children if isinstance(value, int) and value > _AUDIO_ID_MIN]
        names.update(node_names)
        if len(node_names) == 1 and len(node_ids) == 1:
            id_names[str(node_ids[0])] = [node_names[0], category]
    elif isinstance(node, list):
        children = node
    for child in children:
        _collect_audio_labels(child, names, id_names, category)


def fetch_event_names(source, progress=None):
    # Case sensitive, unlike the client harvest, since the tables spell their events exactly.
    name_re = name_pattern(source.get("event_prefixes", "Ev,Play,Stop"))
    names = set()
    for relative_path in source.get("event_files", []):
        if progress:
            progress(0, 1, f"Downloading {relative_path}...")
        names.update(name_re.findall(source_raw(source, relative_path)))
    for subtree in source.get("event_subtrees", []):
        if progress:
            progress(0, 1, f"Downloading {subtree}...")
        for _, _, _, data in _iter_archive(gitlab_archive(source, subtree)):
            names.update(name_re.findall(data))
    return {name.decode("ascii") for name in names}


def fetch_zzz_music(source, progress=None):
    # MusicPlayerConfig ties each track to its Play_ event and to its title's text map key.
    # The avatar rows ride along, since both need the 45 MB text map.
    if progress:
        progress(0, 1, "Downloading ZZZ music config...")
    title_key_by_event = {}
    for row in table_rows(parse_json(gitea_raw(source, source["music_cfg"]))):
        event = title_key = None
        for value in row.values():
            if isinstance(value, str) and value.startswith("Play_"):
                event = value
            elif isinstance(value, str) and value.startswith("TextMap_"):
                title_key = value
        if event and title_key:
            title_key_by_event[event] = title_key
    names = set(title_key_by_event)
    avatar_rows = _avatar_rows(source, progress)
    if progress:
        progress(0, 1, "Downloading ZZZ text map (~45 MB)...")
    # The Overwrite table comes later and wins, since patches fix the titles there.
    text_maps = [source["textmap"]]
    if source.get("textmap_overwrite"):
        text_maps.append(source["textmap_overwrite"])
    texts = _text_map_texts(source, text_maps, avatar_rows + [list(title_key_by_event.values())])
    id_names = {}
    for event, title_key in title_key_by_event.items():
        if texts.get(title_key):
            id_names[str(fnv1_32(event))] = [texts[title_key], Kind.MUSIC]
    for relative_path in source.get("event_cfg_files", []):
        if progress:
            progress(0, 1, f"Downloading {relative_path}...")
        try:
            table = parse_json(gitea_raw(source, relative_path))
        except Exception:
            continue
        names.update(text for text in walk_strings(table) if _WWISE_NAME_RE.match(text))
    return names, id_names, avatar_roster(avatar_rows, texts)


def fetch_avatar_roster(source, progress=None):
    avatar_rows = _avatar_rows(source, progress)
    if not avatar_rows:
        return {}
    if progress:
        progress(0, 1, "Downloading the text map of the avatar names...")
    return avatar_roster(avatar_rows, _text_map_texts(source, source["avatar_textmap"], avatar_rows))


def _avatar_rows(source, progress):
    # Nothing is read by field name, and a table that is gone costs only its own rows.
    avatar_rows = []
    for relative_path in source.get("avatar_cfg", []):
        if progress:
            progress(0, 1, f"Downloading {relative_path}...")
        try:
            table = parse_json(source_raw(source, relative_path))
        except Exception:
            continue
        avatar_rows += [list(walk_scalars(row)) for row in table_rows(table)]
    return avatar_rows


def _text_map_texts(source, relative_paths, rows):
    # Only the keys the rows mention are kept from maps of 20 to 60 MB, and a later file wins.
    wanted_keys = set()
    for row in rows:
        wanted_keys.update(str(value) for value in row)
    texts = {}
    for relative_path in relative_paths:
        for key, text in parse_json(source_raw(source, relative_path)).items():
            if key in wanted_keys and isinstance(text, str):
                texts[key] = text
    return texts


def fetch_state_candidates(source, progress=None):
    # Matching keeps only real hits, so the obfuscated field names that come along do no harm.
    folder_path = source.get("cfg_scan_dir")
    if not folder_path:
        return []

    def download(file_name):
        try:
            return gitea_raw(source, f"{folder_path}/{file_name}")
        except Exception:
            return b""

    try:
        file_names = gitea_file_names(source, folder_path)
    except Exception:
        return []
    candidates = set()
    with ThreadPoolExecutor(max_workers=_TABLE_DOWNLOADS) as pool:
        for done, table_bytes in enumerate(pool.map(download, file_names), 1):
            candidates.update(IDENTIFIER_RE.findall(table_bytes))
            if progress and done % _PROGRESS_EVERY_TABLES == 0:
                message = f"Downloading config tables ({done}/{len(file_names)}, {len(candidates)} candidates)"
                progress(done, len(file_names), message)
    return sorted(candidate.decode("ascii") for candidate in candidates)
