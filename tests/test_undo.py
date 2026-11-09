# -*- coding: utf-8 -*-
"""One-click restore must be boring: idempotent, verified, never write blind."""
from __future__ import annotations

import argparse
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from agypatch import engine, inject as l0, undo
from agypatch.backup import sha256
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


class UndoFlowTest(unittest.TestCase):
    def setUp(self):
        self.rs = load_recipes(ROOT / "recipes" / "2.29.0.json")
        self.tmp = tempfile.TemporaryDirectory()
        self.exe = Path(self.tmp.name) / "language_server.exe"
        self.pristine = synthetic_binary(self.rs)
        self.exe.write_bytes(self.pristine)
        self._pv = mock.patch.object(engine, "product_version", return_value="2.29.0")
        self._pv.start()

    def tearDown(self):
        self._pv.stop()
        self.tmp.cleanup()

    # ---- helpers ---------------------------------------------------------
    def _write_baseline(self) -> str:
        """Fabricate the permanent factory backup exactly as apply_plan would."""
        d = self.exe.parent / ".agybak"
        d.mkdir(exist_ok=True)
        bid = "20260101-000000-tests"
        (d / f"{bid}.bin").write_bytes(self.pristine)
        (d / f"{bid}.json").write_text(json.dumps({
            "id": bid,
            "mode": "full",
            "original_sha256": sha256(self.pristine),
            "size": len(self.pristine),
            "created": "2026-01-01T00:00:00",
            "patch_count": 0,
            "baseline": True,
        }), encoding="utf-8")
        return bid

    def _patch(self):
        data = self.exe.read_bytes()
        plan = engine.build_plan(self.exe, data, self.rs)
        self.assertTrue(plan.ready, "fixture must be patchable")
        # The dev machine runs a real Antigravity; its process guard is correct
        # behaviour and must not decide the test outcome.
        with mock.patch.object(engine, "running_processes", return_value=[]):
            result = engine.apply_plan(self.exe, data, plan, confirm=True)
        self.assertTrue(result.ok, result.messages)
        return plan

    def _run(self, assume_yes=True, statuses=None, reports=None):
        out = io.StringIO()
        kwargs = dict(return_value=statuses if statuses is not None else [])
        with mock.patch.object(engine, "running_processes", return_value=[]), \
                mock.patch.object(undo.l0, "scan", **kwargs), \
                mock.patch.object(undo.l0, "restore",
                                  return_value=reports or l0.InjectReport()), \
                redirect_stdout(out):
            rc = undo.run(self.exe, assume_yes=assume_yes, all_workspaces=True)
        return rc, out.getvalue()

    # ---- tests -----------------------------------------------------------
    def test_restores_factory_bytes_after_patch(self):
        self._write_baseline()
        self._patch()
        self.assertNotEqual(self.exe.read_bytes(), self.pristine)

        rc, out = self._run()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.exe.read_bytes(), self.pristine)
        self.assertIn("已回到出厂状态", out)

    def test_stays_idempotent_on_second_run(self):
        self._write_baseline()
        self._patch()
        self._run()
        rc, out = self._run()
        self.assertEqual(rc, 0, out)
        self.assertIn("已经是出厂状态", out)
        self.assertEqual(self.exe.read_bytes(), self.pristine)

    def test_no_baseline_refuses_and_keeps_bytes(self):
        self._patch()
        patched = self.exe.read_bytes()
        rc, out = self._run()
        self.assertEqual(rc, 1, out)
        self.assertIn("没有可还原的内容", out)
        self.assertEqual(self.exe.read_bytes(), patched, "must not touch the binary")

    def test_cancelled_confirm_writes_nothing(self):
        self._write_baseline()
        self._patch()
        patched = self.exe.read_bytes()
        rc, out = self._run(assume_yes=False)
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.exe.read_bytes(), patched)

    def test_reports_injected_prompt_channels(self):
        ch = l0.ChannelStatus(scope="global", label="AGENTS.md", path=Path("AGENTS.md"),
                              exists=True, size=1200, injected=True)
        rep = l0.InjectReport()
        rep.written = 1
        rc, out = self._run(statuses=[ch], reports=rep)
        self.assertEqual(rc, 0, out)
        self.assertIn("1 个通道已注入", out)
        self.assertIn("提示词已还原 1 个通道", out)

    def test_running_process_blocks_binary_restore(self):
        self._write_baseline()
        self._patch()
        patched = self.exe.read_bytes()
        out = io.StringIO()
        with mock.patch.object(engine, "running_processes",
                               return_value=["language_server.exe"]), \
                mock.patch.object(undo.l0, "scan", return_value=[]), \
                redirect_stdout(out):
            rc = undo.run(self.exe, assume_yes=True, all_workspaces=True)
        self.assertEqual(rc, 1, out.getvalue())
        self.assertIn("还在运行", out.getvalue())
        self.assertEqual(self.exe.read_bytes(), patched)

    def test_render_marks_missing_baseline(self):
        text = undo.render(self.exe, None, sha256(self.pristine), [])
        self.assertIn("无法还原", text)
        self.assertIn("未注入", text)


class UndoCommandTest(unittest.TestCase):
    """The CLI wrapper must forward --yes and tolerate a missing binary."""

    def _args(self, **over):
        base = dict(exe=None, scope="all", workspace=None, include_gemini=False,
                    all_workspaces=True, yes=True)
        base.update(over)
        return argparse.Namespace(**base)

    def test_parser_accepts_undo_yes(self):
        import agy_patcher
        args = agy_patcher.build_parser().parse_args(["undo", "--yes", "--all-workspaces"])
        self.assertEqual(args.command, "undo")
        self.assertTrue(args.yes)
        self.assertTrue(args.all_workspaces)

    def test_forwards_confirmation_flag(self):
        import agy_patcher
        with mock.patch.object(agy_patcher, "discover_exe", return_value=None), \
                mock.patch.object(agy_patcher.undo_flow, "run", return_value=0) as run:
            rc = agy_patcher.cmd_undo(self._args())
        self.assertEqual(rc, 0)
        self.assertTrue(run.call_args.kwargs["assume_yes"])
        self.assertTrue(run.call_args.kwargs["all_workspaces"])

    def test_missing_binary_still_reaches_restore_flow(self):
        import agy_patcher
        with mock.patch.object(agy_patcher, "discover_exe", return_value=None), \
                mock.patch.object(agy_patcher.undo_flow, "run", return_value=1) as run:
            rc = agy_patcher.cmd_undo(self._args(yes=False))
        self.assertEqual(rc, 1)
        self.assertIsNone(run.call_args.args[0])
        self.assertFalse(run.call_args.kwargs["assume_yes"])


if __name__ == "__main__":
    unittest.main()
