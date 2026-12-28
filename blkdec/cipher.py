# The ciphers of the HoYoverse containers, ported from AnimeStudio (Escartem, GPL-3.0).

import struct

from blkdec._keys import GF256Exp, GF256Log, Mr0kBlockKey, Mr0kExpansionKey, Mr0kInitVector, RC4_KEY

_AES_SBOX = bytes.fromhex(
    "637c777bf26b6fc53001672bfed7ab76ca82c97dfa5947f0add4a2af9ca472c0"
    "b7fd9326363ff7cc34a5e5f171d8311504c723c31896059a071280e2eb27b275"
    "09832c1a1b6e5aa0523bd6b329e32f8453d100ed20fcb15b6acbbe394a4c58cf"
    "d0efaafb434d338545f9027f503c9fa851a3408f929d38f5bcb6da2110fff3d2"
    "cd0c13ec5f974417c4a77e3d645d197360814fdc222a908846eeb814de5e0bdb"
    "e0323a0a4906245cc2d3ac629195e479e7c8376d8dd54ea96c56f4ea657aae08"
    "ba78252e1ca6b4c6e8dd741f4bbd8b8a703eb5664803f60e613557b986c11d9e"
    "e1f8981169d98e949b1e87e9ce5528df8ca1890dbfe6426841992d0fb054bb16"
)
_AES_INVERSE_SBOX = bytes(_AES_SBOX.index(value) for value in range(256))
_AES_ROUND_CONSTANTS = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)
# The byte each one comes from when the rows of a 16 byte block shift, one way and back.
_AES_SHIFTED_ROWS = (0, 5, 10, 15, 4, 9, 14, 3, 8, 13, 2, 7, 12, 1, 6, 11)
_AES_UNSHIFTED_ROWS = (0, 13, 10, 7, 4, 1, 14, 11, 8, 5, 2, 15, 12, 9, 6, 3)


def _multiplication_table(factor):
    table = bytearray(256)
    for value in range(256):
        shifted, left = value, factor
        while left:
            if left & 1:
                table[value] ^= shifted
            shifted = (shifted << 1) ^ (0x11B if shifted & 0x80 else 0)
            left >>= 1
    return bytes(table)


_TIMES_2 = _multiplication_table(2)
_TIMES_3 = _multiplication_table(3)
_TIMES_9 = _multiplication_table(9)
_TIMES_11 = _multiplication_table(11)
_TIMES_13 = _multiplication_table(13)
_TIMES_14 = _multiplication_table(14)


def _xor(first, second):
    return bytes(a ^ b for a, b in zip(first, second))


def aes_encrypt(key, block):
    # One 16 byte block with a 128-bit key.
    words = [key[i:i + 4] for i in range(0, 16, 4)]
    for i in range(4, 44):
        word = words[-1]
        if i % 4 == 0:
            word = (word[1:] + word[:1]).translate(_AES_SBOX)
            word = bytes([word[0] ^ _AES_ROUND_CONSTANTS[i // 4 - 1]]) + word[1:]
        words.append(_xor(words[-4], word))
    expanded_key = b"".join(words)

    state = _xor(block, expanded_key[:16])
    for round_number in range(1, 11):
        state = bytes(state[i] for i in _AES_SHIFTED_ROWS).translate(_AES_SBOX)
        if round_number < 10:
            mixed = bytearray()
            for i in range(0, 16, 4):
                a, b, c, d = state[i:i + 4]
                mixed.append(_TIMES_2[a] ^ _TIMES_3[b] ^ c ^ d)
                mixed.append(a ^ _TIMES_2[b] ^ _TIMES_3[c] ^ d)
                mixed.append(a ^ b ^ _TIMES_2[c] ^ _TIMES_3[d])
                mixed.append(_TIMES_3[a] ^ b ^ c ^ _TIMES_2[d])
            state = mixed
        state = _xor(state, expanded_key[round_number * 16:round_number * 16 + 16])
    return state


def _aes_decrypt(expanded_key, block):
    # AnimeStudio ships the key already expanded and in the order of decryption.
    state = _xor(block, expanded_key[:16])
    for round_number in range(1, 11):
        state = state.translate(_AES_INVERSE_SBOX)
        state = bytes(state[i] for i in _AES_UNSHIFTED_ROWS)
        if round_number < 10:
            mixed = bytearray()
            for i in range(0, 16, 4):
                a, b, c, d = state[i:i + 4]
                mixed.append(_TIMES_14[a] ^ _TIMES_11[b] ^ _TIMES_13[c] ^ _TIMES_9[d])
                mixed.append(_TIMES_9[a] ^ _TIMES_14[b] ^ _TIMES_11[c] ^ _TIMES_13[d])
                mixed.append(_TIMES_13[a] ^ _TIMES_9[b] ^ _TIMES_14[c] ^ _TIMES_11[d])
                mixed.append(_TIMES_11[a] ^ _TIMES_13[b] ^ _TIMES_9[c] ^ _TIMES_14[d])
            state = mixed
        state = _xor(state, expanded_key[round_number * 16:round_number * 16 + 16])
    return state


def mr0k_decrypt(data):
    data = bytearray(data)
    first_key = _aes_decrypt(Mr0kExpansionKey, data[0x04:0x14])
    second_key = _xor(data[0x74:0x84], Mr0kInitVector)
    third_key = _aes_decrypt(Mr0kExpansionKey, data[0x84:0x94])
    first_seed = struct.unpack_from("<Q", second_key)[0]
    second_seed = struct.unpack_from("<Q", third_key)[0]
    seed = (first_seed ^ second_seed ^ (first_seed + len(data) - 20)) & 0xFFFFFFFFFFFFFFFF
    seed_bytes = struct.pack("<Q", seed)
    encrypted_size = min((len(data) - 0x94) // 128 * 16, 0x400)
    data[0x84:0x94] = _xor(first_key, third_key)
    for i in range(encrypted_size):
        data[0x94 + i] ^= seed_bytes[i % 8] ^ Mr0kBlockKey[i % len(Mr0kBlockKey)]
    return bytes(data[0x14:])


def rc4_transform(buffer, start, end, key, operations):
    # RC4 in place, where the operations tell how each byte takes its key byte: xor, subtraction or addition.
    state = bytearray(RC4_KEY)
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % 8]) & 0xFF
        state[i], state[j] = state[j], state[i]
    i = j = 0
    for position in range(start, end):
        i = (i + 1) & 0xFF
        j = (j + state[i]) & 0xFF
        state[i], state[j] = state[j], state[i]
        key_byte = state[(state[i] + state[j]) & 0xFF]
        operation = operations[i % 8] % 3
        if operation == 0:
            buffer[position] ^= key_byte
        elif operation == 1:
            buffer[position] = (buffer[position] - key_byte) & 0xFF
        else:
            buffer[position] = (buffer[position] + key_byte) & 0xFF


def descramble(buffer, start, length, shift_rows, key, multipliers, sbox):
    # Three rounds in place on up to 16 bytes, each a shuffle, a GF(256) product, an S-box and a key.
    for round_number in (2, 1, 0):
        chunk = bytearray(length)
        for i in range(length):
            value = buffer[start + shift_rows[round_number * 16 + i] % length]
            product = 0
            if value and multipliers[i % 8]:
                product = GF256Exp[(GF256Log[multipliers[i % 8]] + GF256Log[value]) % 255]
            chunk[i] = key[i % 8] ^ sbox[i % 4 * 256 + product]
        buffer[start:start + length] = chunk
