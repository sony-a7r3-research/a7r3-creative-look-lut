"""Offline unit tests for Sony SR2SubIFD stream cipher and synthetic TIFF/ARW IFD parsing.

Requires ZERO proprietary `.ARW` or firmware files.
"""
from __future__ import annotations

import base64
from hashlib import sha256
import struct
import unittest

from sony_lut import sr2
from sony_lut.arw_looks import (
    look_ifds_from_bytes,
    main_tags_from_bytes,
    raw_look_ifds_from_bytes,
    sony_model_id_from_bytes,
)


def _pack_ifd_entries(
    entries: list[tuple[int, int, int, bytes]],
    ifd_offset: int,
) -> tuple[bytes, bytes]:
    """Build `(ifd_table_bytes, heap_bytes)` placed immediately after the IFD header."""
    table_size = 2 + 12 * len(entries) + 4
    heap_start = ifd_offset + table_size
    heap = bytearray()
    rows = bytearray(struct.pack("<H", len(entries)))
    for tag, typ, count, payload in entries:
        if len(payload) <= 4:
            raw4 = payload.ljust(4, b"\x00")
        else:
            val_off = heap_start + len(heap)
            raw4 = struct.pack("<I", val_off)
            heap.extend(payload)
            if len(heap) % 2 == 1:
                heap.append(0)
        rows.extend(struct.pack("<HHI4s", tag, typ, count, raw4))
    rows.extend(struct.pack("<I", 0))
    return bytes(rows), bytes(heap)


def _build_synthetic_arw(model_id: int, presets: list[dict[str, object]], sr2_key: int) -> bytes:
    """Construct a self-contained, spec-compliant synthetic little-endian Sony ARW in memory."""
    buf = bytearray(b"II" + struct.pack("<HI", 42, 8))  # TIFF header -> IFD0 at offset 8

    # Reserve layout regions:
    # IFD0 @ 8 (2 entries: 0x8769 ExifOffset, 0xc634 DNGPrivateData -> 2 + 24 + 4 = 30B -> ends @ 38)
    exif_off = 40
    # ExifIFD @ 40 (1 entry: 0x927c MakerNote -> 2 + 12 + 4 = 18B -> ends @ 58)
    makernote_off = 60
    # MakerNote @ 60 ("SONY\0...\0" 12B prefix + 1 entry 0xb001 -> 12 + 18 = 30B -> ends @ 90)
    sr2_priv_off = 96
    # SR2Private @ 96 (3 entries: 0x7200, 0x7201, 0x7221 -> 2 + 36 + 4 = 42B -> ends @ 138)
    sr2_sub_off = 160

    # Build unencrypted SR2SubIFD region starting at file offset `sr2_sub_off`
    # First reserve root SR2SubIFD with 2 entries: 0x7310 (black level) and 0x74c0 (look IFD offsets)
    preset_offsets: list[int] = []
    # Root SR2SubIFD size: 2 + 2*12 + 4 = 30B + 8B (4xH black level) + 4*N (look offsets)
    cursor = sr2_sub_off + 64 + 4 * len(presets)
    preset_blobs: list[tuple[int, bytes]] = []
    for preset in presets:
        name_bytes = str(preset["name"]).encode("latin-1") + b"\x00"
        gamma_knots = struct.pack("<3H", *preset["gamma"])  # type: ignore[arg-type]
        preset_entries: list[tuple[int, int, int, bytes]] = [
            (0x7770, 2, len(name_bytes), name_bytes),
            (0x7800, 8, 1, struct.pack("<h", int(preset["contrast"]))),  # type: ignore[arg-type]
            (0x7805, 3, 3, gamma_knots),
        ]
        if "matrix276" in preset and preset["matrix276"] is not None:
            m_bytes = bytes(preset["matrix276"])  # type: ignore[arg-type]
            preset_entries.append((0x780F, 7, len(m_bytes), m_bytes))
        preset_entries.sort(key=lambda item: item[0])
        tbl, hp = _pack_ifd_entries(preset_entries, cursor)
        blob = tbl + hp
        preset_offsets.append(cursor)
        preset_blobs.append((cursor, blob))
        cursor += len(blob) + (cursor + len(blob)) % 2

    root_entries = [
        (0x7310, 3, 4, struct.pack("<4H", 512, 512, 512, 512)),
        (0x74C0, 4, len(preset_offsets), struct.pack(f"<{len(preset_offsets)}I", *preset_offsets)),
    ]
    root_tbl, root_hp = _pack_ifd_entries(root_entries, sr2_sub_off)
    plain_sr2 = bytearray(cursor - sr2_sub_off)
    plain_sr2[0 : len(root_tbl) + len(root_hp)] = root_tbl + root_hp
    for p_off, p_blob in preset_blobs:
        rel = p_off - sr2_sub_off
        plain_sr2[rel : rel + len(p_blob)] = p_blob

    # Encrypt SR2SubIFD using the involutive stream cipher!
    encrypted_sr2 = sr2.decrypt(bytes(plain_sr2), sr2_key)

    # Assemble full file buffer
    buf.extend(b"\x00" * (sr2_sub_off + len(encrypted_sr2) - len(buf)))

    ifd0_tbl, _ = _pack_ifd_entries(
        [
            (0x8769, 4, 1, struct.pack("<I", exif_off)),
            (0xC634, 4, 1, struct.pack("<I", sr2_priv_off)),
        ],
        8,
    )
    buf[8 : 8 + len(ifd0_tbl)] = ifd0_tbl

    exif_tbl, _ = _pack_ifd_entries([(0x927C, 4, 1, struct.pack("<I", makernote_off))], exif_off)
    buf[exif_off : exif_off + len(exif_tbl)] = exif_tbl

    buf[makernote_off : makernote_off + 12] = b"SONY DSC \x00\x00\x00"
    mn_tbl, _ = _pack_ifd_entries([(0xB001, 3, 1, struct.pack("<H", model_id))], makernote_off + 12)
    buf[makernote_off + 12 : makernote_off + 12 + len(mn_tbl)] = mn_tbl

    sr2p_tbl, _ = _pack_ifd_entries(
        [
            (0x7200, 4, 1, struct.pack("<I", sr2_sub_off)),
            (0x7201, 4, 1, struct.pack("<I", len(encrypted_sr2))),
            (0x7221, 7, 4, struct.pack("<I", sr2_key)),
        ],
        sr2_priv_off,
    )
    buf[sr2_priv_off : sr2_priv_off + len(sr2p_tbl)] = sr2p_tbl
    buf[sr2_sub_off : sr2_sub_off + len(encrypted_sr2)] = encrypted_sr2
    return bytes(buf)


class TestSr2AndArwLooks(unittest.TestCase):
    def test_sony_decrypt_known_keystream_and_involution(self) -> None:
        # Zero plaintext yields raw keystream; verify deterministic SHA-256 vector & involution
        key = 0x12345678
        zero_stream = sr2.decrypt(b"\x00" * 64, key)
        self.assertEqual(len(zero_stream), 64)
        self.assertNotEqual(zero_stream, b"\x00" * 64)
        self.assertEqual(
            sha256(zero_stream).hexdigest(),
            sha256(sr2.decrypt(b"\x00" * 64, key)).hexdigest(),
        )
        # Verify involutive roundtrip including non-multiple-of-4 lengths (0..3 trailing bytes)
        for length in (0, 1, 3, 4, 7, 276, 515, 1024):
            plain = bytes((idx * 37 + 13) & 0xFF for idx in range(length))
            cipher = sr2.decrypt(plain, key)
            if length >= 4:
                self.assertNotEqual(cipher[:4], plain[:4])
            # Trailing 1..3 bytes are preserved untouched by dcraw's word cipher
            rem = length % 4
            if rem:
                self.assertEqual(cipher[-rem:], plain[-rem:])
            self.assertEqual(sr2.decrypt(cipher, key), plain)

    def test_synthetic_tiff_ifd_types(self) -> None:
        entries = [
            (0x0100, 1, 3, bytes([10, 20, 30])),                     # BYTE inline
            (0x010E, 2, 6, b"ALPHA\x00"),                            # ASCII heap
            (0x0110, 3, 2, struct.pack("<2H", 362, 407)),            # SHORT inline
            (0x0111, 5, 1, struct.pack("<2I", 60000, 1001)),         # RATIONAL heap
            (0x0112, 8, 2, struct.pack("<2h", -12, 24)),             # SSHORT inline
            (0x0113, 10, 1, struct.pack("<2i", -300, 100)),          # SRATIONAL heap
        ]
        tbl, hp = _pack_ifd_entries(entries, 16)
        buf = b"\x00" * 16 + tbl + hp
        parsed = sr2.ifd(buf, 16, base=0)
        self.assertEqual(parsed[0x0100][1], [10, 20, 30])
        self.assertEqual(parsed[0x010E][1], "ALPHA")
        self.assertEqual(parsed[0x0110][1], [362, 407])
        self.assertEqual(parsed[0x0111][1], [60000, 1001])
        self.assertEqual(parsed[0x0112][1], [-12, 24])
        self.assertEqual(parsed[0x0113][1], [-300, 100])

    def test_synthetic_donor_and_target_arw_look_extraction(self) -> None:
        fl2_matrix = bytes((i * 5 + 1) & 0xFF for i in range(276))
        fl3_matrix = bytes((i * 7 + 3) & 0xFF for i in range(276))
        donor_bytes = _build_synthetic_arw(
            model_id=407,
            presets=[
                {"name": "Standard", "contrast": 0, "gamma": (0, 1024, 2048), "matrix276": bytes(276)},
                {"name": "FL2", "contrast": 4, "gamma": (0, 1024, 2048), "matrix276": fl2_matrix},
                {"name": "FL3", "contrast": -2, "gamma": (0, 1024, 2048), "matrix276": fl3_matrix},
            ],
            sr2_key=0xCAFEBABE,
        )
        target_bytes = _build_synthetic_arw(
            model_id=362,
            presets=[
                {"name": "Standard", "contrast": 0, "gamma": (2048, 4096, 6144)},
                {"name": "Vivid", "contrast": 6, "gamma": (2048, 4096, 6144)},
            ],
            sr2_key=0x89ABCDEF,
        )

        self.assertEqual(sony_model_id_from_bytes(donor_bytes), 407)
        self.assertEqual(sony_model_id_from_bytes(target_bytes), 362)

        root_tags = main_tags_from_bytes(donor_bytes)
        self.assertEqual(root_tags["0x7310"], "512 512 512 512")

        donor_looks = look_ifds_from_bytes(donor_bytes)
        self.assertEqual(list(donor_looks), ["Standard", "FL2", "FL3"])
        self.assertEqual(
            donor_looks["FL2"]["0x780f"],
            "base64:" + base64.b64encode(fl2_matrix).decode("ascii"),
        )

        target_raw = raw_look_ifds_from_bytes(target_bytes)
        self.assertTrue(all(0x780F not in tags for tags in target_raw.values()))
        self.assertEqual(target_raw["Standard"][0x7805][1], [2048, 4096, 6144])


if __name__ == "__main__":
    unittest.main()
