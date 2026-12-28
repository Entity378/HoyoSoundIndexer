# Candidate names from the game's own files: blkdec decrypts the .blk asset blocks, the rest is scanned raw.

import multiprocessing
import os
import re
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from blkdec.blk import iter_blk_blocks

from src.config import read_cache, write_cache
from src.games import HSR_DATA_FOLDER, HSR_PLAIN_FOLDERS, ZZZ_DATA_BLOCK_FOLDERS, persistent_twins
from src.vocabulary import DEFAULT_HARVEST_PREFIXES, HARVEST_PREFIXES_BY_GAME
from src.voice.from_harvest import HarvestedVoice
from src.voice.paths import VO_LEAF_RE, VO_PATH_RE, VO_PREFIX_RE

CACHE_KIND = "harvest"
# Raw files are read in 16 MB chunks overlapping by the longest name, keeping each worker's RAM flat.
_RAW_CHUNK_SIZE = 1 << 24
_RAW_CHUNK_OVERLAP = 256
_MIN_WORKERS = 2
_MAX_WORKERS = 8
_PROGRESS_EVERY_FILES = 5
# UTF-16 text of ASCII collapses to ASCII once isolated NULs go, so "P\0l\0a\0y" reads "Play".
_ISOLATED_NUL_RE = re.compile(rb"(?<=[\x01-\xff])\x00(?=[\x01-\xff])")
IDENTIFIER_RE = re.compile(rb"[A-Za-z][A-Za-z0-9_]{2,79}")
_IDENTIFIER_RUN_RE = re.compile(rb"[A-Za-z0-9_]{3,}")


@dataclass
class HarvestResult:
    names: list = field(default_factory=list)
    voice: HarvestedVoice = field(default_factory=HarvestedVoice)
    cancelled: bool = False
    harvested_on: str = ""


def save_harvest(game, folder, result):
    # Its voice keys are those of a saved voice data file, so --vo-in reads it as well.
    document = {"harvested": result.harvested_on, "folder": str(folder), "names": result.names}
    document.update(result.voice.to_json())
    return write_cache(CACHE_KIND, game, document)


def load_saved_harvest(game):
    document = read_cache(CACHE_KIND, game)
    if document is None or "names" not in document:
        return None
    voice = HarvestedVoice.from_json(document)
    return HarvestResult(document["names"], voice, harvested_on=document.get("harvested", ""))


def default_harvest_prefixes(game):
    return HARVEST_PREFIXES_BY_GAME.get(game, DEFAULT_HARVEST_PREFIXES)


def name_pattern(prefixes, flags=0):
    alternatives = "|".join(re.escape(prefix.strip()) for prefix in prefixes.split(",") if prefix.strip())
    pattern = "(?<![0-9A-Za-z_])(?:" + alternatives + ")_[0-9A-Za-z_]{2,120}"
    return re.compile(pattern.encode(), flags)


def harvest_folder(folder, prefixes, progress=None, cancel=None, game=None):
    # The Persistent twin is harvested too, or a chunk of the newest event names is missed.
    paths = set()
    for root in [Path(folder)] + persistent_twins(folder):
        paths.update(path for path in root.rglob("*") if path.is_file())
    name_re = name_pattern(prefixes, re.IGNORECASE)
    names, voice_prefixes, voice_sources = set(), set(), set()
    worker_count = max(_MIN_WORKERS, min(_MAX_WORKERS, (os.cpu_count() or 4) - 1))
    cancelled = False
    with ProcessPoolExecutor(max_workers=worker_count) as pool:
        futures = [pool.submit(_harvest_file, str(path), name_re, game) for path in sorted(paths)]
        for done, future in enumerate(as_completed(futures), 1):
            if cancel and cancel():
                # A pool asked to drop its queue decrypts it to the last file all the same once this function returns.
                for process in multiprocessing.active_children():
                    process.terminate()
                cancelled = True
                break
            file_names, file_voice_prefixes, file_voice_sources = future.result()
            names |= file_names
            voice_prefixes |= file_voice_prefixes
            voice_sources |= file_voice_sources
            if progress and (done % _PROGRESS_EVERY_FILES == 0 or done == len(paths)):
                progress(done, len(paths), f"Harvesting ({len(names)} names, {len(voice_sources)} voice)")
    if progress:
        message = "Harvest cancelled" if cancelled else "Harvest done"
        progress(len(paths), len(paths), message)
    voice = HarvestedVoice(sorted(voice_prefixes), sorted(voice_sources))
    return HarvestResult(sorted(names), voice, cancelled, datetime.now().strftime("%Y-%m-%d %H:%M"))


def _harvest_container(path, name_re, game):
    # Block by block, never joining the payload: one GI file exceeds 160 MB and workers run in parallel.
    names, voice_prefixes, voice_sources = set(), set(), set()
    is_known = False
    for block in iter_blk_blocks(path, game):
        is_known = True
        data = _ISOLATED_NUL_RE.sub(b"", block)
        for hit in name_re.finditer(data):
            start, end = hit.span()
            # A string is preceded by its int32 length, which cuts the match before the next string.
            length = int.from_bytes(data[start - 4:start], "little") if start >= 4 else 0
            if 4 <= length < end - start:
                end = start + length
            names.add(data[start:end].decode("ascii"))
        # The voice patterns run on lowercased bytes, and each hit is sliced out of the original to keep its casing.
        lowercase_data = data.lower()
        for voice_re, found in ((VO_PREFIX_RE, voice_prefixes), (VO_PATH_RE, voice_sources), (VO_LEAF_RE, voice_sources)):
            for hit in voice_re.finditer(lowercase_data):
                found.add(data[hit.start():hit.end()].decode("ascii"))
    return (names, voice_prefixes, voice_sources) if is_known else None


def _harvest_file(path, name_re, game):
    if game and path.lower().endswith((".blk", ".block")):
        try:
            harvested = _harvest_container(path, name_re, game)
        except Exception:
            harvested = None
        if harvested is not None:
            return harvested
    # Not a container blkdec knows.
    names = set()
    try:
        with open(path, "rb") as f:
            tail = b""
            while True:
                chunk = f.read(_RAW_CHUNK_SIZE)
                if not chunk:
                    break
                data = tail + chunk
                names.update(name.decode("ascii") for name in name_re.findall(data))
                tail = data[-_RAW_CHUNK_OVERLAP:]
    except OSError:
        pass
    return names, set(), set()


def _zzz_data_blocks(root):
    for parts in ZZZ_DATA_BLOCK_FOLDERS:
        folder = root.joinpath(*parts)
        if folder.is_dir():
            return sorted(folder.glob("*.blk"))
    return []


def _hsr_plain_files(root):
    data_folder = root / HSR_DATA_FOLDER
    if not data_folder.is_dir():
        data_folder = root
    files = []
    for parts in HSR_PLAIN_FOLDERS:
        files += [path for path in sorted(data_folder.joinpath(*parts).rglob("*")) if path.is_file()]
    return files


def _metadata_files(root):
    # The il2cpp metadata holds the C# string literals, plaintext on ZZZ, where code-set state names live.
    return sorted(root.glob("il2cpp_data/Metadata/*.dat")) + sorted(root.glob("*_Data/il2cpp_data/Metadata/*.dat"))


def local_name_files(scan_root):
    # The files harvest_local_names reads, whose change makes a saved resolve stale.
    root = Path(scan_root)
    return _zzz_data_blocks(root) + _hsr_plain_files(root) + _metadata_files(root)


def _length_prefixed_names(data):
    # HSR writes a string right after its length byte, which from "0" up reads as part of a name itself.
    # So a run of name characters is tried from every place a length may be, and the hashes drop the wrong cuts.
    names = set()
    for run in _IDENTIFIER_RUN_RE.finditer(data):
        start, end = run.span()
        length = data[start - 1] if start else 0
        if 3 <= length <= end - start:
            names.add(data[start:start + length])
        for length_offset in range(start, end - ord("0")):
            name_offset = length_offset + 1
            length = data[length_offset]
            if name_offset + length <= end:
                names.add(data[name_offset:name_offset + length])
    return {name for name in names if name[:1].isalpha()}


def harvest_local_names(scan_root, progress=None, cancel=None):
    # On HSR it also names half of the events, those of the abilities, the levels and the menus.
    root = Path(scan_root)
    names = set()
    data_blocks = _zzz_data_blocks(root)
    for i, path in enumerate(data_blocks):
        if cancel and cancel():
            break
        if progress:
            progress(i, len(data_blocks), f"Reading data blocks for state names ({len(names)})...")
        try:
            for block in iter_blk_blocks(str(path), "ZZZ"):
                names.update(IDENTIFIER_RE.findall(block))
        except Exception:
            continue
    plain_files = _hsr_plain_files(root)
    for i, path in enumerate(plain_files):
        if cancel and cancel():
            break
        if progress:
            progress(i, len(plain_files), f"Reading game tables for names ({len(names)})...")
        try:
            names |= _length_prefixed_names(path.read_bytes())
        except OSError:
            continue
    for path in _metadata_files(root):
        if cancel and cancel():
            break
        if progress:
            progress(0, 1, f"Reading {path.name} for state names ({len(names)})...")
        try:
            names.update(IDENTIFIER_RE.findall(path.read_bytes()))
        except OSError:
            continue
    if progress and (data_blocks or names):
        progress(1, 1, f"State candidates: {len(names)}")
    return sorted(name.decode("ascii") for name in names)
