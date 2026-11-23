#!/usr/bin/env python3
"""Compare decoded SR2SubIFD Creative Look / Creative Style tags between two Sony .ARW files.

Parameterized offline research CLI — performs zero device I/O and contains no hardcoded paths.

Example:
    PYTHONPATH=src python3 scripts/compare_look_metadata.py \
        --donor-arw /path/to/ILCE-7M5_sample.ARW \
        --target-arw /path/to/ILCE-7RM3_sample.ARW
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from sony_lut import sr2  # noqa: E402
from sony_lut.arw_looks import sony_model_id_from_bytes, sr2_block_from_bytes  # noqa: E402


def extract_looks(path: Path) -> tuple[str, int, dict[str, dict[int, tuple[int, Any, bytes]]]]:
    raw_bytes = path.read_bytes()
    file_sha256 = sha256(raw_bytes).hexdigest()
    model_id = sony_model_id_from_bytes(raw_bytes)
    data, base, tags = sr2_block_from_bytes(raw_bytes)
    looks: dict[str, dict[int, tuple[int, Any, bytes]]] = {}
    for offset in tags[0x74C0][1]:
        look = sr2.ifd(data, offset, base=base)
        looks[str(look[0x7770][1])] = look
    return file_sha256, model_id, looks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare encrypted SR2SubIFD Creative Look / Creative Style parameters across two Sony ARWs."
    )
    parser.add_argument(
        "--donor-arw",
        required=True,
        type=Path,
        help="Path to donor Sony .ARW containing Creative Looks (e.g. ILCE-7M5 with FL2/FL3)",
    )
    parser.add_argument(
        "--target-arw",
        required=True,
        type=Path,
        help="Path to target Sony .ARW containing Creative Styles (e.g. ILCE-7RM3)",
    )
    parser.add_argument(
        "--donor-looks",
        nargs=2,
        default=["FL2", "FL3"],
        metavar=("LOOK_A", "LOOK_B"),
        help="Pair of donor look names to diff (default: FL2 FL3)",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        help="Optional output path for structured JSON comparison summary",
    )
    args = parser.parse_args(argv)

    donor_sha, donor_model, donor_looks = extract_looks(args.donor_arw)
    print(f"{args.donor_arw.name} {donor_sha} model {donor_model}")
    print(list(donor_looks))

    target_sha, target_model, target_looks = extract_looks(args.target_arw)
    print(f"{args.target_arw.name} {target_sha} model {target_model}")
    print(list(target_looks))

    look_a_name, look_b_name = args.donor_looks
    if look_a_name not in donor_looks or look_b_name not in donor_looks:
        missing = [n for n in (look_a_name, look_b_name) if n not in donor_looks]
        raise SystemExit(f"Donor ARW does not contain requested look(s): {missing}")

    look_a, look_b = donor_looks[look_a_name], donor_looks[look_b_name]
    matrix_hashes: dict[str, str] = {}
    for name, tags in [(look_a_name, look_a), (look_b_name, look_b)]:
        if 0x780F in tags:
            matrix = bytes(tags[0x780F][1])
            digest = sha256(matrix).hexdigest()
            matrix_hashes[name] = digest
            print(f"{name} {len(tags)} 0x780f {len(matrix)} {digest}")
        else:
            print(f"{name} {len(tags)} (0x780f absent)")

    shared_keys = sorted(set(look_a) | set(look_b))
    changed = [key for key in shared_keys if look_a.get(key, (None, None))[:2] != look_b.get(key, (None, None))[:2]]
    print(f"{look_a_name}/{look_b_name} changed tags:", [hex(key) for key in changed])

    target_lacks_780f = all(0x780F not in style for style in target_looks.values())
    print(f"Target ({len(target_looks)} styles) all lack 0x780f: {target_lacks_780f}")

    gamma_donor = look_a[0x7805][1][:3] if 0x7805 in look_a else None
    ref_target = target_looks.get("Standard") or next(iter(target_looks.values()))
    gamma_target = ref_target[0x7805][1][:3] if 0x7805 in ref_target else None
    print("gamma knot samples:", gamma_donor, gamma_target)

    if args.json_out is not None:
        report = {
            "donor": {
                "filename": args.donor_arw.name,
                "sha256": donor_sha,
                "sony_model_id": donor_model,
                "presets": list(donor_looks),
                "matrix_0x780f_sha256": matrix_hashes,
            },
            "target": {
                "filename": args.target_arw.name,
                "sha256": target_sha,
                "sony_model_id": target_model,
                "presets": list(target_looks),
                "all_lack_0x780f": target_lacks_780f,
            },
            "diff": {
                "pair": [look_a_name, look_b_name],
                "tag_count_a": len(look_a),
                "tag_count_b": len(look_b),
                "changed_tags": [f"0x{k:04x}" for k in changed],
                "gamma_0x7805_prefix_donor": gamma_donor,
                "gamma_0x7805_prefix_target": gamma_target,
            },
        }
        args.json_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
