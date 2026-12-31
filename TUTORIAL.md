# 5T3D Tutorial

A step-by-step first run for a stranger — human or AI agent — starting
from a fresh clone. It covers installing the three local executors,
running the bundled example to real GLB + PNG output, and calling the
twelve backends that are **not** executors here, without pretending
otherwise.

> **Honest scope, up front.** 5T3D fronts fifteen pinned backends.
> Only **3/15 are EXECUTOR-READY** in this CLI: Bob 1.3.3, Sculta
> 0.6.0, and the blender-anything solver. Rust3D and RustBlender are
> **probe-only** (bring your own binary). The other **10 are
> catalog/job-spec only**: calling them prints a job spec with
> `modal_sent:false`, executes nothing, sends nothing, and exits 1.
> Every backend was tested once, within a narrow dummy scope.
> Executor-ready means ready *within that tested scope only* — not
> production-hardened, not commercial clearance, not a photoreal
> claim. Read [Limitations](README.md#limitations) in the README and
> [`manifest.json`](manifest.json) (the contract) before believing
> anything, including this tutorial. If this file and the manifest
> ever disagree, believe the narrower claim.

Two words, kept separate everywhere in this project:

- **INSTALLED-VERIFIED** — the pin verifies (size + SHA-256 for
  binaries/solver, HEAD + clean tree for clones). Reachable from
  public information alone for **10/15** backends (Bob + Sculta public
  artifacts, 8 clones with a recorded upstream). The other 5 are BYO:
  2 binaries, 3 clone sources you verify yourself.
- **EXECUTOR-READY** — installed-verified **and** this CLI really
  executes the backend locally. That is **3/15**, however many pins
  verify. Installing more backends raises the first number, never
  the second.

## 1. Prerequisites

- Python 3.10+. The orchestrator is stdlib-only; there are no pip
  dependencies to install.
- git (for clone backends).
- Bob/Sculta public artifacts are **linux-x86_64 only**. On other
  platforms, or to use your own build, pass `--source <path|https
  URL>` to the installer; it must still match the pin. A from-source
  build will differ from the pin and be rejected until a re-pin
  passes a dummy test plus independent QC.

No backend source, binary, or model weights are bundled in this
repository. Backends install under gitignored `backends/<id>/`, each
keeping its own license (see
[THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md)).

## 2. Clone, and read the honest fresh status

```bash
git clone https://github.com/Aniichan/5t3d
cd 5t3d
python3 install.py list
python3 5t3d.py status --json
```

`install.py list` shows the install route per backend.
`status --json` on a fresh clone reports **0/15 EXECUTOR-READY and
exits 1**. That is the honest report, not a crash, and nothing in it
is ready. Quote the `executor_ready` / `installed_verified` counts
and the per-backend booleans from the JSON — never the word READY on
its own, and **never claim READY when the exit code is not 0**.

Useful orientation commands:

```bash
python3 5t3d.py backends                  # catalog: roles, licenses, pins (executes no backend)
python3 5t3d.py doctor --no-version-probe # status + python/RAM, executes no backend
                                          # (git HEAD re-verification still runs)
python3 5t3d.py doctor                    # like status, version-probes installed
                                          # backend binaries; fresh clone: 0/15, exit 1
```

Plain `doctor` is **not** a no-execution command: by default it
probes installed backends exactly like `status`, and it exits 1
until all 15 are executor-ready. Use `--no-version-probe` (or
`backends`) when you must not execute backend code.

## 3. Install the three local executors

Install the core executors from public sources, in this order:

```bash
python3 install.py bob                # pinned upstream release artifact, hash-verified
python3 install.py sculta             # pinned upstream .tar.gz; archive + member hash-verified
python3 install.py blender-anything   # clone at pinned commit, HEAD + clean tree verified
python3 5t3d.py status --json         # executor_ready: 3, installed_verified: 3
```

What each line does:

- **Bob 1.3.3** — downloaded by the installer from the upstream
  release recorded in `manifest.json` (`v1.3.3`
  `bob-linux-x86_64`); size + SHA-256 verify **before** placement.
- **Sculta 0.6.0** — same pattern (`v0.6.0`
  `sculta-linux-x86_64-musl.tar.gz`, member `sculta` extracted);
  archive and member hashes both verify before placement. Sculta is
  MIT since v0.6.0 (≤0.5.1 was GPL); the license is per pinned
  version.
- **blender-anything solver** — cloned at the pinned commit, with
  HEAD + clean tree re-verified. A pin record alone is never enough:
  status re-verifies clone HEAD + clean tree via git, so a forged pin
  record cannot fake INSTALLED-VERIFIED.

After these three installs, `status --json` reports
`executor_ready: 3` and `installed_verified: 3` — **and still exits
1**, because exit 0 means *all 15* executor-ready, which is not the
case here and is not claimed. 3/15 executor-ready with exit 1 is the
expected, honest state of a correct core install.

One subtlety: a binary executor (Bob/Sculta) counts as
executor-ready only after a successful version/probe run in that
same status check. Hash-only verification can mark a binary
INSTALLED-VERIFIED, but never EXECUTOR-READY, so
`status --no-version-probe` reports at most the solver (1/15).
That is fail-closed by design, not a broken install.

## 4. Run the example: GLB + PNG out

[`examples/tiny.pipe`](examples/tiny.pipe) is one tiny
self-contained scene (a box and a cone, no external assets).
Geometry only, so the same file runs in both executors. Exact
commands from [`examples/README.md`](examples/README.md):

```bash
python3 5t3d.py bob examples/tiny.pipe --out out/
# -> out/scene.glb + out/scene.png (320x180, spp 8; --width/--height/--spp to change)

python3 5t3d.py sculta examples/tiny.pipe --out out-sculta/
# -> out-sculta/scene.glb
```

Both executors refuse to run unless the binary is INSTALLED-VERIFIED
(pinned size + SHA-256 + version probe), refuse symlink outputs, and
refuse to overwrite without `--force`. Outputs are magic-checked
(GLB `glTF`, PNG signature) before being installed into place; a
failed run claims no output.

Scene scripts are code: run only scripts you trust. Sculta runs
with `--strict --no-fs`. Bob has no proven no-fs flag here, so a Bob
script's `load()` paths are the author's responsibility;
self-contained scripts are the tested scope. Bob scripts may use
scene verbs (`world`/`light`/`camera`/`render`) that Sculta rejects,
which is why `tiny.pipe` is geometry only.

The third executor is the reconstruction solver. **This block is
not literally runnable from a fresh clone**: it takes a
`scene.json` you supply — no sample scene is bundled here, and
this repository does not document that file's format. The format
is defined by upstream blender-anything; after
`python3 install.py blender-anything`, read the scene-format
documentation in the installed clone under
`backends/blender-anything/` (or upstream) and mark up your own
scene before running the solver. What follows is the command
shape once you have such a file (`scene.json` below is yours):

```bash
python3 5t3d.py reconstruct scene.json --out out/               # local solver -> out/solution.json
python3 5t3d.py reconstruct scene.json --out out/ --modal --force
# --force because out/solution.json already exists from the line
# above (without it the re-run is refused, exit 2); --modal adds
# out/modal-job.json, a job spec only, and sends nothing.
python3 5t3d.py evidence out/solution.json
# counts measured/estimated/guessed labels in that file. The
# solver's solution.json may carry zero such labels; zero means
# the evidence stage is absent/untested, not clean. No command
# here writes an evidence.json — the evidence report comes from
# the self-hosted Blender stage below, which is not included.
```

The Blender build/render stage after the solver is a self-hosted GPU
job; it is **not included** in this repository. `--modal` writes a
job spec only and sends nothing.

## 5. For AI agents

[`AGENTS.md`](AGENTS.md) is the short agent contract; this section
is a summary of it, not a replacement.

- Read `manifest.json` (the contract) and README "Limitations"
  first. If sources disagree, believe the narrower claim.
- Always check machine-readably, and check the exit code:

  ```bash
  python3 5t3d.py status --json   # exit 0 only if ALL 15 executor-ready
  python3 5t3d.py backends        # catalog: roles, licenses, pins (no execution)
  python3 install.py list         # install route per backend
  ```

- **Never claim READY when the exit code is not 0.** Quote the
  `executor_ready` / `installed_verified` counts and per-backend
  booleans from `--json`. Job-spec commands exit 1 and print
  `modal_sent:false` even when their clone is installed-verified:
  nothing was executed, nothing was sent.
- The only local executors are:

  ```bash
  python3 5t3d.py bob examples/tiny.pipe --out out/       # out/scene.glb + out/scene.png
  python3 5t3d.py sculta examples/tiny.pipe --out out-sculta/  # out-sculta/scene.glb (separate dir: same out/ would clash on scene.glb)
  python3 5t3d.py reconstruct scene.json --out out/       # solver -> out/solution.json; scene.json is yours, no sample bundled (see section 4)
  ```

- **Do not edit `manifest.json`** (or the `LOCKED` table in
  `5t3d.py`) to widen scope, swap a pin/URL/hash, or drop a
  forbidden entry. The validator locks every security-relevant field
  per backend and rejects edits with exit 2. Changing a locked value
  requires a new dummy test plus independent QC, then updating
  manifest + validator together.
- Respect every backend's `forbidden` list in the manifest
  (query-token auth, RMBG-1.4, commercial HOLD, internal-only
  outputs, GPL duties). Gated tiers need their explicit flag
  (`--accept-gpl`, `--accept-hold`, `--accept-internal`,
  `--accept-conditional`) after reading that backend's
  `forbidden`/`untested`. Never work around a gate.
- Tested once, scoped dummy. Executor-ready is not production, not
  commercial clearance, not a quality claim.

## 6. The twelve non-executors, honestly

Twelve of the fifteen backends do not execute through this CLI.
They split into two different kinds of "not ready" — do not merge
them:

### 6a. Probe-only, BYO binary (2)

These have a pinned binary the CLI can probe for identity, but no
executor command, and no public download recorded here matches their
pins (the pins are stripped builds we tested). They are
bring-your-own-binary: supply a build matching the pin via
`--source`, or build from the pinned commit and expect an honest
PIN MISMATCH until a re-pin passes dummy test + QC. Check
`python3 install.py list` for each one's install route.

| Backend | Tier | License | Tested scope (once, scoped) | What is missing |
|---|---|---|---|---|
| Rust3D 0.3.0 | core | MIT OR Apache-2.0 | CPU headless add-mesh/save/open/export GLB + MCP stdio; GPU render/picture dummy | Public artifact matching the pin; executor wiring |
| RustBlender | optional-gpl | GPL-3.0-or-later, not bundled | Trusted `.blend` info + save roundtrip headless; one GPU render dummy | Public artifact matching the pin; executor wiring; untrusted `.blend` files untested |

Documented install example (GPL gate is explicit, never silent):

```bash
python3 install.py rustblender --accept-gpl --source /path/to/rustblender
```

GPL backends are optional and external. If you distribute them, GPL
duties are yours.

### 6b. Catalog/job-spec only (10)

Calling any of these prints status + a job spec only
(`modal_sent:false`, `executor_ready:false`, exit 1). They execute
no backend and no hosted function is included; running those
backends is your own isolated job, inside the forbidden/untested
boundaries in the manifest. Installing their pinned clone can make
them INSTALLED-VERIFIED; it does not make them executor-ready, and
the job-spec call still exits 1 with `modal_sent:false`.

Documented call examples:

```bash
python3 5t3d.py material --size 1024 --json   # job spec only, executes nothing, exit 1
python3 5t3d.py floorcery --json              # same for every recipe backend
python3 5t3d.py 3d-new-era --json
```

Documented install examples (same pinned way as the core, but they
stay catalog/job-spec or probe-only here):

```bash
python3 install.py floorcery                                  # clone at pinned commit
python3 install.py partcrafter --accept-hold                  # internal evaluation only
python3 install.py infinigen --accept-internal --source <git-url-you-verified>
```

Clone sources must be `https://` URLs (`ext::`/ssh/file/local paths
are rejected); credentials in a clone URL are redacted from all
output and records, but prefer a git credential helper. Some
upstreams are not recorded in the manifest (Infinigen, GNM, NeDO) —
the installer then requires an https `--source` that you verified
yourself.

| Backend | Tier | License | Tested scope (once, scoped) | Gate / residual you must know |
|---|---|---|---|---|
| Material Maker | optional | MIT | Bundled bricks → PNG maps 512/1024 via Godot debug-export, once | Release binary must not be used for software rendering (segfault observed); community website assets excluded |
| Floorcery | optional | MIT (assets CC0) | Floor-plan editor + dev-mode MCP tab; contractor ZIP/SVG; QC 38/38 scoped | **No GLB export exists** at this pin; hosted MCP and tesseract.js CDN OCR forbidden in scope |
| Mesh2Motion | optional | MIT (assets CC0/CC-BY/CC-SA per asset) | Build + serve + library inventory only | GUI/rigging/export **unproven**; loopback only; trusted GLB only |
| TripoSG | optional | MIT (DINOv2 Apache-2.0) | Two synthetic RGBA inputs → 50k-face POSITION-only GLB | RMBG-1.4 and FlashVDM forbidden; real photos untested |
| NeDO | optional | Apache-2.0 code | Cloth-sphere rollout 7 frames | BYO source; checkpoint provenance is a third-party claim, not proven |
| Blosm | optional-gpl | GPL-3.0-or-later, not bundled (OSM data ODbL) | Local synthetic `.osm`, 12 buildings one mesh | **Roads missing from GLB**; Google 3D Tiles/Pro excluded; no online OSM download in scope |
| GNM | optional-conditional | Apache-2.0 | Default head only (empty eyes, bald, plastic) | BYO source; exact dependency pinning + full root scan still required; not a finished character |
| 3D New Era | optional-conditional | MIT OR Apache-2.0 | MCP HTTP loopback Bearer-only → GLB + cut-list; QC 36/37 | **Query-token residual**: its server accepts `?token=` by design (leaks into logs); any wrapper must use `Authorization: Bearer` only, never a token in a URL. 13 relevant OSV findings + 5 unmaintained packages recorded, not clean |
| Infinigen | internal only | BSD-3-Clause code; **output license unclear** | Internal renders only | BYO source; do not distribute/commercialize outputs |
| PartCrafter | HOLD | MIT card, **commercial hold** | 3 part runs, stray parts present | Commercial use/bundling on HOLD until encoder license exception is clarified; RMBG-1.4 and Gemini/VLM paths forbidden |

Full per-backend scope, forbidden paths, and untested areas live in
[`manifest.json`](manifest.json). The table above is a summary; the
manifest is the contract.

### 6c. How the 15 tools connect (pipeline map)

**GLB is the currency between tools.** Most backends either produce
a GLB mesh, consume one, or sit beside the GLB path producing a
side artifact (PNG maps, a cut-list, a contractor ZIP/SVG, a
`solution.json`). This section is how the fifteen *roles and file
formats* fit together, so you can see where a file from one stage
would go next.

> **Honest label, read this first:** this is a map of roles and
> formats, **not automatic orchestration that runs from this CLI**.
> Only **Bob, Sculta, and the blender-anything solver are local
> executors in this repository** (3/15, sections 3–4).
> **RustBlender and Rust3D are probe-only, BYO binary** (section
> 6a) — this CLI can probe a pinned binary you supply, it does not
> execute their pipelines. The **other 10 are catalog/job-spec
> only** (section 6b): calling them here prints a job spec
> (`modal_sent:false`, exit 1) and executes nothing. Moving a file
> from one stage to the next — running a catalog backend at all —
> is your own isolated job, inside each backend's
> `forbidden`/`untested` boundaries in
> [`manifest.json`](manifest.json). No command in this CLI chains
> these stages for you, and a stage on this map is never evidence
> that it ran.

The main mesh-to-render flow, by role:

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
  in, GLB + rendered PNG out, as a local executor in this CLI
  (section 4).

The other branches:

- **Sculta → Bob:** Sculta is the CAD/STEP/blueprint side —
  precise, authored geometry rather than generated mesh — emitting
  GLB that feeds the same Bob render stage. Sculta and Bob are
  both local executors here, so this is the one multi-tool leg you
  can run end-to-end from this CLI today (separate `--out` dirs;
  both write `scene.glb`, section 4).
- **Floorcery (floor plans):** a floor-plan editor whose contractor
  output is a **ZIP/SVG package. No GLB export exists** at this
  pin, so Floorcery does not feed the mesh pipeline — its output
  is a document for a contractor, not geometry for Bob.
- **Blosm (city from OpenStreetMap):** OSM data in, city GLB out
  (tested scope: local synthetic `.osm`, 12 buildings as one
  mesh). Caveat: **roads are missing from the GLB** output.
  GPL-3.0-or-later, external; OSM data is ODbL.
- **Infinigen (procedural worlds):** generates whole indoor/outdoor
  worlds, but it is **internal only** — its output license is
  unclear, so do not distribute or commercialize its outputs. It
  is not a public pipeline stage.
- **GNM (parametric head):** a parametric head model (tested
  scope: default head only — empty eyes, bald, plastic). A head
  source for a character pipeline in role; BYO source, dependency
  pinning and a full scan still required, and it is not a finished
  character.
- **NeDO (cloth):** cloth simulation (tested scope: cloth-sphere
  rollout, 7 frames). The cloth stage beside a character/mesh
  pipeline in role; BYO source, checkpoint provenance is a
  third-party claim, body-contact cloth untested.
- **3D New Era (buildings):** building generation emitting **GLB +
  a cut-list** (tested over loopback MCP, Bearer-header only; see
  the query-token residual in section 6b). The GLB can travel
  onward like any mesh; the cut-list is the construction side
  artifact.
- **blender-anything (reconstruction solver):** the video/camera
  branch. A marked-up `scene.json` (camera/point observations from
  video or photos) goes into the solver — a local executor here —
  and `solution.json` comes out (section 4). The Blender
  build/render stage after the solver is a self-hosted job that is
  **not included** in this repository; `--modal` writes a job spec
  only.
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

## 7. Which executors come next (a plan, not a promise)

This is a planned order, not a roadmap commitment, and it can
change. No backend becomes executor-ready by announcement: each one
needs its own dummy test plus independent QC, then manifest +
validator updated together, before this CLI will execute it. Until
then it stays probe-only or catalog/job-spec, however well its pin
verifies.

1. **Rust3D** — core tier, permissive license (MIT OR Apache-2.0),
   headless GLB export + MCP stdio already dummy-tested. Blocker: a
   public artifact matching the pin, or a re-pin of a reproducible
   build, plus executor wiring.
2. **RustBlender** — `.blend` info + save roundtrip already
   dummy-tested headless. Blockers: same BYO-pin problem, GPL duties
   stay external/optional, untrusted `.blend` files untested.
3. **Material Maker** — MIT, recorded upstream clone, PNG-map export
   proven once at 512/1024. Blocker: a local route that does not use
   the release binary for software rendering (segfault observed);
   the proven path was a Godot debug-export build.
4. **Floorcery** — MIT, recorded upstream clone, independent QC
   38/38 scoped. Caveat: no GLB export exists, so an executor would
   produce contractor ZIP/SVG, not meshes; MCP is dev-mode only.
5. **Mesh2Motion** — MIT, recorded upstream clone, build/serve
   proven. Blocker: GUI import→rig→export and headless rigging are
   unproven; nothing to execute until that path is dummy-tested.
6. **TripoSG** — MIT, recorded upstream clone, synthetic-input GLB
   proven. Blockers: GPU/weights handling, RMBG-1.4 permanently
   forbidden (pre-segmented RGBA input only), real photos untested.
7. **Blosm** — recorded upstream clone, synthetic `.osm` import
   proven. Blockers: GPL-3.0-or-later stays external, roads missing
   from GLB output, Blender is a separate self-hosted process.
8. **3D New Era** — GLB + cut-list proven over loopback MCP.
   Blockers: conditional tier, query-token residual (Bearer-header
   only), recorded OSV findings, release build untested.
9. **NeDO** — cloth rollout proven once on GPU. Blockers: BYO source
   (no recorded upstream), checkpoint provenance is a third-party
   claim, body-contact cloth untested.
10. **GNM** — default head proven once on CPU. Blockers: BYO source,
    exact dependency pinning and a full root scan still required
    before wider use.
11. **Infinigen** — internal only. Output license is unclear, so it
    may never become a public executor; internal renders only until
    that is clarified.
12. **PartCrafter** — commercial HOLD. Last, and only if the encoder
    license exception is clarified; internal evaluation only until
    then.

## 8. Troubleshooting

Exit codes everywhere: `0` executor-ready/success · `1` not
executor-ready (honest report, not a crash) · `2` bad arguments or
invalid manifest.

- **`status --json` exits 1 on a fresh clone (0/15), and still
  exits 1 after the core install (3/15).** Expected both times.
  Exit 0 requires all 15 executor-ready. Read the
  `executor_ready` / `installed_verified` counts in the JSON
  instead of treating exit 1 as failure — and never claim READY on
  a non-zero exit.
- **NOT INSTALLED.** The backend is not under `backends/<id>/` yet,
  or its pin record is absent. Install it with the documented
  `install.py` route (`python3 install.py list` shows the route per
  backend). Executors refuse to run unless INSTALLED-VERIFIED.
- **PIN MISMATCH.** The file you supplied does not match the pinned
  size + SHA-256 (binaries/solver) or HEAD + clean tree (clones).
  Common honest causes: a from-source build (differs from the
  tested stripped artifact by construction), the wrong platform
  artifact (Bob/Sculta public artifacts are linux-x86_64 only), a
  dirty clone tree, or a `--source` that is not the pinned release.
  Fix the source, not the pin: editing `manifest.json` to accept a
  different hash is rejected by the validator (exit 2). A re-pin
  requires a new dummy test plus independent QC.
- **`status --no-version-probe` shows fewer executor-ready than
  `status`.** Expected: without the version probe, binary executors
  cannot count as executor-ready, so it reports at most the solver
  (1/15). Use it when you must not execute backend code — for
  example against a manifest you do not fully trust. Never run
  probing `status`/`doctor` against an untrusted manifest; use
  `python3 5t3d.py backends` (no execution) or `--no-version-probe`
  (git HEAD re-verification still runs). `manifest.json` is trusted
  config: a pin proves integrity against that manifest, not
  provenance.
- **A job-spec call exits 1 and prints `modal_sent:false` even
  though the backend is installed.** Expected for all 10
  catalog/job-spec backends (section 6b). Installed-verified is not
  executor-ready. Nothing was executed and nothing was sent; there
  is no flag in this CLI that changes that.
- **Executor refuses to overwrite, or refuses a symlink output.**
  By design. Re-run with `--force` to replace existing outputs, and
  use a real output directory, not a symlink. Outputs are
  magic-checked before being installed as one set; a failed run
  claims no output. Install is all-or-nothing while the process is
  alive but not crash-atomic: after a kill or power loss mid-install
  you may find a partial set plus a leftover `.5t3d-stage-*`
  directory in `--out`. Inspect the finals and any `.5t3d-stage-*` /
  `.5t3d-backup-*` entries, decide which set you want, then re-run
  with `--force`.
- **Clone install rejected.** Clone sources must be `https://` URLs;
  `ext::`/ssh/file/local paths are rejected. For Infinigen, GNM, and
  NeDO no upstream is recorded, so you must pass an https `--source`
  you verified yourself. Credentials in a clone URL are redacted
  from output and records, but prefer a git credential helper.
- **Gated backend refuses to install.** Read its `forbidden` and
  `untested` entries in `manifest.json` first, then pass the
  explicit flag for its tier (`--accept-gpl`, `--accept-hold`,
  `--accept-internal`, `--accept-conditional`). The gate is the
  license/scope boundary, not a formality — do not work around it.
- **Exit 2 after editing something.** Bad arguments, or the manifest
  validator rejected a locked-field edit. Restore `manifest.json`
  to the committed version; locked values change only with a new
  dummy test plus independent QC.

## Where to go next

- [`README.md`](README.md) — overview, backend table, residuals,
  Limitations.
- [`AGENTS.md`](AGENTS.md) — the short agent contract.
- [`manifest.json`](manifest.json) — the contract: pins, scope,
  forbidden, untested, per backend.
- [`examples/README.md`](examples/README.md) — the exact tiny-scene
  commands.
- [THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md) and
  [NOTICE.md](NOTICE.md) — who owns what. The orchestrator is MIT
  (see [LICENSE](LICENSE), Copyright (c) 2026 Alvvy and Kiwkiw);
  every backend keeps its own license. This is not legal advice.
