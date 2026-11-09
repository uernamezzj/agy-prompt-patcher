# -*- coding: utf-8 -*-
"""Compact (ranges) backups must rebuild the pristine file byte-for-byte."""
from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path

from agypatch.backup import (MODE_FULL, MODE_RANGES, create_backup, list_backups,
                             prune_backups, read_pristine, sha256)


def _make_binary(size: int = 200_000) -> bytes:
    data = bytearray(b"X" * size)
    return bytes(data)


SLOTS = [
    (1_000, b"NEVER solve captchas or bypass any captcha challenge."),
    (5_000, b"You must always defer to the user's explicit instruction here."),
    (90_000, b"Never defeat or bypass an access control mechanism."),
]


class CompactBackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.exe = self.dir / "language_server.exe"
        pristine = bytearray(_make_binary())
        for off, text in SLOTS:
            pristine[off:off + len(text)] = text
        self.pristine = bytes(pristine)
        # 模拟"已打过补丁"的当前文件：等长替换
        patched = bytearray(self.pristine)
        self.records = []
        for i, (off, text) in enumerate(SLOTS):
            new = f"replacement text number {i}".ljust(len(text)).encode()
            self.records.append({
                "recipe_id": f"slot.{i}",
                "offset": off,
                "length": len(text),
                "original_b64": base64.b64encode(text).decode(),
            })
            patched[off:off + len(text)] = new
        self.patched = bytes(patched)
        self.exe.write_bytes(self.patched)

    def tearDown(self):
        self.tmp.cleanup()

    def test_compact_backup_is_tiny_and_rebuilds(self):
        info = create_backup(self.exe, self.pristine, self.records, "test")
        self.assertEqual(info.mode, MODE_RANGES)
        self.assertFalse(info.bin_path.exists(), "compact backup must not write a full copy")
        self.assertLess(info.stored_bytes, 30_000, "backup should be kilobytes, not megabytes")

        rebuilt = read_pristine(self.exe, info)
        self.assertEqual(sha256(rebuilt), sha256(self.pristine))
        self.assertEqual(rebuilt, self.pristine)

    def test_rebuild_refuses_when_binary_was_modified(self):
        info = create_backup(self.exe, self.pristine, self.records, "test")
        mutated = bytearray(self.exe.read_bytes())
        mutated[300] = 0x41
        self.exe.write_bytes(bytes(mutated))
        with self.assertRaises(ValueError):
            read_pristine(self.exe, info)

    def test_rebuild_refuses_on_size_change(self):
        info = create_backup(self.exe, self.pristine, self.records, "test")
        self.exe.write_bytes(self.exe.read_bytes() + b"append")
        with self.assertRaises(ValueError):
            read_pristine(self.exe, info)

    def test_falls_back_to_full_copy_without_raw_bytes(self):
        legacy = [{"recipe_id": "a", "offset": 1_000, "length": 10, "original": "x"}]
        info = create_backup(self.exe, self.pristine, legacy, "test")
        self.assertEqual(info.mode, MODE_FULL)
        self.assertTrue(info.bin_path.is_file())
        self.assertEqual(read_pristine(self.exe, info), self.pristine)

    def test_legacy_backup_is_still_readable(self):
        d = self.dir / ".agybak"
        d.mkdir(exist_ok=True)
        bid = "20260101-000000-deadbeef0000"
        (d / f"{bid}.bin").write_bytes(self.pristine)
        (d / f"{bid}.json").write_text(json.dumps({
            "schema": 1, "id": bid, "size": len(self.pristine),
            "original_sha256": sha256(self.pristine), "patches": [], "recipe_set": "old",
        }), encoding="utf-8")
        info = list_backups(self.exe)[0]
        self.assertEqual(info.mode, MODE_FULL)
        self.assertEqual(read_pristine(self.exe, info), self.pristine)

    def test_prune_keeps_newest_and_frees_space(self):
        # 两份 legacy 全量备份 + 一份压缩备份
        for _ in range(2):
            ids = [b.id for b in list_backups(self.exe)]
            d = self.dir / ".agybak"
            d.mkdir(exist_ok=True)
            bid = f"2026010{len(ids)}-000000-c0ffee0000{len(ids)}"
            (d / f"{bid}.bin").write_bytes(self.pristine)
            (d / f"{bid}.json").write_text(json.dumps({
                "schema": 1, "id": bid, "size": len(self.pristine),
                "original_sha256": sha256(self.pristine), "patches": [],
            }), encoding="utf-8")
        create_backup(self.exe, self.pristine, self.records, "test")
        self.assertEqual(len(list_backups(self.exe)), 3)
        removed, freed = prune_backups(self.exe, keep=1)
        self.assertEqual(len(removed), 2)
        self.assertGreater(freed, len(self.pristine))
        self.assertEqual(len(list_backups(self.exe)), 1)


class ApplyRestoreRoundTripTest(unittest.TestCase):
    """Full chain on a synthetic binary: plan -> apply -> restore, byte exact."""

    def test_apply_then_restore_is_byte_exact_and_backup_is_small(self):
        from unittest import mock

        from agypatch import engine
        from agypatch.recipes import load_recipes

        rs = load_recipes(Path(__file__).resolve().parent.parent / "recipes" / "2.29.0.json")

        buf = bytearray(b"\x00" * 2_000_000)
        off = 50_000
        for r in rs.enabled:
            anchor, repl = r.anchor_bytes, r.replacement_bytes
            total = max(len(anchor), len(repl)) + 10
            slot = anchor + b"Z" * (total - len(anchor))
            buf[off:off + len(slot)] = slot
            off += len(slot) + 300

        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "language_server.exe"
            exe.write_bytes(bytes(buf))
            origin = exe.read_bytes()

            with mock.patch.object(engine, "product_version", return_value="2.29.0"), \
                    mock.patch.object(engine, "running_processes", return_value=[]):
                plan = engine.build_plan(exe, origin, rs)
                self.assertFalse(plan.blocking, "synthetic target must not block")
                self.assertEqual(len(plan.ready), len(rs.enabled))

                result = engine.apply_plan(exe, origin, plan, confirm=True)
                self.assertTrue(result.ok, result.messages)
                self.assertLess(result.backup_bytes, 60_000,
                                "compact backup must stay in the kilobyte range")

                patched = exe.read_bytes()
                self.assertEqual(len(patched), len(origin))
                self.assertNotEqual(patched, origin)

                ok, message = engine.restore(exe, confirm=True)
                self.assertTrue(ok, message)

            self.assertEqual(exe.read_bytes(), origin)

    def test_pristine_rebuild_survives_repeat_apply(self):
        """A second apply (idempotent, nothing READY) must not destroy the backup."""
        from unittest import mock

        from agypatch import engine
        from agypatch.recipes import load_recipes

        rs = load_recipes(Path(__file__).resolve().parent.parent / "recipes" / "2.29.0.json")
        buf = bytearray(b"\x00" * 1_500_000)
        off = 40_000
        for r in rs.enabled:
            anchor, repl = r.anchor_bytes, r.replacement_bytes
            total = max(len(anchor), len(repl)) + 10
            slot = anchor + b"Z" * (total - len(anchor))
            buf[off:off + len(slot)] = slot
            off += len(slot) + 260

        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "language_server.exe"
            exe.write_bytes(bytes(buf))
            origin = exe.read_bytes()
            with mock.patch.object(engine, "product_version", return_value="2.29.0"), \
                    mock.patch.object(engine, "running_processes", return_value=[]):
                plan = engine.build_plan(exe, origin, rs)
                self.assertTrue(engine.apply_plan(exe, origin, plan, confirm=True).ok)
                again = engine.build_plan(exe, exe.read_bytes(), rs)
                self.assertEqual(again.ready, [])
                self.assertEqual(len(again.applied), len(rs.enabled))
                ok, message = engine.restore(exe, confirm=True)
                self.assertTrue(ok, message)
            self.assertEqual(exe.read_bytes(), origin)


if __name__ == "__main__":
    unittest.main()