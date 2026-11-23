#!/usr/bin/env python3
"""Verify A7R3 CamCore 5x9x9 3D LUT packing, 405-point permutation, and 8-bank partitioning.

Supports two modes:
1. `--offline` (or when no firmware path is given): Verifies the closed-form 8-bank parity
   permutation, signed 7-bit packing/unpacking, synthetic 405-point roundtrip, and 8-bank
   1,620-byte layout invariants with ZERO firmware blobs required.
2. `--av-cam /path/to/av-cam.bin` (or `--fw-root` / `$A7R3_FW_ROOT`): Additionally verifies
   the SHA-256 of `av-cam.bin` (`35e3ff3f...`), resolves the Thumb PC-relative table pointer at
   `0x63ac7948 + *(i32*)0x63ac7974 == 0x63e5e16e`, and asserts a word-for-word match between
   the firmware's 405-entry `u16` index table and `build_parity_permutation()`.
"""
from __future__ import annotations

import argparse
from itertools import product
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from sony_lut.camcore_lut import (  # noqa: E402
    AV_CAM_INDEX_TABLE_VA,
    BANK_OFFSETS,
    LUT_BYTE_SIZE,
    LUT_POINT_COUNT,
    build_parity_permutation,
    decode_lut_405,
    encode_lut_405,
    extract_avcam_permutation,
    join_banks,
    pack_sample,
    split_banks,
    unpack_sample,
)


def resolve_avcam_path(av_cam: Path | None, fw_root: Path | None) -> Path | None:
    if av_cam is not None:
        return av_cam
    root = fw_root
    if root is None:
        env_root = os.environ.get("A7R3_FW_ROOT", "").strip()
        if env_root:
            root = Path(env_root)
    if root is None:
        return None
    direct = root / "av-cam.bin"
    if direct.is_file():
        return direct
    nested = root / "filesystems/nflasha3/export/av-cam.bin"
    if nested.is_file():
        return nested
    raise FileNotFoundError(
        f"Could not locate av-cam.bin under {root} (checked av-cam.bin and filesystems/nflasha3/export/av-cam.bin)"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify A7R3 FW 3.10 CamCore 5x9x9 (405-point, 1,620-byte) 3D LUT format."
    )
    parser.add_argument("--av-cam", type=Path, help="Optional path to unpacked A7R3 FW 3.10 av-cam.bin")
    parser.add_argument(
        "--fw-root",
        type=Path,
        help="Optional root of unpacked A7R3 FW 3.10 tree (falls back to $A7R3_FW_ROOT if set)",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Force pure offline analytical verification without reading any firmware files",
    )
    parser.add_argument(
        "--no-sha256-check",
        action="store_true",
        help="Skip strict FW 3.10 SHA-256 check when inspecting an alternate av-cam.bin image",
    )
    args = parser.parse_args(argv)

    analytical_perm = build_parity_permutation()
    assert sorted(analytical_perm) == list(range(LUT_POINT_COUNT))

    av_path = None if args.offline else resolve_avcam_path(args.av_cam, args.fw_root)
    if av_path is not None:
        index_address, fw_perm = extract_avcam_permutation(
            av_path.read_bytes(),
            verify_sha256=not args.no_sha256_check,
        )
        assert index_address == AV_CAM_INDEX_TABLE_VA
        assert fw_perm == analytical_perm
        permutation = fw_perm
        print(f"verified 405-point permutation in av-cam.bin at {index_address:#010x} (exact parity match)")
    else:
        permutation = analytical_perm
        print(f"verified analytical 405-point 8-bank parity permutation (target VA {AV_CAM_INDEX_TABLE_VA:#010x})")

    assert all(
        unpack_sample(pack_sample((value, value, value))) == (value, value, value)
        for value in range(-64, 64)
    )
    assert pack_sample((-64, 63, -1)) == 0x403F7F

    samples = [(y - 2, cb - 4, cr - 4) for y, cb, cr in product(range(5), range(9), range(9))]
    payload = encode_lut_405(samples, permutation=permutation)
    assert len(payload) == LUT_BYTE_SIZE == BANK_OFFSETS[-1]
    assert decode_lut_405(payload, permutation=permutation) == samples

    banks = split_banks(payload)
    assert len(banks) == 8
    assert join_banks(banks) == payload

    print("verified signed 7-bit packing and synthetic 405-point round trip")
    print(f"verified partition into 8 banks, total {len(payload)} bytes")
    print("No target execution. No Sony FL2/FL3 payload generated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
