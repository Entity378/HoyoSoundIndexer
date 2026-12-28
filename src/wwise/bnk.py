import struct
from dataclasses import dataclass, field

# A chunk claiming to run further past the bank than this is garbage and ends the walk.
_CHUNK_OVERRUN_SLACK = 16
_BKHD_FIELDS_SIZE = 12
_DIDX_ENTRY_SIZE = 12


@dataclass(slots=True)
class BNKInfo:
    file_path: str
    language: str
    # The id of the pck table, while header_bnk_id is the one in the bank's own BKHD chunk.
    bnk_id: int = 0
    header_bnk_id: int = 0
    hirc_offset: int = 0
    hirc_size: int = 0
    # (wem id, absolute offset, size) of each wem.
    embedded_wems: list = field(default_factory=list)


def read_bnk_chunks(f, bnk_offset, bnk_size, bnk):
    end = bnk_offset + bnk_size
    position = bnk_offset
    didx_entries = []
    data_offset = None
    while position + 8 <= end:
        f.seek(position)
        chunk_header = f.read(8)
        if len(chunk_header) < 8:
            break
        tag = chunk_header[:4]
        chunk_size = struct.unpack("<I", chunk_header[4:])[0]
        payload_offset = position + 8
        if payload_offset + chunk_size > end + _CHUNK_OVERRUN_SLACK:
            break
        if tag == b"BKHD":
            fields = f.read(min(_BKHD_FIELDS_SIZE, chunk_size))
            if len(fields) == _BKHD_FIELDS_SIZE:
                _, bnk.header_bnk_id, _ = struct.unpack("<III", fields)
        elif tag == b"DIDX":
            didx = f.read(chunk_size)
            for i in range(len(didx) // _DIDX_ENTRY_SIZE):
                didx_entries.append(struct.unpack_from("<III", didx, i * _DIDX_ENTRY_SIZE))
        elif tag == b"DATA":
            data_offset = payload_offset
        elif tag == b"HIRC":
            bnk.hirc_offset = payload_offset
            bnk.hirc_size = chunk_size
        position = payload_offset + chunk_size
    # DIDX offsets are relative to the DATA payload, which may come after it.
    if data_offset is not None:
        for wem_id, wem_offset, wem_size in didx_entries:
            bnk.embedded_wems.append((wem_id, data_offset + wem_offset, wem_size))
