# -*- coding: utf-8 -*-
"""Regression tests for chained-ranges restore, auto idempotency, and L0 edge cases."""
from __future__ import annotations

import argparse
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import agy_patcher  # noqa: E402
from agypatch import backup as bk  # noqa: E402
from agypatch import engine, inject as l0, undo  # noqa: E402
from agypatch.recipes import Recipe, RecipeSet  # noqa: E402
from tools import verify_deployment as vd  # noqa: E402


def _build_two_step_fixture() -> tuple[bytes, RecipeSet, RecipeSet]:
    r1 = Recipe(id="step1.a", anchor="AAA_ANCHOR_ONE_XXXX_PAD1234", replacement="AAA_PATCHED_ONE_YYYY", group="g")
    r2 = Recipe(id="step2.b", anchor="BBB_ANCHOR_TWO_XXXX_PAD1234", replacement="BBB_PATCHED_TWO_YYYY", group="g")
    buf = bytearray(b"\x00" * 40_000)
    buf[4000:4000 + len(r1.anchor_bytes)] = r1.anchor_bytes
    buf[12000:12000 + len(r2.anchor_bytes)] = r2.anchor_bytes
    rs1 = RecipeSet(name="step1", recipes=[r1])
    rs2 = RecipeSet(name="step2", recipes=[r2])
    return bytes(buf), rs1, rs2


class ChainedRestoreTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.ws = Path(self.td.name)
        self.exe = self.ws / "language_server.exe"
        self.pristine, self.rs1, self.rs2 = _build_two_step_fixture()
        self.exe.write_bytes(self.pristine)
        self._pv = mock.patch.object(engine, "product_version", return_value="2.31.2")
        self._pv.start()

    def tearDown(self):
        self._pv.stop()
        self.td.cleanup()

    def test_undo_unwinds_chained_ranges_backups_back_to_factory(self):
        # Step 1: apply rs1 from factory -> B1 (mode=ranges, baseline=True)
        with mock.patch.object(engine, "factory_shas", return_value={bk.sha256(self.pristine)}), \
                mock.patch.object(engine, "running_processes", return_value=[]):
            d1 = self.exe.read_bytes()
            p1 = engine.build_plan(self.exe, d1, self.rs1)
            res1 = engine.apply_plan(self.exe, d1, p1, confirm=True)
            self.assertTrue(res1.ok, res1.messages)
            self.assertTrue(res1.backup_is_baseline)

            # Step 2: incremental apply rs2 on top -> B2 (mode=ranges, baseline=False)
            d2 = self.exe.read_bytes()
            p2 = engine.build_plan(self.exe, d2, self.rs2)
            res2 = engine.apply_plan(self.exe, d2, p2, confirm=True)
            self.assertTrue(res2.ok, res2.messages)

        self.assertEqual(bk.find_baseline(self.exe).id, res1.backup_id)
        self.assertNotEqual(self.exe.read_bytes(), self.pristine)

        out = io.StringIO()
        with mock.patch.object(engine, "running_processes", return_value=[]), \
                mock.patch.object(undo.l0, "scan", return_value=[]), \
                redirect_stdout(out):
            rc = undo.run(self.exe, assume_yes=True, all_workspaces=True)
        self.assertEqual(rc, 0, out.getvalue())
        self.assertEqual(self.exe.read_bytes(), self.pristine)

    def test_corrupt_gap_still_refused_during_chained_restore(self):
        with mock.patch.object(engine, "factory_shas", return_value={bk.sha256(self.pristine)}), \
                mock.patch.object(engine, "running_processes", return_value=[]):
            d1 = self.exe.read_bytes()
            res1 = engine.apply_plan(self.exe, d1, engine.build_plan(self.exe, d1, self.rs1), confirm=True)
            d2 = self.exe.read_bytes()
            res2 = engine.apply_plan(self.exe, d2, engine.build_plan(self.exe, d2, self.rs2), confirm=True)
            self.assertTrue(res1.ok and res2.ok)

        tampered = bytearray(self.exe.read_bytes())
        tampered[2000] = ord("Q")
        self.exe.write_bytes(bytes(tampered))

        with mock.patch.object(engine, "running_processes", return_value=[]):
            ok, msg = engine.restore(self.exe, res1.backup_id, confirm=True)
        self.assertFalse(ok)
        self.assertIn("SHA256", msg)
        self.assertEqual(self.exe.read_bytes(), bytes(tampered))


class AutoAndL0EdgeTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.ws = Path(self.td.name)
        self.exe = self.ws / "language_server.exe"
        self.pristine, self.rs1, _ = _build_two_step_fixture()
        self.exe.write_bytes(self.pristine)
        self.rp = self.ws / "recipes.json"
        self.rp.write_text(json.dumps({
            "name": "t",
            "recipes": [{"id": r.id, "anchor": r.anchor, "replacement": r.replacement,
                         "group": r.group, "enabled": True} for r in self.rs1.recipes],
        }), encoding="utf-8")
        self.payload = self.ws / "payload.md"
        self.payload.write_text("<ag_t>OK</ag_t>\n", encoding="utf-8")
        self.rules = self.ws / ".agents" / "AGENTS.md"
        self.rules.parent.mkdir(parents=True)
        self.orig_crlf = b"# Header\r\n- Keep CRLF\r\n"
        self.rules.write_bytes(self.orig_crlf)

    def tearDown(self):
        self.td.cleanup()

    def _auto_args(self):
        return argparse.Namespace(
            exe=str(self.exe),
            recipes=str(self.rp),
            scope="project",
            workspace=str(self.ws),
            payload=str(self.payload),
            include_gemini=False,
            all_workspaces=False,
            position="append",
            from_factory=True,
            yes=True,
        )

    def test_auto_is_idempotent_and_blocks_before_mutating_l0(self):
        # Running process must prevent L0 from being modified halfway!
        out_block = io.StringIO()
        with mock.patch("agypatch.config.running_processes", return_value=["Antigravity.exe"]), \
                mock.patch.object(engine, "product_version", return_value="2.31.2"), \
                redirect_stdout(out_block):
            rc_blocked = agy_patcher.cmd_auto(self._auto_args())
        self.assertEqual(rc_blocked, 1, out_block.getvalue())
        self.assertIn("还在运行", out_block.getvalue())
        self.assertEqual(self.rules.read_bytes(), self.orig_crlf, "must not mutate L0 when L3 locked")

        # First auto deployment succeeds
        out1 = io.StringIO()
        with mock.patch("agypatch.config.running_processes", return_value=[]), \
                mock.patch.object(engine, "running_processes", return_value=[]), \
                mock.patch.object(engine, "product_version", return_value="2.31.2"), \
                redirect_stdout(out1):
            rc1 = agy_patcher.cmd_auto(self._auto_args())
        self.assertEqual(rc1, 0, out1.getvalue())

        # Second auto deployment is idempotent and STILL returns 0 even if Antigravity is running
        out2 = io.StringIO()
        with mock.patch("agypatch.config.running_processes", return_value=["Antigravity.exe"]), \
                mock.patch.object(engine, "product_version", return_value="2.31.2"), \
                redirect_stdout(out2):
            rc2 = agy_patcher.cmd_auto(self._auto_args())
        self.assertEqual(rc2, 0, out2.getvalue())
        self.assertIn("最新部署状态", out2.getvalue())

    def test_l0_restore_handles_missing_agybak_bin_and_verify_handles_crlf(self):
        rep = l0.inject(scope="project", workspace=self.ws, payload_name=str(self.payload), confirm=True)
        self.assertTrue(rep.ok, rep.blocked)

        # verify_deployment must accept original CRLF raw SHA256
        with mock.patch.object(l0, "discover_channels", return_value=[
            l0.Channel("project", "项目 UserRules", self.rules, primary=True, optional=False),
        ]), mock.patch.object(l0, "load_payload", return_value=(self.payload, self.payload.read_text(encoding="utf-8"))):
            v = vd.verify_l0(self.ws)
        self.assertTrue(v["ok"], v)

        # Delete .agybak binary copy while leaving .agybak.json manifest -> restore must fall back cleanly
        bak, _mf = l0._backup_files(self.rules)
        bak.unlink()
        rep2 = l0.restore(scope="project", workspace=self.ws, confirm=True)
        self.assertTrue(rep2.ok, rep2.blocked)
        self.assertNotIn(l0.MARKER_BEGIN, self.rules.read_text(encoding="utf-8"))
        self.assertIn("- Keep CRLF", self.rules.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
