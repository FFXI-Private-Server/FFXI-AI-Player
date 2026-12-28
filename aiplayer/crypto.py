"""The game's packet scrambling: a Blowfish variant and a fixed Huffman code.

Both read their tables from the server's own files, so they always match it.
"""
import hashlib
import re
import struct
from pathlib import Path

M = 0xFFFFFFFF


class Tables:
    def __init__(self, server_dir):
        server_dir = Path(server_dir)
        text = (server_dir / "src/common/blowfish.cpp").read_text()
        body = re.search(r"subkey\[4168\]\s*=\s*\{(.*?)\};", text, re.S)[1]
        raw = bytes(int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]{1,2})\b", body))
        if len(raw) != 4168:
            raise ValueError(f"expected 4168 Blowfish table bytes, found {len(raw)}")
        self.p = struct.unpack_from("<18I", raw, 0)
        self.s = struct.unpack_from("<1024I", raw, 72)

        words = struct.unpack("<512I", (server_dir / "res/compress.dat").read_bytes())
        self.enc = []
        for byte in range(256):
            i = (byte + 128) % 256  # the table is indexed by the signed byte plus 128
            length = words[256 + i]
            self.enc.append((words[i] & ((1 << length) - 1), length))
        self.longest = max(n for _, n in self.enc)
        self.dec = [(0, 0)] * (1 << self.longest)
        for byte, (code, length) in enumerate(self.enc):
            for high in range(1 << (self.longest - length)):
                self.dec[code | high << length] = (byte, length)


class Blowfish:
    def __init__(self, tables, key20):
        digest = hashlib.md5(key20).digest()
        zero = digest.find(0)
        if zero >= 0:
            digest = digest[:zero] + bytes(16 - zero)
        p, self.s, j = list(tables.p), list(tables.s), 0
        for i in range(18):
            data = 0
            for _ in range(4):
                # The server's key bytes are signed, so high ones fill the bits above them
                byte = digest[j]
                data = (data << 8 & M) | (byte if byte < 128 else byte | 0xFFFFFF00)
                j = (j + 1) % 16
            p[i] ^= data
        self.p = p
        left = right = 0
        for table in (p, self.s):
            for i in range(0, len(table), 2):
                left, right = self._block(left, right, p[:16], p[16], p[17])
                table[i], table[i + 1] = left, right

    def _block(self, left, right, rounds, last_right, last_left):
        s = self.s
        for k in rounds:
            left ^= k
            right ^= (((s[256 + (left >> 8 & 255)] & 1) ^ 32) + ((s[768 + (left >> 24)] & 1) ^ 32)
                      + s[512 + (left >> 16 & 255)] + s[left & 255]) & M
            left, right = right, left
        return right ^ last_left, left ^ last_right

    def _run(self, data, rounds, last_right, last_left):
        count = len(data) // 8 * 2
        words = list(struct.unpack_from(f"<{count}I", data))
        for i in range(0, count, 2):
            words[i], words[i + 1] = self._block(words[i], words[i + 1], rounds, last_right, last_left)
        return struct.pack(f"<{count}I", *words) + data[count * 4:]

    def encrypt(self, data):
        return self._run(data, self.p[:16], self.p[16], self.p[17])

    def decrypt(self, data):
        return self._run(data, self.p[17:1:-1], self.p[1], self.p[0])


def huffman_encode(tables, data):
    """Returns the encoded bytes and their length in bits."""
    acc = bits = 0
    for byte in data:
        code, length = tables.enc[byte]
        acc |= code << bits
        bits += length
    return b"\x01" + acc.to_bytes((bits + 7) // 8, "little"), bits + 8


def huffman_decode(tables, data, bits):
    if bits < 8 or bits > len(data) * 8:
        raise ValueError("bad length")
    bits -= 8
    if data[0] != 1:
        return data[1:1 + bits // 8]
    out, longest, dec, mask = bytearray(), tables.longest, tables.dec, (1 << tables.longest) - 1
    acc = have = used = 0
    source = iter(data[1:])
    while used < bits:
        while have < longest:
            acc |= next(source, 0) << have
            have += 8
        byte, length = dec[acc & mask]
        if not length or used + length > bits:
            break
        out.append(byte)
        acc >>= length
        have -= length
        used += length
    return bytes(out)
