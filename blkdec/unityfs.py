# UnityFS bundles, and Star Rail's ENCR ones, a UnityFS with no version strings and no hash.

import struct

from blkdec.cipher import mr0k_decrypt
from blkdec.compression import MR0K_TYPES, decompress

UNITYFS_SIGNATURE = b"UnityFS\0"
ENCR_SIGNATURE = b"ENCR\0"
_FLAG_INFO_AT_END = 0x80
_BLOCK_TYPE_MASK = 0x3F


def iter_unityfs_blocks(data):
    offset = 0
    while data.startswith(UNITYFS_SIGNATURE, offset):
        position = offset + len(UNITYFS_SIGNATURE)
        version = struct.unpack_from(">I", data, position)[0]
        # The version and the revision of Unity.
        position = data.index(b"\0", position + 4) + 1
        position = data.index(b"\0", position) + 1
        blocks_offset = position + 20
        if version >= 7:
            blocks_offset = (blocks_offset + 15) // 16 * 16
        # A 16 byte hash comes before the block count.
        blocks, offset = _read_bundle(data, offset, position, blocks_offset, 16)
        yield from blocks
        while data[offset:offset + 1] == b"\0":
            offset += 1


def iter_encr_blocks(data):
    offset = 0
    while data.startswith(ENCR_SIGNATURE, offset):
        position = offset + len(ENCR_SIGNATURE)
        blocks, offset = _read_bundle(data, offset, position, position + 20, 0)
        yield from blocks
        # Anything between two bundles is padding.
        offset = data.find(ENCR_SIGNATURE, offset)
        if offset < 0:
            return


def _read_bundle(data, offset, position, blocks_offset, count_offset):
    # Returns the decompressed blocks and where the bundle ends.
    bundle_size, compressed_info_size, info_size, flags = struct.unpack_from(">qIII", data, position)
    info_offset = blocks_offset
    if flags & _FLAG_INFO_AT_END:
        info_offset = offset + bundle_size - compressed_info_size
    else:
        blocks_offset += compressed_info_size
    info = _decompress(flags, data[info_offset:info_offset + compressed_info_size], info_size)
    block_count = struct.unpack_from(">i", info, count_offset)[0]
    blocks = []
    for i in range(block_count):
        out_size, block_size, block_flags = struct.unpack_from(">IIH", info, count_offset + 4 + i * 10)
        blocks.append(_decompress(block_flags, data[blocks_offset:blocks_offset + block_size], out_size))
        blocks_offset += block_size
    return blocks, max(offset + bundle_size, blocks_offset)


def _decompress(flags, block, out_size):
    block_type = flags & _BLOCK_TYPE_MASK
    if block_type in MR0K_TYPES and block.startswith(b"mr0k"):
        block = mr0k_decrypt(block)
    return decompress(block_type, block, out_size)
