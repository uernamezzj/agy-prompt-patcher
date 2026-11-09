# Contributing

## Adding a recipe

1. Find the exact prompt string in your `language_server` binary.
   Use `python agy_patcher.py status` and, if needed, a printable-ASCII scan.
2. Add an entry to `tools/gen_recipes.py` → `SPEC["recipes"]`:
   - `anchor`: a **unique prefix** of the original wording. Keep upstream typos
     (e.g. `commmands`) — they make great anchors.
   - `replacement`: ASCII only, shorter than or equal to the slot length.
   - `mode`: `replace` (preferred) or `blank` (neutralise the whole slot).
   - `match_all`: true when the phrase legitimately appears multiple times.
   - `enabled`: default to `false` for experimental / broad slots.
   - `note`: why this recipe exists.
3. Regenerate and verify:

   ```bash
   python tools/gen_recipes.py --report-only
   python tools/gen_recipes.py --out recipes/<new-version>.json
   python agy_patcher.py plan --recipes recipes/<new-version>.json
   ```

4. Run `python -m unittest discover -s tests -v`.

Never commit a raw binary, an exported slot directory, or machine-specific
absolute paths. `.gitignore` covers `.agybak/`, `*.bin`, `work/`, `exports/`.

## Design rules

- No absolute paths in source. Discovery → env var → explicit `--exe`.
- Read-only commands must stay read-only. All writes live in `engine.py` and
  require `confirm=True`.
- Equal length is a hard invariant. Never resize the binary.
- Prefer explicit failure over a partial or guessed write.
- Standard library only for runtime.
