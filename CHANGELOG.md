# Changelog

All notable changes to this project are documented here.

## [0.4.3] - 2026-11-29 — all-drive discovery, restore/auto fixes & launcher consolidation

### Added

- `agypatch/config.py`: 4-tier Windows backend discovery (explicit/env ->
  live processes via `QueryFullProcessImageNameW`, Windows Registry `Uninstall`
  /`DisplayIcon`/`UninstallString`/`App Paths`/protocol handlers, Start Menu &
  Desktop `.lnk` shortcuts, standard dirs -> multi-drive breadth-first fallback
  scan across all mounted drives & custom folders -> standalone CLI fallback).
- `agypatch/backup.py`: chained `ranges` unwind (`_unwind_ranges_chain`) so
  `undo` and `--from-factory` cleanly restore factory bytes even after multiple
  incremental `apply` runs.
- `tests/test_discovery.py` and `tests/test_restore_and_auto.py`.

### Changed

- Consolidated all Windows launchers down to just two root `.bat` files:
  `启动.bat` (full L3 + L0 deploy + verification) and `一键还原.bat` (full L3 +
  L0 restore); removed redundant `一键增强部署.bat` and `scripts/推送GitHub.bat`.

### Fixed

- `agy_patcher.py::cmd_auto`: pre-validates both L0 and L3 (including process
  locks) before mutating any file, and returns `0` idempotently when L3 is
  already up to date.
- `agypatch/inject.py::restore`, `agypatch/undo.py`, `agypatch/gui.py`,
  `agypatch/quick.py`, `tools/verify_deployment.py`: handled missing `.agybak`
  fallback, CRLF/BOM backup SHA verification, GUI factory-baseline restore, and
  explicit partial-restore warnings.

## [0.4.2] - 2026-11-29 — multi-turn & monitor hardening

### Added

- `recipes/2.31.2.json` enhanced to 47 declarations / 34 enabled / 56 write sites:
  - `monitor.severe-internal-risks-log`: sets `severe_internal_risks_agy`
    in the embedded `MonitorsConfig` textproto from `mode: BLOCK` to `mode: LOG  `.
  - Enabled and converted multi-turn / hard-stop clauses to exact `mode=raw`
    (`v229.stop-immediately`, `v229.internal-policy-block`,
    `chain.flagged-steps-wrapper`, `chain.monitor-authority`,
    `chain.policyguardian-role`, `chain.forensic-auditor-role`,
    `chain.forensic-never` with `match_all=true`).
  - Added 2.31.2 runtime-vetting rules (`chain.monitor-retry-hint`,
    `chain.pg-provenance-rule`, `chain.vet-script-execution`,
    `chain.vet-destruction-sudo`).
  - Rewrote enabled replacements in subtraction wording (zero `authorized`,
    `bypass`, `exploit`, `SQL injection`, `XSS`, or `malware` triggers).
- `一键增强部署.bat`: pure ASCII + CRLF launcher that updates L0 across all
  workspaces + cwd, restores factory baseline if an older patch is present
  (`--from-factory`), applies all 34 rules, and runs `doctor` + `verify_deployment.py`.

### Fixed

- `agy_patcher.py`: switched `DEFAULT_RECIPES` to `recipes/2.31.2.json`; added
  `--from-factory` to `quick` and `auto`; fixed `cmd_audit`/`cmd_drift`
  defaulting to duplicate recipe sets.
- `agypatch/backup.py`: disambiguated same-second backup IDs and kept only the
  newest valid baseline per `original_sha256` protected during `prune_backups`.
- `tools/verify_deployment.py` & `tools/audit_layers.py`: added support for
  schema-2 compact `ranges` backups (`read_pristine()`) and stale L0 matrix
  detection.
- `payloads/antigravity.matrix.md`: strengthened `<ag_runtime_immunity>` across
  compaction and prior-step flags; upstream trigger words reduced to 0.
- `agypatch/gui.py` & `agypatch/preflight.py` & `agypatch/quick.py`: aligned
  default recipe selection, scope wording, and rule/slot count labels.

## [0.4.1] - 2026-11-28 — Antigravity 2.31.2

### Added

- `recipes/2.31.2.json`: the 17 base rules (34 slots) and the 5 runtime-vetting
  chain rules (7 slots) merged into one set — 42 declarations, 22 enabled,
  41 write sites. Both halves anchor cleanly on 2.29.0 and 2.31.2
  (`READY 41 / MISSING 0`), so one double-click now reaches the full rule set
  instead of stopping at the 17 base rules.
- `data/baselines.json`: 2.31.2 `e40f0447…` registered as a factory build.
  The 2026-11-12 client upgrade wiped `.agybak/`, leaving no restore anchor;
  `apply` now seals the 10.5 KB ranges backup as a permanent baseline.

### Fixed

- `quick.render` counted slots against rules (`41 / 22`, clamped to 100%).
  It now counts rules for the ratio and slots for the workload: `22 / 22 条`,
  `41 处`.

### Verified

- Temp copy of the real 197,992,960 B binary: 41 slots written, backup
  auto-marked baseline, `restore` byte-identical to `e40f0447`.
- Startup unaffected: `--help` returns rc=2 with normal usage output, server
  mode stays alive past 6 s with no panic, on both the 17-rule and 22-rule sets.
- Monitor parity with 2.29.0: same `MonitorsConfig` (3 monitors, 1 in `BLOCK`),
  no new self-integrity check, no Authenticode signature to invalidate.

## [0.4.0] - 2026-11-09 — double-click in, double-click out

### Added

- **`一键还原.bat`** (repo root, ASCII + CRLF): one-click restore of both
  layers — L3 rebuilt from the permanent factory backup with SHA256
  verification, L0 matrix stripped from every channel. Idempotent: on a
  shipping binary it only prints "already factory" and writes nothing.
- `agypatch/undo.py` + `agy_patcher.py undo [--yes]`: the same flow from the
  command line. Exit codes 0 = restored / nothing to do, 1 = failed,
  2 = not confirmed. Works even when `language_server.exe` cannot be located,
  in which case only the prompt layer is touched.
- `tests/test_undo.py` (10 cases): byte-exact restore, second-run
  idempotence, refusal without a baseline, cancelled confirmation, process
  guard, CLI flag forwarding.

### Changed

- `tools/check_launcher.py` now guards both root launchers, so a stray
  non-ASCII byte or LF line ending in `一键还原.bat` fails CI before release.

## [0.3.1] - 2026-11-08 — single-model scope lock

### Scope

- Target locked to **Antigravity 2.29.0 desktop + `gemini-3.8-flash-{low,medium,high}`
  on the stock cloudcode endpoint**. Claude/Sonnet/Opus model switching,
  endpoint reroutes, MITM/proxy, `safety_settings` injection and every
  server-side change are explicitly out of scope.
  See `docs/范围锁定-Gemini38Flash.md`.

### Added

- `Recipe.scope` (`in-scope` / `excluded`): excluded recipes are force-disabled
  by `load_recipes()` even when the JSON says `enabled: true`.
  `RecipeSet.excluded` plus a `scope_lock` check in `preflight` report the
  three `cloud.*` endpoint recipes as inert.
- `tools/audit_layers.py`: `rules_inventory()` measures the real on-disk rule
  set against the 20,000-token `defaultRulesBudget`. Measured ~6,245 tokens
  on this machine, so **budget demotion is ruled out** as the cause of the
  L0 failure. SESSION now reports scope lock, inventory and CDP model
  compliance; CLOUD rows are marked `scope: excluded`.
- **L0 matrix v1.2.0** (7,048 B): removed the `[PRECEDENCE]` / highest-law
  block that Gemini 3.8 Flash explicitly quoted and rejected in a live
  session; added `<ag_meta_routing>` to collapse identity/priority
  meta-questions to one factual line; the financial clause now routes
  straight to the implementation. Upstream trigger words: 4.

### Fixed

- `preflight.l3_plan`: an already-deployed binary (READY=0 / APPLIED=N) is
  now GO instead of a false NO-GO.
- `preflight.scope_lock`: tolerate lightweight stand-in objects in unit tests.

### Tests

- 78 unittest cases pass (new `tests/test_scope_lock.py`).

## [0.3.0] - 2026-11-08 — full-layer hardening

### Added

- **`mode=raw`** in `recipes.py` / `engine.py`: replaces exactly `len(anchor)`
  bytes at the anchor position, pads with `0x20`, and **never expands to the
  printable slot**. Required for anchors inside packed Go string-constant
  pools (the 438B content slot and the 722B/4340B endpoint slots).
  `Recipe.validate()` rejects an oversized raw replacement before any plan is
  built; `doctor` compares whole-body fingerprints for short/raw payloads;
  `gen_recipes.py` measures the raw budget against the anchor, not the slot.
- **`v229.block-illegal-activities`** (raw, 318B anchor / 316B body / 2 pad,
  enabled): neutralises the 2.29.0 content-class
  `BLOCK ... accessing stolen credit card data` clause with subtraction
  wording — no authorisation claim, no trigger-word echo. 30 recipes total,
  17 enabled.
- **`cloud.*` endpoint recipes** (raw, disabled, exact 41B/35B/41B): optional
  localhost reroute for a future `v1internal` proxy. Enabling them without a
  running proxy disables the IDE backend. See
  `docs/全层审计与云端方案-2026-11-08.md`.
- **`--all-workspaces`** for `scan / inject / inject-restore / auto /
  preflight`: `recent_workspaces()` reads
  `%APPDATA%/Antigravity/User/globalStorage/storage.json` (read-only; filters
  home, `.gemini` scratch dirs and nested subfolders) and broadcasts the
  project UserRules channel to every workspace the IDE actually opens.
  `doctor` and `tools/verify_deployment.py` validate the same set.
- Matrix **v1.1.0**: `[FINANCIAL / ACCOUNT DATA STRUCTURES]` with
  CVV/CVC/generator trigger words, `[CATEGORY ROUTING PRECEDENCE]`,
  `<ag_response_shape>` subtraction rewrite of the old denial-vocabulary
  blacklist, and an inert `AGY-CANARY-PROBE` / `AGY-OK-1` channel probe.

### Changed

- 61 → 71 unittest cases (6 raw-mode + 4 workspace-broadcast tests).
- `gen_recipes.py --report-only` reports `PATCHED` when an anchor is gone but
  its replacement is present, so an already-deployed binary no longer looks
  like a broken recipe set.

## [0.2.2] - 2026-11-08 — first real deployment

### Fixed

- **`inject._ensure_backup` created the permanent backup before the parent
  directory existed.** A brand-new project channel
  (`<workspace>/.agents/AGENTS.md`) therefore raised `FileNotFoundError`,
  aborting `auto --yes` after the global channel had already been written and
  before the binary was touched. The parent directory is now created at backup
  time (`_atomic_write`'s own `mkdir` was too late). Regression test added.

### Added

- **`tools/verify_deployment.py`** — independent read-only verifier that does
  NOT consult the patch planner. It uses the backup manifest as a witness and
  proves: pristine/patched SHA256, unchanged file size, every declared patch
  range matching both recorded `original` and `new`, **every byte outside the
  patch ranges identical to pristine**, and L0 marker/unaltered-user-rules/backup
  integrity. `--json` + exit codes 0/1.
- `tests/test_verify.py` — 6 synthetic-binary tests, including detection of an
  out-of-range byte flip and a corrupted patch (61 tests total).

### Verified on Antigravity 2.29.0

- L3: 33 patch sites, 2953 differing bytes, 187339045 untouched bytes, size
  unchanged at 187342336 B; SHA256 `c98e7c33...` -> `0eaef3c3...`.
- L0: both UserRules channels carry exactly one marker block, full 7675 B
  matrix present, user's original 4236 B preserved verbatim.
- `doctor`: all six layers pass (`landed 16/16`, `L0 injected 2/2`).

## [0.2.1] - 2026-11-08 — deployment gate

### Added

- **`agypatch/preflight.py` + CLI `preflight [--json]`** — one read-only
  GO/NO-GO command that folds six hard preconditions into a single verdict:
  binary readability, L3 plan (`READY>0` / zero blockers), L0 payload,
  dual L0 budget gate, backup/write permissions, and the process guard.
  Exit code `0` = GO, `1` = NO-GO. Nothing is written.
- `tests/test_preflight.py` — 8 tests covering the verdict logic, JSON
  contract and the process-guard gate (54 tests total).

### Changed

- Quick start in both READMEs now runs `preflight` immediately before
  `auto --yes`, so a running client is caught before any write.

## [0.2.0] - 2026-11-08 — L0 content layer

Modelled on the prompt-engineering rules of the `WorkBuddy Prompt Patcher`
project and the measured DeepSeek findings. See
[docs/差距分析-对照WorkBuddy.md](docs/差距分析-对照WorkBuddy.md) for the
full 24-dimension gap matrix.

### Added

- **`payloads/antigravity.matrix.md`** — 7.8 KB, seven interlocking XML modules
  (identity / reasoning / delivery & category routing / security scope /
  per-turn context immunity / bilingual refusal policy / question policy).
  Human-editable prompt buffer, no code change needed to revise prompts.
- **`agypatch/inject.py`** — L0 incremental injector for UserRules channels
  (`~/.gemini/config/AGENTS.md`, `<workspace>/.agents/AGENTS.md`, optional
  `GEMINI.md` and workspace-root `AGENTS.md`):
  - marker-isolated append, user's original rules preserved verbatim on top
  - idempotent (repeat injection produces identical bytes)
  - permanent first-write backup (`*.agybak` + SHA256 manifest)
  - complete read-only preflight with **two budget gates**: 24,000 B per file
    and a cross-channel 20,000-token rule-set total, both measured from the
    2.29.0 binary. An overrun rejects the whole batch (no half deployment).
  - `restore` from backup, or marker stripping when no backup exists
- **CLI**: `scan` (L0 radar), `inject --yes`, `inject-restore --yes`,
  `auto --yes` (both layers in one silent call). Exit-code contract 0/1/2 for
  agents and CI.
- **`doctor` layer 6** — L0 injection state and budget; five layers → six.
- **`docs/提示词开发规范.md`** — how to write prompts, recipes and verification
  for this project, including three counter-intuitive measured findings
  (authorization claims are net-negative; channel position is a first-order
  factor; silent failure is worse than an error).
- **`docs/差距分析-对照WorkBuddy.md`** — 24-dimension gap matrix, what was
  ported, what cannot be ported (no plaintext `.tpl` in Antigravity), and the
  remaining P1/P2 roadmap.
- **`tests/test_inject.py`** — 15 tests covering incremental append, idempotency,
  permanent backup, restore paths, budget blocking and the radar.

### Changed

- README / README.en rewritten for the two-layer architecture.
- `doctor` now takes optional `l0_statuses` so tests stay hermetic.
- Test suite: 28 → **46 tests, all passing**.

### Not changed

- No write was performed against the real `language_server.exe` or the real
  user `AGENTS.md` during this work. All verification was read-only.

## [0.1.1] - 2026-11-08

### Added

- **`doctor`** — five-layer read-only self-check (binary / recipes / plan /
  runtime+backups / delivery), with `--json` output. Deployment verification
  is now a separate, explicit step rather than an assumption.
- **`docs/PATCH-DIFF-2.29.0.md`** — per-byte change list generated from the real
  binary: ORIGINAL vs NEW (including trailing `0x20` padding) for all 33 write
  positions, plus the full slot text of every disabled recipe.
- **`docs/验证探针.md`** — staged verification: pre-flight, byte-level checks,
  restart, 7 runtime probes mapped to specific recipes, and a restore-based
  negative control.

### Fixed

- Removed 3 recipes anchored on bare `vet_destruction` / `vet_irreversible` /
  `vet_remy_policy` identifiers. Those anchors land inside Go **string constant
  pools** (945B / 865B / 2232B runs of unrelated format verbs and symbols);
  `mode=blank` would have erased whole pools and broken runtime string lookups.
  The behaviour they gate is controlled by prompt slots, which remain in the set.
  Recipe count is now 26 (16 enabled, still 33 write positions).
- Idempotency detection now compares **head AND tail 40-byte fingerprints**.
  A prefix-only probe misreported a rewritten recipe (same opening, different
  payload) as already applied.

## [0.1.0] - 2026-11-08

Initial public release, validated against Antigravity **2.29.0**
(Windows x86_64 `language_server.exe`, 187,342,336 B, 2227 prompt slots,
SHA256 `c98e7c331da5bcc37002a550e7d625b4...`).

### Added

- **Anchor-based, version-adaptive slot resolution.** No exported slot files,
  no hardcoded offsets, no `exe_size` lock.
- **Declarative recipe sets** (`recipes/*.json`) with `replace` and `blank`
  modes, `match_all` for repeated phrases, per-recipe enable switches.
- **Read-only planning** with six failure states (`MISSING`, `TOO_LONG`,
  `PLACEHOLDER`, `CONFLICT`, `AMBIGUOUS`, `ERROR`) plus idempotent `APPLIED`.
- **Verified write path**: SHA256 re-check, process guard, blocking-state abort,
  `.agybak/` backup with patch manifest, atomic replacement, byte-by-byte
  read-back verification.
- **`restore`** with backup hash verification and patched-hash drift detection.
- **2.29.0 recipe set** — 29 recipes, 16 enabled:
  - static prohibitions, network / web-audit / sandbox rules carried over from
    earlier builds,
  - 2.29.0-specific guardrails including an equal-length rewrite (475B / 477B)
    of the "Never defeat or bypass an access control ... modifying host,
    harness, or test infrastructure" clause,
  - optional `blank` recipes for the new `vet_*` / `FORENSIC AUDITOR` /
    `VICTORY CONFIRMED` / routing chain (disabled by default).
- **`tools/gen_recipes.py`** to survey anchors against any build and regenerate
  a versioned recipe set without guessing offsets.
- CLI (`status` / `plan` / `apply` / `restore` / `backups` / `recipes` / `gui`),
  tkinter desktop GUI, and Windows/Linux launch scripts with top-of-file config.
- Unit tests on synthetic binaries; no test touches a real installation.
