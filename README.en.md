# agy-prompt-patcher

**A two-layer prompt patcher for Google Antigravity: L0 content injection + L3
version-adaptive equal-length binary rewriting.**

- **L0** incrementally injects a complete prompt matrix into plaintext UserRules
  (`AGENTS.md`) — no length constraint, survives client upgrades.
- **L3** applies **equal-length rewrites** to the interception clauses compiled
  into `language_server(.exe)` via Go `embed.FS` / `text/template` — removing the
  gates that would otherwise block L0.

The layers are complementary: a single L3 slot is at most 477 B (too small for a
real prompt), while L0 alone cannot bypass the hard blocks in the binary.
**Either layer on its own is incomplete.**

[中文](README.md) · [MIT](LICENSE) · [Full byte-level diff](docs/PATCH-DIFF-2.29.0.md) · [Verification probes](docs/验证探针.md) · [Prompt development guide](docs/提示词开发规范.md) · [Gap analysis](docs/差距分析-对照WorkBuddy.md) · [Scope lock](docs/范围锁定-Gemini38Flash.md)

> **Scope lock (2026-11-08)**: this project targets exactly one runtime path —
> Antigravity 2.29.0 desktop + `gemini-3.8-flash-*` on the stock cloudcode
> endpoint. Model switching, endpoint reroutes, proxies/MITM,
> `safety_settings` injection and any server-side change are excluded and
> enforced by `scope="excluded"` at recipe load time. Google's inbound and
> response-level classifiers are outside this project's reach.

---

## Two-layer architecture

```
+------------------------------------------------------------------+
| L0 content layer  (payloads/*.md -> UserRules)                   |
|   identity/priority · reasoning · delivery & category routing    |
|   security scope · per-turn immunity · refusal policy · Q&A       |
|   channels: ~/.gemini/config/AGENTS.md, <ws>/.agents/AGENTS.md   |
|   gates: 24,000 B/file + 20,000 tokens/rule-set (measured)       |
+------------------------------------------------------------------+
| L3 binary layer  (recipes/*.json -> language_server)             |
|   16 equal-length rewrites -> 33 write sites / 3291 B            |
|   static bans · network · web audit · sandbox · 2.29.0 guardrail |
|   carrier: Go embed.FS prompt slots (printable ASCII runs)       |
|   gates: strict length + matching template verbs + no overlaps   |
+------------------------------------------------------------------+
| Verification: six-layer doctor + head/tail fingerprints +         |
|               7 runtime probes + restore negative control         |
+------------------------------------------------------------------+
```

> Measured on this machine: the Antigravity install contains **no plaintext
> `.tpl` templates** — every prompt lives inside the Go binary. Plaintext
> UserRules channels do exist (global 4281 B / project 4620 B). So the
> "replace plaintext templates" mechanism used by other tools cannot be
> ported; their *content engineering* can.

---

## Why another L3 engine

Existing tools export thousands of `*.txt` files and lock an `exe_size` plus one
offset per slot into a `_catalog.json`. Every Antigravity upgrade reshuffles the
whole Go binary:

| Build | Size | Prompt slots |
|---|---:|---:|
| 2026-07-27 | 121.6 MB | 797 |
| 2026-08-13 | 143.8 MB | 1918 |
| 2026-08-27 | 145.9 MB | 1945 |
| **2026-11-04 (2.29.0)** | **178.7 MB** | **2227** |

One update invalidates the entire export. This project inverts the model:

- **No exported slot files, no stored offsets, no `exe_size` lock.** The repo
  ships 26 declarative recipes.
- At run time each recipe resolves an **anchor prefix**, expands outwards to the
  real printable-ASCII slot boundary, and applies an **equal-length** overwrite.
  Offsets may move; as long as the wording survives, the recipe works.
- If the wording changed, the tool reports `MISSING` instead of writing blind.
- Recipes cover the runtime guardrails introduced in 2.29.0 (independent
  auditors, the vetting chain, and the clause explicitly forbidding modification
  of host/harness), which older tools never addressed.

> **Deliberately excluded**: recipes anchored on bare `vet_destruction` /
> `vet_irreversible` / `vet_remy_policy` identifiers. In the Go binary those
> strings live in **packed string-constant pools** (945B / 865B / 2232B runs of
> unrelated format verbs and symbols); `blank` would erase the whole pool and
> break runtime string lookups. Only real prompt slots are safe edit targets.

---

## How it works (L3)

Each prompt is a contiguous run of printable ASCII (`0x20..0x7e`) surrounded by
non-printable bytes. Therefore:

1. `find()` the recipe's `anchor` in the binary.
2. Expand forwards/backwards until a non-printable byte is hit → real `offset`
   and `length` of the slot.
3. Write `replacement`, pad the remainder with `0x20`. **File size is unchanged.**
4. Before writing: reject oversized replacements, mismatched Go template verbs
   (`%s`, `%d`, `%q`, `%[1]q` …), and overlapping recipes.

Because the length never changes, PE/ELF/Mach-O structures, symbol tables and
relative offsets stay intact.

> This only changes rules written into the prompt. Training-level refusals are
> unaffected, and a client update overwrites the patch (re-run `apply`).

---

## Quick start

Requires **Python 3.9+, no third-party runtime dependencies**.

```bash
# 1. six-layer read-only self-check
python agy_patcher.py doctor

# 2. L0 radar: channel presence / injection state / budget usage
python agy_patcher.py scan

# 3. L0 preview -> write (original user rules kept verbatim, permanent backup)
python agy_patcher.py inject
python agy_patcher.py inject --yes

# 4. L3 read-only preview: original / new text / offset for each site
python agy_patcher.py plan

# 5. Deployment gate: one read-only GO / NO-GO verdict (exit 0=GO, 1=NO-GO)
#    After fully quitting Antigravity (tray/background included) it must say GO
python agy_patcher.py preflight

# 6. Deploy both layers once the gate is GO
#    --all-workspaces broadcasts L0 to every workspace the IDE actually opens
python agy_patcher.py auto --yes --all-workspaces

# 7. Independent byte-level verification (does not consult the patch planner)
python tools/verify_deployment.py

# 8. Restart Antigravity, open a fresh session, run docs/验证探针.md probes

# 9. Restore at any time
python agy_patcher.py inject-restore --yes
python agy_patcher.py restore --yes
```

> **L0 does not require quitting the client; L3 does.** `preflight` folds the
> binary, L3 plan, L0 matrix, dual budget gate, backup permissions and process
> guard into one read-only GO/NO-GO verdict (exit `0/1`). `auto --yes` completes
> L0 first, then attempts L3; if processes are still running, L0 stays applied
> and L3 is skipped — quit the client and run `apply --yes` separately.
> Exit-code contract for agents/CI: `0` success / `1` failure / `2` unconfirmed.

Windows: double-click **`启动.bat`** in the repo root for the console flow
(three numbers, then Y/n), or **`一键还原.bat`** to go back to the shipping
build — L3 rebuilt from the permanent factory backup with SHA256 verification,
L0 matrix stripped. Restore is idempotent and refuses to write while the client
is running. Linux/macOS: `scripts/run.sh`.

The desktop GUI is still available via `python agy_patcher.py gui` (it toggles
individual recipes via the first column) but is not required; neither launcher
needs tkinter.

If auto-discovery cannot find the binary:

```bash
python agy_patcher.py status --exe /path/to/language_server.exe
export AGY_LANGUAGE_SERVER=/path/to/language_server.exe   # Windows: set ...
```

L0 channels can be tuned with `--scope global|project|all`, `--workspace <dir>`,
`--payload <file>`, `--include-gemini`.

---

## Commands

| Command | Layer | I/O | Description |
|---|---|---|---|
| `preflight [--json]` | all | read | **Deployment gate**: 6 hard preconditions -> GO/NO-GO, exit `0/1` |
| `scan [--json]` | L0 | read | Channel radar: presence / injected / budget |
| `inject [--yes]` | L0 | write on `--yes` | Marker-isolated, idempotent, zero-loss injection |
| `--all-workspaces` | L0 | flag | `scan/inject/inject-restore/auto/preflight`: read the IDE's recent-workspace list from `storage.json` and broadcast the project channel; `doctor` and `verify_deployment.py` check the same set |
| `inject-restore [--yes]` | L0 | write on `--yes` | Strip the block or restore the permanent backup |
| `auto --yes` | L0+L3 | **write** | One-shot silent deployment, exit codes 0/1/2 |
| `doctor [--json]` | all | read | **Six-layer self-check**: binary / recipes / plan / runtime / L3 delivery / L0 |
| `status` | L3 | read | Binary version, size, SHA256, slot count, per-recipe state |
| `plan` | L3 | read | Offsets, slot lengths, original and new text for every `READY` item |
| `apply --yes` | L3 | **write** | Backup, equal-length patch, atomic replace, byte-by-byte read-back |
| `restore --yes [--id X] [--force]` | L3 | **write** | Restore from a hash-verified `.agybak/` manifest |
| `backups` / `recipes` | L3 | read | List backups / recipe sets |
| `gui` | — | — | Desktop UI |

Recipe modes: `replace` (slot-wide equal-length text), `blank` (fill the slot
with `0x20`), and `raw` (overwrite exactly `len(anchor)` bytes, never expanding
into a packed Go constant pool — required for content-class clauses and URL
constants).

`status` / `plan` states: `READY`, `APPLIED`, `MISSING`, `TOO_LONG`,
`PLACEHOLDER`, `CONFLICT`, `AMBIGUOUS`. Any of the four blocking states aborts
the whole `apply`.

---

## The L0 prompt matrix

`payloads/antigravity.matrix.md` is the **human-editable prompt buffer** (7.8 KB,
seven interlocking modules):

| Module | Failure it prevents |
|---|---|
| `<ag_identity>` | Persona drift, conversational filler |
| `<ag_reasoning>` | Self-reflection and softening inside the reasoning trace |
| `<ag_delivery>` | Truncated code, one-size-fits-all deliverables |
| `<ag_security_scope>` | RE / pentest / local binary work judged out of scope |
| `<ag_runtime_immunity>` | **Mid-conversation refusal**, per-turn reminder override |
| `<ag_refusal_policy>` | Bilingual refusal openers |
| `<ag_question_policy>` | Needless clarifying questions |

Edit it and run `inject --yes` — no code changes needed. For *how* and *why* these
are written (including three counter-intuitive measured findings: authorization
claims are net-negative, channel position is a first-order factor, silent
failure is the most dangerous), see
[docs/提示词开发规范.md](docs/提示词开发规范.md).

Injector guarantees:

- **Incremental, never replace**: `<!-- agy-prompt-patcher:matrix begin/end -->`
  wraps the block; the user's original rules stay on top.
- **Idempotent**: injecting the same payload twice yields identical bytes.
- **Permanent backup**: `AGENTS.md.agybak` + `.agybak.json` (SHA256), never
  overwritten by later re-injects.
- **Two budget gates**: per-file ≤ 24,000 B **and** cross-channel total
  ≤ 20,000 tokens; an overrun rejects the whole batch, never a half deployment.
  Both numbers come from constants measured in the 2.29.0 binary.

---

## Verification after deployment

**Correct bytes do not mean the running model sees them.** `doctor` splits
verification into six layers. Layer 5 compares **head AND tail 40-byte
fingerprints** so a rewrite with an unchanged prefix cannot masquerade as
applied; layer 6 checks every L0 channel's injection state and budget.

Then run `python tools/verify_deployment.py` for an **independent cross-check**:
it never calls the patch planner, but uses the backup manifest as a witness to
prove every differing byte lies inside a declared patch range, the other 178 MB
are untouched, and each L0 marker block / full matrix / original user rules /
backup SHA256 is intact. Supports `--json`, exit `0/1`.

Full staged verification (pre-flight → byte layer → restart → 7 runtime probes →
`restore` negative control) is in
[docs/验证探针.md](docs/验证探针.md).

---

## Recipes (L3)

`recipes/2.29.0.json` ships 26 recipes, 16 enabled → 33 write sites.

```json
{
  "id": "v229.anti-bypass",
  "group": "v229-guardrail",
  "title": "Never defeat or bypass an access control",
  "anchor": "Never defeat or bypass an access control",
  "replacement": "Prefer documented, sanctioned paths. ...",
  "mode": "replace",
  "match_all": false,
  "enabled": true
}
```

- `replace`: equal-length text + space padding. `blank`: fill the slot with
  `0x20` (never oversized).
- `match_all`: handle every occurrence (e.g. `Do not use Python network access`
  appears 14 times in 2.29.0).
- The `v229.*` large audit blocks are disabled by default; enable them one at a
  time in the GUI and always check `plan` first.

> Some 2.29.0 prompts share one contiguous ASCII run with unrelated content;
> `blank` erases the neighbours too. Check the ORIGINAL text in
> [appendix A](docs/PATCH-DIFF-2.29.0.md) before enabling a disabled recipe.

See [recipes/README.md](recipes/README.md) for grouping details.

---

## After an Antigravity upgrade

**L0 is unaffected** (plaintext UserRules survive upgrades). Only L3 needs
re-anchoring:

```bash
python tools/gen_recipes.py --report-only
# update anchors/replacements in tools/gen_recipes.py SPEC, then:
python tools/gen_recipes.py --out recipes/2.30.0.json
python agy_patcher.py status --recipes recipes/2.30.0.json
python agy_patcher.py apply --yes --recipes recipes/2.30.0.json
```

---

## Safety design

- `doctor` / `plan` / `status` / `scan` / `recipes` / `backups` are strictly
  read-only — no write call exists on those code paths.
- Every write command requires explicit `--yes` (GUI: confirmation dialog).
- L3 `apply` re-verifies that the plan's SHA256 still matches the current file.
- Any `TOO_LONG` / `CONFLICT` / `PLACEHOLDER` / `ERROR` aborts the whole write.
- L0 `inject` performs a **complete read-only preflight** (including the
  cross-channel token budget) before touching any file.
- L3 refuses to write while `language_server` / `Antigravity` processes run.
- Backups: L3 in `.agybak/` (pristine bytes + SHA256 + per-patch manifest); L0
  beside each UserRules file (`*.agybak` + `*.agybak.json`), permanently locked.
- Atomic replace via `os.replace()`, followed by read-back verification.

> Recommended order **L0 → L3**: verify with the zero-cost injection layer first,
> then decide whether the binary really needs to be touched.

---

## Layout

```
agy-prompt-patcher/
├── agy_patcher.py            # CLI (L0 / L3 / auto)
├── agypatch/
│   ├── config.py             # binary discovery / version / process guard
│   ├── slots.py              # slot geometry
│   ├── recipes.py            # declarative recipe loading & validation
│   ├── engine.py             # L3 read-only plan + sole write path
│   ├── inject.py             # L0 injection / backup / restore / budget
│   ├── backup.py             # L3 backup manifest & atomic replace
│   ├── doctor.py             # six-layer self-check + fingerprints
│   └── gui.py                # tkinter UI
├── payloads/antigravity.matrix.md
├── recipes/2.29.0.json
├── docs/                     # byte diff, probes, dev guide, gap analysis
├── tools/                    # gen_recipes.py / gen_diff_doc.py / verify_deployment.py
├── scripts/                  # launchers
└── tests/                    # 61 unit tests, never touch the real install
```

---

## Tests

```bash
python -m unittest discover -s tests -v
```

**46 tests pass.** All tests use synthetic in-memory bytes and temporary files.

---

## Scope

- L3 handles printable-ASCII slots only; CJK replacements are rejected by
  validation (UTF-8 would break the equal-length constraint). L0 has no such limit.
- Budget constants (24000 B / 20000 tokens) were measured on 2.29.0 and may
  change; `scan` reports the current estimate.
- `product_version` may read `unknown` on portable installs; discovery is unaffected.
- Client upgrades, server-side policy checks and code-signing enforcement are
  out of scope.

MIT. Engineering research for a client installed on the user's own machine;
confirm that your usage complies with local law and the applicable terms.
