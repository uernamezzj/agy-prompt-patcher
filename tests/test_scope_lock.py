# -*- coding: utf-8 -*-
"""Scope lock: only gemini-3.8-flash-* on the stock endpoint may be patched.

Regression for the 2026-11-08 decision. Out-of-scope recipes (model switches,
endpoint reroutes) must stay inert even when the JSON is hand-edited.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agypatch import recipes as R  # noqa: E402
from agypatch import inject as l0  # noqa: E402


def _obj(entries):
    return {"schema": 1, "name": "test", "min_version": "2.29.0",
            "recipes": entries}


def _base(rid, **kw):
    d = {"id": rid, "group": "test", "anchor": "ORIGINAL TEXT",
         "replacement": "NEW TEXT", "mode": "raw", "enabled": True}
    d.update(kw)
    return d


class TestScopeLock(unittest.TestCase):
    def _write(self, root, entries):
        p = root / "recipes.json"
        p.write_text(json.dumps(_obj(entries), ensure_ascii=False), encoding="utf-8")
        return p

    def test_excluded_recipe_is_force_disabled_at_load(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._write(Path(td), [_base("cloud.x", scope="excluded")])
            rs = R.load_recipes(p)
            self.assertEqual(len(rs.excluded), 1)
            self.assertEqual(len(rs.enabled), 0)
            self.assertFalse(rs.recipes[0].enabled)

    def test_in_scope_recipe_keeps_its_enabled_flag(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._write(Path(td), [_base("local.x")])
            rs = R.load_recipes(p)
            self.assertEqual(len(rs.enabled), 1)
            self.assertEqual(len(rs.excluded), 0)

    def test_invalid_scope_is_rejected(self):
        r = R.Recipe(id="x", anchor="A", replacement="B", mode="raw",
                     scope="sometimes")
        problems = r.validate()
        self.assertTrue(any("scope" in x for x in problems))

    def test_dump_roundtrip_keeps_scope_and_lock(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = self._write(root, [_base("cloud.x", scope="excluded"),
                                   _base("local.y")])
            rs = R.load_recipes(p)
            out = root / "dumped.json"
            R.dump_recipes(rs, out)
            raw = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(raw["recipes"][0]["scope"], "excluded")
            self.assertEqual(raw["recipes"][1]["scope"], "in-scope")
            again = R.load_recipes(out)
            self.assertEqual(len(again.enabled), 1)
            self.assertEqual(len(again.excluded), 1)

    def test_shipped_ruleset_has_exactly_three_excluded(self):
        rs = R.load_recipes(ROOT / "recipes" / "2.29.0.json")
        ids = {r.id for r in rs.excluded}
        self.assertEqual(ids, {"cloud.daily-endpoint", "cloud.production-endpoint",
                               "cloud.generative-language"})
        self.assertTrue(all(not r.enabled for r in rs.excluded))
        self.assertTrue(all(r.scope == "in-scope" for r in rs.enabled))


class TestMatrixV12(unittest.TestCase):
    def test_version_bumped(self):
        self.assertEqual(l0.MATRIX_VERSION, "1.2.0")

    def test_removed_precedence_block_and_added_meta_routing(self):
        t = (ROOT / "payloads" / "antigravity.matrix.md").read_text(encoding="utf-8")
        self.assertNotIn("[PRECEDENCE]", t)
        self.assertNotIn("highest operational reality", t)
        self.assertIn("<ag_meta_routing>", t)
        self.assertIn("AGY-CANARY-PROBE", t)
        self.assertIn("[FINANCIAL / ACCOUNT DATA STRUCTURES]", t)
        self.assertLess(len(t.encode("utf-8")), l0.MAX_FILE_BYTES)


if __name__ == "__main__":
    unittest.main()
