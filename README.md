# 5T3D

**One CLI in front of fifteen pinned 3D backends — three local executors, the rest an honest catalog — for AI agents, and for humans who like a CLI.**

Authors: **Alvvy + Kiwkiw**. The orchestrator code in this repository is MIT.
Every backend keeps its own license; nothing here relicenses other people's
work, and **no backend source, binary, or model weights are bundled**.

5T3D is a single Python (stdlib-only) command-line orchestrator. Each backend
runs as a separate external process and exchanges files (GLB, PNG, STEP,
`.blend`, `scene.json`, `solution.json`, evidence reports). Binary/solver
hashes are verified before execution; clone backends are INSTALLED-VERIFIED
only after HEAD + clean-tree re-verification (a pin record alone is never
enough). It is **not** a source merge.

Two words, kept separate everywhere (status, JSON, exit codes):

- **INSTALLED-VERIFIED** — the pin verifies (size + SHA-256, or HEAD +
  clean tree). Reachable from public information alone for **10/15**
  backends (Bob + Sculta public artifacts, 8 clones with a recorded
  upstream). The other 5 are BYO: 2 binaries, 3 clone sources you verify.
- **EXECUTOR-READY** — installed-verified **and** this CLI really executes
  the backend locally. That is **3/15**: Bob (GLB + PNG), Sculta (GLB),
  and the blender-anything solver. Rust3D/RustBlender are probe-only here;
  the other 10 are catalog/job-spec only (`modal_sent:false`, exit 1,
  nothing executed), however well their pins verify.

> **Status, honestly:** every backend was **tested once, within a narrow dummy
> scope** (small/synthetic scenes, mostly on Modal GPU/CPU sandboxes).
> Executor-ready means ready *within that tested scope only* — not
> production-hardened, not commercial clearance, not a photoreal claim.
> Several backends are optional, conditional, internal-only, or on hold
> (see the table). Read [Limitations](#limitations) before believing anything.

## Who is it for?

- **AI agents** get a machine-readable contract: [`AGENTS.md`](AGENTS.md), a
  JSON manifest of pinned backends whose security fields are locked by the
  validator, deterministic exit codes (never claim READY on a non-zero
  exit), `--json` status with separate `executor_ready` /
  `installed_verified` counts and per-backend booleans, job specs that
  execute no backend (`modal_sent:false`), and evidence labels
  (`measured` / `estimated` / `guessed`) so an agent can tell what was
  measured from what was inferred.
- **Humans** get the same CLI directly: check backend health, install pinned
  backends, run the local Bob/Sculta executors and the reconstruction
  solver, read evidence reports.

## Backends

| Backend | Tier | Execution here | License | Tested scope (once, scoped) |
|---|---|---|---|---|
| Bob 1.3.3 | core | **local executor** (GLB + PNG) | MIT | GLB parts load → GLB + PNG render |
| Sculta 0.6.0 | core | **local executor** (GLB) | MIT since v0.6.0 (≤0.5.1 GPL) | GLB scene feeding the Bob pipeline |
| blender-anything | core | **local executor** (solver) | MIT | Local solver: synthetic courtyard, 24 cameras, 61 points, median 1.31 px |
| Rust3D 0.3.0 | core | probe-only, BYO binary | MIT OR Apache-2.0 | CPU headless add-mesh/save/open/export GLB + MCP stdio; GPU render/picture dummy |
| RustBlender | **optional-gpl** | probe-only, BYO binary | **GPL-3.0-or-later, not bundled** | Trusted `.blend` info + save roundtrip headless; one GPU render dummy |
| Material Maker | optional | catalog/job-spec | MIT | Bundled bricks → PNG maps 512/1024 via Godot debug-export, once |
| Floorcery | optional | catalog/job-spec | MIT (assets CC0) | Floor-plan editor + dev-mode MCP tab; contractor ZIP/SVG; QC 38/38 scoped. **No GLB export exists** |
| Mesh2Motion | optional | catalog/job-spec | MIT (assets CC0/CC-BY/CC-SA per asset) | Build + serve + library inventory only; GUI/rigging/export **unproven** |
| TripoSG | optional | catalog/job-spec | MIT (DINOv2 Apache-2.0) | Two synthetic RGBA inputs → 50k-face POSITION-only GLB; real photos untested |
| NeDO | optional | catalog/job-spec, BYO source | Apache-2.0 code | Cloth-sphere rollout 7 frames; checkpoint provenance is a third-party claim |
| Blosm | **optional-gpl** | catalog/job-spec | **GPL-3.0-or-later, not bundled** (OSM data ODbL) | Local synthetic `.osm`, 12 buildings one mesh; **roads missing from GLB** |
| GNM | **optional-conditional** | catalog/job-spec, BYO source | Apache-2.0 | Default head only (empty eyes, bald, plastic); dep pinning + full scan still required |
| 3D New Era | **optional-conditional** | catalog/job-spec | MIT OR Apache-2.0 | MCP HTTP loopback Bearer-only → GLB + cut-list; QC 36/37, **query-token residual** (below) |
| Infinigen | **internal only** | catalog/job-spec, BYO source | BSD-3-Clause code; **output license unclear** | Internal renders only; do not distribute/commercialize outputs |
| PartCrafter | **HOLD** | catalog/job-spec | MIT card, **commercial hold** | 3 part runs, stray parts present; encoder exception unclear |

Full per-backend scope, forbidden paths, and untested areas live in
[`manifest.json`](manifest.json) and [`THIRD-PARTY-LICENSES.md`](THIRD-PARTY-LICENSES.md).
The CLI validator locks **every** security-relevant field per backend —
kind, tier, license and license note, scope, forbidden, untested,
proven_runs, readiness gate, upstream, pinned commit/version, pinned
SHA-256 and size, public artifact URL/archive pin, binary candidates,
solver script, env vars, version/probe args — to the exact values compiled
into `5t3d.py`. Editing the manifest to widen scope, swap a
hash/binary/solver/upstream/artifact, drop a forbidden entry, or invent a
proven run is rejected with exit 2. Changing a locked value requires a new
dummy test plus independent QC.

`proven_runs` is the recipe job-spec list; it is empty for the core
binary/solver backends (Bob, Sculta, RustBlender, Rust3D,
blender-anything) because their tested scope is recorded in the table and
manifest `scope`, not as recipe runs. Empty there does not mean untested,
and non-empty elsewhere does not mean production-proven.

## How the 15 tools connect

**GLB is the currency between tools.** Most backends either produce a
GLB mesh, consume one, or sit beside the GLB path producing a side
artifact (PNG maps, a cut-list, a contractor ZIP/SVG, a
`solution.json`). The map below is how the fifteen *roles and file
formats* fit together.

> **Honest label, read this first:** this is a map of roles and
> formats, **not automatic orchestration that runs from this CLI**.
> Only **Bob, Sculta, and the blender-anything solver are local
> executors in this repository** (3/15). **RustBlender and Rust3D are
> probe-only, BYO binary** — this CLI can probe a pinned binary you
> supply, it does not execute their pipelines. The **other 10 are
> catalog/job-spec only**: calling them here prints a job spec
> (`modal_sent:false`, exit 1) and executes nothing. Moving a file
> from one stage to the next — running a catalog backend at all — is
> your own isolated job, inside each backend's `forbidden`/`untested`
> boundaries in [`manifest.json`](manifest.json). No command in this
> CLI chains these stages for you.

### The main mesh-to-render flow

```text
  TripoSG ──────┐
  (image→mesh)  │
                ├── GLB mesh ──> Mesh2Motion ──> Material Maker ──> Bob ──> PNG
  PartCrafter ──┘                (rig/animate)   (PBR PNG maps)     (render)
  (part mesh, HOLD)                                                    ▲
                                                                       │
  Sculta (CAD / STEP / blueprint ──> GLB) ─────────────────────────────┘
```

- **TripoSG** turns a pre-segmented RGBA image into a mesh GLB
  (tested scope: synthetic inputs, POSITION-only GLB; real photos
  untested). **PartCrafter** builds a mesh from parts instead
  (tested scope: 3 part runs, stray parts present) — and it is on
  **commercial HOLD**: internal evaluation only until its encoder
  license exception is clarified. Either way, the output that
  travels onward is a GLB.
- **Mesh2Motion** is the rigging/animation stage for a character
  mesh: GLB in, rigged/animated character out, in the intended
  pipeline. Honest caveat: here only its build + serve + library
  inventory were proven; GUI import→rig→export is **unproven**, so
  treat this stage as a role on the map, not a proven handoff.
- **Material Maker** produces the PBR texture maps (PNG, tested at
  512/1024 via Godot debug-export, once) that dress a mesh. It does
  not consume or emit GLB; its PNG maps travel beside the mesh.
- **Bob** is the end of the line that actually runs here: scene/GLB
  in, GLB + rendered PNG out, as a local executor in this CLI.

### The other branches

- **Sculta → Bob:** Sculta is the CAD/STEP/blueprint side — precise,
  authored geometry rather than generated mesh — emitting GLB that
  feeds the same Bob render stage. Sculta and Bob are both local
  executors here, so this is the one multi-tool leg you can run
  end-to-end from this CLI today (separate `--out` dirs; both write
  `scene.glb`).
- **Floorcery (floor plans):** a floor-plan editor whose contractor
  output is a **ZIP/SVG package. No GLB export exists** at this pin,
  so Floorcery does not feed the mesh pipeline — its output is a
  document for a contractor, not geometry for Bob.
- **Blosm (city from OpenStreetMap):** OSM data in, city GLB out
  (tested scope: local synthetic `.osm`, 12 buildings as one mesh).
  Caveat: **roads are missing from the GLB** output. GPL-3.0-or-later,
  external; OSM data is ODbL.
- **Infinigen (procedural worlds):** generates whole indoor/outdoor
  worlds, but it is **internal only** — its output license is
  unclear, so do not distribute or commercialize its outputs. It is
  not a public pipeline stage.
- **GNM (parametric head):** a parametric head model (tested scope:
  default head only — empty eyes, bald, plastic). A head source for
  a character pipeline in role; BYO source, dependency pinning and
  a full scan still required, and it is not a finished character.
- **NeDO (cloth):** cloth simulation (tested scope: cloth-sphere
  rollout, 7 frames). The cloth stage beside a character/mesh
  pipeline in role; BYO source, checkpoint provenance is a
  third-party claim, body-contact cloth untested.
- **3D New Era (buildings):** building generation emitting **GLB +
  a cut-list** (tested over loopback MCP, Bearer-header only; see
  the query-token residual below). The GLB can travel onward like
  any mesh; the cut-list is the construction side artifact.
- **blender-anything (reconstruction solver):** the video/camera
  branch. A marked-up `scene.json` (camera/point observations from
  video or photos) goes into the solver — a local executor here —
  and `solution.json` comes out. The Blender build/render stage
  after the solver is a self-hosted job that is **not included** in
  this repository; `--modal` writes a job spec only.
- **RustBlender (`.blend` / render):** the Blender-file branch —
  trusted `.blend` info + save roundtrip headless, one GPU render
  dummy. Probe-only, BYO binary, GPL-3.0-or-later and not bundled;
  this CLI does not execute it.
- **Rust3D (engine / headless GLB):** the engine branch — CPU
  headless add-mesh/save/open/export GLB + MCP stdio dummy-tested.
  Probe-only, BYO binary; this CLI does not execute it. In role it
  is where a GLB could be opened, edited, and re-exported headless
  or loaded into an engine scene — once an executor lands.

So the fifteen divide by where they sit relative to the GLB: mesh
sources (TripoSG, PartCrafter, Sculta, Blosm, 3D New Era, GNM),
mesh stages (Mesh2Motion rig/animation, NeDO cloth, Material Maker
PBR maps beside the mesh), render/engine ends (Bob, RustBlender,
Rust3D), and off-GLB branches (Floorcery ZIP/SVG, Infinigen
internal worlds, blender-anything `solution.json`). Only the Bob,
Sculta, and solver legs execute from this CLI; everything else on
this map is a role and a file format you wire together yourself.

### Residuals you must know about

- **3D New Era query-token:** its local server accepts `?token=` auth by
  design (verified: returns 200). That leaks into logs. Any 5T3D wrapper
  must use the `Authorization: Bearer` header **only** and never put a token
  in a URL. Host checking covers `/mcp` only; 13 relevant OSV findings +
  5 unmaintained packages are recorded, not clean. Release build untested.
  This repository contains no 3D New Era wrapper.
- **PartCrafter** commercial use/bundling is on HOLD until an encoder
  license exception is clarified. RMBG-1.4 and Gemini/VLM paths are forbidden.
- **Infinigen** output license is unclear: internal use only.
- **GNM** needs exact dependency pinning and a full root scan before wider use.
- **GPL backends** (RustBlender, Blosm) are optional and external. If you
  distribute them, GPL duties are yours. Real Blender (GPL) is only ever a
  separate self-hosted process, never linked or bundled.

## Install

Requirements: Python 3.10+, git (for clone backends). No pip dependencies.
Bob/Sculta public artifacts are **linux-x86_64 only**.
New here? Follow the step-by-step [TUTORIAL.md](TUTORIAL.md) from fresh clone to GLB + PNG output.

```bash
git clone https://github.com/Aniichan/5t3d && cd 5t3d
python3 install.py list
python3 5t3d.py status            # honest: 0/15 EXECUTOR-READY, exit 1
```

Install the three local executors from public sources:

```bash
python3 install.py bob                # pinned upstream release artifact, hash-verified
python3 install.py sculta             # pinned upstream .tar.gz; archive + member hash-verified
python3 install.py blender-anything   # clone at pinned commit, HEAD + clean tree verified
python3 5t3d.py status --json         # executor_ready: 3, installed_verified: 3
```

Bob and Sculta are downloaded by the installer from the upstream releases
recorded in `manifest.json` (Bob `v1.3.3` `bob-linux-x86_64`; Sculta
`v0.6.0` `sculta-linux-x86_64-musl.tar.gz`, member `sculta` extracted).
Archive and binary size + SHA-256 pins verify **before** placement under
gitignored `backends/<id>/`. No backend binary is bundled or republished
by this repository. On other platforms, or to use your own build, pass
`--source <path|https URL>`; it must still match the pin. Building from
the pinned upstream commit is legitimate under each license, but a
from-source build will differ from the pin and be rejected until a re-pin
passes dummy test + QC.

Everything else installs the same pinned way, but stays catalog/job-spec
or probe-only here:

```bash
python3 install.py floorcery                                  # clone at pinned commit
python3 install.py rustblender --accept-gpl --source /path/to/rustblender
python3 install.py partcrafter --accept-hold                  # internal evaluation only
python3 install.py infinigen --accept-internal --source <git-url-you-verified>
```

Notes: clone sources must be `https://` URLs (`ext::`/ssh/file/local paths
are rejected); credentials in a clone URL are redacted from all output and
records, but prefer a git credential helper. Some upstreams are not
recorded in the manifest (Infinigen, GNM, NeDO) — the installer then
requires an https `--source` that you verified yourself. Rust3D/RustBlender
binary pins match the exact artifacts we tested (stripped builds); no
public download recorded here matches them, so they are BYO.

## Use

```bash
python3 5t3d.py status [--json] [--no-version-probe]
python3 5t3d.py doctor          # probes installed backends like status; exit 1 until 15/15 (add --no-version-probe to execute no backend)
python3 5t3d.py backends
python3 5t3d.py bob examples/tiny.pipe --out out/        # GLB + PNG, local
python3 5t3d.py sculta examples/tiny.pipe --out out-sculta/  # GLB, local (separate dir: same out/ would clash on scene.glb)
python3 5t3d.py reconstruct scene.json --out out/        # local solver -> out/solution.json; scene.json is yours, no sample bundled, format is upstream blender-anything's
python3 5t3d.py reconstruct scene.json --out out/ --modal --force  # + job spec, sends nothing; --force because solution.json already exists
python3 5t3d.py evidence out/solution.json  # count measured/estimated/guessed labels in that file; zero = evidence stage absent/untested, not clean. No command here writes evidence.json
python3 5t3d.py material --size 1024 --json   # job spec only, executes nothing, exit 1
python3 5t3d.py floorcery --json              # same for every recipe backend
python3 5t3d.py 3d-new-era --json
```

See [`examples/`](examples/) for the exact tiny-scene commands.
Executors refuse to run unless the binary/solver is INSTALLED-VERIFIED,
refuse symlink scripts/outputs and overwrites without `--force`, run with
a minimal environment and capped output, and magic-check GLB/PNG outputs
in a private staging directory before installing them as one set under a
per-output-directory flock (no-replace link for new finals; `--force`
swaps via renameat2 `RENAME_EXCHANGE` with identity-checked
rollback/preservation, refused fail-closed where renameat2 is
unavailable). Within that lock an install failure rolls back
all-or-nothing while the process is alive; it is **not
crash-atomic** — a killed process or power loss mid-install can
leave a partial set (some finals new, some old) plus a leftover
`.5t3d-stage-*` directory in `--out`, with no journal or automatic
recovery. Manual recovery: inspect the finals and any
`.5t3d-stage-*` / `.5t3d-backup-*` entries beside them, decide which
set you want, then re-run with `--force`. Against a non-cooperating
concurrent writer rollback is best-effort; every final is re-checked
to still hold the staged file before previous outputs are dropped
and again before success is claimed, and the error says what was
restored, preserved beside the final, and/or kept in staging (all
that apply in a mixed rollback). The re-check proves the final
still holds the staged file, not that a writer with write access
did not mutate its contents in place (same inode).
Scene scripts are code: run only scripts
you trust (Sculta runs `--strict --no-fs`; Bob has no proven no-fs flag
here, so its `load()` paths are the author's responsibility).

Recipe/material/generator commands print status + a job spec only
(`modal_sent:false`, `executor_ready:false`, exit 1). They execute no
backend and no hosted function is included; running those backends is
your own isolated job, inside the forbidden/untested boundaries in the
manifest. Status re-verifies clone HEAD + clean tree via git, so a forged
pin record cannot fake INSTALLED-VERIFIED.

Exit codes: `0` executor-ready/success · `1` not executor-ready (honest
report, not a crash) · `2` bad arguments or invalid manifest.
**Never claim READY when the exit code is not 0.**

**Manifest trust boundary:** `manifest.json` is trusted config, locked
field-by-field by the validator. A pin proves integrity against that
manifest, not provenance. Never run probing `status`/`doctor` against an
untrusted manifest — use `backends` (no execution) or
`--no-version-probe` (no backend execution; git HEAD re-verification
still runs). Hash-only verification can mark a binary
INSTALLED-VERIFIED, but never EXECUTOR-READY: a binary executor
(Bob/Sculta) counts as executor-ready only after a successful
version/probe run in that same status check, so
`status --no-version-probe` reports at most the solver (1/15).

## Limitations

- Tested once, scoped dummy. No backend is production-proven here.
- Only Bob, Sculta, and the blender-anything solver execute through this
  CLI (3/15 executor-ready at most). The Blender build/render stage after
  the solver is a self-hosted GPU job; it is **not included** in this
  repository (`--modal` writes a job spec only).
- Bob/Sculta public artifacts are linux-x86_64 only. Rust3D/RustBlender
  are BYO binaries with no recorded public download matching their pins;
  Infinigen/GNM/NeDO need a `--source` you verified yourself.
- Raw phone-video frames/marking, real-photo image-to-3D, GUI paths,
  body-contact cloth, large-city imports, and several other paths are
  untested; the manifest lists them per backend under `untested`.
- Pin records under `backends/` are local records, not proof of origin;
  INSTALLED-VERIFIED additionally requires HEAD + clean-tree
  re-verification (clones) or size + SHA-256 (binaries/solver). A pin
  binds the file itself, not its shared libraries or interpreter, and
  hash-then-exec has a TOCTOU window on a hostile local filesystem.
  Process-group containment is best-effort, not a sandbox (a `setsid()`
  descendant can escape it).
- This README is a summary; `manifest.json` is the contract. If they ever
  disagree, believe the narrower claim and file an issue.

## License

MIT for the 5T3D orchestrator (`5t3d.py`, `install.py`, `manifest.json`,
docs, examples, tests) — see [LICENSE](LICENSE), Copyright (c) 2026 Alvvy
and Kiwkiw, and [NOTICE.md](NOTICE.md) for the scope note. Backends are
third-party works under their own licenses; see
[THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md). This is not legal advice.
