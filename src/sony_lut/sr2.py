#!/usr/bin/env python3
"""Read the encrypted Sony SR2SubIFD of an ARW (read-only; same cipher as dcraw's sony_decrypt).

IFD0 tag 0xc634 (DNGPrivateData) -> SR2Private IFD with 0x7200 (offset), 0x7201 (length),
0x7221 (key). The SR2SubIFD block is XOR-decrypted and parsed as a little-endian TIFF IFD whose
value offsets are absolute file offsets.

Adapted from 751K/sony-a7m5-looks (MIT License).
Usage: python3 -m sony_lut.sr2 ARW [TAG ...]   (tags in hex, e.g. 0x7984)
"""
from __future__ import annotations

import argparse
from pathlib import Path
import struct
from typing import Any

TYPES: dict[int, tuple[str, int]] = {
    1: ("B", 1),
    2: ("s", 1),
    3: ("H", 2),
    4: ("I", 4),
    5: ("II", 8),
    6: ("b", 1),
    7: ("B", 1),
    8: ("h", 2),
    9: ("i", 4),
    10: ("ii", 8),
    11: ("f", 4),
    12: ("d", 8),
    13: ("I", 4),
}


def ifd(buf: bytes | memoryview, off: int, base: int = 0) -> dict[int, tuple[int, Any, bytes]]:
    """Parse a little-endian TIFF IFD at file offset `off` inside `buf` (loaded at `base`)."""
    rel = off - base
    if rel < 0 or rel + 2 > len(buf):
        raise ValueError(f"IFD offset {off:#x} out of bounds for buffer length {len(buf)} (base={base:#x})")
    n = struct.unpack_from("<H", buf, rel)[0]
    out: dict[int, tuple[int, Any, bytes]] = {}
    for i in range(n):
        entry_off = rel + 2 + 12 * i
        tag, typ, cnt, raw = struct.unpack_from("<HHI4s", buf, entry_off)
        fmt, size = TYPES.get(typ, ("B", 1))
        total = size * cnt
        if total <= 4:
            data = bytes(raw[:total])
        else:
            val_off = struct.unpack("<I", raw)[0] - base
            if val_off < 0 or val_off + total > len(buf):
                raise ValueError(
                    f"Tag {tag:#06x} value slice [{val_off:#x}:{val_off + total:#x}] out of bounds"
                )
            data = bytes(buf[val_off : val_off + total])
        if typ == 2:
            val: Any = data.split(b"\0")[0].decode("latin-1")
        elif typ in (5, 10):
            val = list(struct.unpack("<%d%s" % (2 * cnt, fmt[0]), data))
        else:
            val = list(struct.unpack("<%d%s" % (cnt, fmt), data))
        out[tag] = (typ, val, raw)
    return out


def decrypt(block: bytes, key: int) -> bytes:
    """Apply Sony's involutive 128-word LFSR XOR stream cipher (`dcraw` `sony_decrypt`).

    Because this is an additive keystream XOR cipher dependent only on `key`, calling
    `decrypt(decrypt(data, key), key)` reproduces `data` identically (including any
    trailing 1..3 bytes when `len(block) % 4 != 0`).
    """
    key &= 0xFFFFFFFF
    pad = [0] * 128
    for p in range(4):
        key = (key * 48828125 + 1) & 0xFFFFFFFF
        pad[p] = key
    pad[3] = ((pad[3] << 1) | ((pad[0] ^ pad[2]) >> 31)) & 0xFFFFFFFF
    for p in range(4, 127):
        pad[p] = (((pad[p - 4] ^ pad[p - 2]) << 1) | ((pad[p - 3] ^ pad[p - 1]) >> 31)) & 0xFFFFFFFF
    pad = [int.from_bytes(v.to_bytes(4, "little"), "big") for v in pad]  # htonl
    word_count = len(block) // 4
    words = list(struct.unpack("<%dI" % word_count, block[: word_count * 4]))
    p = 127
    for i in range(len(words)):
        pad[p & 127] = pad[(p + 1) & 127] ^ pad[(p + 65) & 127]
        words[i] ^= pad[p & 127]
        p += 1
    return struct.pack("<%dI" % len(words), *words) + block[word_count * 4 :]


def sr2_subifd_from_bytes(data: bytes) -> tuple[bytes, int, dict[int, tuple[int, Any, bytes]]]:
    """Decrypt and parse `SR2SubIFD` from raw little-endian TIFF/ARW bytes."""
    if data[:2] != b"II":
        raise ValueError("Not a little-endian TIFF/ARW file (expected 'II' header)")
    ifd0 = ifd(data, struct.unpack_from("<I", data, 4)[0])
    priv = struct.unpack("<I", ifd0[0xC634][2])[0]
    sr2p = ifd(data, priv)
    off, length = sr2p[0x7200][1][0], sr2p[0x7201][1][0]
    key = struct.unpack("<I", sr2p[0x7221][2])[0]  # dcraw: key = get4() (II order)
    block = decrypt(data[off : off + length], key)
    return block, off, ifd(block, off, base=off)


def sr2_subifd(path: str | Path) -> dict[int, tuple[int, Any, bytes]]:
    """Read an `.ARW` file and return its decrypted `SR2SubIFD` tag map."""
    data = Path(path).read_bytes()
    _, _, parsed = sr2_subifd_from_bytes(data)
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Decrypt and print Sony ARW SR2SubIFD tags (read-only).")
    parser.add_argument("arw", type=Path, help="Path to Sony .ARW file")
    parser.add_argument("tags", nargs="*", help="Optional hex tag IDs to print (e.g. 0x74c0 0x7805)")
    args = parser.parse_args(argv)

    tags = sr2_subifd(args.arw)
    want = [int(t, 16) for t in args.tags] or sorted(tags)
    for t in want:
        if t in tags:
            print(hex(t), tags[t][1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
