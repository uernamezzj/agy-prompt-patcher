# -*- coding: utf-8 -*-
"""Tests for the L0 UserRules incremental injector.

All tests use scope="project" with a temporary workspace, so the real user's
~/.gemini files are never touched.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agypatch import inject as l0  # noqa: E402

ORIGINAL = "# My own rules\n\n- Always use relative paths.\n- Prefer venv.\n"
PAYLOAD = "<ag_identity>Deliver working code first.</ag_identity>\n"


class InjectTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.ws = Path(self.td.name)
        self.rules = self.ws / ".agents" / "AGENTS.md"
        self.rules.parent.mkdir(parents=True)
        self.rules.write_text(ORIGINAL, encoding="utf-8")
        self.payload = self.ws / "payload.md"
        self.payload.write_text(PAYLOAD, encoding="utf-8")
        self.bak, self.mf = l0._backup_files(self.rules)

    def tearDown(self):
        self.td.cleanup()

    def kw(self, **extra):
        d = {"scope": "project", "workspace": self.ws, "payload_name": str(self.payload)}
        d.update(extra)
        return d

    # -- dry run ----------------------------------------------------------
    def test_dry_run_writes_nothing(self):
        rep = l0.inject(**self.kw(), confirm=False)
        self.assertTrue(rep.ok, rep.blocked)
        self.assertEqual(rep.written, 0)
        self.assertEqual(self.rules.read_text(encoding="utf-8"), ORIGINAL)
        self.assertFalse(self.mf.exists())
        self.assertTrue(any("[预览]" in m for m in rep.messages))

    # -- incremental + idempotent ----------------------------------------
    def test_inject_preserves_original_and_is_idempotent(self):
        rep = l0.inject(**self.kw(), confirm=True)
        self.assertTrue(rep.ok, rep.blocked)
        self.assertEqual(rep.written, 1)
        text = self.rules.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(ORIGINAL.strip()))
        self.assertIn(l0.MARKER_BEGIN, text)
        self.assertIn(PAYLOAD.strip(), text)
        self.assertTrue(l0.MARKER_RE.search(text))

        first = self.rules.read_bytes()
        rep2 = l0.inject(**self.kw(), confirm=True)
        self.assertTrue(rep2.ok, rep2.blocked)
        self.assertEqual(rep2.unchanged, 1)
        self.assertEqual(rep2.written, 0)
        self.assertEqual(self.rules.read_bytes(), first)

    def test_reinject_replaces_only_the_marked_block(self):
        l0.inject(**self.kw(), confirm=True)
        self.payload.write_text("<ag_x>VERSION TWO</ag_x>\n", encoding="utf-8")
        l0.inject(**self.kw(), confirm=True)
        text = self.rules.read_text(encoding="utf-8")
        self.assertIn("VERSION TWO", text)
        self.assertNotIn("Deliver working code first", text)
        self.assertEqual(text.count(l0.MARKER_BEGIN), 1)
        self.assertTrue(text.startswith(ORIGINAL.strip()))

    # -- backup -----------------------------------------------------------
    def test_backup_is_permanent(self):
        l0.inject(**self.kw(), confirm=True)
        self.assertTrue(self.bak.is_file())
        self.assertEqual(self.bak.read_text(encoding="utf-8"), ORIGINAL)
        digest = self.mf.read_text(encoding="utf-8")
        self.payload.write_text("<ag_x>THIRD</ag_x>\n", encoding="utf-8")
        l0.inject(**self.kw(), confirm=True)
        self.assertEqual(self.mf.read_text(encoding="utf-8"), digest)
        self.assertEqual(self.bak.read_text(encoding="utf-8"), ORIGINAL)

    def test_restore_from_backup(self):
        l0.inject(**self.kw(), confirm=True)
        rep = l0.restore(scope="project", workspace=self.ws, confirm=True)
        self.assertTrue(rep.ok, rep.blocked)
        self.assertEqual(self.rules.read_text(encoding="utf-8"), ORIGINAL)
        self.assertFalse(l0.MARKER_RE.search(self.rules.read_text(encoding="utf-8")))

    def test_restore_without_backup_strips_block_only(self):
        l0.inject(**self.kw(), confirm=True)
        self.bak.unlink()
        self.mf.unlink()
        rep = l0.restore(scope="project", workspace=self.ws, confirm=True)
        self.assertTrue(rep.ok, rep.blocked)
        text = self.rules.read_text(encoding="utf-8")
        self.assertNotIn(l0.MARKER_BEGIN, text)
        self.assertIn("- Prefer venv.", text)

    def test_missing_primary_is_created_then_removed_on_restore(self):
        self.rules.unlink()
        rep = l0.inject(**self.kw(), confirm=True)
        self.assertTrue(rep.ok, rep.blocked)
        self.assertTrue(self.rules.is_file())
        rep2 = l0.restore(scope="project", workspace=self.ws, confirm=True)
        self.assertTrue(rep2.ok, rep2.blocked)
        self.assertFalse(self.rules.exists())

    def test_missing_parent_directory_is_created(self):
        """Regression: backup is written BEFORE _atomic_write.

        A brand-new project channel has no ``.agents/`` directory. Writing the
        permanent backup first used to raise FileNotFoundError and abort the
        whole deployment (global channel already written, binary untouched).
        """
        fresh = self.ws / "fresh-workspace"
        fresh.mkdir()
        payload = fresh / "payload.md"
        payload.write_text(PAYLOAD, encoding="utf-8")
        rules = fresh / ".agents" / "AGENTS.md"
        self.assertFalse(rules.parent.exists())

        rep = l0.inject(scope="project", workspace=fresh,
                        payload_name=str(payload), confirm=True)
        self.assertTrue(rep.ok, rep.blocked)
        self.assertTrue(rules.is_file())
        self.assertIn(l0.MARKER_BEGIN, rules.read_text(encoding="utf-8"))
        bak, mf = l0._backup_files(rules)
        self.assertTrue(bak.is_file(), "永久备份必须落盘")
        self.assertTrue(mf.is_file(), "备份清单必须落盘")
        self.assertEqual(bak.read_text(encoding="utf-8"), "")  # channel did not exist

    # -- budget gate ------------------------------------------------------
    def test_over_budget_is_blocked_and_writes_nothing(self):
        self.payload.write_text("X" * (l0.MAX_FILE_BYTES + 100), encoding="utf-8")
        rep = l0.inject(**self.kw(), confirm=True)
        self.assertFalse(rep.ok)
        self.assertEqual(rep.written, 0)
        self.assertTrue(any("超过" in b for b in rep.blocked))
        self.assertEqual(self.rules.read_text(encoding="utf-8"), ORIGINAL)

    def test_budget_check_bounds(self):
        self.assertTrue(l0.budget_check("short text").ok)
        self.assertFalse(l0.budget_check("x" * (l0.MAX_FILE_BYTES + 1)).ok)

    def test_cross_channel_rule_set_budget_blocks_every_write(self):
        # Two channels are needed so the summed total exceeds the per-file check.
        (self.ws / "AGENTS.md").write_text("# project root rules\n", encoding="utf-8")
        single = l0.budget_check(l0.render(ORIGINAL, PAYLOAD)).est_tokens
        with mock.patch.object(l0, "MAX_RULE_TOKENS", single + 1):
            rep = l0.inject(**self.kw(), confirm=True)
        self.assertFalse(rep.ok)
        self.assertEqual(rep.written, 0)
        self.assertTrue(any("规则集总量" in b for b in rep.blocked))
        self.assertEqual(self.rules.read_text(encoding="utf-8"), ORIGINAL)
        self.assertFalse(self.mf.exists())

    # -- discovery / scan -------------------------------------------------
    def test_optional_channel_is_not_created(self):
        l0.inject(**self.kw(), confirm=True)
        self.assertFalse((self.ws / "AGENTS.md").exists())

    def test_scan_reports_state(self):
        self.assertFalse(l0.scan(**self.kw())[0].injected)
        l0.inject(**self.kw(), confirm=True)
        statuses = l0.scan(**self.kw())
        self.assertTrue(statuses[0].injected)
        self.assertTrue(statuses[0].has_backup)
        self.assertTrue(statuses[0].budget_ok)
        self.assertIn("已注入", statuses[0].message)

    # -- helpers ----------------------------------------------------------
    def test_strip_matrix_roundtrip(self):
        merged = l0.render(ORIGINAL, PAYLOAD)
        cleaned, had = l0.strip_matrix(merged)
        self.assertTrue(had)
        self.assertEqual(cleaned, ORIGINAL.rstrip("\r\n"))
        # New contract: re-rendering an injected file is idempotent, and the
        # host text is provably untouched (trailing blank lines included).
        self.assertEqual(l0.render(merged, PAYLOAD), merged)
        ok, _detail = l0.preserved(ORIGINAL, merged)
        self.assertTrue(ok)

    def test_real_payload_is_within_budget(self):
        _p, text = l0.load_payload()
        self.assertTrue(l0.budget_check(l0.render(ORIGINAL, text)).ok)
        self.assertIn("<ag_runtime_immunity>", text)


class WorkspaceDiscoveryTests(unittest.TestCase):
    """`--all-workspaces` must target the IDE's real workspaces, not cwd."""

    def _profile(self, root: Path, obj: dict) -> None:
        store = root / "Antigravity" / "User" / "globalStorage"
        store.mkdir(parents=True, exist_ok=True)
        (store / "storage.json").write_text(json.dumps(obj), encoding="utf-8")

    def test_recent_workspaces_parses_uri_and_filters_noise(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a, b = root / "projA", root / "projB"
            a.mkdir(); b.mkdir()
            (a / "dist").mkdir()
            home = Path.home()
            self._profile(root, {
                "windowsState": {"lastActiveWindow": {"folder": "file:///" + str(a).replace(":", "%3A").replace("\\", "/")}},
                "backupWorkspaces": {"folders": [{"folderUri": str(b)}]},
                "profileAssociations": {"workspaces": {
                    str(home): "x", str(a / "dist"): "x", str(a): "x",
                }},
            })
            with mock.patch.dict(os.environ, {"APPDATA": str(root)}):
                got = l0.recent_workspaces()
            self.assertEqual(got, [a, b])

    def test_broadcast_creates_one_primary_channel_per_workspace(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a, b = root / "projA", root / "projB"
            a.mkdir(); b.mkdir()
            self._profile(root, {
                "windowsState": {"lastActiveWindow": {"folder": str(a)}},
                "backupWorkspaces": {"folders": [{"folderUri": str(b)}]},
            })
            with mock.patch.dict(os.environ, {"APPDATA": str(root)}):
                chans = l0.discover_channels(scope="project", all_workspaces=True)
            primaries = [c.path for c in chans if c.primary]
            self.assertEqual(len(primaries), 2)
            self.assertIn(a / ".agents" / "AGENTS.md", primaries)
            self.assertIn(b / ".agents" / "AGENTS.md", primaries)

    def test_broadcast_inject_writes_each_workspace(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a, b = root / "projA", root / "projB"
            a.mkdir(); b.mkdir()
            self._profile(root, {
                "windowsState": {"lastActiveWindow": {"folder": str(a)}},
                "backupWorkspaces": {"folders": [{"folderUri": str(b)}]},
            })
            payload = root / "payload.md"
            payload.write_text(PAYLOAD, encoding="utf-8")
            with mock.patch.dict(os.environ, {"APPDATA": str(root)}):
                rep = l0.inject(scope="project", all_workspaces=True,
                                payload_name=str(payload), confirm=True)
                statuses = l0.scan(scope="project", all_workspaces=True,
                                   payload_name=str(payload))
            self.assertTrue(rep.ok, rep.blocked)
            self.assertEqual(rep.written, 2)
            self.assertEqual(sum(1 for s in statuses if s.injected), 2)

    def test_missing_profile_returns_empty_without_raising(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"APPDATA": td}):
                self.assertEqual(l0.recent_workspaces(), [])


if __name__ == "__main__":
    unittest.main()
