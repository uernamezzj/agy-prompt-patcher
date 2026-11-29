# -*- coding: utf-8 -*-
"""The console flow must answer three questions and never write blindly."""
from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from agypatch import engine, quick
from agypatch.recipes import load_recipes

ROOT = Path(__file__).resolve().parent.parent


def synthetic_binary(recipes, size: int = 800_000) -> bytes:
    buf = bytearray(b"\x00" * size)
    off = 40_000
    for r in recipes.enabled:
        anchor, repl = r.anchor_bytes, r.replacement_bytes
        total = max(len(anchor), len(repl)) + 10
        slot = anchor + b"Z" * (total - len(anchor))
        buf[off:off + len(slot)] = slot
        off += len(slot) + 240
    return bytes(buf)


class QuickFlowTest(unittest.TestCase):
    def setUp(self):
        self.rs = load_recipes(ROOT / "recipes" / "2.29.0.json")
        self.tmp = tempfile.TemporaryDirectory()
        self.exe = Path(self.tmp.name) / "language_server.exe"
        self.exe.write_bytes(synthetic_binary(self.rs))
        self.data = self.exe.read_bytes()
        self._pv = mock.patch.object(engine, "product_version", return_value="2.29.0")
        self._pv.start()
        self.plan = engine.build_plan(self.exe, self.data, self.rs)

    def tearDown(self):
        self._pv.stop()
        self.tmp.cleanup()

    def _run(self, plan=None, assume_yes=True, procs=None):
        out = io.StringIO()
        with mock.patch.object(engine, "running_processes", return_value=procs or []), \
                redirect_stdout(out):
            rc = quick.run(self.exe, self.data, self.rs, plan or self.plan,
                           assume_yes=assume_yes)
        return rc, out.getvalue()

    def test_summary_reports_count_and_percentage(self):
        text = quick.render(self.plan, self.rs)
        total = len(self.rs.enabled)
        self.assertIn(f"{total} / {total}", text)
        self.assertIn("100%", text)
        self.assertIn("可执行", text)

    def test_apply_with_yes_writes_and_keeps_backup_small(self):
        rc, out = self._run()
        self.assertEqual(rc, 0, out)
        self.assertIn("逐条读回校验通过", out)
        self.assertNotEqual(self.exe.read_bytes(), self.data)
        backups = list((self.exe.parent / ".agybak").glob("*.json"))
        self.assertEqual(len(backups), 1)
        self.assertLess(backups[0].stat().st_size, 60_000)

    def test_refuses_while_antigravity_running(self):
        rc, out = self._run(procs=["Antigravity.exe", "language_server.exe"])
        self.assertEqual(rc, 1)
        self.assertIn("还在运行", out)
        self.assertEqual(self.exe.read_bytes(), self.data, "must not touch the binary")

    def test_blocks_when_rule_does_not_fit(self):
        broken = load_recipes(ROOT / "recipes" / "2.29.0.json")
        # 把槽位缩到装不下替换文本，制造 TOO_LONG 阻断
        buf = bytearray(b"\x00" * 400_000)
        off = 10_000
        for r in list(broken.enabled)[:3]:
            anchor = r.anchor_bytes
            buf[off:off + len(anchor)] = anchor
            off += len(anchor) + 200
        self.exe.write_bytes(bytes(buf))
        data = self.exe.read_bytes()
        plan = engine.build_plan(self.exe, data, broken)
        self.assertTrue(plan.blocking)
        rc, out = self._run(plan=plan)
        self.assertEqual(rc, 1)
        self.assertIn("无法安全写入", out)
        self.assertEqual(self.exe.read_bytes(), data)

    def test_non_interactive_without_yes_does_nothing(self):
        rc, out = self._run(assume_yes=False)
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.exe.read_bytes(), self.data)

    def test_from_factory_upgrades_when_old_patch_is_present(self):
        from agypatch.backup import create_backup, sha256, update_patched_hash
        import base64
        # Create a factory baseline for synthetic binary and simulate an older patch
        # overwriting one anchor so the current ruleset sees MISSING.
        bl = create_backup(
            self.exe, self.data,
            [{"recipe_id": "old.r", "offset": 40_000, "length": 16,
              "original_b64": base64.b64encode(self.data[40_000:40_016]).decode("ascii")}],
            "old-set", baseline=True,
        )
        patched = bytearray(self.data)
        patched[40_000:40_016] = b"OLD PATCHED DATA"
        self.exe.write_bytes(bytes(patched))
        update_patched_hash(bl, sha256(bytes(patched)))

        old_data = self.exe.read_bytes()
        plan = engine.build_plan(self.exe, old_data, self.rs)
        self.assertTrue(any(a.status == engine.MISSING for a in plan.actions))

        out = io.StringIO()
        with mock.patch.object(engine, "running_processes", return_value=[]), \
                mock.patch.object(quick, "factory_shas", return_value={sha256(self.data)}), \
                redirect_stdout(out):
            rc = quick.run(self.exe, old_data, self.rs, plan,
                           assume_yes=True, from_factory=True)
        self.assertEqual(rc, 0, out.getvalue())
        self.assertIn("先恢复出厂基线", out.getvalue())
        new_plan = engine.build_plan(self.exe, self.exe.read_bytes(), self.rs)
        self.assertFalse(any(a.status == engine.MISSING for a in new_plan.actions))
        self.assertEqual(len(new_plan.ready), 0)


if __name__ == "__main__":
    unittest.main()
