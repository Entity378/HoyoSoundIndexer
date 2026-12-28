# A wem is a RIFF (RIFX when big endian) whose chunks, unlike a real RIFF's, carry no padding byte.

import struct

# Covers the chunks before data on every wem of ZZZ, GI and HSR.
HEADER_BYTES = 4096
CODEC_VORBIS = 0xFFFF
# Platinum ADPCM, which GI and HSR use next to Vorbis.
CODEC_PTADPCM = 0x8311
# Every Wwise Vorbis of these games keeps its setup inside a fmt chunk of this size.
_VORBIS_FMT_SIZE = 0x42
_VORBIS_SAMPLE_COUNT_OFFSET = 0x18


def wem_duration_ms(header):
    # Checked against vgmstream on both codecs, and None for another codec or a cut header.
    if header[:4] == b"RIFF":
        order = "<"
    elif header[:4] == b"RIFX":
        order = ">"
    else:
        return None
    fmt_offset, fmt_size, data_size = None, 0, None
    position = 12
    while position + 8 <= len(header):
        tag = header[position:position + 4]
        chunk_size = struct.unpack_from(f"{order}I", header, position + 4)[0]
        if tag == b"fmt ":
            fmt_offset, fmt_size = position + 8, chunk_size
        elif tag == b"data":
            data_size = chunk_size
            break
        position += 8 + chunk_size
    if fmt_offset is None or fmt_offset + 16 > len(header):
        return None
    codec, channels, sample_rate, _, block_align = struct.unpack_from(f"{order}HHIIH", header, fmt_offset)
    if not channels or not sample_rate:
        return None
    sample_count_offset = fmt_offset + _VORBIS_SAMPLE_COUNT_OFFSET
    if codec == CODEC_VORBIS and fmt_size == _VORBIS_FMT_SIZE and sample_count_offset + 4 <= len(header):
        sample_count = struct.unpack_from(f"{order}I", header, sample_count_offset)[0]
    elif codec == CODEC_PTADPCM and data_size is not None and block_align >= channels * 6:
        # Of the bytes a frame holds per channel, 4 are its header and each other one decodes to 2 samples.
        frame_size = block_align // channels
        sample_count = data_size // block_align * (frame_size - 4) * 2
    else:
        return None
    return sample_count * 1000 // sample_rate
