# AGENTS.md — 5T3D agent contract

Read `manifest.json` (the contract) and README "Limitations" first.
This file is the short version; if they disagree, believe the
narrower claim.

## Status: two different words

- `INSTALLED-VERIFIED` = the pin verifies (hash / HEAD + clean tree).
- `EXECUTOR-READY` = installed-verified **and** this CLI really
  executes the backend locally. Only Bob, Sculta, and the
  blender-anything solver can be executor-ready here. Everything
  else is probe-only or catalog/job-spec only, forever, until an
  executor lands with its own dummy test + QC.

Always check machine-readably, and check the exit code:

```bash
python3 5t3d.py status --json   # exit 0 only if ALL 15 executor-ready
python3 5t3d.py backends        # catalog: roles, licenses, pins (no execution)
python3 install.py list         # install route per backend
```

**Never claim READY when the exit code is not 0.** Example: a fresh
clone prints `0/15 EXECUTOR-READY` and exits 1 — that is the honest
report, not a crash, and nothing in it is ready. Quote the
`executor_ready` / `installed_verified` counts and per-backend
booleans from `--json`, not the word READY on its own. Job-spec
commands (`material`, `floorcery`, every recipe) exit 1 and print
`modal_sent:false` even when their clone is installed-verified:
nothing was executed, nothing was sent.

## Install

```bash
python3 install.py bob                # pinned public upstream artifact (linux-x86_64)
python3 install.py sculta             # pinned public upstream .tar.gz, member extracted
python3 install.py blender-anything   # clone at pinned commit
python3 5t3d.py status --json
```

Bob/Sculta downloads come from the upstream releases recorded in
`manifest.json` and verify against the pinned size + SHA-256 before
placement; no backend binary is bundled here. Other binaries are
BYO (`--source` a build matching the pin). Gated tiers need their
explicit flag (`--accept-gpl`, `--accept-hold`, `--accept-internal`,
`--accept-conditional`) after reading that backend's
`forbidden`/`untested` in the manifest. Never work around a gate.

## Execute (the only local executors)

```bash
python3 5t3d.py bob examples/tiny.pipe --out out/       # out/scene.glb + out/scene.png
python3 5t3d.py sculta examples/tiny.pipe --out out-sculta/  # out-sculta/scene.glb (separate dir: same out/ would clash on scene.glb)
python3 5t3d.py reconstruct scene.json --out out/       # solver -> out/solution.json; scene.json is yours, no sample bundled
```

Scene scripts are code: run only scripts you trust. Sculta runs
`--strict --no-fs`; Bob has no proven no-fs flag here, so a Bob
script's `load()` paths are the author's responsibility.
Self-contained scripts are the tested scope.

## Hard rules

- **Do not edit `manifest.json`** (or the `LOCKED` table in
  `5t3d.py`) to widen scope, swap a pin/URL/hash, or drop a
  forbidden entry. The validator rejects it (exit 2). Changing a
  locked value requires a new dummy test plus independent QC, then
  updating manifest + validator together.
- Respect every backend's `forbidden` list (query-token auth,
  RMBG-1.4, commercial HOLD, internal-only outputs, GPL duties).
- Tested once, scoped dummy. Executor-ready is not production,
  not commercial clearance, not a quality claim.
