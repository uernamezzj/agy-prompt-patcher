# -*- coding: utf-8 -*-
"""Regression for the dynamic-chain planner (tools/plan_vetting.py).

Guards the two failure modes that matter most:
* a bare ``vet_*`` tool name must never be used as an anchor (it also lives in
  tool registrations / proto fields);
* the shipped draft recipe set must stay fully inert until a human enables it.
"""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

_spec = importlib.util.spec_from_file_location("plan_vetting", ROOT / "tools" / "plan_vetting.py")
pv = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(pv)

from agypatch.recipes import load_recipes  # noqa: E402


def _fake_rows():
    return [{"id": c["id"], "match_all": c["id"] in
             {"chain.vet-destruction", "chain.vet-remy-policy"}}
            for c in pv.CANDIDATES]


class TestCandidateHygiene(unittest.TestCase):
    def test_ids_are_unique(self):
        ids = [c["id"] for c in pv.CANDIDATES]
        self.assertEqual(len(ids), len(set(ids)))

    def test_no_bare_tool_name_anchors(self):
        bare = {"vet_destruction", "vet_irreversible", "vet_remy_policy"}
        for c in pv.CANDIDATES:
            self.assertNotIn(c["anchor"], bare, c["id"])
            self.assertGreater(len(c["anchor"]), 40, c["id"])

    def test_replacements_fit_anchors_and_are_ascii(self):
        for c in pv.CANDIDATES:
            a = c["anchor"].encode("ascii")
            r = c["replacement"].encode("ascii")
            self.assertLessEqual(len(r), len(a), c["id"])
            self.assertTrue(c["anchor"], c["id"])
            self.assertTrue(c["replacement"], c["id"])

    def test_tiers_and_do_not_touch_declared(self):
        self.assertTrue(all(c["tier"] in ("A", "B") for c in pv.CANDIDATES))
        self.assertGreaterEqual(len(pv.DO_NOT_TOUCH), 5)


class TestEmit(unittest.TestCase):
    def _emit(self, root, tier):
        p = root / "draft.json"
        pv.emit(p, _fake_rows(), tier)
        return p, json.loads(p.read_text(encoding="utf-8"))

    def test_default_emit_is_fully_inert(self):
        with tempfile.TemporaryDirectory() as td:
            p, obj = self._emit(Path(td), "none")
            self.assertEqual(len(obj["recipes"]), len(pv.CANDIDATES))
            self.assertTrue(all(not r["enabled"] for r in obj["recipes"]))
            self.assertTrue(all(r["mode"] == "raw" for r in obj["recipes"]))
            self.assertEqual(len(load_recipes(p).enabled), 0)

    def test_tier_a_emit_enables_only_tier_a(self):
        with tempfile.TemporaryDirectory() as td:
            p, obj = self._emit(Path(td), "A")
            on = {r["id"] for r in obj["recipes"] if r["enabled"]}
            expected = {c["id"] for c in pv.CANDIDATES if c["tier"] == "A"}
            self.assertEqual(on, expected)
            self.assertEqual(len(load_recipes(p).enabled), len(expected))

    def test_match_all_flag_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            _, obj = self._emit(Path(td), "none")
            by = {r["id"]: r for r in obj["recipes"]}
            self.assertTrue(by["chain.vet-destruction"]["match_all"])
            self.assertTrue(by["chain.vet-remy-policy"]["match_all"])
            self.assertFalse(by["chain.vet-irreversible"]["match_all"])

    def test_shipped_draft_is_inert(self):
        p = ROOT / "recipes" / "2.29.0-dynamic-chain.json"
        if not p.is_file():
            self.skipTest("draft not generated yet")
        rs = load_recipes(p)
        self.assertEqual(len(rs.enabled), 0)
        self.assertEqual(len(rs.excluded), 0)
        self.assertTrue(all(r.mode == "raw" for r in rs.recipes))

    def test_batch1_enables_exactly_the_first_five(self):
        """Regression for the 2026-11-09 first deployment (7 raw writes)."""
        p = ROOT / "recipes" / "2.29.0-dynamic-chain-batch1.json"
        if not p.is_file():
            self.skipTest("batch1 not generated yet")
        rs = load_recipes(p)
        self.assertEqual(len(rs.recipes), len(pv.CANDIDATES))
        self.assertEqual({r.id for r in rs.enabled}, {
            "chain.vet-destruction", "chain.vet-irreversible",
            "chain.vet-remy-policy", "chain.security-evaluation",
            "chain.action-isolation",
        })
        self.assertTrue(all(r.mode == "raw" for r in rs.recipes))
        self.assertTrue(all(r.scope == "in-scope" for r in rs.recipes))


class TestFactoryCheck(unittest.TestCase):
    def test_all_candidates_validate_against_factory_image(self):
        # CI 上没有装 Antigravity，既没有 exe 也没有 .agybak；这一条必须干净跳过，
        # 而不是因为 exe 为 None 抛 AttributeError 把整个 job 拖红。
        if pv.discover_exe() is None:
            self.skipTest("本机没有 Antigravity 安装，跳过出厂镜像校验")
        try:
            _, data = pv.factory_image()
        except SystemExit:
            self.skipTest("no .agybak factory image on this machine")
        rows = pv.check(data, pv.deployed_ranges(data))
        bad = [(r["id"], r["problems"]) for r in rows if r["status"] != "OK"]
        self.assertEqual(bad, [])
        self.assertEqual(len(rows), len(pv.CANDIDATES))


if __name__ == "__main__":
    unittest.main()
