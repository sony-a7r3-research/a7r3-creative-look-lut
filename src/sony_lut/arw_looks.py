#!/usr/bin/env python3
"""Creative Look / Creative Style parameters and front-end tags from a Sony ARW (read-only).

Sony bodies store every Creative Look / Creative Style preset as an IFD inside the encrypted
SR2SubIFD (`sr2.py`); SR2SubIFD tag `0x74c0` lists their absolute file offsets and tag `0x7770`
names each preset (`Standard`, `Vivid`, ..., `FL2`, `FL3`).

Adapted from 751K/sony-a7m5-looks (MIT License).
"""
from __future__ import annotations

import argparse
import base64
from functools import lru_cache
import json
from pathlib import Path
import struct
from typing import Any

from . import sr2


def sr2_block_from_bytes(data: bytes) -> tuple[bytes, int, dict[int, tuple[int, Any, bytes]]]:
    """Return `(decrypted_block, base_offset, sr2_subifd_dict)` from raw ARW bytes."""
    return sr2.sr2_subifd_from_bytes(data)


@lru_cache(maxsize=4)
def sr2_block(path: str) -> tuple[bytes, int, dict[int, tuple[int, Any, bytes]]]:
    """Cached file wrapper returning `(decrypted_block, base_offset, sr2_subifd_dict)`."""
    data = Path(path).read_bytes()
    return sr2_block_from_bytes(data)


def _fmt(typ: int, val: Any) -> Any:
    if typ == 7:
        return "base64:" + base64.b64encode(bytes(val)).decode("ascii")
    if typ == 2:
        return val
    return val[0] if len(val) == 1 else " ".join(str(v) for v in val)


def main_tags_from_bytes(data: bytes) -> dict[str, Any]:
    """Extract formatted `SR2SubIFD` root tags from raw ARW bytes."""
    _, _, sub = sr2_block_from_bytes(data)
    return {f"0x{k:04x}": _fmt(*sub[k][:2]) for k in sorted(sub)}


def main_tags(path: str | Path) -> dict[str, Any]:
    """SR2SubIFD tags as `{'0x7310': '512 512 512 512', ...}`."""
    _, _, sub = sr2_block(str(path))
    return {f"0x{k:04x}": _fmt(*sub[k][:2]) for k in sorted(sub)}


def sony_model_id_from_bytes(data: bytes) -> int:
    """Extract `MakerNote` `0xb001` `SonyModelID` (`362` = ILCE-7RM3, `407` = ILCE-7M5)."""
    if data[:2] != b"II":
        raise ValueError("Not a little-endian TIFF/ARW file")
    ifd0 = sr2.ifd(data, struct.unpack_from("<I", data, 4)[0])
    exif = sr2.ifd(data, struct.unpack("<I", ifd0[0x8769][2])[0])
    mn = struct.unpack("<I", exif[0x927C][2])[0]
    note = sr2.ifd(data, mn + 12 if data[mn : mn + 4] == b"SONY" else mn)
    return int(note[0xB001][1][0])


def sony_model_id(path: str | Path) -> int:
    """Read `MakerNote` `0xb001` `SonyModelID` from an ARW file."""
    return sony_model_id_from_bytes(Path(path).read_bytes())


def raw_look_ifds_from_bytes(data: bytes) -> dict[str, dict[int, tuple[int, Any, bytes]]]:
    """Return unformatted `{name: {tag_id: (typ, val, raw)}}` for every preset in `0x74c0`."""
    blk, off, sub = sr2_block_from_bytes(data)
    out: dict[str, dict[int, tuple[int, Any, bytes]]] = {}
    for o in sub[0x74C0][1]:
        parsed = sr2.ifd(blk, o, base=off)
        name = str(parsed[0x7770][1])
        out[name] = parsed
    return out


def raw_look_ifds(path: str | Path) -> dict[str, dict[int, tuple[int, Any, bytes]]]:
    """Read unformatted `{name: {tag_id: (typ, val, raw)}}` for every preset in `0x74c0`."""
    blk, off, sub = sr2_block(str(path))
    out: dict[str, dict[int, tuple[int, Any, bytes]]] = {}
    for o in sub[0x74C0][1]:
        parsed = sr2.ifd(blk, o, base=off)
        name = str(parsed[0x7770][1])
        out[name] = parsed
    return out


def look_ifds_from_bytes(data: bytes) -> dict[str, dict[str, Any]]:
    """Return JSON-friendly `{ColorMode: {'0x7805': ..., 'ColorMode': name}}` from ARW bytes."""
    raw_map = raw_look_ifds_from_bytes(data)
    out: dict[str, dict[str, Any]] = {}
    for name, t in raw_map.items():
        g = {f"0x{k:04x}": _fmt(*t[k][:2]) for k in sorted(t) if k != 0x7770}
        g["ColorMode"] = name
        out[name] = g
    return out


def look_ifds(path: str | Path) -> dict[str, dict[str, Any]]:
    """Return JSON-friendly `{ColorMode: {'0x7805': ..., 'ColorMode': name}}` from an ARW file."""
    blk, off, sub = sr2_block(str(path))
    out: dict[str, dict[str, Any]] = {}
    for o in sub[0x74C0][1]:
        t = sr2.ifd(blk, o, base=off)
        g = {f"0x{k:04x}": _fmt(*t[k][:2]) for k in sorted(t) if k != 0x7770}
        g["ColorMode"] = t[0x7770][1]
        out[g["ColorMode"]] = g
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract Creative Look / Style IFDs from a Sony .ARW file.")
    parser.add_argument("arw", type=Path, help="Input Sony .ARW file")
    parser.add_argument("out_json", nargs="?", type=Path, help="Optional JSON output path")
    args = parser.parse_args(argv)

    looks = look_ifds(args.arw)
    print(", ".join(looks))
    if args.out_json is not None:
        args.out_json.write_text(json.dumps(looks, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
