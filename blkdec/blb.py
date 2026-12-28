# The Blb3 container of current Genshin, from AnimeStudio (Escartem, GPL-3.0).

import struct

from blkdec._keys import Blb3Key, Blb3Mul, Blb3SBox, Blb3ShiftRow
from blkdec.cipher import aes_encrypt, descramble, rc4_transform
from blkdec.compression import OODLE_TYPES, TYPE_LZMA, TYPE_NONE, decompress

BLB_SIGNATURE = b"Blb\x03"
_HEADER_SIZE = 28
_ENCRYPTED_SIZE = 128


def iter_blb_blocks(data):
    # Every bundle concatenated in the file: stopping at the first one lost over 90% of the content.
    offset = 0
    while data[offset:offset + 4] == BLB_SIGNATURE:
        blocks, offset = _read_bundle(data, offset)
        yield from blocks
        while data[offset:offset + 1] == b"\0":
            offset += 1


def _read_bundle(data, offset):
    # Returns the decompressed blocks and where the bundle ends.
    info_size = struct.unpack_from("<I", data, offset + 4)[0]
    key = data[offset + 12:offset + _HEADER_SIZE]
    block_offset = offset + _HEADER_SIZE + info_size
    info = _decrypt(data[offset + _HEADER_SIZE:block_offset], key)
    last_size, block_type, size_exponent = struct.unpack_from("<4xI12xBB", info)
    block_count, table_offset = struct.unpack_from("<i4xq", info, 24)
    # The table holds where each compressed block ends, counted from the first one.
    block_ends = struct.unpack_from(f"<{block_count}I", info, 32 + table_offset)
    blocks = []
    start = 0
    for i, end in enumerate(block_ends):
        block = data[block_offset + start:block_offset + end]
        out_size = last_size if i == block_count - 1 else 1 << size_exponent
        # A later block as long as its content is stored as it is.
        is_stored = i > 0 and end - start == out_size
        actual_type = TYPE_NONE if is_stored else block_type
        if actual_type != TYPE_LZMA and not (actual_type in OODLE_TYPES and len(block) <= 6):
            block = _decrypt(block, key)
        blocks.append(decompress(actual_type, block, out_size))
        start = end
    return blocks, block_offset + start


def _decrypt(encrypted, key):
    buffer = bytearray(encrypted)
    for i in range(min(len(buffer), 16)):
        buffer[i] ^= key[i]
    if len(buffer) >= 16:
        buffer[:16] = aes_encrypt(key, bytes(buffer[:16]))
        rc4_transform(buffer, 16, min(len(buffer), _ENCRYPTED_SIZE), buffer[:8], buffer[8:16])
        descramble(buffer, 0, 16, Blb3ShiftRow, Blb3Key, Blb3Mul, Blb3SBox)
    return bytes(buffer)
