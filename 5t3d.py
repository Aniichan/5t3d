#!/usr/bin/env python3
"""5T3D - one CLI in front of fifteen separate, pinned 3D backends.

Authors: Alvvy + Kiwkiw. Orchestrator code: MIT (see LICENSE).
Backends keep their own licenses; none are bundled here.

Architecture: each backend is an external program installed by
install.py at a pinned commit or pinned SHA-256. Binary/solver
hashes are verified before execution; clone backends are
INSTALLED-VERIFIED only after HEAD + clean-tree re-verification
(a pin record alone is never enough). INSTALLED-VERIFIED means
the pin verifies; EXECUTOR-READY additionally means this CLI
really executes the backend locally (Bob, Sculta, and the
blender-anything solver). Rust3D and RustBlender are probe-only;
every other backend is catalog / job-spec only here, however well
its pin verifies. Contracts
between backends are files (GLB, PNG, STEP, .blend, scene.json,
solution.json, evidence reports). This is NOT a source merge.

Honest status: every backend was tested ONCE, within a narrow dummy
scope (see manifest.json "scope"/"untested"). Executor-ready
means ready within that scope only - not production, not
commercial clearance, not a quality claim. GPL backends are
optional/external, PartCrafter is on commercial HOLD, Infinigen
output license is unclear (internal only), GNM / 3D New Era are
conditional.

Commands:
  status / doctor / backends   readiness, pins, licenses
  bob scene.pipe --out DIR     local Bob executor: GLB + PNG
  sculta scene.pipe --out DIR  local Sculta executor: GLB
  material / infinigen / <recipe>  status + job spec only, no execution
  reconstruct scene.json --out DIR [--modal]
                               local solver; --modal writes a job
                               spec only (modal_sent:false, no send)
  evidence FILE                count measured/estimated/guessed labels

Exit codes: 0 executor-ready/success, 1 not executor-ready
(honest report, not a crash), 2 bad arguments or invalid manifest.
Job-spec commands therefore exit 1 even when their clone is
INSTALLED-VERIFIED: nothing was executed.

Manifest trust boundary: manifest.json is trusted config, and the
validator locks every security-relevant field to the values in
this file. A pin proves integrity against that manifest, not
provenance. Never run probing status/doctor against an untrusted
manifest; use `backends` (no execution) or `--no-version-probe`
(no backend execution; git HEAD re-verification still runs).

Python 3.10+ standard library only.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import platform
import re
import secrets
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # non-POSIX: install fails closed below
    fcntl = None

VERSION = "0.5.0-prototype"
EXPECTED_IDS = ("bob", "sculta", "rustblender", "rust3d",
                "blender-anything", "material-maker", "infinigen",
                "floorcery", "mesh2motion", "triposg", "blosm",
                "partcrafter", "gnm", "nedo", "3d-new-era")
RECIPE_IDS = ("floorcery", "mesh2motion", "triposg", "blosm",
              "partcrafter", "gnm", "nedo", "3d-new-era")
# Backends this CLI really executes locally. Everything else is
# probe-only (binary pin + version/help) or job-spec only, and can
# be INSTALLED-VERIFIED without ever being EXECUTOR-READY here.
EXECUTOR_IDS = ("bob", "sculta", "blender-anything")
# Locked identity per backend: EVERY security-relevant manifest field
# is locked to the exact value below (kind, tier, license, license
# note, name, role, scope, forbidden, untested, proven_runs,
# readiness_gate, upstream, pinned commit/version, pinned SHA-256,
# pinned size, binary_candidates, solver_script, env_vars,
# version_args, probe, pin_note, public_artifact). Editing the
# manifest to widen
# scope, swap a hash/binary/solver/upstream, drop a forbidden entry,
# or invent a proven run is rejected (exit 2). Fields locked to
# _ABSENT must not appear at all. Changing any locked value requires
# a new dummy test + independent QC, then updating this table and
# manifest.json together in the same change.
_ABSENT = object()
_LOCK_FIELDS = ("name", "kind", "tier", "upstream", "role", "scope",
                "license", "license_note", "forbidden", "untested",
                "proven_runs", "readiness_gate", "pinned_version",
                "pinned_commit", "pinned_sha256", "pinned_size_bytes",
                "binary_candidates", "solver_script", "env_vars",
                "version_args", "probe", "pin_note", "public_artifact")


def _locked(**kw):
    base = {field: _ABSENT for field in _LOCK_FIELDS}
    base.update(kw)
    return base


_STRIPPED_PIN_NOTE = (
    "SHA-256 pin is our stripped build artifact; a from-source build "
    "will differ and report PIN MISMATCH honestly. Build from the "
    "pinned commit and re-pin locally if you trust your build.")

LOCKED = {
    "bob": _locked(
        name="Bob", kind="binary", tier="core",
        upstream="https://github.com/Bndrwe/bob",
        role="Scripted 3D modeling, path-traced PNG render, GLB export.",
        scope="GLB parts load -> GLB + PNG render (tested once, scoped).",
        license="MIT",
        license_note="MIT; keep upstream copyright + license notice if redistributed.",
        forbidden=[],
        untested=["Full feature surface beyond the tested GLB pipeline."],
        proven_runs=[], readiness_gate=None, pinned_version="1.3.3",
        pinned_commit="1eb7333bbe6519fb262b0d6adef35cf2fdd2a074",
        pinned_sha256="4dddf1efefe726e28ce609f941261d51837717cc09961dfd063032f098e5d7d0",
        pinned_size_bytes=1249792,
        binary_candidates=["backends/bob/bob"],
        env_vars=["5T3D_BOB", "4T3D_BOB"],
        version_args=[["version"], ["--version"]],
        public_artifact={
            "url": "https://github.com/Bndrwe/bob/releases/download/v1.3.3/bob-linux-x86_64",
            "platform": "linux-x86_64"}),
    "sculta": _locked(
        name="Sculta", kind="binary", tier="core",
        upstream="https://github.com/wrong-nebula/sculta",
        role="Scripted modeling (Sculta-Pipe), GLB scene output.",
        scope="GLB scene feeding the Bob pipeline (tested once, scoped).",
        license="MIT (since v0.6.0)",
        license_note="MIT since v0.6.0; v0.5.1 and earlier were GPL-3.0-or-later. License is per pinned version. Keep upstream copyright + license notice if redistributed.",
        forbidden=[],
        untested=["STEP/blueprint/preview paths not fully tested here."],
        proven_runs=[], readiness_gate=None, pinned_version="0.6.0",
        pinned_commit="b7079ac750f59270f8466f65af9dbf2e28db71de",
        pinned_sha256="91d11f6c9a3937fb8270a67e3764d97b7f7d05cb6aa3e0a5afdb641c952fcd9c",
        pinned_size_bytes=7596040,
        binary_candidates=["backends/sculta/sculta"],
        env_vars=["5T3D_SCULTA", "4T3D_SCULTA"],
        version_args=[["version"], ["--version"]],
        public_artifact={
            "url": "https://github.com/wrong-nebula/sculta/releases/download/v0.6.0/sculta-linux-x86_64-musl.tar.gz",
            "platform": "linux-x86_64",
            "archive_sha256": "60230f20dfc6f1474a45084d6529aa972d3f99ad74d78e13446e5ce0f9fa7345",
            "archive_size_bytes": 6942217,
            "archive_member": "sculta"}),
    "rustblender": _locked(
        name="RustBlender", kind="binary", tier="optional-gpl",
        upstream="https://github.com/bearcraft-studios/rustblender",
        role=".blend compatibility backend (external process only).",
        scope="info + save --plain roundtrip of a trusted .blend headless; one GPU render dummy on Modal T4.",
        license="GPL-3.0-or-later",
        license_note="GPL-3.0-or-later as a whole. NOT bundled; install it yourself and meet GPL terms for that component. Blender is a trademark of the Blender Foundation; no endorsement.",
        forbidden=["Do not bundle into an MIT package without meeting GPL obligations.",
                   "Untrusted .blend files untested."],
        untested=["view/ui/bench", "untrusted .blend files",
                  "local GPU render on the dev VM (no GPU)"],
        proven_runs=[], readiness_gate="lolos-qc-dummy",
        pinned_version="0.0.1",
        pinned_commit="86f796ebf0c303e115ec1d98a2e8d25d1f7a63e5",
        pinned_sha256="622693ffab4563108866a69bc215248c0cd9f2966c99a8954968d36f19507eb4",
        pinned_size_bytes=57324176,
        binary_candidates=["backends/rustblender/rustblender"],
        env_vars=["5T3D_RUSTBLENDER", "4T3D_RUSTBLENDER"],
        version_args=[],
        probe={"argv": ["--help"], "expected_exit": 2,
               "expect_substring": "RustBlender"},
        pin_note=_STRIPPED_PIN_NOTE),
    "rust3d": _locked(
        name="Rust3D", kind="binary", tier="core",
        upstream="https://github.com/eedali/Rust3D",
        role="3D studio core, headless commands, MCP over stdio.",
        scope="CPU headless add-mesh/save/open/export GLB + MCP stdio; GPU render/picture dummy on Modal T4 (OIDN denoise off).",
        license="MIT OR Apache-2.0",
        license_note="MIT OR Apache-2.0 (recipient chooses); keep upstream NOTICE/third-party attributions if redistributed.",
        forbidden=[],
        untested=["Interactive GUI", "bench", "OIDN denoise"],
        proven_runs=[], readiness_gate="lolos-qc-dummy",
        pinned_version="0.3.0",
        pinned_commit="4d1583d75d834fe842a7d1d9bf8a49eb28dc4b0b",
        pinned_sha256="11f6ce6429a5ea4e3c245e26acf9d3eef5c8ff9327275cfc50525e8bfa3251ff",
        pinned_size_bytes=139575880,
        binary_candidates=["backends/rust3d/r3d"],
        env_vars=["5T3D_RUST3D", "4T3D_RUST3D"],
        version_args=[],
        probe={"argv": ["--help"], "expected_exit": 0,
               "expect_substring": "r3d render <file.r3d> [options]"},
        pin_note=_STRIPPED_PIN_NOTE),
    "blender-anything": _locked(
        name="blender-anything", kind="solver", tier="core",
        upstream="https://github.com/TiElixir/blender-anything",
        role="Scene reconstruction solver with measured/estimated/guessed evidence labels.",
        scope="Local solver scene.json -> solution.json (synthetic courtyard: 24 cameras, 61 points, median 1.31px). Real Blender build/render stage is a self-hosted GPU job, not included.",
        license="MIT",
        license_note="MIT. Real Blender (GPL) is a separate program, never linked or bundled here.",
        forbidden=[],
        untested=["Raw phone video frames/marking stage",
                  "non-courtyard real scenes end-to-end"],
        proven_runs=[], readiness_gate="lolos-qc-dummy",
        pinned_commit="04adc9f1490c1af231711d3dea0bd6f707900f00",
        pinned_sha256="3b32c558cc6c31fbb2a40e2e28c582e3666b0ddcd5ef5496d94efb7ac312cb03",
        pinned_size_bytes=26140,
        solver_script="backends/blender-anything/skills/blender-anything/scripts/solve_scene.py"),
    "material-maker": _locked(
        name="Material Maker", kind="material", tier="optional",
        upstream="https://github.com/RodZill4/material-maker",
        role="Procedural material authoring (external).",
        scope="Export of the bundled bricks .ptex to PNG maps (albedo/height/normal/ORM) at 512/1024 via a Godot 4.8 debug-export build on Modal CPU, once.",
        license="MIT",
        license_note="MIT (source, Godot, bundled bricks); community website assets are per-asset licensed and excluded. Keep Godot/font notices if redistributing builds.",
        forbidden=["Do not use the release binary for software rendering (segfault observed).",
                   "website: community assets excluded."],
        untested=["GUI", "custom materials", "local run",
                  "sizes other than 512/1024"],
        proven_runs=["size-512", "size-1024"],
        readiness_gate="lolos-qc-dummy",
        pinned_commit="bc8ed144edba4229d50913ad485664b7bc40b6af"),
    "infinigen": _locked(
        name="Infinigen", kind="generator",
        tier="internal-output-license-unclear", upstream=None,
        role="Procedural scene/asset generator (external, internal use).",
        scope="Internal renders only: livingroom 2 seeds (Cycles) + sofa/bricks, minimal install without submodules, on Modal T4.",
        license="BSD-3-Clause (code); output license UNCLEAR",
        license_note="Code BSD-3-Clause; OUTPUT license is UNCLEAR. Outputs are internal-only here: do not distribute or use commercially until clarified. GPL submodule not touched.",
        forbidden=["Do not distribute/commercialize outputs (license unclear).",
                   "Flask compare.py forbidden in this scope."],
        untested=["terrain/OpenGL GT/fluid", "USD/FBX export", "local run"],
        proven_runs=["livingroom-seed42", "livingroom-seed7",
                     "sofa-seed3", "bricks-torus-seed0"],
        readiness_gate="lolos-qc-dummy",
        pinned_commit="3a33ea7191a9cece395eb572ee6136643b3c2a80"),
    "floorcery": _locked(
        name="Floorcery", kind="recipe", tier="optional",
        upstream="https://github.com/kafk3d/floorcery",
        role="Floor-plan editor with MCP bridge (external).",
        scope="Static editor + live-tab MCP in dev mode only; 54.68 m2 plan, contractor ZIP/SVG, PDF only via Chromium print-to-PDF. Independent QC passed scoped 38/38.",
        license="MIT (assets CC0)",
        license_note="MIT, assets CC0; keep MIT notice if redistributed.",
        forbidden=["No GLB/OBJ export exists at this pin: not a mesh path.",
                   "tesseract.js CDN OCR forbidden/untested.",
                   "Hosted MCP forbidden in this scope."],
        untested=["GLB/OBJ export (absent)", "OCR",
                  "markup single-quote escaping", "ZIP via UI click",
                  "3D walkthrough/sunlight"],
        proven_runs=["static-editor-loopback", "dev-mcp-denah-54.68m2",
                     "contractor-zip-svg-pdf", "markup-jahat-xss-aman"],
        readiness_gate="lolos-qc-dummy",
        pinned_commit="a471b9bd17f8e6c1480e3d52974aecd5bfe21b7a"),
    "mesh2motion": _locked(
        name="Mesh2Motion", kind="recipe", tier="optional",
        upstream="https://github.com/Mesh2Motion/mesh2motion-app",
        role="Rig/animation library (external).",
        scope="Build + serve index + structured library inventory (9 rigs/342 animations) only.",
        license="MIT (assets CC0 default; some variants CC-BY/CC-SA 4.0)",
        license_note="MIT code; assets CC0 by default, some variants CC-BY (attribution) / CC-SA 4.0 (share-alike) per asset. Do not generalize CC0.",
        forbidden=["Do not claim GUI/rigging/export works (unproven).",
                   "Loopback only (16 npm audit findings not yet triaged per prod package).",
                   "Trusted GLB only."],
        untested=["GUI import->rig->export in a real browser",
                  "headless rigging/export",
                  "npm vulnerability triage"],
        proven_runs=["build-serve-index-loopback",
                     "pustaka-9-rig-342-animasi",
                     "glb-v2-11-file-terparse"],
        readiness_gate="lolos-qc-dummy",
        pinned_commit="342da14956893dab0d2a4687588c2ce09f423e01"),
    "triposg": _locked(
        name="TripoSG", kind="recipe", tier="optional",
        upstream="https://github.com/VAST-AI-Research/TripoSG",
        role="Image-to-geometry (external).",
        scope="Two synthetic RGBA inputs only; simplified 50k-face GLB, POSITION-only (no normals/material/texture).",
        license="MIT (code+weights; DINOv2 encoder Apache-2.0)",
        license_note="MIT code+weights; DINOv2 encoder Apache-2.0. RMBG-1.4 (non-commercial) and FlashVDM/diso are forbidden in this scope.",
        forbidden=["Never download/use RMBG-1.4.",
                   "FlashVDM off always (use_flash_decoder=False).",
                   "RGBA pre-segmented input only."],
        untested=["Real photos", "normals/material/texture",
                  "watertightness"],
        proven_runs=["cube-sintetis-50k", "sphere-sintetis-50k"],
        readiness_gate="lolos-qc-dummy",
        pinned_commit="a2fce33522cebc080247ad35ab811aeeedc19581"),
    "blosm": _locked(
        name="Blosm", kind="recipe", tier="optional-gpl",
        upstream="https://github.com/vvoovv/blosm",
        role="OpenStreetMap import for Blender (external).",
        scope="Local synthetic .osm import: 12 buildings as one combined mesh. Roads were MISSING from the GLB output.",
        license="GPL-3.0-or-later (OSM data ODbL+attribution)",
        license_note="GPL-3.0-or-later. NOT bundled; distributing it requires GPL source+license. OSM data is ODbL, attribution required.",
        forbidden=["Google 3D Tiles / Pro / realistic mode excluded.",
                   "Untrusted PML styles forbidden.",
                   "No online OSM download/API key in this scope."],
        untested=["Roads/parks/water as GLB objects",
                  "per-building objects", "large real-city .osm"],
        proven_runs=["osm-sintetis-lokal-12-bangunan"],
        readiness_gate="lolos-qc-dummy",
        pinned_commit="152cdd27128672ed4a6f45a32f25cf7122cc98df"),
    "partcrafter": _locked(
        name="PartCrafter", kind="recipe", tier="hold-commercial",
        upstream="https://github.com/wgsxm/PartCrafter",
        role="Image-to-parts generation (external, HOLD).",
        scope="Three runs (8/12/5 parts) on bundled images with near-white alpha threshold; stray parts present; POSITION-only part GLBs.",
        license="MIT code+weight card; commercial HOLD (encoder exception unclear)",
        license_note="MIT code and MIT weight card, BUT commercial/bundling HOLD: an encoder license exception is unclear. Internal evaluation only until clarified.",
        forbidden=["Commercial use/bundling on HOLD.",
                   "RMBG-1.4 and Gemini/VLM paths forbidden.",
                   "Raw setup.sh forbidden."],
        untested=["Real photos / true alpha segmentation",
                  "stray-part cleanup", "encoder license exception"],
        proven_runs=["np8-p8-s42", "np12-p12-s7", "np5-p5-s123"],
        readiness_gate="lolos-qc-dummy",
        pinned_commit="3d773bf02fad51c7ab31a5615573fec93b287b30"),
    "gnm": _locked(
        name="GNM", kind="recipe", tier="optional-conditional",
        upstream=None,
        role="Parametric head model (external, conditional).",
        scope="Default head, zero parameters, CPU: 17,821 vertices / 35,324 faces. Honestly: empty eyes, bald, plastic-looking template, not a finished character.",
        license="Apache-2.0 (code+head weights)",
        license_note="Apache-2.0 code + head weights (google/gnm-v4). Conditions before wider use: pin script dependencies exactly and complete a full root scan.",
        forbidden=["Extras [all]/mitsuba/notebook/demo/TensorFlow/opencv excluded.",
                   "Do not claim a finished character."],
        untested=["Photo/prediction path", "texture/UDIM render",
                  "dependency pinning + full root scan"],
        proven_runs=["head-default-parameter-nol"],
        readiness_gate="dummy-lolos-syarat-qc-belum-beres",
        pinned_commit="aa3c1150a8b0ab75304cd8784a840accb5a47f0c"),
    "nedo": _locked(
        name="NeDO", kind="recipe", tier="optional", upstream=None,
        role="GPU cloth simulation (external).",
        scope="Procedural cloth-sphere rollout, 7 frames / 60 steps on T4, inference only with a clean checkpoint.",
        license="Apache-2.0 code; clean checkpoint is a third-party claim",
        license_note="Apache-2.0 code; the clean checkpoint is a third-party claim, provenance NOT proven. No commercial provenance claim.",
        forbidden=["Upstream checkpoint/prepare_data/pickle/training forbidden.",
                   "smplx / examples-zip / Drive data forbidden."],
        untested=["Large scenes", "body contact",
                  "provenance verification"],
        proven_runs=["cloth-sphere-rollout-7-frame-60-step"],
        readiness_gate="lolos-qc-dummy",
        pinned_commit="b857e4536ba1306a8d610349a8e7eb1da46634e9"),
    "3d-new-era": _locked(
        name="3D New Era", kind="recipe", tier="optional-conditional",
        upstream="https://github.com/3dneweraai/3d-new-era-ai",
        role="Building/joinery studio with local MCP HTTP server (external, conditional).",
        scope="Quick profile, MCP HTTP loopback Bearer-only -> GLB + cut-list CSV + plan/view PNG/SVG, telemetry off, empty plugins. Independent QC: PASS scoped WITH residual, 36/37.",
        license="MIT OR Apache-2.0",
        license_note="MIT OR Apache-2.0. Residuals are security, not license: query-token auth exists by design, host check covers /mcp only, 13 relevant OSV + 5 unmaintained recorded, not clean.",
        forbidden=["Query-token (?token=) must NEVER be used; the 5T3D wrapper is Bearer-header-only.",
                   "Relay/cloud/agent egress and non-empty plugins forbidden.",
                   "Loopback + token only; never bind non-loopback or run tokenless.",
                   "Release build untested: do not claim it clean (tunnel/update-check)."],
        untested=["GLB opened in Bob/Blender pipeline",
                  "release build, stdio MCP, GUI",
                  "OSV reachability (heapless/zbus)", "full root scan"],
        proven_runs=["mcp-http-loopback-bearer-glb-rumah-dummy",
                     "cut-list-csv-plan-view-png-svg"],
        readiness_gate="lolos-qc-dummy",
        pinned_commit="c8f6a228751fc6936c1cffe0f9080b1856ee9ec0"),
}
# Locked top-level claims (name/version/architecture/license/notes).
LOCKED_TOP = {
    "name": "5T3D",
    "version": "0.5.0-prototype",
    "architecture": "One stdlib-only Python CLI (5t3d.py) in front of fifteen separate, pinned external backends. Not a source merge; no backend source, binary, or model weights are bundled in this repository. Bob, Sculta, and the blender-anything solver execute locally through this CLI; Rust3D and RustBlender are probe-only; every other backend is catalog/job-spec only here. Contracts between backends are files (GLB/PNG/STEP/.blend/scene.json/solution.json/evidence). Tested once, scoped (dummy/small scenes) - not production-hardened, not a photoreal claim.",
    "license": "MIT for the 5T3D orchestrator code in this repository only (see LICENSE). Every backend keeps its own license (see THIRD-PARTY-LICENSES.md); nothing here relicenses other people's work.",
    "notes": [
        "Backends are installed externally with install.py (pinned commit or pinned SHA-256 verified before placement) into backends/<id>/, which is gitignored.",
        "Status is fail-closed and split: INSTALLED-VERIFIED means the pin verifies; EXECUTOR-READY additionally means this CLI executes the backend locally (Bob, Sculta, blender-anything solver). Not installed = NOT INSTALLED, exit 1.",
        "Bob and Sculta install from pinned public upstream release artifacts (linux-x86_64 only), downloaded by install.py and verified against the pinned size + SHA-256 before placement; no backend binary is bundled or republished here.",
        "Recipe/material/generator backends: the CLI prints status + a job spec only (modal_sent:false, exit 1). It does not execute them and no hosted function is included.",
        "GPL backends (RustBlender, Blosm) are optional and external. PartCrafter is on commercial HOLD. Infinigen output license is unclear (internal only). GNM and 3D New Era are conditional (see forbidden/untested).",
    ],
}
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_HASH_BYTES = 2_000_000_000
ALLOWED_VERSION_ARGS = (["version"], ["--version"])
ALLOWED_PROBE_ARGS = ("--help", "help", "version", "--version")
_CONTROL_RE = re.compile(
    "[\x00-\x1f\x7f-\x9f\u00ad\u034f\u061c\u180e\u200b-\u200f"
    "\u2028\u2029\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb"
    "\ud800-\udfff]")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b.")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
_VERSION_RE = re.compile(r"^[0-9][0-9A-Za-z.+-]*$")
_RUN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_ENV_RE = re.compile(r"^(?:5T3D|4T3D)_[A-Z0-9_]+$")
MAX_PIN_RECORD_BYTES = 65536
MAX_PROBE_OUTPUT = 65536


def clean(value: object) -> str:
    return _CONTROL_RE.sub(" ", _ANSI_RE.sub("", "" if value is None else str(value)))


def dump_json(obj: object) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=True, sort_keys=False))


def expand(raw: str, base: Path) -> Path | None:
    """Expand only ~/ and $HOME at the start; relative = manifest dir.
    No general env expansion: an untrusted manifest must not leak
    environment values into output."""
    if raw.startswith("~/"):
        home = os.environ.get("HOME")
        return Path(home) / raw[2:] if home else None
    if raw == "$HOME" or raw.startswith("$HOME/"):
        home = os.environ.get("HOME")
        return Path(home) / raw[6:] if home else None
    if raw.startswith("~"):
        return None
    p = Path(raw)
    return p if p.is_absolute() else base / p


def _no_dupes(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError(f"duplicate key {k!r}")
        obj[k] = v
    return obj


def _scan_tree(obj: object, depth: int = 0) -> str | None:
    if depth > 50:
        return "manifest nesting too deep"
    if isinstance(obj, str):
        if len(obj) > 10000:
            return "manifest string too long"
        if any(0xD800 <= ord(c) <= 0xDFFF for c in obj):
            return "manifest contains lone surrogate"
    elif isinstance(obj, float):
        if obj != obj or obj in (float("inf"), float("-inf")):
            return "manifest contains non-finite number"
    elif isinstance(obj, dict):
        for v in obj.values():
            err = _scan_tree(v, depth + 1)
            if err:
                return err
    elif isinstance(obj, list):
        for v in obj:
            err = _scan_tree(v, depth + 1)
            if err:
                return err
    return None


def _is_str_list(value: object, *, non_empty_items: bool = True) -> bool:
    return isinstance(value, list) and all(
        isinstance(x, str) and (x.strip() if non_empty_items else True)
        for x in value)


def _is_safe_rel_path(value: object) -> bool:
    if not isinstance(value, str) or not value or "\\" in value:
        return False
    parts = value.split("/")
    return (not value.startswith(("/", "~", "-"))
            and all(part not in ("", ".", "..") for part in parts))


def _validate_backend_types(b: dict, where: str) -> str | None:
    """Full type/shape validation. Runs before the exact-value lock
    comparison so hostile types yield a clean error (exit 2), never
    a traceback. Every field that is present is checked."""
    for field in ("name", "kind", "tier", "role", "scope", "license",
                  "license_note"):
        if field in b and (not isinstance(b[field], str)
                           or not b[field].strip()):
            return f"{where}.{field} must be a non-empty string"
    if "upstream" in b and b["upstream"] is not None:
        up = b["upstream"]
        if (not isinstance(up, str)
                or not up.startswith("https://github.com/")
                or any(c.isspace() for c in up)
                or "?" in up or "#" in up
                or re.search(r"://[^/]*@", up)):
            return (f"{where}.upstream must be null or a plain "
                    "https://github.com/ URL without credentials/query")
    for field in ("forbidden", "untested", "proven_runs"):
        if field in b and not _is_str_list(b[field]):
            return f"{where}.{field} must be a list of non-empty strings"
    if "proven_runs" in b and isinstance(b["proven_runs"], list):
        for run in b["proven_runs"]:
            if isinstance(run, str) and not _RUN_RE.match(run):
                return f"{where}.proven_runs entry {clean(run)!r} malformed"
    if "readiness_gate" in b and b["readiness_gate"] is not None:
        if (not isinstance(b["readiness_gate"], str)
                or not b["readiness_gate"].strip()):
            return f"{where}.readiness_gate must be null or non-empty string"
    if "pinned_version" in b:
        if (not isinstance(b["pinned_version"], str)
                or not _VERSION_RE.match(b["pinned_version"])):
            return f"{where}.pinned_version malformed"
    if "pinned_commit" in b:
        if (not isinstance(b["pinned_commit"], str)
                or not _COMMIT_RE.match(b["pinned_commit"])):
            return f"{where}.pinned_commit must be 40 lowercase hex chars"
    if "pinned_sha256" in b:
        if (not isinstance(b["pinned_sha256"], str)
                or not _SHA_RE.match(b["pinned_sha256"])):
            return f"{where}.pinned_sha256 must be 64 lowercase hex chars"
    if "pinned_size_bytes" in b:
        size = b["pinned_size_bytes"]
        if (not isinstance(size, int) or isinstance(size, bool)
                or not 0 < size <= MAX_HASH_BYTES):
            return f"{where}.pinned_size_bytes must be a positive int"
    if "binary_candidates" in b:
        cands = b["binary_candidates"]
        if not _is_str_list(cands) or not cands:
            return f"{where}.binary_candidates must be a non-empty list of strings"
        for cand in cands:
            if not _is_safe_rel_path(cand) or not cand.startswith("backends/"):
                return (f"{where}.binary_candidates entry {clean(cand)!r} "
                        "must be a relative path under backends/")
    if "solver_script" in b:
        script = b["solver_script"]
        if (not _is_safe_rel_path(script)
                or not script.startswith("backends/")
                or not script.endswith(".py")):
            return (f"{where}.solver_script must be a relative .py path "
                    "under backends/")
    if "env_vars" in b:
        if not _is_str_list(b["env_vars"]):
            return f"{where}.env_vars must be a list of strings"
        for env in b["env_vars"]:
            if not _ENV_RE.match(env):
                return f"{where}.env_vars entry {clean(env)!r} not allowed"
    if "version_args" in b:
        va = b["version_args"]
        if (not isinstance(va, list)
                or not all(isinstance(x, list) and _is_str_list(x)
                           for x in va)
                or any(x not in ALLOWED_VERSION_ARGS for x in va)):
            return f"{where}.version_args not in allowlist"
    if "probe" in b:
        probe = b["probe"]
        if not isinstance(probe, dict) or set(probe) != {
                "argv", "expected_exit", "expect_substring"}:
            return f"{where}.probe has wrong fields"
        if probe["argv"] not in [[a] for a in ALLOWED_PROBE_ARGS]:
            return f"{where}.probe.argv not in allowlist"
        if (not isinstance(probe["expected_exit"], int)
                or isinstance(probe["expected_exit"], bool)
                or not 0 <= probe["expected_exit"] <= 255):
            return f"{where}.probe.expected_exit must be int 0-255"
        if (not isinstance(probe["expect_substring"], str)
                or not probe["expect_substring"].strip()
                or len(probe["expect_substring"]) > 200):
            return (f"{where}.probe.expect_substring must be a "
                    "non-empty string (empty would always match)")
    if "public_artifact" in b:
        art = b["public_artifact"]
        plain = {"url", "platform"}
        archived = plain | {"archive_sha256", "archive_size_bytes",
                            "archive_member"}
        if not isinstance(art, dict) or set(art) not in (plain, archived):
            return (f"{where}.public_artifact must have exactly "
                    "{url, platform} or {url, platform, archive_sha256, "
                    "archive_size_bytes, archive_member}")
        url = art["url"]
        if (not isinstance(url, str)
                or not url.startswith("https://github.com/")
                or any(c.isspace() for c in url)
                or "?" in url or "#" in url
                or re.search(r"://[^/]*@", url)):
            return (f"{where}.public_artifact.url must be a plain "
                    "https://github.com/ URL without credentials/query")
        if art["platform"] != "linux-x86_64":
            return f"{where}.public_artifact.platform is locked to linux-x86_64"
        if set(art) == archived:
            if (not isinstance(art["archive_sha256"], str)
                    or not _SHA_RE.match(art["archive_sha256"])):
                return f"{where}.public_artifact.archive_sha256 malformed"
            size = art["archive_size_bytes"]
            if (not isinstance(size, int) or isinstance(size, bool)
                    or not 0 < size <= MAX_HASH_BYTES):
                return f"{where}.public_artifact.archive_size_bytes malformed"
            member = art["archive_member"]
            if (not isinstance(member, str)
                    or not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", member)):
                return (f"{where}.public_artifact.archive_member must be "
                        "a plain basename")
    if "pin_note" in b:
        if not isinstance(b["pin_note"], str) or not b["pin_note"].strip():
            return f"{where}.pin_note must be a non-empty string"
    return None


def _validate_manifest_inner(data: object) -> str | None:
    if not isinstance(data, dict):
        return "manifest must be a JSON object"
    err = _scan_tree(data)
    if err:
        return err
    if set(data) != {"name", "version", "schema_version",
                     "architecture", "license", "notes", "backends"}:
        return "manifest top-level fields are locked (no extra/missing)"
    if type(data.get("schema_version")) is not int \
            or data["schema_version"] != 1:
        return "schema_version must be exactly 1"
    for field, locked in LOCKED_TOP.items():
        if data.get(field) != locked:
            return (f"manifest.{field} is locked; changing it needs "
                    "new dummy test + independent QC")
    backends = data.get("backends")
    if not isinstance(backends, list) or len(backends) != len(EXPECTED_IDS):
        return f"manifest must contain exactly the 15 backends {list(EXPECTED_IDS)}"
    for i, b in enumerate(backends):
        where = f"backends[{i}]"
        if not isinstance(b, dict):
            return f"{where} must be an object"
        bid = b.get("id")
        if not isinstance(bid, str) or bid not in EXPECTED_IDS:
            return f"{where}.id {clean(bid)!r} is not a known 5T3D backend"
        if bid != EXPECTED_IDS[i]:
            return (f"{where}.id order is locked: expected "
                    f"{EXPECTED_IDS[i]!r}, got {bid!r}")
        where = f"backends[{bid}]"
        unknown = set(b) - {"id"} - set(_LOCK_FIELDS)
        if unknown:
            return f"{where} has unknown locked-out fields {sorted(unknown)}"
        err = _validate_backend_types(b, where)
        if err:
            return err
        for field, locked in LOCKED[bid].items():
            if locked is _ABSENT:
                if field in b:
                    return (f"{where}.{field} must be absent for {bid}; "
                            "adding it needs new QC")
            elif field not in b:
                return f"{where}.{field} is required and locked for {bid}"
            elif b[field] != locked:
                return (f"{where}.{field} is locked for {bid}; widening "
                        "or changing it needs new dummy test + QC")
    return None


def validate_manifest(data: object) -> str | None:
    """Return an error string, or None when valid. Never raises:
    any hostile shape is a clean validation error (exit 2)."""
    try:
        return _validate_manifest_inner(data)
    except Exception as exc:  # belt: hostile types must not traceback
        return f"manifest invalid: {clean(exc)}"


def load_manifest(path: Path) -> tuple[dict | None, str | None]:
    try:
        with path.open("rb") as fh:
            raw = fh.read(MAX_MANIFEST_BYTES + 1)
    except OSError as exc:
        return None, f"manifest not readable: {clean(path)} ({exc.strerror or exc})"
    if len(raw) > MAX_MANIFEST_BYTES:
        return None, "manifest larger than 1 MiB cap"
    try:
        data = json.loads(raw.decode("utf-8"),
                          object_pairs_hook=_no_dupes,
                          parse_constant=lambda c: (_ for _ in ()).throw(
                              ValueError(f"non-finite {c}")))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        return None, f"manifest is not valid JSON: {clean(exc)}"
    err = validate_manifest(data)
    return (None, err) if err else (data, None)


def sha256_file(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_HASH_BYTES:
            return None
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _kill_group(proc: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def run_isolated(argv: list[str], timeout: float = 3.0,
                 output_cap: int = MAX_PROBE_OUTPUT,
                 env_extra: dict | None = None,
                 ) -> tuple[int | None, bytes, bool, bool]:
    """Run a child with minimal env (no inherited tokens), private
    temp cwd/HOME, closed stdin, own process group, hard timeout,
    and output capped WHILE reading (memory-DoS safe: the child is
    killed as soon as the cap is exceeded, not buffered first).

    Returns (returncode|None, output, truncated, timed_out).
    Residual: a descendant that calls setsid() escapes the process
    group; this is best-effort containment, not a sandbox."""
    with tempfile.TemporaryDirectory(prefix="5t3d-run-") as td:
        env = {"PATH": "/usr/bin:/bin", "HOME": td, "TMPDIR": td,
               "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
        if env_extra:
            env.update(env_extra)
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, cwd=td,
                                    env=env, start_new_session=True)
        except OSError:
            return None, b"", False, False
        os.set_blocking(proc.stdout.fileno(), False)
        out = bytearray()
        truncated = False
        timed_out = False
        deadline = time.monotonic() + timeout
        sel = selectors.DefaultSelector()
        try:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    _kill_group(proc, signal.SIGTERM)
                    break
                events = sel.select(timeout=min(0.2, remaining))
                if not events:
                    if proc.poll() is not None:
                        # Drain whatever is left (non-blocking: a
                        # descendant may still hold the pipe), finish.
                        try:
                            chunk = os.read(proc.stdout.fileno(), 65536)
                        except OSError:
                            chunk = b""
                        if not chunk:
                            break
                        if len(out) + len(chunk) > output_cap:
                            truncated = True
                        out.extend(chunk[:max(0, output_cap - len(out))])
                        break
                    continue
                try:
                    chunk = os.read(proc.stdout.fileno(), 65536)
                except BlockingIOError:
                    continue
                except OSError:
                    chunk = b""
                if not chunk:
                    break
                room = output_cap - len(out)
                if len(chunk) > room:
                    out.extend(chunk[:max(0, room)])
                    truncated = True
                    _kill_group(proc, signal.SIGKILL)
                    break
                out.extend(chunk)
        finally:
            sel.close()
            if proc.poll() is None:
                if timed_out:
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        _kill_group(proc, signal.SIGKILL)
                else:
                    _kill_group(proc, signal.SIGKILL)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            # Reap any surviving descendants still in the group.
            _kill_group(proc, signal.SIGKILL)
            try:
                proc.stdout.close()
            except OSError:
                pass
        rc = None if timed_out else proc.returncode
        return rc, bytes(out), truncated, timed_out


def version_matches(pin: str, text: str) -> bool:
    return re.search(r"(?<![0-9A-Za-z.])v?" + re.escape(pin) +
                     r"(?![0-9A-Za-z.+_-])", text) is not None


def check_binary(entry: dict, base: Path, probe: bool, result: dict) -> dict:
    chosen: Path | None = None
    for env in entry.get("env_vars") or []:
        val = os.environ.get(env, "").strip()
        if val:
            chosen = expand(val, base)
            result["binary_source"] = f"env {env} (value not printed)"
            if chosen is None or not chosen.is_file():
                result.update(status="INVALID",
                              warnings=[f"{env} points to a missing file (fail-closed)"])
                return result
            break
    if chosen is None:
        for cand in entry.get("binary_candidates") or []:
            p = expand(cand, base)
            if p is not None and p.is_file():
                if not os.access(p, os.X_OK):
                    result["warnings"].append(
                        f"candidate {clean(cand)} not executable, skipped")
                    continue
                chosen = p
                result["binary_source"] = "manifest candidate"
                break
    if chosen is None:
        result["status"] = "NOT INSTALLED"
        return result
    result["binary_path"] = str(chosen)
    if not os.access(chosen, os.X_OK):
        result["status"] = "NOT EXECUTABLE"
        return result
    try:
        size = chosen.stat().st_size
    except OSError:
        result["status"] = "INVALID"
        result["warnings"].append("binary vanished while checking")
        return result
    if size != entry["pinned_size_bytes"]:
        result.update(status="PIN MISMATCH",
                      warnings=result["warnings"] + [
                          f"size {size} != pinned {entry['pinned_size_bytes']}"])
        return result
    digest = sha256_file(chosen)
    result["sha256_match"] = digest == entry.get("pinned_sha256")
    if not result["sha256_match"]:
        result["status"] = "PIN MISMATCH"
        return result
    if not probe:
        result["status"] = "INSTALLED-VERIFIED"
        result["verification"] = "sha256+size"
        result["warnings"].append(
            "pin hash matches; version not verified (--no-version-probe)")
        return result
    probe_spec = entry.get("probe")
    if probe_spec:
        rc, out, truncated, timed_out = run_isolated(
            [str(chosen), *probe_spec["argv"]])
        text = clean(out.decode("utf-8", "replace"))
        if (not truncated and not timed_out
                and rc == probe_spec["expected_exit"]
                and probe_spec["expect_substring"] in text):
            result["status"] = "INSTALLED-VERIFIED"
            result["verification"] = "sha256+size+probe"
        else:
            result["status"] = "PROBE FAILED"
            if truncated:
                result["warnings"].append("probe output exceeded cap; killed")
            if timed_out:
                result["warnings"].append("probe timed out; killed")
        return result
    for va in entry.get("version_args") or []:
        rc, out, truncated, timed_out = run_isolated([str(chosen), *va])
        text = clean(out.decode("utf-8", "replace"))
        if (not truncated and not timed_out and rc == 0
                and version_matches(entry["pinned_version"], text)):
            result["status"] = "INSTALLED-VERIFIED"
            result["verification"] = "sha256+size+version-probe"
            result["detected_version"] = entry["pinned_version"]
            return result
    result["status"] = "PROBE FAILED"
    return result


def _git_executable() -> str | None:
    for cand in ("/usr/bin/git", "/bin/git"):
        if Path(cand).is_file() and os.access(cand, os.X_OK):
            return cand
    return shutil.which("git", path="/usr/bin:/bin")


# Local git config in a managed clone is allowlisted, not denylisted:
# a clone this tool installed needs only the keys below. Anything
# else -- filter drivers, include.path/includeIf, core.worktree,
# hooksPath, fsmonitor, credential helpers, sparse checkout, proxy
# or upload-pack commands, submodule/worktree config -- makes the
# clone unverifiable, because `git status`/`checkout` would honor
# it (a clean filter can run a command and can also normalize a
# modified file back to "clean"). Keep in sync with install.py.
_LOCAL_CONFIG_ALLOWED = {
    "core.repositoryformatversion", "core.filemode", "core.bare",
    "core.logallrefupdates", "core.ignorecase",
    "core.precomposeunicode", "extensions.objectformat",
}
_LOCAL_CONFIG_ALLOWED_SUFFIX = (
    # remote.<name>.url / .fetch, branch.<name>.remote / .merge
    ("remote.", (".url", ".fetch")),
    ("branch.", (".remote", ".merge")),
)


def _local_config_problem(entries: list[tuple[str, str | None]],
                          ) -> str | None:
    """Allowlist check over entries parsed from .git/config
    (include.path itself is not allowlisted, so included files
    are never reached).
    Values are never echoed: a remote URL could carry credentials."""
    for key, value in entries:
        lowered = key.lower()
        allowed = lowered in _LOCAL_CONFIG_ALLOWED or any(
            lowered.startswith(prefix)
            and lowered.endswith(suffixes)
            and len(lowered) > len(prefix) + min(
                len(s) for s in suffixes)
            for prefix, suffixes in _LOCAL_CONFIG_ALLOWED_SUFFIX)
        if not allowed:
            return (f"local git config key {clean(key)[:80]!r} is "
                    "not allowlisted in a managed clone "
                    "(filter/include/worktree/hooks/fsmonitor/"
                    "credential config makes the tree unverifiable); "
                    "reinstall")
        val = (value or "").strip().lower()
        if lowered == "core.bare" and val not in ("false", "no",
                                                  "off", "0"):
            return "local git config core.bare is not false; reinstall"
        if lowered == "core.filemode" and val in ("false", "no",
                                                  "off", "0"):
            return ("local git config core.filemode=false hides "
                    "mode changes; reinstall")
        if lowered == "core.repositoryformatversion" \
                and val not in ("0", "1"):
            return ("local git config repositoryformatversion "
                    "unsupported; reinstall")
        if lowered == "extensions.objectformat" \
                and val not in ("sha1", "sha256"):
            return ("local git config extensions.objectformat "
                    "unsupported; reinstall")
        if lowered.startswith("remote.") \
                and lowered.endswith(".url") and value:
            if "?" in value or "#" in value \
                    or re.search(r"://[^/]*@", value):
                return ("local git config remote URL carries "
                        "credentials/query; reinstall")
    return None


def _config_value(raw: str) -> str | None:
    """Parse one git-config value; None = unparseable (fail-closed).
    Handles quoted segments, comments outside quotes, and the
    documented escapes; anything else is rejected, not guessed."""
    out: list[str] = []
    in_quote = False
    i = 0
    escapes = {"n": "\n", "t": "\t", "b": "\b",
               "\\": "\\", '"': '"'}
    while i < len(raw):
        char = raw[i]
        if char == "\\":
            if i + 1 >= len(raw) or raw[i + 1] not in escapes:
                return None
            out.append(escapes[raw[i + 1]])
            i += 2
        elif char == '"':
            in_quote = not in_quote
            i += 1
        elif char in ";#" and not in_quote:
            break
        else:
            out.append(char)
            i += 1
    if in_quote:
        return None
    return "".join(out).strip()


def _parse_local_config(git_dir: Path,
                        ) -> tuple[list[tuple[str, str | None]] | None,
                                   str | None]:
    """Parse .git/config ourselves, BEFORE git runs in the clone.
    `git config --list` cannot be the judge: it follows
    include.path (the indirection being rejected, which could
    block on a FIFO or pull in a filter driver) and its merged
    diagnostics can pollute parsing. Every local key lives in
    this file once config.worktree/commondir indirection is
    rejected structurally, and include.path itself is not
    allowlisted, so judging this file judges the whole local
    config. Fail-closed on anything unparseable."""
    path = git_dir / "config"
    try:
        st = path.stat()
    except OSError:
        return None, "local git config missing"
    if not stat.S_ISREG(st.st_mode) or st.st_size > 262144:
        return None, "local git config not a regular file / oversize"
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None, "local git config unreadable/unparseable"
    entries: list[tuple[str, str | None]] = []
    section: str | None = None
    for raw_line in text.lstrip("\ufeff").splitlines():
        line = raw_line.strip()
        if not line or line[0] in ";#":
            continue
        if line.endswith("\\"):
            return None, ("local git config line continuation "
                          "unsupported (fail-closed)")
        if line.startswith("["):
            match = re.fullmatch(
                r'\[([A-Za-z0-9.-]+)'
                r'(?:[ \t]+"((?:[^"\\]|\\.)*)")?\]'
                r'[ \t]*(?:[;#].*)?', line)
            if not match:
                return None, "local git config unparseable"
            section = match.group(1).lower()
            if match.group(2) is not None:
                if "\\" in match.group(2):
                    return None, ("local git config escaped "
                                  "subsection unsupported "
                                  "(fail-closed)")
                section = f"{section}.{match.group(2)}"
            continue
        if section is None:
            return None, "local git config unparseable"
        match = re.fullmatch(
            r"([A-Za-z][A-Za-z0-9-]*)[ \t]*(?:=(.*))?", line)
        if not match:
            return None, "local git config unparseable"
        value = None
        if match.group(2) is not None:
            value = _config_value(match.group(2))
            if value is None:
                return None, "local git config unparseable"
        entries.append((f"{section}.{match.group(1).lower()}",
                        value))
    return entries, None


def _git_dir_structure_problem(dest: Path) -> str | None:
    """Structural checks that must pass BEFORE git runs in the
    clone: .git must be a real directory (a .git file with a
    `gitdir:` pointer, or a symlink, redirects the repository
    elsewhere), linked-worktree/commondir indirection is rejected,
    and files that redirect objects/attributes or graft history
    must not exist. A managed clone also never creates
    .git/shallow (no shallow clone), .git/modules (submodules are
    never initialized), or .git/worktrees (no linked worktree),
    so their mere presence is rejected — hooks or other payload
    planted under modules/worktrees cannot ride along. The rest
    of .git is NOT inventoried (see SECURITY.md residuals).
    Config/index/HEAD must be regular files."""
    git_dir = dest / ".git"
    if git_dir.is_symlink() or not git_dir.is_dir():
        return (".git is not a real directory (gitdir pointer "
                "file/symlink rejected; pin record alone is not "
                "proof); reinstall")
    for rel in ("config.worktree", "commondir", "gitdir",
                "info/attributes", "info/grafts",
                "objects/info/alternates", "shallow", "modules",
                "worktrees"):
        if (git_dir / rel).exists() or (git_dir / rel).is_symlink():
            return (f".git/{rel} present (repository indirection "
                    "or state a managed clone never creates is "
                    "not verifiable); reinstall")
    for rel in ("config", "index", "HEAD", "packed-refs"):
        path = git_dir / rel
        if path.is_symlink():
            return f".git/{rel} is a symlink; reinstall"
        if path.exists() and not path.is_file():
            return f".git/{rel} is not a regular file; reinstall"
    hooks = git_dir / "hooks"
    if hooks.is_symlink():
        return ".git/hooks is a symlink; reinstall"
    if hooks.is_dir():
        for hook in hooks.iterdir():
            if not hook.name.endswith(".sample"):
                return (f".git/hooks/{clean(hook.name)[:60]} present "
                        "in a managed clone; reinstall")
    return None


# Tracked-content verification caps (keep in sync with install.py).
# Content is hashed raw, in-process: git hash-object / status would
# apply text/eol conversion and clean filters selected by pinned
# .gitattributes, so a filter must never be the judge of its own
# input. Anything over a cap fails closed (not READY), never
# "probably clean".
_MAX_TRACKED_ENTRIES = 100000
_MAX_TRACKED_FILE_BYTES = 2000000000
_MAX_TRACKED_TOTAL_BYTES = 8000000000
_TRACKED_VERIFY_DEADLINE_SECONDS = 300.0
_TRACKED_MODES = {b"100644": b"blob", b"100755": b"blob",
                  b"120000": b"blob", b"160000": b"commit"}


def _parse_ls_tree(out: bytes):
    """Parse `git ls-tree -r -l -z <commit>` output strictly.
    Returns (entries, problem); entries are (mode, oid, size|None,
    path-bytes). Unknown modes/types, unsafe or duplicate paths,
    malformed sizes/OIDs, and cap overruns all fail closed."""
    entries = []
    seen = set()
    total = 0
    oid_len = None
    for chunk in out.split(b"\0"):
        if not chunk:
            continue
        meta, sep, path = chunk.partition(b"\t")
        fields = meta.split()
        if not sep or len(fields) != 4 or not path:
            return None, "tracked content tree listing malformed"
        mode, obj_type, oid_raw, size_raw = fields
        if _TRACKED_MODES.get(mode) != obj_type:
            return None, ("tracked content tree has unknown "
                          "mode/type (fail-closed)")
        try:
            oid = oid_raw.decode("ascii")
        except UnicodeDecodeError:
            return None, "tracked content tree OID malformed"
        if len(oid) not in (40, 64) or \
                any(c not in "0123456789abcdef" for c in oid):
            return None, "tracked content tree OID malformed"
        if oid_len is None:
            oid_len = len(oid)
        elif len(oid) != oid_len:
            return None, "tracked content tree OID length mixed"
        if mode == b"160000":
            if size_raw != b"-":
                return None, "tracked content gitlink size malformed"
            size = None
        else:
            if not size_raw.isdigit():
                return None, "tracked content blob size malformed"
            size = int(size_raw)
            if size > _MAX_TRACKED_FILE_BYTES:
                return None, ("tracked content exceeds verification "
                              "cap (single file over "
                              f"{_MAX_TRACKED_FILE_BYTES} bytes); "
                              "fail-closed, not verified")
            total += size
            if total > _MAX_TRACKED_TOTAL_BYTES:
                return None, ("tracked content exceeds verification "
                              "cap (total over "
                              f"{_MAX_TRACKED_TOTAL_BYTES} bytes); "
                              "fail-closed, not verified")
        parts = path.split(b"/")
        if path.startswith(b"/") or any(
                part in (b"", b".", b"..", b".git")
                for part in parts):
            return None, ("tracked content tree path unsafe "
                          "(fail-closed)")
        if path in seen:
            return None, "tracked content tree path duplicated"
        seen.add(path)
        entries.append((mode, oid, size, path))
        if len(entries) > _MAX_TRACKED_ENTRIES:
            return None, ("tracked content exceeds verification "
                          "cap (too many tracked entries); "
                          "fail-closed, not verified")
    return entries, None


def _verify_tracked_entries(dest: Path, entries) -> str | None:
    """Hash every tracked worktree entry raw and compare it to the
    HEAD tree blob. This is the check index stat-cache forgery
    cannot fake: status/diff trust index stat fields, raw bytes do
    not lie. Regular files must match type, executable bit, size,
    and git blob hash of the raw bytes (text/eol/filter
    normalization is NOT applied or trusted: a checkout whose raw
    bytes differ from the blob, e.g. CRLF from pinned attributes,
    fails closed). Tracked symlinks must still be symlinks whose
    target bytes hash to the blob. Gitlinks (submodules) are never
    initialized by the installer, so the path must be a real,
    empty directory; any content inside is unverifiable payload
    that status cannot see. Missing or type-changed paths, and
    symlinked parent directories, are dirty."""
    deadline = time.monotonic() + _TRACKED_VERIFY_DEADLINE_SECONDS
    root = os.fsencode(dest)
    checked_parents = set()
    for mode, oid, size, rel in entries:
        shown = clean(rel.decode("utf-8", "replace"))[:80]
        parts = rel.split(b"/")
        parent = root
        for part in parts[:-1]:
            parent = parent + b"/" + part
            if parent in checked_parents:
                continue
            try:
                pst = os.lstat(parent)
            except OSError:
                return (f"tracked content missing: {shown} "
                        "(parent directory gone)")
            if stat.S_ISLNK(pst.st_mode) or \
                    not stat.S_ISDIR(pst.st_mode):
                return (f"tracked content type mismatch: {shown} "
                        "(parent is not a real directory)")
            checked_parents.add(parent)
        full = root + b"/" + rel
        try:
            st = os.lstat(full)
        except OSError:
            return f"tracked content missing: {shown}"
        if mode == b"160000":
            if stat.S_ISLNK(st.st_mode) or \
                    not stat.S_ISDIR(st.st_mode):
                return (f"tracked content type mismatch: {shown} "
                        "(gitlink is not a real directory)")
            try:
                with os.scandir(full) as it:
                    occupied = next(it, None) is not None
            except OSError:
                return (f"tracked content unverifiable: {shown} "
                        "(gitlink unreadable)")
            if occupied:
                return (f"tracked content unverifiable: {shown} "
                        "(gitlink/submodule directory is not "
                        "empty; submodules are never initialized "
                        "or verified here)")
            continue
        algo = "sha1" if len(oid) == 40 else "sha256"
        digest = hashlib.new(algo, usedforsecurity=False)
        digest.update(b"blob " + str(size).encode() + b"\0")
        if mode == b"120000":
            if not stat.S_ISLNK(st.st_mode):
                return (f"tracked content type mismatch: {shown} "
                        "(tracked symlink replaced)")
            try:
                target = os.readlink(full)
            except OSError:
                return f"tracked content unreadable: {shown}"
            if isinstance(target, str):
                target = os.fsencode(target)
            if len(target) != size:
                return (f"tracked content mismatch: {shown} "
                        "(symlink target differs from HEAD blob)")
            digest.update(target)
        else:
            if stat.S_ISLNK(st.st_mode) or \
                    not stat.S_ISREG(st.st_mode):
                return (f"tracked content type mismatch: {shown} "
                        "(tracked file replaced)")
            want_exec = mode == b"100755"
            if bool(st.st_mode & 0o111) != want_exec:
                return (f"tracked content mode mismatch: {shown} "
                        "(executable bit differs from HEAD tree)")
            if st.st_size != size:
                return (f"tracked content mismatch: {shown} "
                        "(raw size differs from HEAD blob; "
                        "text/eol/filter normalization is not "
                        "trusted)")
            try:
                fd = os.open(full, os.O_RDONLY
                             | getattr(os, "O_NOFOLLOW", 0)
                             | getattr(os, "O_NONBLOCK", 0))
            except OSError:
                return f"tracked content unreadable: {shown}"
            try:
                fst = os.fstat(fd)
                if not stat.S_ISREG(fst.st_mode) or \
                        fst.st_size != size or \
                        bool(fst.st_mode & 0o111) != want_exec:
                    return (f"tracked content type mismatch: "
                            f"{shown} (changed while verifying)")
                remaining = size
                while remaining > 0:
                    if time.monotonic() > deadline:
                        return ("tracked content exceeds "
                                "verification cap (deadline); "
                                "fail-closed, not verified")
                    chunk = os.read(fd, min(1048576, remaining))
                    if not chunk:
                        return (f"tracked content mismatch: "
                                f"{shown} (short read)")
                    digest.update(chunk)
                    remaining -= len(chunk)
                if os.read(fd, 1):
                    return (f"tracked content mismatch: {shown} "
                            "(grew while verifying)")
            except OSError:
                return f"tracked content unreadable: {shown}"
            finally:
                os.close(fd)
        if digest.hexdigest() != oid:
            return (f"tracked content mismatch: {shown} "
                    "(raw bytes differ from HEAD blob; "
                    "text/eol/filter normalization is not "
                    "trusted)")
    return None


def _verify_clone_head(dest: Path, commit: str) -> str | None:
    """Re-verify a clone at status time: HEAD must equal the pinned
    commit and the working tree must be clean, fail-closed on
    untracked AND ignored files (the pin record is the only
    allowed extra file, whether it shows as untracked or ignored;
    empty untracked directories are not reported by git status
    and are not detected, and the rest of .git beyond the
    structural checks is not inventoried — SECURITY.md
    residuals). An ignored sibling module must not ride along
    invisibly.
    Index flags cannot hide modifications either: every tracked
    path must carry the normal `H` tag in `ls-files -v`
    (assume-unchanged lowercase tags and skip-worktree `S` are
    dirty), the index (mode/OID/path per entry) must equal the
    pinned commit's tree exactly, and every tracked worktree
    entry is hashed raw in-process and compared to its HEAD blob
    (see _verify_tracked_entries), so a forged index stat cache
    that makes status/diff report clean cannot fake READY.
    Replace refs are disabled (GIT_NO_REPLACE_OBJECTS=1)
    so HEAD's tree cannot be swapped under a clean status. Local
    config is allowlisted before status runs, so filter drivers,
    include.path, and core.worktree cannot execute or redirect.
    Returns None when verified, else a reason. A forged
    .5t3d-pin.json alone can never pass this."""
    if dest.is_symlink() or not dest.is_dir():
        return "clone dir missing or is a symlink"
    problem = _git_dir_structure_problem(dest)
    if problem:
        return problem
    git = _git_executable()
    if git is None:
        return "git not found; HEAD cannot be re-verified (fail-closed)"
    base_argv = [git, "--no-optional-locks",
                 "-c", "core.fsmonitor=false",
                 "-c", "core.hooksPath=/dev/null",
                 "-c", "core.attributesFile=/dev/null",
                 "-c", "core.excludesFile=/dev/null",
                 "-c", "core.untrackedCache=false",
                 "-c", "core.pager=cat",
                 "-c", "protocol.allow=never",
                 "-c", "protocol.ext.allow=never",
                 "-c", "protocol.file.allow=never",
                 "-c", "protocol.fd.allow=never",
                 "-c", "diff.external=",
                 "-c", "credential.helper=",
                 "-C", str(dest)]
    env = {"GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_SYSTEM": "/dev/null",
           "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_NO_REPLACE_OBJECTS": "1",
           "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "false"}
    # Judge local config ourselves before git runs in the clone
    # (see _parse_local_config): no filter/hook/fsmonitor/
    # credential helper/include can execute or redirect first.
    entries, problem = _parse_local_config(dest / ".git")
    if problem:
        return f"{problem}; tree not verified (reinstall)"
    problem = _local_config_problem(entries)
    if problem:
        return problem
    rc, out, truncated, timed_out = run_isolated(
        [*base_argv, "rev-parse", "HEAD"], timeout=10, env_extra=env)
    head = out.decode("utf-8", "replace").strip()
    if timed_out or truncated or rc != 0 or head != commit:
        return f"HEAD {clean(head)[:40]!r} != pinned commit (reinstall)"
    rc, out, truncated, timed_out = run_isolated(
        [*base_argv, "ls-files", "-v", "--stage", "-z"],
        timeout=30, output_cap=16777216, env_extra=env)
    if timed_out or truncated or rc != 0:
        return "git ls-files failed/timed out; tree not verified"
    index_entries = {}
    for chunk in out.split(b"\0"):
        if not chunk:
            continue
        if chunk[:1] != b"H":
            return (f"working tree dirty (index flag "
                    f"{chunk[:1].decode('utf-8', 'replace')!r} on a "
                    "tracked path hides modifications: "
                    "assume-unchanged/skip-worktree/unmerged are "
                    "not clean); reinstall or clean it")
        meta, sep, path = chunk[2:].partition(b"\t")
        fields = meta.split(b" ")
        if not sep or len(fields) != 3 or fields[2] != b"0" \
                or not path or path in index_entries:
            return ("working tree dirty (tracked content index "
                    "listing malformed/unmerged); reinstall or "
                    "clean it")
        try:
            index_entries[path] = (fields[0],
                                   fields[1].decode("ascii"))
        except UnicodeDecodeError:
            return ("working tree dirty (tracked content index "
                    "OID malformed); reinstall or clean it")
    rc, out, truncated, timed_out = run_isolated(
        [*base_argv, "ls-tree", "-r", "-l", "-z", commit],
        timeout=30, output_cap=16777216, env_extra=env)
    if timed_out or truncated or rc != 0:
        return "git ls-tree failed/timed out; tree not verified"
    entries, problem = _parse_ls_tree(out)
    if problem:
        return f"working tree dirty ({problem}); reinstall"
    tree_entries = {path: (mode, oid)
                    for mode, oid, _size, path in entries}
    if index_entries != tree_entries:
        return ("working tree dirty (tracked content index/tree "
                "mismatch: index entries differ from the pinned "
                "commit tree); reinstall or clean it")
    problem = _verify_tracked_entries(dest, entries)
    if problem:
        return f"working tree dirty ({problem}); reinstall"
    rc, out, truncated, timed_out = run_isolated(
        [*base_argv, "status", "--porcelain=v1",
         "--untracked-files=all", "--ignored=traditional",
         "--no-renames"],
        timeout=30, env_extra=env)
    if timed_out or truncated or rc != 0:
        return "git status failed/timed out; tree not verified"
    allowed = {"?? .5t3d-pin.json", "!! .5t3d-pin.json"}
    dirty = [line for line in out.decode("utf-8", "replace").splitlines()
             if line.strip() and line not in allowed]
    if dirty:
        return (f"working tree dirty ({len(dirty)} path(s), first: "
                f"{clean(dirty[0])[:80]}); reinstall or clean it")
    return None


def _read_pin_record(pin_file: Path, entry: dict) -> str | None:
    """Validate the pin record itself: regular file (never a
    symlink), size-capped, JSON object, id/commit match, and no
    credential-bearing source persisted. None = valid."""
    if pin_file.is_symlink():
        return "pin record is a symlink; rejected"
    try:
        st = pin_file.stat()
    except OSError:
        return "pin record missing; reinstall with install.py"
    if not stat.S_ISREG(st.st_mode):
        return "pin record is not a regular file; reinstall"
    if st.st_size > MAX_PIN_RECORD_BYTES:
        return "pin record over size cap; rejected"
    try:
        with pin_file.open("rb") as fh:
            raw = fh.read(MAX_PIN_RECORD_BYTES + 1)
        record = json.loads(raw.decode("utf-8"),
                            object_pairs_hook=_no_dupes)
    except (OSError, ValueError, UnicodeDecodeError, RecursionError):
        # Deeply nested JSON raises RecursionError, not ValueError;
        # fail closed as an invalid record, never a traceback.
        return "pin record unreadable; reinstall"
    if not isinstance(record, dict):
        return "pin record is not a JSON object; reinstall"
    if set(record) - {"id", "pinned_commit", "source", "note"}:
        return "pin record has unknown fields; reinstall"
    if record.get("id") != entry["id"]:
        return "pin record id mismatch; reinstall"
    if record.get("pinned_commit") != entry.get("pinned_commit"):
        return "pin record commit mismatch; reinstall"
    source = record.get("source")
    if source is not None:
        if not isinstance(source, str):
            return "pin record source malformed; reinstall"
        if "?" in source or "#" in source or re.search(r"://[^/]*@", source):
            return ("pin record source carries credentials/query; "
                    "reinstall so only the redacted source is stored")
    return None


def check_installed(entry: dict, base: Path, result: dict) -> dict:
    """Solver/recipe/material/generator INSTALLED-VERIFIED
    requires ALL of: a
    valid pin record, HEAD == pinned commit re-verified now, every
    tracked entry hashing raw to the pinned tree (index stat-cache
    forgery cannot fake this), and a
    clean working tree including ignored files (the pin record is
    the only allowed extra file; empty untracked directories and
    non-inventoried .git contents are disclosed residuals in
    SECURITY.md). Solver additionally requires the script
    size+SHA-256 pin (sibling modules are covered by the clean-tree
    check, not by the script hash alone)."""
    backends_dir = base / "backends"
    dest = backends_dir / entry["id"]
    if backends_dir.is_symlink():
        result["status"] = "INVALID"
        result["warnings"].append("backends/ is a symlink; rejected")
        return result
    if not dest.exists() and not dest.is_symlink():
        result["status"] = "NOT INSTALLED"
        return result
    if dest.is_symlink() or not dest.is_dir():
        result["status"] = "INVALID"
        result["warnings"].append("clone dir is a symlink or not a directory")
        return result
    pin_err = _read_pin_record(dest / ".5t3d-pin.json", entry)
    if pin_err:
        result["status"] = "INVALID"
        result["warnings"].append(pin_err)
        return result
    head_err = _verify_clone_head(dest, entry["pinned_commit"])
    if head_err:
        result["status"] = "PIN MISMATCH"
        result["warnings"].append(head_err)
        return result
    if entry["kind"] == "solver":
        script = expand(entry["solver_script"], base)
        if script is None or script.is_symlink() or not script.is_file():
            result["status"] = "INVALID"
            result["warnings"].append(
                "solver script missing or is a symlink; reinstall")
            return result
        try:
            script_size = script.stat().st_size
        except OSError:
            script_size = -1
        if script_size != entry["pinned_size_bytes"] or \
                sha256_file(script) != entry["pinned_sha256"]:
            result["status"] = "PIN MISMATCH"
            result["sha256_match"] = False
            return result
        result["sha256_match"] = True
        result["binary_path"] = str(script)
        result["verification"] = "sha256+size+head+clean-tree"
    else:
        result["binary_path"] = str(dest)
        result["verification"] = "head+clean-tree"
    result["status"] = "INSTALLED-VERIFIED"
    return result


def check_backend(entry: dict, base: Path, probe: bool = True) -> dict:
    result = {
        "id": entry["id"], "name": entry["name"], "kind": entry["kind"],
        "tier": entry["tier"], "license": entry["license"],
        "scope": entry["scope"], "status": "UNKNOWN",
        "ready_scope": entry["scope"], "binary_path": None,
        "binary_source": None, "sha256_match": None,
        "verification": None,
        "detected_version": None, "warnings": [],
        "pinned_commit": entry.get("pinned_commit"),
        "pinned_version": entry.get("pinned_version"),
        "readiness_gate": entry.get("readiness_gate"),
        "forbidden": entry["forbidden"], "untested": entry["untested"],
        "installed_verified": False, "executor_ready": False,
        "executor": ("local" if entry["id"] in EXECUTOR_IDS else
                     "probe-only" if entry["kind"] == "binary"
                     else "job-spec-only"),
        "public_artifact": entry.get("public_artifact"),
    }
    if entry["kind"] == "binary":
        result = check_binary(entry, base, probe, result)
    else:
        result = check_installed(entry, base, result)
    result["installed_verified"] = \
        result["status"] == "INSTALLED-VERIFIED"
    # A binary executor is ready only after a successful version/
    # probe run in this check. Hash+size alone (--no-version-probe,
    # verification == "sha256+size") proves INSTALLED-VERIFIED, never
    # EXECUTOR-READY: that mode promises not to execute the binary.
    # The solver is not a binary; its clone HEAD + clean-tree check
    # is its verification.
    probe_ok = (entry["kind"] != "binary"
                or str(result["verification"]).endswith("probe"))
    result["executor_ready"] = bool(
        result["installed_verified"] and result["executor"] == "local"
        and probe_ok)
    return result


def collect(manifest: dict, manifest_path: Path, probe: bool) -> dict:
    base = manifest_path.resolve().parent
    backends = [check_backend(b, base, probe) for b in manifest["backends"]]
    installed = sum(1 for b in backends if b["installed_verified"])
    executor = sum(1 for b in backends if b["executor_ready"])
    return {
        "tool": "5t3d", "tool_version": VERSION,
        # "ready" is the executor-ready count: the only count an
        # agent may quote as READY. installed_verified is separate.
        "ready": executor, "executor_ready": executor,
        "installed_verified": installed, "total": len(backends),
        "all_ready": executor == len(backends),
        "all_installed_verified": installed == len(backends),
        "class": "tested once, scoped dummy; not production/commercial clearance",
        "warning": (f"{executor}/{len(backends)} EXECUTOR-READY, "
                    f"{installed}/{len(backends)} INSTALLED-VERIFIED, "
                    "within each tested scope only. Only Bob, Sculta, "
                    "and the blender-anything solver execute through "
                    "this CLI; the rest are probe-only or job-spec "
                    "only. GPL backends optional/external, "
                    "PartCrafter commercial HOLD, Infinigen output "
                    "license unclear (internal only), GNM/3D New Era "
                    "conditional (3D New Era residual: query-token "
                    "auth by design, wrapper must be Bearer-only)."),
        "backends": backends,
    }


def print_status(report: dict) -> None:
    print(f"5T3D {VERSION} - {report['executor_ready']}/"
          f"{report['total']} EXECUTOR-READY, "
          f"{report['installed_verified']}/{report['total']} "
          f"INSTALLED-VERIFIED (within tested scope only)")
    for b in report["backends"]:
        tag = ("EXECUTOR-READY" if b["executor_ready"] else
               b["executor"])
        print(f"  {b['status']:<20} {b['name']} [{b['tier']}] "
              f"({tag}) {clean(b['license'])}")
        print(f"                 scope: {clean(b['scope'])}")
        for w in b["warnings"]:
            print(f"                 ! {clean(w)}")
    print(report["warning"])


def print_backends(manifest: dict) -> None:
    for b in manifest["backends"]:
        pin = b.get("pinned_commit") or b.get("pinned_version")
        print(f"{b['name']} ({b['id']}, {b['kind']}, {b['tier']})")
        print(f"  role   : {clean(b['role'])}")
        print(f"  license: {clean(b['license'])} - {clean(b['license_note'])}")
        print(f"  pin    : {clean(pin)}")
        print(f"  scope  : {clean(b['scope'])}")
        if b.get("upstream"):
            print(f"  upstream: {clean(b['upstream'])}")
        else:
            print("  upstream: not recorded; supply --source to install.py")
        if b.get("public_artifact"):
            art = b["public_artifact"]
            print(f"  install : public upstream artifact "
                  f"({clean(art['platform'])}): {clean(art['url'])}")
            if art.get("archive_member"):
                print(f"            archive member "
                      f"{clean(art['archive_member'])}, archive sha256 "
                      f"{clean(art['archive_sha256'][:12])}...")
        executor = ("local" if b["id"] in EXECUTOR_IDS else
                    "probe-only" if b["kind"] == "binary"
                    else "none (catalog/job-spec only)")
        print(f"  executor: {executor}")
        for f in b["forbidden"]:
            print(f"  forbidden: {clean(f)}")
        for u in b["untested"]:
            print(f"  untested : {clean(u)}")


def job_spec(entry: dict, base: Path, runs: list[str]) -> dict:
    checked = check_backend(entry, base, probe=False)
    return {
        "tool": "5t3d", "command": entry["id"], "backend": entry["id"],
        "status": checked["status"],
        "installed_verified": checked["installed_verified"],
        "executor_ready": False, "executor": "job-spec-only",
        "tier": entry["tier"],
        "license": entry["license"], "scope": entry["scope"],
        "runs": runs, "proven_runs": entry["proven_runs"],
        "pinned_commit": entry.get("pinned_commit"),
        "forbidden": entry["forbidden"], "untested": entry["untested"],
        "execution": ("job spec only: this command executes no backend, "
                      "sends nothing, and no hosted function is included "
                      "(status re-verifies clone HEAD via git)"),
        "modal_sent": False,
        "class": "tested once, scoped dummy",
    }


def cmd_job(args, manifest: dict, manifest_path: Path, backend_id: str) -> int:
    entry = next(b for b in manifest["backends"] if b["id"] == backend_id)
    base = manifest_path.resolve().parent
    if backend_id == "material-maker":
        sizes = [args.size] if args.size else [512, 1024]
        runs = [f"size-{s}" for s in sizes]
    else:
        runs = [args.run] if getattr(args, "run", None) else list(entry["proven_runs"])
    report = job_spec(entry, base, runs)
    if args.json:
        dump_json(report)
    else:
        print(f"5T3D {backend_id} - {report['status']} [{report['tier']}]")
        print(f"  scope  : {clean(report['scope'])}")
        print(f"  runs   : {runs} (proven: {entry['proven_runs']})")
        print(f"  license: {clean(report['license'])}")
        for f in entry["forbidden"]:
            print(f"  forbidden: {clean(f)}")
        for u in entry["untested"]:
            print(f"  untested : {clean(u)}")
        print(f"  {report['execution']}; modal_sent=false")
        print("  executor_ready=false: exit 1, nothing was executed")
    # Job spec only: never executor-ready through this CLI, so the
    # exit code stays 1 even when the clone is INSTALLED-VERIFIED.
    return 1


MAX_SCENE_BYTES = 1024 * 1024
MAX_OUTPUT_BYTES = 256 * 1024 * 1024
_GLB_MAGIC = b"glTF"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _final_problem(out: Path, name: str, force: bool) -> str | None:
    """Pre-flight one final output target (no write yet).

    A symlink target is always rejected. Without --force any
    existing target is rejected. With --force only a regular file
    may be replaced: a directory/FIFO/device target is rejected
    here, before any sibling output is touched, so a Bob rerun
    whose scene.png is a directory cannot half-replace scene.glb.
    """
    if not out.is_dir():
        return None
    try:
        st = os.lstat(out / name)
    except FileNotFoundError:
        return None
    except OSError:
        return f"{name} cannot be inspected; rejected"
    if stat.S_ISLNK(st.st_mode):
        return (f"{name} symlink rejected "
                "(refusing to write through a symlink)")
    if not force:
        return f"{name} exists (use --force)"
    if not stat.S_ISREG(st.st_mode):
        return (f"{name} exists and is not a regular file; "
                "refusing --force replacement")
    return None


def _staged_problem(stage_fd: int, name: str, magic: bytes | None,
                    max_bytes: int, min_bytes: int = 1) -> str | None:
    """Validate a staged output through a no-follow fd.

    The backend wrote into a private (0700) staging directory; a
    symlink swapped in there is never followed, and a FIFO/device
    cannot hang or pass the regular-file check.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) \
        | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(name, flags, dir_fd=stage_fd)
    except OSError:
        return f"{name} was not produced as a regular file"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return f"{name} was not produced as a regular file"
        if st.st_size < min_bytes or st.st_size > max_bytes:
            return (f"{name} size {st.st_size} outside "
                    f"{min_bytes}..{max_bytes}")
        if magic is not None:
            head = os.read(fd, len(magic))
            if head != magic:
                return f"{name} has wrong magic (not a valid output)"
        return None
    except OSError:
        return f"{name} vanished while checking"
    finally:
        os.close(fd)


def _staged_record(stage_fd: int, name: str) -> dict:
    """Size + SHA-256 of a staged output, read no-follow."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(name, flags, dir_fd=stage_fd)
    try:
        digest = hashlib.sha256()
        size = 0
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
        return {"bytes": size, "sha256": digest.hexdigest()}
    finally:
        os.close(fd)


_INSTALL_LOCK_TIMEOUT = 5.0
_RENAME_NOREPLACE = 1
_RENAME_EXCHANGE = 2
# renameat2 syscall numbers per arch (Linux); unknown arch or a
# libc without the wrapper and no number here = unavailable, and
# --force replacement of an existing final fails closed.
_RENAMEAT2_SYSCALL = {"x86_64": 316, "amd64": 316, "i386": 353,
                      "i686": 353, "aarch64": 276, "arm64": 276,
                      "armv7l": 382, "riscv64": 276, "s390x": 347,
                      "ppc64le": 357, "ppc64": 357,
                      "loongarch64": 276}
_libc = None


def _renameat2(src_dir_fd: int, src: str, dst_dir_fd: int,
               dst: str, flags: int) -> None:
    """renameat2(2) via libc wrapper or raw syscall; OSError out."""
    global _libc
    if _libc is None:
        _libc = ctypes.CDLL(None, use_errno=True)
    fn = getattr(_libc, "renameat2", None)
    if fn is not None:
        fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                       ctypes.c_char_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        rc = fn(src_dir_fd, os.fsencode(src), dst_dir_fd,
                os.fsencode(dst), flags)
    else:
        nr = _RENAMEAT2_SYSCALL.get(platform.machine())
        if nr is None or not sys.platform.startswith("linux"):
            raise OSError(38, "renameat2 unavailable on this "
                          "platform", src)  # ENOSYS
        _libc.syscall.restype = ctypes.c_long
        rc = _libc.syscall(nr, src_dir_fd, os.fsencode(src),
                           dst_dir_fd, os.fsencode(dst), flags)
    if rc != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), src)


def _renameat2_available() -> bool:
    """Heuristic only; a runtime ENOSYS still fails closed."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return False
    return (getattr(libc, "renameat2", None) is not None
            or platform.machine() in _RENAMEAT2_SYSCALL)


def _exchange(stage_fd: int, out_fd: int, name: str) -> None:
    """Atomically swap staged ``name`` with final ``name``."""
    _renameat2(stage_fd, name, out_fd, name, _RENAME_EXCHANGE)


def _preserve_unique(out_fd: int, stage_fd: int, stage_name: str,
                     final_name: str) -> str | None:
    """Preserve a staged inode beside the finals, collision-free.

    The destination name carries 64 random bits and is created
    no-replace (hard link, or renameat2 NOREPLACE for a directory /
    symlink / hardlink-denied file), retrying on collision, so an
    existing ``.5t3d-backup-*`` file is never clobbered and the
    preserved inode is never the one cleanup deletes. Returns the
    preserved name, or None when preservation itself failed (the
    caller then keeps the staging directory instead of deleting
    the only copy)."""
    for _ in range(100):
        cand = (f".5t3d-backup-{final_name}-"
                f"{secrets.token_hex(8)}")
        try:
            os.link(stage_name, cand, src_dir_fd=stage_fd,
                    dst_dir_fd=out_fd, follow_symlinks=False)
        except FileExistsError:
            continue
        except OSError:
            try:
                _renameat2(stage_fd, stage_name, out_fd, cand,
                           _RENAME_NOREPLACE)
                return cand
            except FileExistsError:
                continue
            except OSError:
                return None
        try:
            os.unlink(stage_name, dir_fd=stage_fd)
        except OSError:
            pass  # preserved link exists; stage copy is a duplicate
        return cand
    return None


def _mark_stage_keep(stage_fd: int) -> bool:
    """Tell caller cleanup: staging holds the only copy, keep it.

    Returns True only when a ``.5t3d-keep`` entry remains in the
    staging directory afterwards (cleanup checks it no-follow, so
    any entry type keeps the stage). A pre-existing symlink or
    other non-regular entry -- planted by a backend/scene script
    or left over -- is unlinked itself (never followed) and
    replaced with a regular marker; if that unlink fails the
    entry remains, so cleanup still keeps the stage and True is
    honest. False (e.g. ENOSPC creating the marker, no entry
    remains) is NOT swallowed: the caller must keep the stage by
    the explicit keep flag returned from _install_staged and
    disclose the marker failure in its message."""
    for _ in range(2):
        try:
            fd = os.open(".5t3d-keep", os.O_WRONLY | os.O_CREAT
                         | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                         0o600, dir_fd=stage_fd)
        except FileExistsError:
            try:
                st = os.stat(".5t3d-keep", dir_fd=stage_fd,
                             follow_symlinks=False)
            except FileNotFoundError:
                continue  # raced away; retry creating it
            except OSError:
                return True  # entry exists; cleanup fail-closed
            if stat.S_ISREG(st.st_mode):
                return True
            try:
                os.unlink(".5t3d-keep", dir_fd=stage_fd)
            except OSError:
                return True  # entry remains; cleanup keeps stage
            continue
        except OSError:
            break
        os.close(fd)
        return True
    try:
        os.stat(".5t3d-keep", dir_fd=stage_fd,
                follow_symlinks=False)
    except OSError:
        return False
    return True


def _cleanup_stage(stage: Path, keep: bool = False) -> None:
    """Delete staging unless it holds the only copy of something.

    ``keep`` is the explicit flag from _install_staged's failure
    tuple and is authoritative even when the keep-marker could
    not be created (ENOSPC). The marker check is no-follow
    (lstat): a dangling ``.5t3d-keep`` symlink counts as keep,
    where Path.exists() would follow it, see nothing, and delete
    the only copy. Any lstat error other than ENOENT also keeps
    the stage (fail-closed)."""
    if keep:
        return
    try:
        os.lstat(stage / ".5t3d-keep")
    except FileNotFoundError:
        pass
    except OSError:
        return  # cannot prove no marker; never delete blind
    else:
        return  # marker entry present (any type); keep stage
    shutil.rmtree(stage, ignore_errors=True)


class _InstallRace(Exception):
    """A concurrent writer swapped a final mid-install."""

    def __init__(self, name: str, notes: list[str]):
        super().__init__(name)
        self.name = name
        self.notes = notes


def _install_staged(out: Path, stage: Path, names: list[str],
                    force: bool) -> tuple[str, int, bool] | None:
    """Install staged outputs into ``out`` as one set.

    Scope of the guarantee, stated plainly: cooperating 5T3D
    processes serialize on an flock held on the output-directory
    fd for the whole install (no lock file is left behind), and
    within that lock -- plus the no-replace hard links used for
    new finals -- an install failure rolls the set back
    all-or-nothing while this process is alive. It is NOT
    crash-atomic: a process killed (or power lost) after the
    first of several links/exchanges leaves a partial set (some
    finals new, some old) and possibly a leftover
    ``.5t3d-stage-*`` directory in ``--out``; there is no journal
    or automatic recovery. Manual recovery: inspect the finals
    plus any ``.5t3d-stage-*`` / ``.5t3d-backup-*`` entries beside
    them, decide which set you want, then re-run with ``--force``.
    Against a non-cooperating concurrent writer (one that ignores
    the lock and renames finals directly) no POSIX primitive
    gives a compare-and-swap on a name, so --force replacement
    uses renameat2 RENAME_EXCHANGE: the staged file and the final
    swap atomically, then the swapped-out inode is
    identity-checked against the verified previous output. A
    raced inode is never discarded: it is swapped back, or
    preserved beside the final under a unique
    ``.5t3d-backup-<name>-<random>`` name. Before success is
    claimed -- and before any previous output is dropped -- every
    final is re-checked to still hold its staged inode, and
    again after the drop; a writer that replaced a final in
    between is rejected with a nonzero exit (rollback while the
    previous outputs still exist), never reported as success
    with the staged hash. The identity re-check proves the final
    name still holds the staged inode; it does not detect a
    writer mutating that file's contents in place (same inode,
    opened through the final name), before or after the check --
    the reported staged hash may then not match the final bytes.
    A writer acting after that last check is likewise
    indistinguishable from one overwriting the output after
    this process exits. Rollback after a mid-set failure is
    therefore best-effort under writer races, and the failure
    message says exactly what was restored, what was preserved
    beside the final, and/or what was kept in the staging
    directory (all that apply in a mixed rollback).
    Where renameat2 is unavailable, replacing an existing final
    with --force is refused fail-closed (nothing replaced) rather
    than falling back to a racy rename; new finals still install
    by atomic no-replace link. Returns (message, exit_code,
    keep_stage) on failure, None on success; the caller MUST pass
    keep_stage to _cleanup_stage, because the keep-marker alone
    can fail to be created (ENOSPC) while staging holds the only
    copy."""
    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) \
        | getattr(os, "O_NOFOLLOW", 0)
    try:
        out_fd = os.open(out, dir_flags)
        try:
            stage_fd = os.open(stage, dir_flags)
        except OSError:
            os.close(out_fd)
            raise
    except OSError as exc:
        return f"cannot open output directory: {clean(exc)}", 2, False
    try:
        if fcntl is None:
            return ("output install refused: flock unavailable on "
                    "this platform (fail-closed, nothing "
                    "replaced)"), 2, False
        deadline = time.monotonic() + _INSTALL_LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(out_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    return ("output directory is locked by another "
                            "5T3D install; nothing replaced"), 2, False
                time.sleep(0.02)
            except OSError as exc:
                return (f"cannot lock output directory "
                        f"({clean(exc)}); nothing replaced"), 2, False
        try:
            return _install_locked(out, out_fd, stage, stage_fd,
                                   names, force)
        finally:
            try:
                fcntl.flock(out_fd, fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        os.close(stage_fd)
        os.close(out_fd)


def _install_locked(out: Path, out_fd: int, stage: Path,
                    stage_fd: int, names: list[str],
                    force: bool) -> tuple[str, int, bool] | None:
    existing: dict[str, tuple[int, int]] = {}
    for name in names:
        try:
            st = os.stat(name, dir_fd=out_fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        except OSError:
            return f"{name} cannot be inspected; rejected", 2, False
        if stat.S_ISLNK(st.st_mode):
            return (f"{name} symlink rejected (refusing to "
                    "write through a symlink)"), 2, False
        if not force:
            return f"{name} exists (use --force)", 2, False
        if not stat.S_ISREG(st.st_mode):
            return (f"{name} exists and is not a regular file; "
                    "refusing --force replacement"), 2, False
        existing[name] = (st.st_dev, st.st_ino)
    staged: dict[str, tuple[int, int]] = {}
    for name in names:
        try:
            st = os.stat(name, dir_fd=stage_fd,
                         follow_symlinks=False)
        except OSError:
            return (f"{name} was not produced as a regular file; "
                    "nothing replaced"), 1, False
        if not stat.S_ISREG(st.st_mode):
            return (f"{name} was not produced as a regular file; "
                    "nothing replaced"), 1, False
        staged[name] = (st.st_dev, st.st_ino)
    if existing and not _renameat2_available():
        return ("renameat2 unavailable on this platform; --force "
                "replacement refused fail-closed, nothing "
                "replaced"), 2, False

    swapped: list[str] = []   # final holds new, stage holds old
    linked: list[str] = []    # final holds new, no previous final

    def ident(dir_fd: int, name: str):
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        return (st.st_dev, st.st_ino), st

    # Staging holds the only copy of something that must survive
    # cleanup. The explicit keep flag returned to the caller is
    # authoritative; the .5t3d-keep marker is a second signal and
    # its creation can itself fail (ENOSPC), which is disclosed in
    # the message instead of being swallowed behind a kept claim.
    keep_state = {"keep": False, "marker_ok": True}

    def request_keep() -> None:
        keep_state["keep"] = True
        if not _mark_stage_keep(stage_fd):
            keep_state["marker_ok"] = False

    def kept_note(what: str) -> str:
        note = (f"{what} kept in staging directory {stage} "
                "(not deleted")
        if not keep_state["marker_ok"]:
            note += ("; keep-marker could not be created, cleanup "
                     "is told explicitly to keep it")
        return note + ")"

    def rollback(head: str, code: int,
                 extra_notes: list[str]) -> tuple[str, int, bool]:
        notes = list(extra_notes)
        preserved_old: list[str] = []
        restored: list[str] = []
        kept_items: list[str] = []
        for name in reversed(linked):
            try:
                cur, _ = ident(out_fd, name)
                if cur == staged[name]:
                    os.unlink(name, dir_fd=out_fd)
                else:
                    notes.append(
                        f"{name} is now owned by a concurrent "
                        "writer and was left untouched")
            except FileNotFoundError:
                pass
            except OSError:
                notes.append(f"could not remove installed {name}")
        for name in reversed(swapped):
            try:
                _exchange(stage_fd, out_fd, name)
            except OSError:
                cand = _preserve_unique(out_fd, stage_fd, name,
                                        name)
                if cand is not None:
                    preserved_old.append(cand)
                else:
                    request_keep()
                    kept_items.append(
                        f"previous output for {name}")
                continue
            # The exchange should have put the previous output
            # back at the final name and our staged file (or a
            # writer file that raced in before the exchange)
            # into staging. Checking staging alone does not prove
            # "restored": a writer can replace the final right
            # after the exchange, leaving staging untouched while
            # the previous output leaves the final name. Verify
            # the final still holds the verified previous inode
            # before this name may be claimed restored; the
            # re-check of every restored name before the message
            # is composed below covers a writer acting later,
            # during the rest of the rollback.
            try:
                cur, _ = ident(stage_fd, name)
            except OSError:
                notes.append(f"could not verify rollback of {name}")
                continue
            try:
                final, fst = ident(out_fd, name)
            except OSError:
                final, fst = None, None
            if final == existing[name] and fst is not None \
                    and stat.S_ISREG(fst.st_mode):
                restored.append(name)
            else:
                notes.append(
                    f"{name} changed after rollback (concurrent "
                    f"writer); previous output for {name} is no "
                    "longer at the final name, not restored "
                    "in place")
            if cur != staged[name]:
                cand = _preserve_unique(out_fd, stage_fd, name,
                                        name)
                if cand is not None:
                    notes.append(
                        f"concurrent-writer file for {name} "
                        f"preserved as {cand}")
                else:
                    request_keep()
                    kept_items.append(
                        f"concurrent-writer file for {name}")
        # Re-check every restored final before claiming it: a
        # writer may have replaced an already-restored final
        # while the remaining outputs were still rolling back
        # (the per-exchange check above cannot see that). A
        # mismatch drops the name from the restored claim and
        # names the writer replacement instead; the writer file
        # is left untouched. A writer acting after this last
        # check is the stated POSIX residual, indistinguishable
        # from overwriting the output after this process exits.
        verified_restored: list[str] = []
        for name in restored:
            try:
                final, fst = ident(out_fd, name)
            except OSError:
                final, fst = None, None
            if final == existing[name] and fst is not None \
                    and stat.S_ISREG(fst.st_mode):
                verified_restored.append(name)
            else:
                notes.append(
                    f"{name} changed after rollback (concurrent "
                    f"writer); previous output for {name} is no "
                    "longer at the final name, not restored "
                    "in place")
        restored = verified_restored
        # Combine every state that applies: a mixed rollback can
        # restore one output, preserve another beside the final,
        # and keep a third (the sole copy) in staging. An elif
        # chain here would drop the kept staging directory from
        # the message exactly when the user most needs its name.
        parts: list[str] = []
        if restored:
            if len(restored) == len(swapped):
                parts.append("previous outputs restored")
            else:
                parts.append("previous output restored in place "
                             "for " + ", ".join(restored))
        if preserved_old:
            parts.append("previous output preserved beside the "
                         "final as " + ", ".join(preserved_old)
                         + " (not restored in place)")
        if kept_items:
            parts.append(kept_note(", ".join(kept_items)))
        if parts:
            state = "; ".join(parts)
        elif swapped:
            state = ("rollback of previous outputs could not "
                     "be verified")
        else:
            state = "no previous output was replaced"
        tail = ("; " + "; ".join(notes)) if notes else ""
        return (f"{head}; {state}{tail}; nothing claimed "
                "(rollback is best-effort against a "
                "non-cooperating concurrent writer)"), code, \
            keep_state["keep"]

    try:
        for name in names:
            if name not in existing:
                os.link(name, name, src_dir_fd=stage_fd,
                        dst_dir_fd=out_fd, follow_symlinks=False)
                linked.append(name)
                continue
            # Re-validate immediately before the swap; the swap
            # itself is atomic and the swapped-out inode is
            # checked below, so a writer racing this window is
            # detected, never silently discarded.
            try:
                cur, st = ident(out_fd, name)
            except OSError:
                raise _InstallRace(name, [])
            if cur != existing[name] or not stat.S_ISREG(st.st_mode):
                raise _InstallRace(name, [])
            _exchange(stage_fd, out_fd, name)
            try:
                cur, st = ident(stage_fd, name)
            except OSError:
                cur, st = None, None
            if cur != existing[name] or st is None \
                    or not stat.S_ISREG(st.st_mode):
                # A raced inode was swapped into staging and our
                # new file sits at the final name. Swap back so
                # the raced file returns to its name; verify our
                # staged inode came back, else preserve whatever
                # raced in second.
                notes: list[str] = []
                try:
                    _exchange(stage_fd, out_fd, name)
                except OSError:
                    cand = _preserve_unique(out_fd, stage_fd,
                                            name, name)
                    if cand is not None:
                        notes.append(
                            f"concurrent-writer file for {name} "
                            f"preserved as {cand}")
                    else:
                        request_keep()
                        notes.append(kept_note(
                            f"concurrent-writer file for {name}"))
                    try:
                        cur2, _ = ident(out_fd, name)
                        if cur2 == staged[name]:
                            os.unlink(name, dir_fd=out_fd)
                    except OSError:
                        pass
                    raise _InstallRace(name, notes)
                try:
                    cur2, _ = ident(stage_fd, name)
                except OSError:
                    cur2 = None
                if cur2 != staged[name]:
                    cand = _preserve_unique(out_fd, stage_fd,
                                            name, name)
                    if cand is not None:
                        notes.append(
                            f"second concurrent-writer file for "
                            f"{name} preserved as {cand}")
                    else:
                        request_keep()
                        notes.append(kept_note(
                            f"second concurrent-writer file for "
                            f"{name}"))
                raise _InstallRace(name, notes)
            swapped.append(name)
    except _InstallRace as race:
        return rollback(
            f"{race.name} changed during install (concurrent "
            "writer); rejected", 2, race.notes)
    except OSError as exc:
        if exc.errno == 38 and existing and not swapped:  # ENOSYS
            return rollback(
                "renameat2 unavailable at runtime; --force "
                "replacement refused fail-closed", 2, [])
        return rollback(f"output install failed ({clean(exc)})",
                        1, [])
    # Success path, but success is not claimed yet: a
    # non-cooperating writer may have replaced a final after its
    # exchange/link and identity check. Re-check every final
    # still holds its staged inode BEFORE dropping any previous
    # output; on mismatch roll back (previous outputs restored,
    # or preserved/kept, writer file preserved or left) and fail
    # nonzero instead of reporting success and the staged hash
    # for a final that now holds the writer's file.
    def final_mismatch() -> str | None:
        for name in names:
            if name not in linked and name not in swapped:
                continue
            try:
                cur, st = ident(out_fd, name)
            except OSError:
                return name
            if cur != staged[name] \
                    or not stat.S_ISREG(st.st_mode):
                return name
        return None

    bad = final_mismatch()
    if bad is not None:
        return rollback(
            f"{bad} changed after install (concurrent writer); "
            "rejected", 2, [])
    # Drop the verified previous outputs from staging. Identity
    # is re-checked first; anything else that raced into staging
    # is preserved beside the finals, never unlinked.
    notes = []
    kept_in_stage = False
    for name in swapped:
        try:
            cur, _ = ident(stage_fd, name)
        except FileNotFoundError:
            continue
        except OSError:
            cur = None
        if cur == existing[name]:
            try:
                os.unlink(name, dir_fd=stage_fd)
            except OSError:
                pass  # duplicate in private staging; cleanup's job
        else:
            cand = _preserve_unique(out_fd, stage_fd, name, name)
            if cand is not None:
                notes.append(f"concurrent-writer file for {name} "
                             f"preserved as {cand}")
            else:
                request_keep()
                kept_in_stage = True
                notes.append(kept_note(
                    f"concurrent-writer file for {name}"))
    # Last check before claiming success: a writer that swapped
    # a final while previous outputs were being dropped must
    # still not receive a success claim. Previous outputs are
    # already dropped at this point and are not restored; the
    # message says so instead of pretending otherwise.
    bad = final_mismatch()
    if bad is not None:
        tail = ("; " + "; ".join(notes)) if notes else ""
        return (f"{bad} changed after install (concurrent "
                "writer); rejected at final verification; the "
                "set at the final names is not the staged set, "
                "previous outputs are not restored (dropped "
                f"after the first final check){tail}; nothing "
                "claimed"), 2, keep_state["keep"]
    if notes:
        return ("outputs installed, but " + "; ".join(notes)
                + "; nothing claimed beyond the installed "
                "set"), 1, keep_state["keep"]
    return None


def cmd_scene(args, manifest: dict, manifest_path: Path,
              backend_id: str) -> int:
    """Local executor for Bob (GLB + PNG) and Sculta (GLB).

    The binary must be INSTALLED-VERIFIED first (size + SHA-256 pin
    + version probe, fail-closed). The scene script is code: run
    only scripts you trust. Sculta runs with --strict --no-fs;
    Bob has no proven no-fs flag here, so a Bob script's load()
    paths are the script author's responsibility. Execution uses
    the same isolation as probes (minimal env, private temp
    cwd/HOME, closed stdin, process-group kill, capped output);
    self-contained scripts are the tested scope, external asset
    loads are untested. The backend writes into a private (0700)
    staging directory inside --out, never at a final path; staged
    outputs are magic-checked through no-follow fds and installed
    as one set under a per-output-directory flock (no-replace link
    for new finals; --force swaps via renameat2 RENAME_EXCHANGE
    with identity-checked rollback/preservation). Within the lock
    an install failure rolls back all-or-nothing while this
    process is alive, including when one target (e.g. scene.png)
    is a directory; it is not crash-atomic (a killed process can
    leave a partial set plus a .5t3d-stage-* directory -- inspect
    and re-run with --force). Against a non-cooperating
    concurrent writer rollback is best-effort, finals are
    re-checked before success is claimed, and the error message
    states what was restored or preserved -- see _install_staged
    for the exact scope."""
    base = manifest_path.resolve().parent
    entry = next(b for b in manifest["backends"] if b["id"] == backend_id)
    script = Path(args.input).expanduser()
    out = Path(args.out).expanduser()
    if script.is_symlink() or not script.is_file():
        print(f"ERROR: scene script not found or is a symlink: "
              f"{clean(script)}", file=sys.stderr)
        return 2
    try:
        script_size = script.stat().st_size
    except OSError:
        print("ERROR: scene script vanished", file=sys.stderr)
        return 2
    if script_size == 0 or script_size > MAX_SCENE_BYTES:
        print(f"ERROR: scene script size {script_size} outside "
              f"1..{MAX_SCENE_BYTES}", file=sys.stderr)
        return 2
    if backend_id == "bob":
        for name, value, lo, hi in (("--width", args.width, 16, 4096),
                                    ("--height", args.height, 16, 4096),
                                    ("--spp", args.spp, 1, 1024)):
            if not lo <= value <= hi:
                print(f"ERROR: {name} {value} outside {lo}..{hi}",
                      file=sys.stderr)
                return 2
    if out.is_symlink():
        print("ERROR: --out symlink rejected", file=sys.stderr)
        return 2
    finals = {"glb": "scene.glb"}
    if backend_id == "bob":
        finals["png"] = "scene.png"
    # Pre-flight EVERY target before running or replacing anything:
    # a directory/symlink/existing target aborts the whole set.
    for target in finals.values():
        problem = _final_problem(out, target, args.force)
        if problem:
            print(f"ERROR: {problem}", file=sys.stderr)
            return 2
    checked = check_backend(entry, base, probe=True)
    if not checked["installed_verified"]:
        print(f"ERROR: {backend_id} {checked['status']}: executor "
              "not run (fail-closed pin). Install it with "
              "install.py first.", file=sys.stderr)
        return 1
    binary = checked["binary_path"]
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"ERROR: cannot create --out: {clean(exc)}",
              file=sys.stderr)
        return 2
    if out.is_symlink():
        print("ERROR: output path became a symlink; rejected",
              file=sys.stderr)
        return 2
    stage: Path | None = None
    keep_stage = False
    try:
        stage = Path(tempfile.mkdtemp(dir=out, prefix=".5t3d-stage-"))
        staged = {}
        for kind, name in finals.items():
            fd = os.open(stage / name,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | getattr(os, "O_NOFOLLOW", 0), 0o600)
            os.close(fd)
            staged[kind] = stage / name
        if backend_id == "bob":
            argv = [binary, "eval", "--scene", "--out",
                    str(staged["glb"].absolute()), "--render",
                    str(staged["png"].absolute()), "--size",
                    f"{args.width}x{args.height}", "--spp",
                    str(args.spp), str(script.absolute())]
        else:
            argv = [binary, "eval", "--scene", "--strict", "--no-fs",
                    "--out", str(staged["glb"].absolute()),
                    str(script.absolute())]
        rc, output, truncated, timed_out = run_isolated(
            argv, timeout=300, output_cap=262144)
        if timed_out:
            print("ERROR: executor timed out after 300s; killed",
                  file=sys.stderr)
            return 1
        if truncated:
            print("ERROR: executor output exceeded cap; killed",
                  file=sys.stderr)
            return 1
        if rc != 0:
            tail = clean(output.decode("utf-8", "replace"))[-500:]
            print(f"ERROR: {backend_id} failed rc={rc}: {tail}",
                  file=sys.stderr)
            return 1
        stage_fd = os.open(stage, os.O_RDONLY
                           | getattr(os, "O_DIRECTORY", 0)
                           | getattr(os, "O_NOFOLLOW", 0))
        try:
            outputs = {}
            for kind, magic in (("glb", _GLB_MAGIC),
                                ("png", _PNG_MAGIC)):
                if kind not in finals:
                    continue
                problem = _staged_problem(
                    stage_fd, finals[kind], magic, MAX_OUTPUT_BYTES)
                if problem:
                    print(f"ERROR: {problem}; nothing claimed",
                          file=sys.stderr)
                    return 1
                fd = os.open(finals[kind],
                             os.O_RDONLY
                             | getattr(os, "O_NOFOLLOW", 0),
                             dir_fd=stage_fd)
                try:
                    os.fchmod(fd, 0o644)
                finally:
                    os.close(fd)
                rec = _staged_record(stage_fd, finals[kind])
                rec["path"] = str(out / finals[kind])
                outputs[kind] = rec
        finally:
            os.close(stage_fd)
        failure = _install_staged(
            out, stage, list(finals.values()), args.force)
        if failure:
            keep_stage = failure[2]
            print(f"ERROR: {failure[0]}", file=sys.stderr)
            return failure[1]
    except OSError as exc:
        print(f"ERROR: executor output handling failed: {clean(exc)}",
              file=sys.stderr)
        return 1
    finally:
        if stage is not None:
            _cleanup_stage(stage, keep=keep_stage)
    report = {"tool": "5t3d", "command": backend_id,
              "backend": backend_id, "installed_verified": True,
              "executor_ready": True, "modal_sent": False,
              "outputs": outputs,
              "note": ("local executor, tested once scoped; scene "
                       "scripts are code, run only trusted scripts")}
    if args.json:
        dump_json(report)
    else:
        for kind, rec in outputs.items():
            print(f"{kind}: {rec['path']} ({rec['bytes']} bytes, "
                  f"sha256 {rec['sha256'][:12]}...)")
        print(report["note"] + "; modal_sent=false")
    return 0


def cmd_reconstruct(args, manifest: dict, manifest_path: Path) -> int:
    base = manifest_path.resolve().parent
    entry = next(b for b in manifest["backends"]
                 if b["id"] == "blender-anything")
    out = Path(args.out).expanduser()
    scene = Path(args.input).expanduser()
    if not scene.is_file():
        print(f"ERROR: scene file not found: {clean(scene)}", file=sys.stderr)
        return 2
    # Output-path validation first (also before pin check): symlinks
    # and non-regular --force targets are rejected for EVERY final
    # before anything runs or is replaced.
    if out.is_symlink():
        print("ERROR: --out symlink rejected", file=sys.stderr)
        return 2
    names = ["solution.json"]
    if args.modal:
        names.append("modal-job.json")
    for target in names:
        problem = _final_problem(out, target, args.force)
        if problem:
            print(f"ERROR: {problem}", file=sys.stderr)
            return 2
    checked = check_backend(entry, base, probe=False)
    if not checked["installed_verified"]:
        print(f"ERROR: blender-anything {checked['status']}: solver not "
              "run (fail-closed pin). Install it with install.py first.",
              file=sys.stderr)
        return 1
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"ERROR: cannot create --out: {clean(exc)}", file=sys.stderr)
        return 2
    if out.is_symlink():
        print("ERROR: output path became a symlink; rejected",
              file=sys.stderr)
        return 2
    script = expand(entry["solver_script"], base)
    # The solver writes into a private (0700) staging directory,
    # never at the final solution.json path: a concurrent writer
    # to --out cannot swap in a symlink and redirect the write.
    # Same isolation as probes: minimal env (no inherited tokens),
    # private temp cwd/HOME, closed stdin, process-group kill,
    # output capped while reading, timeout caught (exit 1, no
    # traceback). -I: isolated interpreter (no PYTHONPATH/user site).
    stage: Path | None = None
    keep_stage = False
    try:
        stage = Path(tempfile.mkdtemp(dir=out, prefix=".5t3d-stage-"))
        staged_solution = stage / "solution.json"
        rc, output, truncated, timed_out = run_isolated(
            [sys.executable, "-I", str(script),
             str(scene.absolute()), str(staged_solution.absolute())],
            timeout=600, output_cap=262144,
            env_extra={"PYTHONDONTWRITEBYTECODE": "1",
                       "PYTHONNOUSERSITE": "1"})
        if timed_out:
            print("ERROR: solver timed out after 600s; killed",
                  file=sys.stderr)
            return 1
        if truncated:
            print("ERROR: solver output exceeded cap; killed",
                  file=sys.stderr)
            return 1
        stage_fd = os.open(stage, os.O_RDONLY
                           | getattr(os, "O_DIRECTORY", 0)
                           | getattr(os, "O_NOFOLLOW", 0))
        try:
            problem = _staged_problem(
                stage_fd, "solution.json", None,
                512 * 1024 * 1024, min_bytes=0)
        finally:
            os.close(stage_fd)
        if rc != 0 or problem:
            tail = clean(output.decode("utf-8", "replace"))[-500:]
            detail = problem or f"solver failed rc={rc}: {tail}"
            print(f"ERROR: {detail}; nothing claimed",
                  file=sys.stderr)
            return 1
        solution = out / "solution.json"
        report = {"tool": "5t3d", "command": "reconstruct",
                  "backend": "blender-anything",
                  "installed_verified": True, "executor_ready": True,
                  "solution": str(solution), "modal_sent": False,
                  "note": ("local solver only; Blender build/render stage "
                           "is a self-hosted GPU job, not included")}
        if args.modal:
            job = {"backend": "blender-anything",
                   "stage": "blender-build-render",
                   "solution": str(solution), "modal_sent": False,
                   "note": "job spec only; no hosted function is included "
                           "in this repository, nothing was sent"}
            fd = os.open(stage / "modal-job.json",
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(job, indent=2) + "\n")
            report["modal_job"] = str(out / "modal-job.json")
        failure = _install_staged(out, stage, names, args.force)
        if failure:
            keep_stage = failure[2]
            print(f"ERROR: {failure[0]}", file=sys.stderr)
            return failure[1]
    except OSError as exc:
        print(f"ERROR: solver output handling failed: {clean(exc)}",
              file=sys.stderr)
        return 1
    finally:
        if stage is not None:
            _cleanup_stage(stage, keep=keep_stage)
    if args.json:
        dump_json(report)
    else:
        print(f"solution: {solution}")
        print(report["note"] + "; modal_sent=false")
    return 0


EVIDENCE_LABELS = ("measured", "estimated", "guessed")


def count_evidence(data: object) -> dict:
    counts = {label: 0 for label in EVIDENCE_LABELS}
    stack = [data]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if (k in ("evidence", "label", "source")
                        and isinstance(v, str) and v in counts):
                    counts[v] += 1
                stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return counts


def cmd_evidence(args) -> int:
    path = Path(args.file).expanduser()
    try:
        with path.open("rb") as fh:
            raw = fh.read(16 * 1024 * 1024 + 1)
    except OSError:
        print(f"ERROR: evidence file not found: {clean(path)}",
              file=sys.stderr)
        return 2
    if len(raw) > 16 * 1024 * 1024:
        print("ERROR: evidence file over 16 MiB cap", file=sys.stderr)
        return 2
    try:
        data = json.loads(raw.decode("utf-8"))
    except RecursionError:
        print("ERROR: evidence JSON nested too deep", file=sys.stderr)
        return 2
    except (ValueError, UnicodeDecodeError):
        # Markdown/text evidence: count label tokens on their own lines.
        text = raw.decode("utf-8", "replace")
        counts = {label: len(re.findall(rf"\b{label}\b", text))
                  for label in EVIDENCE_LABELS}
        source = "text token count (weaker than structured JSON)"
    else:
        counts = count_evidence(data)
        source = "structured JSON labels"
    report = {"tool": "5t3d", "command": "evidence", "file": str(path),
              "counts": counts, "source": source,
              "note": "zero labels = Blender evidence stage absent/untested, not clean"}
    if args.json:
        dump_json(report)
    else:
        print(f"5T3D evidence {clean(path)} ({source})")
        for label in EVIDENCE_LABELS:
            print(f"  {label}: {counts[label]}")
        if sum(counts.values()) == 0:
            print("  ! zero labels: evidence stage absent/UNTESTED")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    json_mode = "--json" in (argv if argv is not None else sys.argv[1:])

    class Parser(argparse.ArgumentParser):
        def __init__(self, *a, **kw):
            kw.setdefault("allow_abbrev", False)
            super().__init__(*a, **kw)

        def error(self, message):
            if json_mode:
                dump_json({"tool": "5t3d", "tool_version": VERSION,
                           "error": clean(message)})
                raise SystemExit(2)
            super().error(message)

    parser = Parser(
        prog="5t3d",
        description="5T3D: one CLI in front of 15 pinned external 3D "
                    "backends. Tested once, scoped; not a source merge.")
    parser.add_argument("--manifest",
                        default=str(Path(__file__).resolve().parent
                                    / "manifest.json"))
    parser.add_argument("--version", action="version",
                        version=f"5t3d {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True,
                                parser_class=Parser)
    for name, help_text in (
            ("status", "readiness summary for 15 backends"),
            ("doctor", "status + python/RAM detail"),
            ("backends", "roles, licenses, pins from the manifest")):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--json", action="store_true")
        cmd.add_argument("--manifest", dest="manifest_sub", default=None)
        if name in ("status", "doctor"):
            cmd.add_argument("--no-version-probe", action="store_true",
                             help="execute no backend binary (git HEAD "
                                  "re-verification still runs)")
    rec = sub.add_parser("reconstruct",
                         help="local blender-anything solver scene.json -> solution.json")
    rec.add_argument("input")
    rec.add_argument("--out", required=True)
    rec.add_argument("--modal", action="store_true",
                     help="also write a Blender GPU job spec (sends nothing)")
    rec.add_argument("--force", action="store_true")
    rec.add_argument("--json", action="store_true")
    rec.add_argument("--manifest", dest="manifest_sub", default=None)
    for bid, help_text in (
            ("bob", "local Bob executor: scene.pipe -> scene.glb + scene.png"),
            ("sculta", "local Sculta executor: scene.pipe -> scene.glb")):
        cmd = sub.add_parser(bid, help=help_text)
        cmd.add_argument("input")
        cmd.add_argument("--out", required=True)
        cmd.add_argument("--force", action="store_true")
        cmd.add_argument("--json", action="store_true")
        cmd.add_argument("--manifest", dest="manifest_sub", default=None)
        if bid == "bob":
            cmd.add_argument("--width", type=int, default=320)
            cmd.add_argument("--height", type=int, default=180)
            cmd.add_argument("--spp", type=int, default=8)
    ev = sub.add_parser("evidence", help="count measured/estimated/guessed labels")
    ev.add_argument("file")
    ev.add_argument("--json", action="store_true")
    ev.add_argument("--manifest", dest="manifest_sub", default=None)
    mat = sub.add_parser("material",
                         help="Material Maker job spec (bricks 512/1024); executes no backend")
    mat.add_argument("--size", type=int, choices=(512, 1024), default=None)
    mat.add_argument("--json", action="store_true")
    mat.add_argument("--manifest", dest="manifest_sub", default=None)
    for rid in ("infinigen",) + RECIPE_IDS:
        cmd = sub.add_parser(rid, help=f"{rid} status + job spec; executes no backend")
        cmd.add_argument("--run", default=None,
                         help="one proven run (default: all proven runs)")
        cmd.add_argument("--json", action="store_true")
        cmd.add_argument("--manifest", dest="manifest_sub", default=None)
    args = parser.parse_args(argv)
    if getattr(args, "manifest_sub", None):
        args.manifest = args.manifest_sub
    manifest_path = expand(args.manifest, Path.cwd()) or Path(args.manifest)
    manifest, error = load_manifest(manifest_path)
    if error:
        if getattr(args, "json", False):
            dump_json({"tool": "5t3d", "tool_version": VERSION,
                       "error": clean(error)})
        else:
            print(f"ERROR: {clean(error)}", file=sys.stderr)
        return 2
    if args.command == "evidence":
        return cmd_evidence(args)
    if args.command == "reconstruct":
        return cmd_reconstruct(args, manifest, manifest_path)
    if args.command in ("bob", "sculta"):
        return cmd_scene(args, manifest, manifest_path, args.command)
    if args.command == "material":
        return cmd_job(args, manifest, manifest_path, "material-maker")
    if args.command == "infinigen" or args.command in RECIPE_IDS:
        entry = next(b for b in manifest["backends"] if b["id"] == args.command)
        if args.run and args.run not in entry["proven_runs"]:
            msg = (f"--run {clean(args.run)!r} is not a proven run for "
                   f"{args.command}: {entry['proven_runs']}")
            if args.json:
                dump_json({"tool": "5t3d", "command": args.command,
                           "error": msg, "modal_sent": False})
            else:
                print(f"ERROR: {msg}", file=sys.stderr)
            return 2
        return cmd_job(args, manifest, manifest_path, args.command)
    if args.command == "backends":
        if args.json:
            dump_json(manifest)
        else:
            print_backends(manifest)
        return 0
    report = collect(manifest, manifest_path,
                     probe=not args.no_version_probe)
    if args.command == "doctor":
        report["python_version"] = platform.python_version()
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemAvailable:"):
                    report["ram_available_mb"] = int(line.split()[1]) // 1024
        except (OSError, ValueError, IndexError):
            report["ram_available_mb"] = None
    if args.json:
        dump_json(report)
    else:
        print_status(report)
        if args.command == "doctor":
            print(f"python: {platform.python_version()} ({sys.executable})")
            print(f"RAM available: {report.get('ram_available_mb')} MB")
            print("INSTALLED-VERIFIED clone requires pin record + "
                  "HEAD == pinned commit + clean tree, re-verified "
                  "now; a pin record alone is never verified and is "
                  "not proof of origin. EXECUTOR-READY additionally "
                  "requires a local executor in this CLI.")
    return 0 if report["all_ready"] else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except OSError:
            pass
        raise SystemExit(1)
