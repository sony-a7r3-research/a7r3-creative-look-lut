"""Offline unit tests for ILCE-7RM3 (FW 3.10) CamCore 5x9x9 (405-point) 3D LUT codec.

Requires ZERO firmware blobs (`av-cam.bin`) or camera media.
"""
from __future__ import annotations

from itertools import product
from struct import pack
import unittest

from sony_lut.camcore_lut import (
    AV_CAM_BASE,
    AV_CAM_INDEX_TABLE_VA,
    AV_CAM_REL_DISP_VA,
    AV_CAM_REL_PC_ANCHOR,
    BANK_OFFSETS,
    BANK_WORD_COUNTS,
    CHROMA_AXIS,
    LUMA_AXIS,
    LUT_BYTE_SIZE,
    LUT_POINT_COUNT,
    build_parity_permutation,
    clamp_luma_endpoint,
    clamp_signed7,
    decode_lut_405,
    encode_lut_405,
    extract_avcam_permutation,
    grid_slot_for_coord,
    join_banks,
    pack_sample,
    split_banks,
    unpack_sample,
)


class TestCamCoreLutCodec(unittest.TestCase):
    def test_grid_axes_and_bank_layout_invariants(self) -> None:
        self.assertEqual(LUMA_AXIS, (0, 64, 128, 192, 256))
        self.assertEqual(CHROMA_AXIS, (-128, -96, -64, -32, 0, 32, 64, 96, 128))
        self.assertEqual(len(LUMA_AXIS) * len(CHROMA_AXIS) * len(CHROMA_AXIS), LUT_POINT_COUNT)
        self.assertEqual(sum(BANK_WORD_COUNTS), LUT_POINT_COUNT)
        self.assertEqual(LUT_POINT_COUNT * 4, LUT_BYTE_SIZE)
        self.assertEqual(LUT_BYTE_SIZE, 1620)

        expected_offsets = [0]
        for words in BANK_WORD_COUNTS:
            expected_offsets.append(expected_offsets[-1] + words * 4)
        self.assertEqual(tuple(expected_offsets), BANK_OFFSETS)

    def test_signed7_clamping_and_endpoint_rules(self) -> None:
        self.assertEqual(clamp_signed7(-100), -64)
        self.assertEqual(clamp_signed7(-64), -64)
        self.assertEqual(clamp_signed7(0), 0)
        self.assertEqual(clamp_signed7(63), 63)
        self.assertEqual(clamp_signed7(99), 63)

        # Black endpoint (y_idx=0) suppresses negative delta; white endpoint (y_idx=4) suppresses positive
        self.assertEqual(clamp_luma_endpoint(0, -15), 0)
        self.assertEqual(clamp_luma_endpoint(0, 20), 20)
        self.assertEqual(clamp_luma_endpoint(2, -15), -15)
        self.assertEqual(clamp_luma_endpoint(2, 20), 20)
        self.assertEqual(clamp_luma_endpoint(4, 20), 0)
        self.assertEqual(clamp_luma_endpoint(4, -15), -15)

    def test_pack_unpack_roundtrip_and_range_validation(self) -> None:
        self.assertEqual(pack_sample((-64, 63, -1)), 0x403F7F)
        self.assertEqual(unpack_sample(0x403F7F), (-64, 63, -1))
        self.assertEqual(pack_sample((-90, 90, 0), clamp=True), pack_sample((-64, 63, 0)))

        boundary_vals = (-64, -63, -32, -1, 0, 1, 31, 62, 63)
        for h, m, l in product(boundary_vals, repeat=3):
            word = pack_sample((h, m, l))
            self.assertEqual(word >> 24, 0)
            self.assertEqual(word & 0x808080, 0)
            self.assertEqual(unpack_sample(word), (h, m, l))

        with self.assertRaises(ValueError):
            pack_sample((-65, 0, 0))
        with self.assertRaises(ValueError):
            pack_sample((0, 64, 0))
        with self.assertRaises(ValueError):
            unpack_sample(0x01000000)
        with self.assertRaises(ValueError):
            unpack_sample(0x00800000)

    def test_405_permutation_bijection_and_2x2x2_cube_parallel_banks(self) -> None:
        perm = build_parity_permutation()
        self.assertEqual(len(perm), 405)
        self.assertEqual(sorted(perm), list(range(405)))
        # Match known prefix from av-cam.bin 0x63e5e16e
        self.assertEqual(perm[:10], (0, 75, 1, 76, 2, 77, 3, 78, 4, 135))

        # Every 2x2x2 interpolation sub-cube in 5x9x9 (4 * 8 * 8 = 256 cubes) MUST touch all 8 banks!
        for y0 in range(4):
            for cb0 in range(8):
                for cr0 in range(8):
                    banks = set()
                    slots = set()
                    for dy, dcb, dcr in product((0, 1), repeat=3):
                        bank, slot = grid_slot_for_coord(y0 + dy, cb0 + dcb, cr0 + dcr)
                        self.assertGreaterEqual(slot, BANK_OFFSETS[bank] // 4)
                        self.assertLess(slot, BANK_OFFSETS[bank + 1] // 4)
                        banks.add(bank)
                        slots.add(slot)
                    self.assertEqual(banks, set(range(8)))
                    self.assertEqual(len(slots), 8)

    def test_encode_decode_405_and_8_bank_partition_roundtrip(self) -> None:
        samples = [
            (
                ((y * 17 - cb * 5 + cr * 3) % 128) - 64,
                ((cb * 13 - cr * 7 + y * 11) % 128) - 64,
                ((cr * 19 + y * 9 - cb * 3) % 128) - 64,
            )
            for y, cb, cr in product(range(5), range(9), range(9))
        ]
        payload = encode_lut_405(samples)
        self.assertEqual(len(payload), 1620)
        self.assertEqual(decode_lut_405(payload), samples)

        banks = split_banks(payload)
        self.assertEqual([len(b) for b in banks], [300, 240, 240, 192, 200, 160, 160, 128])
        self.assertEqual(join_banks(banks), payload)

        with self.assertRaises(ValueError):
            join_banks(banks[:7])
        with self.assertRaises(ValueError):
            join_banks([banks[0] + b"\x00", *banks[1:]])

    def test_synthetic_avcam_image_extractor(self) -> None:
        # Build a minimal synthetic memory image exercising PC-relative table resolution
        perm = build_parity_permutation()
        img_len = (AV_CAM_INDEX_TABLE_VA - AV_CAM_BASE) + 405 * 2 + 64
        fake_img = bytearray(img_len)
        disp = AV_CAM_INDEX_TABLE_VA - AV_CAM_REL_PC_ANCHOR
        disp_off = AV_CAM_REL_DISP_VA - AV_CAM_BASE
        fake_img[disp_off : disp_off + 4] = pack("<i", disp)
        tbl_off = AV_CAM_INDEX_TABLE_VA - AV_CAM_BASE
        fake_img[tbl_off : tbl_off + 405 * 2] = pack("<405H", *perm)

        resolved_va, extracted = extract_avcam_permutation(bytes(fake_img), verify_sha256=False)
        self.assertEqual(resolved_va, AV_CAM_INDEX_TABLE_VA)
        self.assertEqual(extracted, perm)


if __name__ == "__main__":
    unittest.main()
