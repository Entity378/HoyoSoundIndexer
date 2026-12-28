import ctypes
import lzma
import os
import struct
import sys
from functools import cache
from pathlib import Path

try:
    from lz4.block import decompress as native_lz4_decompress
except ImportError:
    native_lz4_decompress = None

# AnimeStudio's block types: 5 is LZ4 inside mr0k, 6 HSR's Oodle and 7 Oodle inside mr0k.
TYPE_NONE = 0
TYPE_LZMA = 1
LZ4_TYPES = (2, 3, 5)
OODLE_TYPES = (6, 7, 9)
MR0K_TYPES = (5, 7)
# Oodle can write a few bytes past the decoded end.
_OODLE_SLACK = 0x10000


def decompress(block_type, block, out_size):
    if block_type == TYPE_NONE:
        return block[:out_size]
    if block_type in LZ4_TYPES:
        return lz4_decompress(block, out_size)
    if block_type in OODLE_TYPES:
        return oodle_decompress(block, out_size)
    if block_type == TYPE_LZMA:
        properties, dictionary_size = struct.unpack_from("<BI", block)
        lzma_filter = {
            "id": lzma.FILTER_LZMA1,
            "dict_size": dictionary_size,
            "lc": properties % 9,
            "lp": properties // 9 % 5,
            "pb": properties // 45,
        }
        return lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=[lzma_filter]).decompress(block[5:], out_size)
    raise ValueError(f"unsupported block type {block_type}")


def lz4_decompress(block, out_size):
    if native_lz4_decompress is not None:
        try:
            return native_lz4_decompress(block, uncompressed_size=out_size)
        except Exception:
            # A malformed or cut stream goes to the tolerant decoder below.
            pass
    out = bytearray(out_size)
    position = out_position = 0
    while position < len(block) and out_position < out_size:
        token = block[position]
        position += 1
        literal_size = token >> 4
        if literal_size == 15:
            extra_size, position = _lz4_extra_size(block, position)
            literal_size += extra_size
        out[out_position:out_position + literal_size] = block[position:position + literal_size]
        position += literal_size
        out_position += literal_size
        if position >= len(block):
            break
        distance = block[position] | block[position + 1] << 8
        position += 2
        match_size = token & 15
        if match_size == 15:
            extra_size, position = _lz4_extra_size(block, position)
            match_size += extra_size
        match_size += 4
        match_start = out_position - distance
        if match_size <= distance:
            out[out_position:out_position + match_size] = out[match_start:match_start + match_size]
        else:
            # The match overlaps what it writes.
            for i in range(match_size):
                out[out_position + i] = out[match_start + i]
        out_position += match_size
    return bytes(out)


def _lz4_extra_size(block, position):
    size = 0
    while block[position] == 255:
        size += 255
        position += 1
    return size + block[position], position + 1


@cache
def _oodle_function():
    package_folder = Path(__file__).resolve().parent
    bundle_folder = Path(getattr(sys, "_MEIPASS", package_folder))
    candidates = []
    if os.environ.get("WEM_FINDER_OOZ"):
        candidates.append(Path(os.environ["WEM_FINDER_OOZ"]))
    for name in ("AnimeStudio.Ooz.dll", "ooz.dll", "oo2core_9_win64.dll"):
        candidates += [bundle_folder / name, bundle_folder / "blkdec" / name, package_folder / name]
    for path in candidates:
        if path.is_file():
            function = ctypes.WinDLL(str(path)).Ooz_Decompress
            function.restype = ctypes.c_int
            function.argtypes = [
                ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
            ]
            return function
    raise RuntimeError("Oodle DLL not available (needed for this game/version)")


def oodle_decompress(block, out_size):
    out = ctypes.create_string_buffer(out_size + _OODLE_SLACK)
    written_size = _oodle_function()(block, len(block), out, out_size, 1, 0, 0, None, 0, None, None, None, None, 3)
    if written_size != out_size:
        raise RuntimeError(f"Oodle decompress wrote {written_size}, expected {out_size}")
    return out.raw[:out_size]
