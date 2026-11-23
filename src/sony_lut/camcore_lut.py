"""Sony ILCE-7RM3 (FW 3.10) CamCore 5x9x9 (405-point) Hardware 3D LUT Codec.

Reverse-engineered from RTOS image `av-cam.bin` (load base `0x635c6000`):
- `0x63ac7d8a` (`LutBuildOrCopy`) -> `0x63ac7934` (sample packer & index lookup)
- `0x63e5e16e` (405-entry `u16` 8-bank parity permutation table)
- `0x63bcf92c` (`CamCoreLutUpdate`) -> `0x63cbe37c` -> `0x63cbe22c` (8-bank SRAM writer)

Hardware Grid & Bank Architecture
---------------------------------
- Grid dimensions: `5 x 9 x 9 = 405` lattice points:
  - Luma axis (`Y`, 5 points): `(0, 64, 128, 192, 256)`
  - Chroma axes (`Cb`, `Cr`, 9 points each): `(-128, -96, -64, -32, 0, +32, +64, +96, +128)`
- Sample encoding: Three signed 7-bit deltas (`-64..+63`) packed into bytes `2, 1, 0` of a
  little-endian 32-bit word (`((high & 0x7F) << 16) | ((mid & 0x7F) << 8) | (low & 0x7F)`),
  with byte 3 (`bits 24..31`) equal to `0`.
- 8-Bank Parity Interleave (`1,620` bytes = `0x654`):
  For trilinear interpolation in CamCore ASIC hardware, every `2x2x2` unit cell's 8 vertices
  must be fetched simultaneously from 8 independent SRAM banks. Each grid coordinate
  `(y_idx, cb_idx, cr_idx)` is assigned to bank:
      `bank = ((y_idx & 1) << 2) | ((cb_idx & 1) << 1) | (cr_idx & 1)`
  giving word counts `(75, 60, 60, 48, 50, 40, 40, 32)` (`405` words = `1,620` bytes) and
  cumulative byte offsets `(0, 0x12c, 0x21c, 0x30c, 0x3cc, 0x494, 0x534, 0x5d4, 0x654)`.
"""
from __future__ import annotations

from hashlib import sha256
from struct import pack, unpack_from
from typing import Iterable, Sequence

AV_CAM_BASE = 0x635C6000
AV_CAM_SHA256 = "35e3ff3f931fa725928ab8c7493d4b9842e1f90c3fa7b90ab4e23274256dd800"
AV_CAM_REL_PC_ANCHOR = 0x63AC7948
AV_CAM_REL_DISP_VA = 0x63AC7974
AV_CAM_INDEX_TABLE_VA = 0x63E5E16E

LUMA_AXIS: tuple[int, ...] = (0, 64, 128, 192, 256)
CHROMA_AXIS: tuple[int, ...] = (-128, -96, -64, -32, 0, 32, 64, 96, 128)

LUT_SHAPE: tuple[int, int, int] = (5, 9, 9)
LUT_POINT_COUNT = 405
LUT_BYTE_SIZE = 0x654  # 1,620 bytes

BANK_WORD_COUNTS: tuple[int, ...] = (75, 60, 60, 48, 50, 40, 40, 32)
BANK_WORD_OFFSETS: tuple[int, ...] = (0, 75, 135, 195, 243, 293, 333, 373, 405)
BANK_OFFSETS: tuple[int, ...] = (0, 0x12C, 0x21C, 0x30C, 0x3CC, 0x494, 0x534, 0x5D4, 0x654)

Sample3 = tuple[int, int, int]


def clamp_signed7(value: int) -> int:
    """Clamp an integer delta into CamCore's signed 7-bit range `[-64, +63]`."""
    if value < -64:
        return -64
    if value > 63:
        return 63
    return int(value)


def clamp_luma_endpoint(y_idx: int, delta_y: int) -> int:
    """Apply `LutBuildOrCopy` (`0x63ac8078..0x63ac8090`) luma endpoint clamp rules.

    - First clamp into `[-64, +63]`.
    - At black endpoint `y_idx == 0` (`Y = 0`), negative luma deltas clamp to `0`.
    - At white endpoint `y_idx == 4` (`Y = 256`), positive luma deltas clamp to `0`.
    """
    if not 0 <= y_idx < 5:
        raise ValueError(f"y_idx must be in 0..4, got {y_idx}")
    clamped = clamp_signed7(delta_y)
    if y_idx == 0 and clamped < 0:
        return 0
    if y_idx == 4 and clamped > 0:
        return 0
    return clamped


def pack_sample(sample: Sequence[int], *, clamp: bool = False) -> int:
    """Pack `(high, middle, low)` signed 7-bit deltas into a 32-bit CamCore LUT word."""
    if len(sample) != 3:
        raise ValueError(f"Expected 3-component LUT sample, got {len(sample)} components")
    high, middle, low = (int(sample[0]), int(sample[1]), int(sample[2]))
    if clamp:
        high = clamp_signed7(high)
        middle = clamp_signed7(middle)
        low = clamp_signed7(low)
    elif any(v < -64 or v > 63 for v in (high, middle, low)):
        raise ValueError(f"Sample {(high, middle, low)} outside signed 7-bit range [-64, 63]")
    return ((high & 0x7F) << 16) | ((middle & 0x7F) << 8) | (low & 0x7F)


def unpack_sample(word: int) -> Sample3:
    """Unpack a 32-bit CamCore LUT word into `(high, middle, low)` in `[-64, +63]`."""
    if word < 0 or word > 0xFFFFFFFF:
        raise ValueError(f"32-bit word out of range: {word:#x}")
    if (word >> 24) != 0:
        raise ValueError(f"Reserved top byte (bits 24..31) must be zero, got {word:#010x}")
    if word & 0x808080:
        raise ValueError(f"Reserved bit 7 set in packed 7-bit channel byte: {word:#010x}")
    return (
        ((word >> 16) & 0x3F) - ((word >> 16) & 0x40),
        ((word >> 8) & 0x3F) - ((word >> 8) & 0x40),
        (word & 0x3F) - (word & 0x40),
    )


def grid_slot_for_coord(y_idx: int, cb_idx: int, cr_idx: int) -> tuple[int, int]:
    """Compute `(bank, slot_index)` for logical grid coordinate `(y_idx, cb_idx, cr_idx)`.

    Matches the 405-entry `u16` lookup table at `av-cam.bin` `0x63e5e16e` identically.
    """
    if not (0 <= y_idx < 5 and 0 <= cb_idx < 9 and 0 <= cr_idx < 9):
        raise ValueError(f"Grid coordinate {(y_idx, cb_idx, cr_idx)} outside 5x9x9 bounds")
    bank = ((y_idx & 1) << 2) | ((cb_idx & 1) << 1) | (cr_idx & 1)
    ncb_half = 5 if (cb_idx & 1) == 0 else 4
    ncr_half = 5 if (cr_idx & 1) == 0 else 4
    in_bank_index = (y_idx >> 1) * (ncb_half * ncr_half) + (cb_idx >> 1) * ncr_half + (cr_idx >> 1)
    return bank, BANK_WORD_OFFSETS[bank] + in_bank_index


def build_parity_permutation() -> tuple[int, ...]:
    """Generate the canonical 405-entry `(y, cb, cr)` -> hardware word-slot permutation."""
    slots: list[int] = []
    for y_idx in range(5):
        for cb_idx in range(9):
            for cr_idx in range(9):
                _, slot = grid_slot_for_coord(y_idx, cb_idx, cr_idx)
                slots.append(slot)
    return tuple(slots)


def extract_avcam_permutation(
    av_cam_bytes: bytes,
    *,
    verify_sha256: bool = True,
) -> tuple[int, tuple[int, ...]]:
    """Read `(table_va, permutation_405)` directly from an A7R3 FW 3.10 `av-cam.bin` image."""
    if verify_sha256:
        digest = sha256(av_cam_bytes).hexdigest()
        if digest != AV_CAM_SHA256:
            raise ValueError(
                f"Unexpected av-cam.bin SHA-256: got {digest}, expected {AV_CAM_SHA256}"
            )
    disp = unpack_from("<i", av_cam_bytes, AV_CAM_REL_DISP_VA - AV_CAM_BASE)[0]
    index_address = (AV_CAM_REL_PC_ANCHOR + disp) & 0xFFFFFFFF
    table_offset = index_address - AV_CAM_BASE
    if table_offset < 0 or table_offset + LUT_POINT_COUNT * 2 > len(av_cam_bytes):
        raise ValueError(f"Resolved LUT index table VA {index_address:#010x} outside av-cam.bin")
    indexes = unpack_from(f"<{LUT_POINT_COUNT}H", av_cam_bytes, table_offset)
    if sorted(indexes) != list(range(LUT_POINT_COUNT)):
        raise ValueError("Extracted table is not a bijection on 0..404")
    return index_address, tuple(int(v) for v in indexes)


def encode_lut_405(
    samples: Sequence[Sequence[int]],
    *,
    permutation: Sequence[int] | None = None,
    clamp: bool = False,
) -> bytes:
    """Serialize 405 logical `(Y, Cb, Cr)`-ordered samples into the 1,620-byte CamCore payload."""
    if len(samples) != LUT_POINT_COUNT:
        raise ValueError(f"Expected {LUT_POINT_COUNT} samples, got {len(samples)}")
    perm = build_parity_permutation() if permutation is None else tuple(permutation)
    if len(perm) != LUT_POINT_COUNT or sorted(perm) != list(range(LUT_POINT_COUNT)):
        raise ValueError("Invalid 405-point permutation table")
    words = [0] * LUT_POINT_COUNT
    for slot, sample in zip(perm, samples):
        words[slot] = pack_sample(sample, clamp=clamp)
    return pack(f"<{LUT_POINT_COUNT}I", *words)


def decode_lut_405(
    payload: bytes,
    *,
    permutation: Sequence[int] | None = None,
) -> list[Sample3]:
    """Deserialize a 1,620-byte CamCore payload back into 405 logical `(Y, Cb, Cr)` samples."""
    if len(payload) != LUT_BYTE_SIZE:
        raise ValueError(f"Expected {LUT_BYTE_SIZE}-byte CamCore LUT payload, got {len(payload)} bytes")
    perm = build_parity_permutation() if permutation is None else tuple(permutation)
    if len(perm) != LUT_POINT_COUNT or sorted(perm) != list(range(LUT_POINT_COUNT)):
        raise ValueError("Invalid 405-point permutation table")
    return [unpack_sample(unpack_from("<I", payload, slot * 4)[0]) for slot in perm]


def split_banks(payload: bytes) -> tuple[bytes, ...]:
    """Partition a 1,620-byte CamCore LUT payload into its 8 hardware SRAM bank slices."""
    if len(payload) != LUT_BYTE_SIZE:
        raise ValueError(f"Expected {LUT_BYTE_SIZE} bytes, got {len(payload)}")
    return tuple(
        payload[lo:hi] for lo, hi in zip(BANK_OFFSETS[:-1], BANK_OFFSETS[1:])
    )


def join_banks(banks: Iterable[bytes]) -> bytes:
    """Concatenate and validate 8 hardware SRAM bank slices into a 1,620-byte LUT payload."""
    bank_list = list(banks)
    if len(bank_list) != 8:
        raise ValueError(f"Expected 8 banks, got {len(bank_list)}")
    expected_sizes = [
        (hi - lo) for lo, hi in zip(BANK_OFFSETS[:-1], BANK_OFFSETS[1:])
    ]
    for idx, (chunk, expected) in enumerate(zip(bank_list, expected_sizes)):
        if len(chunk) != expected:
            raise ValueError(f"Bank {idx} expected {expected} bytes, got {len(chunk)} bytes")
    return b"".join(bank_list)
