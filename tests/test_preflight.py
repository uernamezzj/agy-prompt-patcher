# -*- coding: utf-8 -*-
"""Tests for the read-only deployment GO/NO-GO gate."""
from __future__ import annotations

import json
import unittest
from unittest import mock

from agypatch import preflight


def _pf(*pairs):
    """pairs of (key, ok, blocking)."""
    return preflight.Preflight([
        preflight.Check(k, k, ok, "detail " + k, blocking=b)
        for k, ok, b in pairs
    ])


class PreflightLogic(unittest.TestCase):
    def test_all_ok_is_go(self):
        pf = _pf(("binary", True, True), ("processes", True, True))
        self.assertTrue(pf.go)
        self.assertEqual(pf.blockers, [])
        self.assertTrue(pf.as_dict()["go"])
        self.assertEqual(pf.as_dict()["blockers"], [])

    def test_blocking_failure_is_no_go(self):
        pf = _pf(("binary", True, True), ("processes", False, True))
        self.assertFalse(pf.go)
        self.assertEqual([c.key for c in pf.blockers], ["processes"])

    def test_non_blocking_warn_does_not_block(self):
        pf = _pf(("binary", True, True), ("processes", True, True),
                 ("backup", False, False))
        self.assertTrue(pf.go)
        self.assertEqual(pf.blockers, [])
        self.assertIn("[WARN]", preflight.render(pf))

    def test_multiple_blockers_all_reported(self):
        pf = _pf(("binary", False, True), ("processes", False, True),
                 ("budget", False, True))
        self.assertEqual(len(pf.blockers), 3)
        text = preflight.render(pf)
        self.assertIn("NO-GO", text)
        self.assertIn("3 项阻断", text)

    def test_render_go_text(self):
        text = preflight.render(_pf(("binary", True, True)))
        self.assertIn("GO", text)
        self.assertIn("auto --yes", text)
        self.assertIn("退出码：0", text)

    def test_json_contract(self):
        pf = _pf(("binary", True, True), ("processes", False, True))
        d = json.loads(preflight.render(pf, as_json=True))
        self.assertFalse(d["go"])
        self.assertEqual(d["blockers"], ["processes"])
        self.assertEqual([c["key"] for c in d["checks"]], ["binary", "processes"])


class RunPreflightGate(unittest.TestCase):
    """run_preflight must let the process guard decide GO / NO-GO."""

    def _run(self, procs, tmp_path):
        fake_exe = tmp_path / "language_server.exe"
        fake_exe.write_bytes(b"X" * 64)

        class _Action:
            length = 10

        class _Plan:
            product_version = "2.29.0"
            slot_count = 1
            ready = [_Action()]
            applied = []
            blocking = []

        with mock.patch.object(preflight, "build_plan", return_value=_Plan()), \
             mock.patch.object(preflight, "load_recipes", return_value=object()), \
             mock.patch.object(preflight, "running_processes", return_value=procs), \
             mock.patch.object(preflight.l0, "load_payload",
                               return_value=(tmp_path / "p.md", "payload")), \
             mock.patch.object(preflight.l0, "scan", return_value=[
                 preflight.l0.ChannelStatus("global", "g", tmp_path / "a.md",
                                            True, 100, False, True, 10, False)]), \
             mock.patch.object(preflight, "list_backups", return_value=[]):
            return preflight.run_preflight(fake_exe, tmp_path / "r.json")

    def test_running_process_blocks(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            from pathlib import Path
            pf = self._run(["Antigravity.exe", "language_server.exe"], Path(d))
        self.assertFalse(pf.go)
        self.assertIn("processes", [c.key for c in pf.blockers])
        self.assertEqual(
            next(c.value for c in pf.checks if c.key == "processes"),
            ["Antigravity.exe", "language_server.exe"])

    def test_no_process_is_go(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            from pathlib import Path
            pf = self._run([], Path(d))
        self.assertTrue(pf.go)
        keys = [c.key for c in pf.checks]
        self.assertEqual(keys[:4], ["binary", "l3_plan", "l0_payload", "l0_budget"])


if __name__ == "__main__":
    unittest.main()
