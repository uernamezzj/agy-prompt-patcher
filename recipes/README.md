# Recipe sets

Each JSON file here is a self-contained, version-labelled recipe set. Files are
**generated and validated** by `tools/gen_recipes.py` against a real binary —
they do not contain offsets, `exe_size` locks, or exported slot dumps.

```bash
# survey the currently installed binary
python tools/gen_recipes.py --report-only

# regenerate this file (or a new version)
python tools/gen_recipes.py --out recipes/2.29.0.json

# use a specific set
python agy_patcher.py status --recipes recipes/2.29.0.json
```

## Fields

| Field | Type | Meaning |
|---|---|---|
| `id` | string | Unique identifier, also the key used by the GUI toggle |
| `group` | string | Display grouping |
| `title` | string | Human label |
| `anchor` | string | Unique prefix of the original prompt text (ASCII) |
| `replacement` | string | New text (ASCII); ignored when `mode=blank` |
| `mode` | `replace` \| `blank` | Equal-length rewrite, or fill the slot with `0x20` |
| `match_all` | bool | Patch every occurrence instead of only the first |
| `enabled` | bool | Whether `status`/`plan` consider the recipe |
| `note` | string | Rationale / caveats |

## Constraints enforced by the loader and engine

- `anchor` and `replacement` must be ASCII.
- `mode=replace` requires a non-empty replacement.
- `len(replacement) <= slot_length`; otherwise `TOO_LONG` blocks the whole apply.
- Go template verbs (`%s`, `%d`, `%q`, `%[1]q`, …) must appear with the same
  multiset in original and replacement, otherwise `PLACEHOLDER` blocks.
- Two recipes may not target overlapping byte ranges (`CONFLICT`).

## 2.29.0 defaults

`2.29.0.json` ships 26 recipes with 16 enabled (33 actual write positions,
because `match_all` rules hit multiple slots). The `v229.*` audit/vetting
recipes are **disabled by default**: they blank large slots and can remove
useful orchestration behaviour. Enable them one at a time in the GUI and run
`plan` before `apply`.

`v229.anti-bypass` is the exception — it is enabled and uses an equal-length
475B/477B rewrite rather than a blank, because that specific clause explicitly
forbids modifying the host/harness and would otherwise flag every binary edit.

### Do not anchor on string-constant pools

Three earlier recipes anchored on the bare identifiers `vet_destruction`,
`vet_irreversible` and `vet_remy_policy` were removed in 0.1.1. In the Go
binary those strings live inside packed **string-constant pools** (945B / 865B /
2232B printable runs containing unrelated format verbs, protobuf symbols and
file paths). `mode=blank` would have wiped the whole pool and broken runtime
string lookups. Anchors must point at **prompt text**, not at identifiers that
also appear in Go's constant tables. `docs/PATCH-DIFF-2.29.0.md` appendix A
shows the full ORIGINAL slot for every disabled recipe so this can be checked
before enabling anything.

Also note some 2.29.0 prompts share one continuous run with adjacent content;
`blank` removes the neighbours too. Prefer `replace` where the slot is mixed.
