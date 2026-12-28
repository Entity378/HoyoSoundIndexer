# The mhy0 and mhy1 containers: ZZZ's blocks today, and Genshin's before Blb3.

import struct

from blkdec._keys import GIMhyKey, GIMhyMul, GIMhyShiftRow, GISBox
from blkdec.cipher import aes_encrypt, descramble, rc4_transform
from blkdec.compression import lz4_decompress, oodle_decompress

MHY_SIGNATURES = (b"mhy0", b"mhy1")
# A node of the blocks info is a name in a field of fixed width, a flag, an int and an uint.
_NODE_SIZE = 0x105 + 1 + 6 + 7
_BLOCK_ENTRY_SIZE = 6 + 7
_OODLE_MARK = 0x8C


def iter_mhy_blocks(data, game):
    offset = 0
    while data[offset:offset + 4] in MHY_SIGNATURES:
        blocks, offset = _read_bundle(data, offset, game)
        yield from blocks
        while data[offset:offset + 1] == b"\0":
            offset += 1


def _read_bundle(data, offset, game):
    # Returns the decompressed blocks and where the bundle ends.
    is_mhy0 = data[offset:offset + 4] == b"mhy0"
    info_size = struct.unpack_from("<I", data, offset + 4)[0]
    info = bytearray(data[offset + 8:offset + 8 + info_size])
    block_offset = offset + 8 + info_size
    if is_mhy0:
        _descramble_header(info, 0x39, 28, game)
        info = info[32:]
    else:
        _descramble_header(info, 128, 28, game)
        info = info[48:]
    compressed_info = bytes(info[7:])
    decompress = oodle_decompress if compressed_info[:1] == bytes([_OODLE_MARK]) else lz4_decompress
    info = decompress(compressed_info, _read_uint(info, 0))

    position = 6 + _read_int(info, 0) * _NODE_SIZE
    block_count = _read_int(info, position)
    position += 6
    blocks = []
    for entry_offset in range(position, position + block_count * _BLOCK_ENTRY_SIZE, _BLOCK_ENTRY_SIZE):
        block_size = _read_int(info, entry_offset)
        if block_size < 0x10:
            raise ValueError(f"bad compressed block length {block_size}")
        block = bytearray(data[block_offset:block_offset + block_size])
        block_offset += block_size
        if is_mhy0:
            _descramble_header(block, 0x21, 8, game)
            block = block[12:]
        else:
            _descramble_header(block, 128, 8, game)
            block = block[28:]
        blocks.append(decompress(bytes(block), _read_uint(info, entry_offset + 6)))
    return blocks, block_offset


def _read_int(buffer, position):
    return buffer[position + 2] | buffer[position + 4] << 8 | buffer[position] << 16 | buffer[position + 5] << 24


def _read_uint(buffer, position):
    return buffer[position + 1] | buffer[position + 6] << 8 | buffer[position + 3] << 16 | buffer[position + 2] << 24


def _descramble_header(buffer, header_size, entry_size, game):
    # Only the first bytes of a block are scrambled, in place.
    header_size = min(header_size, len(buffer))
    rounded_size = (entry_size + 15) // 16 * 16
    if game == "ZZZ":
        _descramble_chunk(buffer, 4)
        if buffer[4:12] != b"mhynewec":
            raise ValueError("bad signature, expected mhynewec")
        if header_size <= 35:
            return
        _descramble_chunk(buffer, 20)
        encrypted = aes_encrypt(bytes(buffer[:16]), bytes(buffer[20:36]))
        buffer[20:36] = encrypted
        for i in range(4):
            buffer[i] ^= encrypted[i]
        rc4_transform(buffer, 20 + rounded_size, header_size, buffer[20:28], buffer[28:36])
        return
    for start in range(4, 4 + rounded_size, 16):
        _descramble_chunk(buffer, start)
    for i in range(4):
        buffer[i] ^= buffer[i + 4]
    for position in range(rounded_size + 4, header_size):
        buffer[position] ^= buffer[4 + (position - rounded_size - 4) % entry_size]


def _descramble_chunk(buffer, start):
    length = min(len(buffer) - 4, 16)
    descramble(buffer, start, length, GIMhyShiftRow, GIMhyKey, GIMhyMul, GISBox)
