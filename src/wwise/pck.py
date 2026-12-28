# AKPK packages: a language table, then the tables of banks, streamed sounds and externals.
# Externals have 64-bit ids, the hashes of the voice file paths.

import struct
from typing import NamedTuple

# A package's own language table renames or adds to these ids.
DEFAULT_LANGUAGES = {0: "sfx", 1: "english", 2: "chinese", 3: "japanese", 4: "korean"}


class PCKEntry(NamedTuple):
    file_id: int
    offset: int
    size: int
    lang_id: int


class PCKTables(NamedTuple):
    language_by_lang_id: dict
    bnks: list
    sounds: list
    externals: list

    def language(self, lang_id):
        return self.language_by_lang_id.get(lang_id, str(lang_id))


def _u32(f):
    return struct.unpack("<I", f.read(4))[0]


def _read_table(f, table_size, wide_ids=False):
    entries = []
    if table_size == 0:
        return entries
    for _ in range(_u32(f)):
        file_id = struct.unpack("<Q", f.read(8))[0] if wide_ids else _u32(f)
        block_size, size, start_block, lang_id = struct.unpack("<IIII", f.read(16))
        offset = start_block * block_size if block_size else start_block
        entries.append(PCKEntry(file_id, offset, size, lang_id))
    return entries


def parse_pck(path):
    language_by_lang_id = dict(DEFAULT_LANGUAGES)
    with open(path, "rb") as f:
        if f.read(4) != b"AKPK":
            raise ValueError("not AKPK")
        header_size = _u32(f)
        # The version is skipped, since the layout of every pck the games ship reads the same.
        _u32(f)
        languages_size = _u32(f)
        bnks_size = _u32(f)
        sounds_size = _u32(f)
        # Older packages end the header after three tables, with no externals.
        externals_size = 0
        if languages_size + bnks_size + sounds_size + 0x10 < header_size:
            externals_size = _u32(f)

        # Language names are addressed relative to the start of the language table.
        languages_offset = f.tell()
        name_offsets = []
        if languages_size > 0:
            for _ in range(_u32(f)):
                name_offset, lang_id = struct.unpack("<II", f.read(8))
                name_offsets.append((lang_id, languages_offset + name_offset))
        for lang_id, name_offset in name_offsets:
            f.seek(name_offset)
            name_bytes = b""
            while True:
                character = f.read(2)
                if len(character) < 2 or character == b"\x00\x00":
                    break
                name_bytes += character
            if name_bytes:
                language_by_lang_id[lang_id] = name_bytes.decode("utf-16-le", "ignore").lower()

        f.seek(languages_offset + languages_size)
        bnks = _read_table(f, bnks_size)
        sounds = _read_table(f, sounds_size)
        externals = _read_table(f, externals_size, wide_ids=True)
    return PCKTables(language_by_lang_id, bnks, sounds, externals)
