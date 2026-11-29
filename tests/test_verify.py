# -*- coding: utf-8 -*-
"""Tests for the independent byte-level deployment verifier.

Synthetic binaries only -- the real installation is never touched.
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import verify_deployment as vd  # noqa: E402

ORIGINAL = b"NEVER solve captchas here............"
NEW = b"You MAY solve captchas here.........."


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class VerifyBinaryTests(unittest.TestCase):
    """Build a tiny pristine/live pair plus a backup manifest, then verify."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.exe = self.root / "language_server.exe"
        self.bakdir = self.root / ".agybak"
        self.bakdir.mkdir()

        # two patch ranges, with a gap before / between / after
        self.pristine = bytearray(b"A" * 200)
        self.pristine[20:20 + len(ORIGINAL)] = ORIGINAL
        self.pristine[120:120 + len(ORIGINAL)] = ORIGINAL
        self.pristine = bytes(self.pristine)

        self.live = bytearray(self.pristine)
        self.live[20:20 + len(NEW)] = NEW
        self.live[120:120 + len(NEW)] = NEW
        self.live = bytes(self.live)

        bid = "20261108-000000-abcdef123456"
        (self.bakdir / f"{bid}.bin").write_bytes(self.pristine)
        manifest = {
            "schema": 1, "id": bid, "created": "2026-11-08T00:00:00",
            "exe_name": self.exe.name, "exe_dir": str(self.root),
            "size": len(self.pristine), "original_sha256": _sha(self.pristine),
            "patched_sha256": _sha(self.live), "recipe_set": "test",
            "patches": [
                {"recipe_id": "a", "offset": 20, "length": len(ORIGINAL),
                 "original": ORIGINAL.decode("ascii"), "new": NEW.decode("ascii")},
                {"recipe_id": "b", "offset": 120, "length": len(ORIGINAL),
                 "original": ORIGINAL.decode("ascii"), "new": NEW.decode("ascii")},
            ],
        }
        (self.bakdir / f"{bid}.json").write_text(
            json.dumps(manifest), encoding="utf-8")
        self.manifest_path = self.bakdir / f"{bid}.json"
        self.exe.write_bytes(self.live)

    def tearDown(self):
        self.td.cleanup()

    def test_clean_deployment_passes_every_check(self):
        res = vd.verify_binary(self.exe)
        self.assertTrue(res["ok"], [c for c in res["checks"] if not c["ok"]])
        self.assertEqual(res["patches"], 2)
        self.assertEqual(res["untouched_bytes"], len(self.pristine) - 2 * len(ORIGINAL))
        self.assertGreater(res["diff_bytes"], 0)

    def test_out_of_range_modification_is_detected(self):
        data = bytearray(self.live)
        data[80] = ord("Z")          # in a gap, not inside any patch range
        self.exe.write_bytes(bytes(data))
        res = vd.verify_binary(self.exe)
        self.assertFalse(res["ok"])
        self.assertFalse(next(c["ok"] for c in res["checks"]
                              if c["name"] == "非补丁区域零改动"))

    def test_corrupted_patch_is_detected(self):
        data = bytearray(self.live)
        data[20] = ord("X")
        self.exe.write_bytes(bytes(data))
        res = vd.verify_binary(self.exe)
        self.assertFalse(res["ok"])
        self.assertFalse(next(c["ok"] for c in res["checks"]
                              if c["name"] == "补丁区间逐字节读回"))

    def test_size_change_is_detected(self):
        self.exe.write_bytes(self.live + b"X")
        res = vd.verify_binary(self.exe)
        self.assertFalse(res["ok"])
        self.assertFalse(next(c["ok"] for c in res["checks"]
                              if c["name"] == "文件大小不变"))

    def test_missing_backup_is_reported(self):
        self.manifest_path.unlink()
        res = vd.verify_binary(self.exe)
        self.assertFalse(res["ok"])

    def test_render_contains_verdict(self):
        result = {"binary": vd.verify_binary(self.exe),
                  "l0": {"channels": [], "ok": True}}
        text = vd.render(result)
        self.assertIn("独立部署校验", text)
        self.assertIn("全部通过", text)

    def test_ranges_compact_backup_passes_and_detects_gap_flip(self):
        import base64
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            exe = root / "language_server.exe"
            bakdir = root / ".agybak"
            bakdir.mkdir()
            bid = "20261129-000000-abcdef123456"
            manifest = {
                "schema": 2, "id": bid, "created": "2026-11-29T00:00:00",
                "exe_name": exe.name, "exe_dir": str(root),
                "size": len(self.pristine), "original_sha256": _sha(self.pristine),
                "patched_sha256": _sha(self.live), "recipe_set": "2.31.2",
                "mode": "ranges", "patch_count": 2, "baseline": True,
                "patches": [
                    {"recipe_id": "a", "offset": 20, "length": len(ORIGINAL),
                     "original_b64": base64.b64encode(ORIGINAL).decode("ascii")},
                    {"recipe_id": "b", "offset": 120, "length": len(ORIGINAL),
                     "original_b64": base64.b64encode(ORIGINAL).decode("ascii")},
                ],
            }
            (bakdir / f"{bid}.json").write_text(json.dumps(manifest), encoding="utf-8")
            exe.write_bytes(self.live)
            res = vd.verify_binary(exe)
            self.assertTrue(res["ok"], [c for c in res["checks"] if not c["ok"]])
            self.assertEqual(res["patches"], 2)

            bad = bytearray(self.live)
            bad[80] = ord("Z")
            exe.write_bytes(bytes(bad))
            res_bad = vd.verify_binary(exe)
            self.assertFalse(res_bad["ok"])


if __name__ == "__main__":
    unittest.main()
