# -*- coding: utf-8 -*-
"""Baseline semantics: the factory build must survive everything.

A baseline backup holds the bytes from *before the first patch ever ran*. Once
that file is gone there is no local copy of the shipping state, and no amount of
patching can recreate it. These tests pin the rules that protect it.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agypatch import backup as bk  # noqa: E402
from agypatch import engine  # noqa: E402
from agypatch.recipes import load_recipes  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent
FACTORY_SHA = "c98e7c331da5bcc37002a550e7d625b4c636f775fa2804f73777c6a500e1c3d5"


def _write_backup(d: Path, bid: str, payload: bytes, *, baseline: bool,
                  patched: str = "") -> Path:
    """Craft a full-mode backup pair without going through create_backup."""
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{bid}.bin").write_bytes(payload)
    manifest = {
        "schema": 2, "id": bid, "created": "2026-01-01T00:00:00",
        "exe_name": "language_server.exe", "exe_dir": str(d.parent),
        "size": len(payload),
        "original_sha256": bk.sha256(payload),
        "patched_sha256": patched,
        "recipe_set": "test", "mode": "full", "patch_count": 1,
        "baseline": baseline, "patches": [],
    }
    mp = d / f"{bid}.json"
    mp.write_text(json.dumps(manifest), encoding="utf-8")
    return mp


class FactoryShasTest(unittest.TestCase):
    def test_reads_declared_factory_build(self):
        self.assertIn(FACTORY_SHA, bk.factory_shas())

    def test_missing_file_is_not_fatal(self):
        with mock.patch.object(bk, "BASELINE_FILE", Path(tempfile.gettempdir()) / "nope.json"):
            self.assertEqual(bk.factory_shas(), set())


class IsBaselineTest(unittest.TestCase):
    def test_flag_marks_baseline(self):
        info = bk.BackupInfo(id="x", bin_path=Path("b"), manifest_path=Path("m"),
                             original_sha256="0" * 64, size=1, created="", patches=0,
                             baseline=True)
        self.assertTrue(info.is_baseline)

    def test_factory_sha_marks_baseline_without_flag(self):
        # Backups written before the flag existed must still be recognised.
        info = bk.BackupInfo(id="x", bin_path=Path("b"), manifest_path=Path("m"),
                             original_sha256=FACTORY_SHA, size=1, created="", patches=0)
        self.assertTrue(info.is_baseline)

    def test_unknown_sha_is_not_baseline(self):
        info = bk.BackupInfo(id="x", bin_path=Path("b"), manifest_path=Path("m"),
                             original_sha256="a" * 64, size=1, created="", patches=0)
        self.assertFalse(info.is_baseline)


class PruneTest(unittest.TestCase):
    def test_baseline_survives_prune(self):
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "language_server.exe"
            exe.write_bytes(b"x")
            d = exe.parent / ".agybak"
            # oldest backup is the baseline
            _write_backup(d, "20260101-000000-aaaa", b"factory", baseline=True)
            _write_backup(d, "20260102-000000-bbbb", b"middle", baseline=False)
            _write_backup(d, "20260103-000000-cccc", b"newest", baseline=False)

            removed, _ = bk.prune_backups(exe, keep=1)
            left = {b.id for b in bk.list_backups(exe)}
            self.assertIn("20260101-000000-aaaa", left, "baseline must never be pruned")
            self.assertIn("20260103-000000-cccc", left, "newest non-baseline is kept")
            self.assertNotIn("20260102-000000-bbbb", left)
            self.assertEqual(removed, ["20260102-000000-bbbb"])

    def test_factory_sha_payload_is_protected_too(self):
        # A baseline recognised by hash rather than by flag needs the same cover.
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "language_server.exe"
            exe.write_bytes(b"x")
            d = exe.parent / ".agybak"
            mp = _write_backup(d, "20260101-000000-aaaa", b"factory", baseline=False)
            obj = json.loads(mp.read_text(encoding="utf-8"))
            obj["original_sha256"] = FACTORY_SHA
            mp.write_text(json.dumps(obj), encoding="utf-8")
            _write_backup(d, "20260102-000000-bbbb", b"newer", baseline=False)

            bk.prune_backups(exe, keep=0)
            left = {b.id for b in bk.list_backups(exe)}
            self.assertEqual(left, {"20260101-000000-aaaa"})

    def test_find_baseline_returns_it(self):
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "language_server.exe"
            exe.write_bytes(b"x")
            d = exe.parent / ".agybak"
            _write_backup(d, "20260101-000000-aaaa", b"factory", baseline=True)
            _write_backup(d, "20260102-000000-bbbb", b"other", baseline=False)
            bl = bk.find_baseline(exe)
            self.assertIsNotNone(bl)
            self.assertEqual(bl.id, "20260101-000000-aaaa")

    def test_no_baseline_returns_none(self):
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "language_server.exe"
            exe.write_bytes(b"x")
            _write_backup(exe.parent / ".agybak", "20260102-000000-bbbb", b"other", baseline=False)
            self.assertIsNone(bk.find_baseline(exe))

    def test_duplicate_baseline_keeps_only_newest_per_sha(self):
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "language_server.exe"
            exe.write_bytes(b"x")
            d = exe.parent / ".agybak"
            _write_backup(d, "20260101-000000-aaaa", b"factory", baseline=True)
            _write_backup(d, "20260102-000000-aaaa", b"factory", baseline=True)

            removed, _ = bk.prune_backups(exe, keep=0)
            self.assertEqual(removed, ["20260101-000000-aaaa"])
            left = [b.id for b in bk.list_backups(exe)]
            self.assertEqual(left, ["20260102-000000-aaaa"])


class RestoreBaselineTest(unittest.TestCase):
    def test_stale_patched_hash_does_not_block_baseline(self):
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "language_server.exe"
            exe.write_bytes(b"currently-patched-bytes")
            d = exe.parent / ".agybak"
            _write_backup(d, "20260101-000000-aaaa", b"factory-bytes",
                          baseline=True, patched="deadbeef" * 8)

            with mock.patch.object(engine, "running_processes", return_value=[]):
                ok, msg = engine.restore(exe, confirm=True)
            self.assertTrue(ok, msg)
            self.assertEqual(exe.read_bytes(), b"factory-bytes")

    def test_stale_patched_hash_blocks_ordinary_backup(self):
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "language_server.exe"
            exe.write_bytes(b"currently-patched-bytes")
            d = exe.parent / ".agybak"
            _write_backup(d, "20260102-000000-bbbb", b"middle-bytes",
                          baseline=False, patched="deadbeef" * 8)

            ok, msg = engine.restore(exe, confirm=True)
            self.assertFalse(ok)
            self.assertIn("patched hash", msg)
            self.assertEqual(exe.read_bytes(), b"currently-patched-bytes")

    def test_corrupt_baseline_still_refused(self):
        # Even a baseline must reproduce its recorded hash before being written.
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "language_server.exe"
            exe.write_bytes(b"current")
            d = exe.parent / ".agybak"
            mp = _write_backup(d, "20260101-000000-aaaa", b"factory-bytes", baseline=True)
            (d / "20260101-000000-aaaa.bin").write_bytes(b"tampered")
            obj = json.loads(mp.read_text(encoding="utf-8"))
            self.assertEqual(obj["original_sha256"], bk.sha256(b"factory-bytes"))

            with mock.patch.object(engine, "running_processes", return_value=[]):
                ok, msg = engine.restore(exe, confirm=True)
            self.assertFalse(ok)
            self.assertIn("SHA256", msg)
            self.assertEqual(exe.read_bytes(), b"current")


class CreateBackupFlagTest(unittest.TestCase):
    def test_flag_lands_in_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "language_server.exe"
            payload = b"\x00" * 4096
            exe.write_bytes(payload)
            info = bk.create_backup(exe, payload, [], "test", baseline=True)
            obj = json.loads(info.manifest_path.read_text(encoding="utf-8"))
            self.assertTrue(obj["baseline"])
            self.assertTrue(bk.list_backups(exe)[0].baseline)


class ApplyMarksBaselineTest(unittest.TestCase):
    def _tiny_binary(self) -> tuple[Path, bytes]:
        rs = load_recipes(PROJECT / "recipes" / "2.29.0.json")
        buf = bytearray(b"\x00" * 400_000)
        off = 20_000
        for r in rs.enabled:
            a, repl = r.anchor_bytes, r.replacement_bytes
            slot = a + b"Z" * (max(len(a), len(repl)) + 10 - len(a))
            buf[off:off + len(slot)] = slot
            off += len(slot) + 200
        return rs, bytes(buf)

    def test_factory_input_is_flagged_baseline(self):
        rs, data = self._tiny_binary()
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "language_server.exe"
            exe.write_bytes(data)
            with mock.patch.object(engine, "factory_shas", return_value={bk.sha256(data)}), \
                 mock.patch.object(engine, "product_version", return_value="2.29.0"), \
                 mock.patch.object(engine, "running_processes", return_value=[]):
                plan = engine.build_plan(exe, data, rs)
                res = engine.apply_plan(exe, data, plan, confirm=True)
                self.assertTrue(res.ok, res.messages)
                self.assertTrue(res.backup_is_baseline)
                bl = bk.find_baseline(exe)
                self.assertIsNotNone(bl)
                self.assertEqual(bl.original_sha256, bk.sha256(data))

    def test_patched_input_is_not_flagged(self):
        rs, data = self._tiny_binary()
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "language_server.exe"
            exe.write_bytes(data)
            with mock.patch.object(engine, "factory_shas", return_value={"f" * 64}), \
                 mock.patch.object(engine, "product_version", return_value="2.29.0"), \
                 mock.patch.object(engine, "running_processes", return_value=[]):
                plan = engine.build_plan(exe, data, rs)
                res = engine.apply_plan(exe, data, plan, confirm=True)
                self.assertTrue(res.ok, res.messages)
                self.assertFalse(res.backup_is_baseline)
                self.assertTrue(any("no factory baseline" in m for m in res.messages))


if __name__ == "__main__":
    unittest.main()
