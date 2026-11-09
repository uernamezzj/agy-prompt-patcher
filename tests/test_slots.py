# -*- coding: utf-8 -*-
"""Slot geometry and recipe validation tests (pure, in-memory)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agypatch.recipes import Recipe, RecipeError, RecipeSet, dump_recipes, load_recipes  # noqa: E402
from agypatch.slots import find_anchors, scan_slots, slot_at  # noqa: E402

SEP = b"\x00\x01\x02\x03"
SLOT_A = b"* NEVER solve captchas or attempt to bypass bot detection in any workflow."
SLOT_B = b"Do not use Python network access such as urllib, requests, sockets, or web APIs"
SLOT_C = b"You MUST invoke %s before proceeding with %d checks on the workspace."


def synthetic() -> bytes:
    return SEP + SLOT_A + SEP + SLOT_B + SEP + SLOT_C + SEP


class SlotTests(unittest.TestCase):
    def test_slot_at_expands_to_real_boundaries(self):
        data = synthetic()
        pos = data.find(SLOT_A) + 10
        slot = slot_at(data, pos)
        self.assertEqual(slot.offset, len(SEP))
        self.assertEqual(slot.length, len(SLOT_A))
        self.assertEqual(slot.text, SLOT_A)
        self.assertEqual(slot.end, len(SEP) + len(SLOT_A))

    def test_trailing_spaces_are_trimmed(self):
        padded = b"\x00" + SLOT_A + b"     " + b"\x00"
        slot = slot_at(padded, 1)
        self.assertEqual(slot.text, SLOT_A)
        self.assertEqual(slot.length, len(SLOT_A))

    def test_find_anchors_first_vs_all(self):
        data = SEP + SLOT_B + SEP + SLOT_B + SEP
        anchor = b"Do not use Python network access"
        self.assertEqual(len(find_anchors(data, anchor, False)), 1)
        self.assertEqual(len(find_anchors(data, anchor, True)), 2)

    def test_scan_slots_is_read_only_and_deterministic(self):
        data = synthetic()
        first = [(s.offset, s.text) for s in scan_slots(data)]
        second = [(s.offset, s.text) for s in scan_slots(data)]
        self.assertEqual(first, second)
        self.assertEqual(data, synthetic())


class RecipeTests(unittest.TestCase):
    def test_validation_rejects_non_ascii(self):
        r = Recipe(id="x", anchor="中文锚点", replacement="ok")
        self.assertTrue(r.validate())

    def test_validation_requires_replacement_for_replace_mode(self):
        r = Recipe(id="x", anchor="abc", mode="replace")
        self.assertTrue(any("requires a replacement" in p for p in r.validate()))

    def test_blank_mode_accepts_empty_replacement(self):
        r = Recipe(id="x", anchor="abc", mode="blank")
        self.assertEqual(r.validate(), [])

    def test_dump_load_roundtrip(self):
        import tempfile
        rs = RecipeSet(name="unit", min_version="9.9", recipes=[
            Recipe(id="a", anchor="anchor one", replacement="new one", group="g"),
        ])
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "r.json"
            dump_recipes(rs, p)
            back = load_recipes(p)
        self.assertEqual(back.name, "unit")
        self.assertEqual(back.min_version, "9.9")
        self.assertEqual(back.recipes[0].anchor, "anchor one")

    def test_load_rejects_duplicate_ids(self):
        import json
        import tempfile
        obj = {"recipes": [
            {"id": "dup", "anchor": "a", "replacement": "b"},
            {"id": "dup", "anchor": "c", "replacement": "d"},
        ]}
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "r.json"
            p.write_text(json.dumps(obj), encoding="utf-8")
            with self.assertRaises(RecipeError):
                load_recipes(p)

    def test_shipped_recipe_set_loads(self):
        rs = load_recipes(ROOT / "recipes" / "2.29.0.json")
        self.assertGreaterEqual(len(rs.recipes), 20)
        self.assertGreater(len(rs.enabled), 0)
        self.assertTrue(all(not r.validate() for r in rs.recipes))


if __name__ == "__main__":
    unittest.main()
