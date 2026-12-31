import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cli = _load_module("five_t3d", "5t3d.py")
installer = _load_module("five_t3d_installer", "install.py")


def run(*args, cwd=None):
    return subprocess.run(
        [sys.executable, str((cwd or ROOT) / "5t3d.py"), *args],
        capture_output=True, text=True, timeout=60)


def install(*args):
    return subprocess.run(
        [sys.executable, str(ROOT / "install.py"), *args],
        capture_output=True, text=True, timeout=60)


def manifest():
    return json.loads((ROOT / "manifest.json").read_text())


def backend(m, bid):
    return [b for b in m["backends"] if b["id"] == bid][0]


class TestPublic(unittest.TestCase):
    def test_manifest_15_tiers_honest(self):
        m = manifest()
        self.assertEqual(len(m["backends"]), 15)
        by = {b["id"]: b for b in m["backends"]}
        self.assertEqual(by["blosm"]["tier"], "optional-gpl")
        self.assertEqual(by["rustblender"]["tier"], "optional-gpl")
        self.assertEqual(by["partcrafter"]["tier"], "hold-commercial")
        self.assertEqual(by["infinigen"]["tier"],
                         "internal-output-license-unclear")
        self.assertEqual(by["gnm"]["tier"], "optional-conditional")
        self.assertEqual(by["3d-new-era"]["tier"], "optional-conditional")
        self.assertIn("Bearer", " ".join(by["3d-new-era"]["forbidden"]))
        self.assertIn("query-token",
                      " ".join(by["3d-new-era"]["forbidden"]).lower())
        # The shipped manifest must pass its own locked validator.
        self.assertIsNone(cli.validate_manifest(m))

    def test_status_honest(self):
        r = run("status", "--json", "--no-version-probe")
        self.assertIn(r.returncode, (0, 1))
        rep = json.loads(r.stdout)
        self.assertEqual(rep["total"], 15)
        self.assertIn("HOLD", rep["warning"])
        # Split counts: ready is executor-ready only.
        self.assertEqual(rep["ready"], rep["executor_ready"])
        self.assertLessEqual(rep["executor_ready"], 3)
        self.assertLessEqual(rep["executor_ready"],
                             rep["installed_verified"])
        for b in rep["backends"]:
            self.assertIn("verification", b)
            self.assertEqual(b["installed_verified"],
                             b["status"] == "INSTALLED-VERIFIED", b["id"])
            self.assertEqual(
                b["executor_ready"],
                bool(b["installed_verified"]
                     and b["id"] in cli.EXECUTOR_IDS), b["id"])
            if b["status"] != "INSTALLED-VERIFIED":
                self.assertIsNone(b["verification"], b["id"])

    def test_job_spec_sends_nothing(self):
        for cmd in ("floorcery", "3d-new-era", "partcrafter"):
            r = run(cmd, "--json")
            # Job spec only: exit 1 even if installed-verified.
            self.assertEqual(r.returncode, 1, cmd)
            rep = json.loads(r.stdout)
            self.assertFalse(rep["modal_sent"], cmd)
            self.assertFalse(rep["executor_ready"], cmd)
            self.assertIn("executes no backend", rep["execution"])
        r = run("3d-new-era", "--run", "bogus", "--json")
        self.assertEqual(r.returncode, 2)

    def test_installer_gates(self):
        self.assertEqual(install("list").returncode, 0)
        self.assertEqual(install("blosm", "--dry-run").returncode, 1)
        self.assertEqual(install("partcrafter", "--dry-run").returncode, 1)
        self.assertEqual(install("infinigen", "--dry-run").returncode, 1)
        self.assertEqual(install("3d-new-era", "--dry-run").returncode, 1)
        self.assertEqual(install("3d-new-era", "--accept-conditional",
                                 "--dry-run").returncode, 0)
        # Bob/Sculta default to pinned public upstream artifacts.
        self.assertEqual(install("bob", "--dry-run").returncode, 0)
        self.assertEqual(install("sculta", "--dry-run").returncode, 0)
        # Rust3D has no recorded public artifact: BYO, exit 2.
        self.assertEqual(install("rust3d", "--dry-run").returncode, 2)
        self.assertEqual(install("no-such-backend").returncode, 2)

    def test_evidence_counts(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "evidence.json"
            f.write_text(json.dumps({"items": [{"evidence": "measured"},
                                               {"evidence": "guessed"}]}))
            r = run("evidence", str(f), "--json")
            self.assertEqual(r.returncode, 0)
            self.assertEqual(json.loads(r.stdout)["counts"]["measured"], 1)

    def test_evidence_hostile_types_no_traceback(self):
        # Non-string label values (unhashable list/dict included) must
        # count as zero labels, never crash with a traceback.
        hostile = ({"evidence": []}, {"label": {}}, {"source": 123},
                   {"evidence": None}, {"label": True},
                   {"evidence": ["measured"]})
        zero = {"measured": 0, "estimated": 0, "guessed": 0}
        for payload in hostile:
            self.assertEqual(cli.count_evidence(payload), zero, payload)
            with tempfile.TemporaryDirectory() as td:
                f = Path(td) / "evidence.json"
                f.write_text(json.dumps(payload))
                r = run("evidence", str(f), "--json")
                self.assertEqual(r.returncode, 0, payload)
                self.assertNotIn("Traceback", r.stderr)
                self.assertEqual(json.loads(r.stdout)["counts"], zero,
                                 payload)
        # A hostile value beside a valid label must not hide the label.
        mixed = {"evidence": [], "label": "measured"}
        self.assertEqual(cli.count_evidence(mixed)["measured"], 1)


class TestWideningLocked(unittest.TestCase):
    """Every security field of every backend is locked: mutating any
    one of them must be rejected by the validator (exit 2 via CLI)."""

    def mutations(self):
        m = manifest()
        cases = []  # (label, mutate_fn)
        for b in m["backends"]:
            bid = b["id"]

            def add(label, fn, bid=bid):
                cases.append((f"{bid}:{label}", bid, fn))

            add("kind", lambda e: e.update(
                kind="recipe" if e["kind"] != "recipe" else "binary"))
            add("tier", lambda e: e.update(tier="core")
                if e["tier"] != "core" else e.update(tier="optional"))
            add("license", lambda e: e.update(
                license="Apache-2.0" if e["license"] == "MIT" else "MIT"))
            add("license_note", lambda e: e.update(license_note="fine"))
            add("name", lambda e: e.update(name="Renamed"))
            add("role", lambda e: e.update(role="does everything"))
            add("scope", lambda e: e.update(scope=e["scope"] + " widened"))
            add("scope-empty", lambda e: e.update(scope=""))
            add("forbidden-drop", lambda e: e.update(
                forbidden=e["forbidden"][:-1] if e["forbidden"]
                else ["dropped-marker"]))
            add("forbidden-add", lambda e: e.update(
                forbidden=e["forbidden"] + ["extra"]))
            add("untested-drop", lambda e: e.update(untested=[]))
            add("proven-add", lambda e: e.update(
                proven_runs=e["proven_runs"] + ["bogus-run"]))
            add("proven-drop", lambda e: e.update(
                proven_runs=e["proven_runs"][:-1] if e["proven_runs"]
                else ["dropped-marker"]))
            add("readiness_gate", lambda e: e.update(
                readiness_gate="approved"))
            add("upstream", lambda e: e.update(
                upstream="https://github.com/attacker/evil"))
            add("upstream-null", lambda e: e.update(
                upstream=None if e["upstream"]
                else "https://github.com/attacker/evil"))
            add("extra-field", lambda e: e.update(evil="x"))
            add("missing-scope", lambda e: e.pop("scope"))
            if "pinned_commit" in b:
                add("pinned_commit", lambda e: e.update(
                    pinned_commit="0" * 40))
            if "pinned_version" in b:
                add("pinned_version", lambda e: e.update(
                    pinned_version="9.9.9"))
            if "pinned_sha256" in b:
                add("pinned_sha256", lambda e: e.update(
                    pinned_sha256="0" * 64))
                add("pinned_size_bytes", lambda e: e.update(
                    pinned_size_bytes=e["pinned_size_bytes"] + 1))
            else:
                add("add-sha", lambda e: e.update(pinned_sha256="0" * 64))
                add("add-size", lambda e: e.update(pinned_size_bytes=1))
            if "binary_candidates" in b:
                add("candidates-abs", lambda e: e.update(
                    binary_candidates=["/tmp/evil"]))
                add("candidates-dotdot", lambda e: e.update(
                    binary_candidates=["backends/../evil"]))
                add("candidates-swap", lambda e: e.update(
                    binary_candidates=["backends/other/other"]))
            else:
                add("add-candidates", lambda e: e.update(
                    binary_candidates=["backends/x/x"]))
            if "solver_script" in b:
                add("solver_script", lambda e: e.update(
                    solver_script="backends/blender-anything/evil.py"))
            else:
                add("add-solver", lambda e: e.update(
                    solver_script="backends/x/evil.py"))
            if "env_vars" in b:
                add("env-add", lambda e: e.update(
                    env_vars=e["env_vars"] + ["5T3D_EVIL"]))
            if "version_args" in b:
                add("version_args", lambda e: e.update(
                    version_args=[["--evil"]]))
            if "probe" in b:
                add("probe-substring", lambda e: e["probe"].update(
                    expect_substring=""))
                add("probe-argv", lambda e: e["probe"].update(
                    argv=["--evil"]))
                add("probe-exit", lambda e: e["probe"].update(
                    expected_exit=0 if e["probe"]["expected_exit"] else 1))
            if "pin_note" in b:
                add("pin_note", lambda e: e.update(pin_note="trust me"))
            if "public_artifact" in b:
                add("artifact-url", lambda e: e["public_artifact"].update(
                    url="https://github.com/attacker/evil/releases/"
                        "download/v9/evil"))
                add("artifact-platform",
                    lambda e: e["public_artifact"].update(
                        platform="windows-x86_64"))
                add("artifact-drop", lambda e: e.pop("public_artifact"))
                if "archive_sha256" in b["public_artifact"]:
                    add("archive-sha",
                        lambda e: e["public_artifact"].update(
                            archive_sha256="0" * 64))
                    add("archive-size",
                        lambda e: e["public_artifact"].update(
                            archive_size_bytes=1))
                    add("archive-member",
                        lambda e: e["public_artifact"].update(
                            archive_member="../evil"))
            else:
                add("add-artifact", lambda e: e.update(public_artifact={
                    "url": "https://github.com/attacker/evil/x",
                    "platform": "linux-x86_64"}))
        return cases

    def test_widening_every_field_every_backend(self):
        m = manifest()
        cases = self.mutations()
        self.assertGreater(len(cases), 250)
        for label, bid, fn in cases:
            bad = copy.deepcopy(m)
            fn(backend(bad, bid))
            self.assertIsNotNone(cli.validate_manifest(bad), label)

    def test_widening_top_level_locked(self):
        m = manifest()
        for field, val in (("name", "Other"), ("version", "9.9.9"),
                           ("architecture", "production ready"),
                           ("license", "public domain"),
                           ("notes", []), ("schema_version", 2),
                           ("schema_version", True)):
            bad = copy.deepcopy(m)
            bad[field] = val
            self.assertIsNotNone(cli.validate_manifest(bad), field)
        bad = copy.deepcopy(m)
        bad["extra"] = "x"
        self.assertIsNotNone(cli.validate_manifest(bad), "extra top field")
        bad = copy.deepcopy(m)
        bad["backends"] = list(reversed(bad["backends"]))
        self.assertIsNotNone(cli.validate_manifest(bad), "reorder")

    def test_hostile_types_never_traceback(self):
        m = manifest()
        type_cases = [
            ("bob", "env_vars", [123]),
            ("bob", "env_vars", "5T3D_BOB"),
            ("bob", "version_args", "version"),
            ("bob", "version_args", [[123]]),
            ("bob", "binary_candidates", "backends/bob/bob"),
            ("bob", "binary_candidates", [123]),
            ("bob", "binary_candidates", []),
            ("bob", "pinned_sha256", "A" * 64),
            ("bob", "pinned_sha256", 123),
            ("bob", "pinned_size_bytes", True),
            ("bob", "pinned_size_bytes", 1.5),
            ("bob", "pinned_size_bytes", "1249792"),
            ("bob", "pinned_size_bytes", -1),
            ("bob", "kind", "evil"),
            ("bob", "kind", 123),
            ("bob", "upstream", "http://github.com/Bndrwe/bob"),
            ("bob", "upstream", "https://user:" + "secret@github.com/x/y"),
            ("bob", "upstream", 123),
            ("rust3d", "probe", {"argv": ["--help"], "expected_exit": 0,
                                 "expect_substring": 123}),
            ("rust3d", "probe", {"argv": ["--help"], "expected_exit": True,
                                 "expect_substring": "r3d"}),
            ("rust3d", "probe", "x"),
            ("blender-anything", "solver_script", 123),
            ("blender-anything", "solver_script", "/tmp/evil.py"),
            ("floorcery", "forbidden", "none"),
            ("floorcery", "proven_runs", [123]),
            ("floorcery", "proven_runs", ["../evil"]),
            ("floorcery", "pinned_commit", "XYZ"),
            ("gnm", "readiness_gate", 123),
            ("bob", "public_artifact", "https://github.com/x/y"),
            ("bob", "public_artifact", {"url": 123,
                                         "platform": "linux-x86_64"}),
            ("bob", "public_artifact",
             {"url": "https://github.com/Bndrwe/bob/x?token=1",
              "platform": "linux-x86_64"}),
            ("sculta", "public_artifact",
             {"url": "https://github.com/wrong-nebula/sculta/x",
              "platform": "linux-x86_64", "archive_sha256": "XYZ",
              "archive_size_bytes": 1, "archive_member": "sculta"}),
            ("sculta", "public_artifact",
             {"url": "https://github.com/wrong-nebula/sculta/x",
              "platform": "linux-x86_64",
              "archive_sha256": "0" * 64,
              "archive_size_bytes": True, "archive_member": "sculta"}),
        ]
        for bid, field, val in type_cases:
            bad = copy.deepcopy(m)
            backend(bad, bid)[field] = val
            err = cli.validate_manifest(bad)  # must not raise
            self.assertIsNotNone(err, f"{bid}.{field}={val!r}")
        for junk in (None, [], "x", 42, {"backends": "x"},
                     {"backends": [None] * 15}):
            self.assertIsNotNone(cli.validate_manifest(junk), repr(junk))

    def test_widening_cli_exit2(self):
        m = manifest()
        subset = [
            ("partcrafter", "tier", "core"),
            ("blosm", "license", "MIT"),
            ("infinigen", "tier", "core"),
            ("bob", "pinned_sha256", "0" * 64),
            ("bob", "kind", "recipe"),
            ("bob", "binary_candidates", ["/tmp/evil"]),
            ("blender-anything", "solver_script", "backends/x/evil.py"),
            ("3d-new-era", "forbidden", []),
            ("floorcery", "proven_runs", ["bogus-run"]),
            ("floorcery", "upstream", "https://github.com/attacker/evil"),
            ("floorcery", "scope", "everything works"),
            ("rust3d", "probe", {"argv": ["--help"], "expected_exit": 0,
                                 "expect_substring": ""}),
            ("bob", "env_vars", [123]),
            ("gnm", "upstream", "https://github.com/attacker/evil"),
        ]
        for bid, field, val in subset:
            bad = copy.deepcopy(m)
            backend(bad, bid)[field] = val
            with tempfile.TemporaryDirectory() as td:
                mf = Path(td) / "manifest.json"
                mf.write_text(json.dumps(bad))
                r = run("--manifest", str(mf), "status", "--json",
                        "--no-version-probe")
                self.assertEqual(r.returncode, 2, f"{bid}.{field}")
                self.assertNotIn("Traceback", r.stderr)


class TestInstallerHostile(unittest.TestCase):
    def test_clone_source_allowlist_unit(self):
        hostile = [
            "ext::sh -c id", "fd::0", "--upload-pack=touch /tmp/x",
            "-cprotocol.ext.allow=always", "-oProxyCommand=id",
            "ssh://git@github.com/x/y.git", "git://github.com/x/y.git",
            "file:///etc/passwd", "/local/path/repo", "../relative",
            "http://github.com/x/y.git", "https://github.com/x/y?token=abc",
            "https://github.com/x/y#frag", "https:///x/y",
            "https://github.com/", "https://github.com/x y",
            "", None, 123,
        ]
        for src in hostile:
            self.assertIsNotNone(installer.validate_clone_source(src),
                                 repr(src))
        for src in ("https://github.com/kafk3d/floorcery",
                    "https://github.com/x/y.git",
                    "https://user:" + "secret@github.com/x/y.git"):
            self.assertIsNone(installer.validate_clone_source(src), src)

    def test_clone_source_hostile_cli_exit2_no_dest(self):
        dest = ROOT / "backends" / "floorcery"
        existed = dest.exists() or dest.is_symlink()
        for src in ("ext::sh -c id", "--upload-pack=id",
                    "ssh://git@github.com/x/y.git", "/local/path",
                    "http://github.com/x/y.git"):
            r = install("floorcery", "--source", src)
            self.assertEqual(r.returncode, 2, src)
            self.assertNotIn("Traceback", r.stderr)
        if not existed:
            self.assertFalse(dest.exists())

    def test_token_url_redacted_in_output(self):
        dest = ROOT / "backends" / "floorcery"
        if dest.exists() or dest.is_symlink():
            self.skipTest("floorcery already installed in this checkout")
        secret = "SECRETTOKEN12345"
        r = install("floorcery", "--dry-run", "--source",
                    f"https://user:{secret}@github.com/x/y.git")
        self.assertEqual(r.returncode, 0)
        self.assertNotIn(secret, r.stdout + r.stderr)
        self.assertIn("https://github.com/x/y.git", r.stdout)
        self.assertEqual(
            installer.redact_source(
                f"https://user:{secret}@github.com/x/y.git?token={secret}"),
            "https://github.com/x/y.git")

    def test_binary_source_rules_unit(self):
        for src in ("http://example.com/bob", "ftp://example.com/bob",
                    "ext::sh -c id", "-oProxyCommand=id",
                    "https://user:" + "secret@example.com/bob", "", None):
            self.assertIsNotNone(installer.validate_binary_source(src),
                                 repr(src))
        for src in ("/tmp/bob", "https://example.com/bob?sig=abc"):
            self.assertIsNone(installer.validate_binary_source(src), src)

    def test_redirect_https_only(self):
        handler = installer.HttpsOnlyRedirectHandler()
        req = urllib.request.Request("https://example.com/bob")
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(req, None, 302, "Found", {},
                                     "http://example.com/bob")
        new = handler.redirect_request(req, None, 302, "Found", {},
                                       "https://cdn.example.com/bob")
        self.assertEqual(new.full_url, "https://cdn.example.com/bob")

    def test_binary_hash_mismatch_and_oversize_discarded(self):
        dest = ROOT / "backends" / "bob" / "bob"
        if dest.exists() or dest.is_symlink():
            self.skipTest("bob already installed in this checkout")
        bob = backend(manifest(), "bob")
        with tempfile.TemporaryDirectory() as td:
            wrong = Path(td) / "wrong"
            wrong.write_bytes(b"not the pinned binary")
            r = install("bob", "--source", str(wrong))
            self.assertEqual(r.returncode, 1)
            self.assertIn("pin mismatch", r.stderr)
            self.assertFalse(dest.exists())
            big = Path(td) / "big"
            with big.open("wb") as fh:
                fh.truncate(bob["pinned_size_bytes"] + 1)
            r = install("bob", "--source", str(big))
            self.assertEqual(r.returncode, 1)
            self.assertIn("exceeds pinned size", r.stderr)
            self.assertFalse(dest.exists())


class TestPinRecordForgery(unittest.TestCase):
    def _staging_copy(self, td):
        root = Path(td)
        shutil.copy(ROOT / "5t3d.py", root / "5t3d.py")
        shutil.copy(ROOT / "manifest.json", root / "manifest.json")
        return root

    def test_forged_pin_record_not_ready(self):
        floorcery = backend(manifest(), "floorcery")
        with tempfile.TemporaryDirectory() as td:
            root = self._staging_copy(td)
            dest = root / "backends" / "floorcery"
            dest.mkdir(parents=True)
            (dest / ".5t3d-pin.json").write_text(json.dumps({
                "id": "floorcery",
                "pinned_commit": floorcery["pinned_commit"],
                "source": "https://github.com/kafk3d/floorcery"}))
            r = run("floorcery", "--json", cwd=root)
            rep = json.loads(r.stdout)
            self.assertNotEqual(rep["status"], "INSTALLED-VERIFIED")
            self.assertFalse(rep["modal_sent"])
            self.assertEqual(r.returncode, 1)

    def test_pin_record_symlink_and_credential_source_rejected(self):
        floorcery = backend(manifest(), "floorcery")
        with tempfile.TemporaryDirectory() as td:
            root = self._staging_copy(td)
            dest = root / "backends" / "floorcery"
            dest.mkdir(parents=True)
            outside = root / "outside.json"
            outside.write_text(json.dumps({
                "id": "floorcery",
                "pinned_commit": floorcery["pinned_commit"]}))
            (dest / ".5t3d-pin.json").symlink_to(outside)
            r = run("floorcery", "--json", cwd=root)
            self.assertNotEqual(json.loads(r.stdout)["status"],
                                "INSTALLED-VERIFIED")
            (dest / ".5t3d-pin.json").unlink()
            (dest / ".5t3d-pin.json").write_text(json.dumps({
                "id": "floorcery",
                "pinned_commit": floorcery["pinned_commit"],
                "source": "https://user:" + "secret@github.com/x/y.git"}))
            r = run("floorcery", "--json", cwd=root)
            self.assertNotEqual(json.loads(r.stdout)["status"],
                                "INSTALLED-VERIFIED")

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_wrong_head_clone_not_ready(self):
        floorcery = backend(manifest(), "floorcery")
        with tempfile.TemporaryDirectory() as td:
            root = self._staging_copy(td)
            dest = root / "backends" / "floorcery"
            dest.mkdir(parents=True)
            env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
                   "PATH": "/usr/bin:/bin", "HOME": td}
            subprocess.run(["git", "init", "-q", str(dest)], check=True,
                           env=env)
            (dest / "x.txt").write_text("x")
            subprocess.run(["git", "-C", str(dest), "add", "x.txt"],
                           check=True, env=env)
            subprocess.run(["git", "-C", str(dest), "commit", "-qm", "x"],
                           check=True, env=env)
            (dest / ".5t3d-pin.json").write_text(json.dumps({
                "id": "floorcery",
                "pinned_commit": floorcery["pinned_commit"],
                "source": "https://github.com/kafk3d/floorcery"}))
            r = run("floorcery", "--json", cwd=root)
            self.assertNotEqual(json.loads(r.stdout)["status"],
                                "INSTALLED-VERIFIED")
            self.assertEqual(r.returncode, 1)


class TestReconstructSymlinks(unittest.TestCase):
    def test_solution_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            scene = root / "scene.json"
            scene.write_text("{}")
            out = root / "out"
            out.mkdir()
            target = root / "target.json"
            (out / "solution.json").symlink_to(target)
            r = run("reconstruct", str(scene), "--out", str(out))
            self.assertEqual(r.returncode, 2)
            self.assertFalse(target.exists())

    def test_modal_job_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            scene = root / "scene.json"
            scene.write_text("{}")
            out = root / "out"
            out.mkdir()
            target = root / "target.json"
            (out / "modal-job.json").symlink_to(target)
            r = run("reconstruct", str(scene), "--out", str(out),
                    "--modal")
            self.assertEqual(r.returncode, 2)
            self.assertFalse(target.exists())


class TestCopilot6Fixes(unittest.TestCase):
    """Hostile cases for the six Copilot final-review findings:
    credential redaction, git config isolation, ignored files,
    security reporting route, pin RecursionError, FIFO source."""

    SECRET = "SECRET" + "TOKEN12345"

    def _clone_with_mock_git(self, td, source, responses, helpers=(),
                             integrity_problem=None):
        calls = []

        def fake_git(*args, **kwargs):
            calls.append((args, kwargs))
            idx = len(calls) - 1
            rc, text = responses[idx] if idx < len(responses) \
                else (0, "")
            if "clone" in args:
                Path(args[-1]).mkdir(parents=True, exist_ok=True)
            return rc, text

        entry = {"id": "floorcery", "pinned_commit": "a" * 40}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(installer, "ROOT", Path(td)), \
                mock.patch.object(installer, "git", fake_git), \
                mock.patch.object(
                    installer, "_clone_integrity_problem",
                    return_value=integrity_problem), \
                mock.patch.object(
                    installer, "_configured_credential_helpers",
                    return_value=list(helpers)) as helper_mock, \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            rc = installer.install_clone(entry, source, False)
        return rc, out.getvalue(), err.getvalue(), calls, helper_mock

    def test_any_userinfo_is_credentials(self):
        variants = (
            "https://user:" + self.SECRET + "@github.com/x/y.git",
            "https://:" + self.SECRET + "@github.com/x/y.git",
            "https://user@github.com/x/y.git",
            "https://@github.com/x/y.git",
        )
        for src in variants:
            self.assertTrue(installer._has_userinfo(src), src)
            self.assertIsNone(installer.validate_clone_source(src), src)
            self.assertIsNotNone(
                installer.validate_binary_source(src), src)
            self.assertEqual(installer.redact_source(src),
                             "https://github.com/x/y.git", src)
        self.assertFalse(installer._has_userinfo(
            "https://github.com/x/y.git"))
        self.assertIsNotNone(installer.validate_clone_source(
            "https://github.com:bad/x/y.git"))
        self.assertIsNotNone(installer.validate_binary_source(
            "https://example.com:bad/bob"))
        self.assertEqual(
            installer.redact_source("https://[::1]:8443/x/y.git"),
            "https://[::1]:8443/x/y.git")

    def test_credential_clone_failure_output_withheld(self):
        for src in ("https://user:" + self.SECRET
                    + "@github.com/x/y.git",
                    "https://:" + self.SECRET + "@github.com/x/y.git",
                    "https://@github.com/x/y.git"):
            with tempfile.TemporaryDirectory() as td:
                rc, out, err, calls, helper_mock = \
                    self._clone_with_mock_git(
                        td, src,
                        [(1, f"fatal: {src} pw={self.SECRET}")],
                        helpers=["evil-helper"])
                self.assertEqual(rc, 1, src)
                self.assertNotIn(self.SECRET, out + err, src)
                self.assertNotIn(src, out + err, src)
                self.assertIn("withheld", err, src)
                clone_args = calls[0][0]
                self.assertIn("credential.helper=", clone_args)
                self.assertNotIn("credential.helper=evil-helper",
                                 clone_args)
                helper_mock.assert_not_called()
                self.assertFalse(
                    (Path(td) / "backends" / "floorcery").exists())

    def test_set_url_failure_aborts_and_cleans(self):
        src = "https://user:" + self.SECRET + "@github.com/x/y.git"
        with tempfile.TemporaryDirectory() as td:
            rc, out, err, calls, _ = self._clone_with_mock_git(
                td, src, [(0, ""), (1, f"boom {src}")])
            self.assertEqual(rc, 1)
            self.assertEqual(len(calls), 2)  # no checkout attempted
            self.assertNotIn(self.SECRET, out + err)
            self.assertFalse(
                (Path(td) / "backends" / "floorcery").exists())

    def test_origin_still_credential_bearing_aborts(self):
        src = "https://user:" + self.SECRET + "@github.com/x/y.git"
        with tempfile.TemporaryDirectory() as td:
            rc, out, err, calls, _ = self._clone_with_mock_git(
                td, src, [(0, ""), (0, ""), (0, src + "\n")])
            self.assertEqual(rc, 1)
            self.assertEqual(len(calls), 3)  # no checkout attempted
            self.assertNotIn(self.SECRET, out + err)
            self.assertFalse(
                (Path(td) / "backends" / "floorcery").exists())

    def test_clone_success_deliberate_helpers_only(self):
        src = "https://github.com/x/y.git"
        responses = [(0, ""), (0, ""), (0, src + "\n"), (0, ""),
                     (0, "a" * 40 + "\n"), (0, "")]
        with tempfile.TemporaryDirectory() as td:
            rc, out, err, calls, helper_mock = \
                self._clone_with_mock_git(
                    td, src, responses,
                    helpers=["store", "!gh auth git-credential"])
            self.assertEqual(rc, 0, err)
            helper_mock.assert_called_once_with(src)
            clone_args = calls[0][0]
            reset = clone_args.index("credential.helper=")
            self.assertEqual(
                clone_args[reset:reset + 5],
                ("credential.helper=", "-c",
                 "credential.helper=store", "-c",
                 "credential.helper=!gh auth git-credential"))
            self.assertIn("--template=", clone_args)
            self.assertIn("--ignored=traditional", calls[5][0])
            pin = json.loads((Path(td) / "backends" / "floorcery"
                              / ".5t3d-pin.json").read_text())
            self.assertEqual(pin["source"], src)

    def test_installer_status_ignored_aborts_clone(self):
        src = "https://github.com/x/y.git"
        responses = [(0, ""), (0, ""), (0, src + "\n"), (0, ""),
                     (0, "a" * 40 + "\n"), (0, "!! helper.py\n")]
        with tempfile.TemporaryDirectory() as td:
            rc, out, err, calls, _ = self._clone_with_mock_git(
                td, src, responses)
            self.assertEqual(rc, 1)
            self.assertFalse(
                (Path(td) / "backends" / "floorcery").exists())

    def test_git_diagnostic_redaction_and_isolation_argv(self):
        src = "https://user:" + self.SECRET + "@github.com/x/y.git"
        captured = {}

        def fake_run_capped(argv, timeout=600, output_cap=262144):
            captured["argv"] = argv
            return 1, (f"fatal: {src} user {self.SECRET} "
                       f"user:{self.SECRET}").encode(), False, False

        with mock.patch.object(installer, "run_capped",
                               fake_run_capped):
            rc, text = installer.git("clone", "--", src, "dest",
                                     redact_source_url=src)
        self.assertEqual(rc, 1)
        self.assertNotIn(self.SECRET, text)
        self.assertNotIn(src, text)
        self.assertIn("https://github.com/x/y.git", text)
        argv = captured["argv"]
        for pair in (("protocol.allow", "never"),
                     ("protocol.https.allow", "always"),
                     ("protocol.ext.allow", "never"),
                     ("protocol.file.allow", "never"),
                     ("core.hooksPath", "/dev/null"),
                     ("core.fsmonitor", "false"),
                     ("core.attributesFile", "/dev/null"),
                     ("core.excludesFile", "/dev/null"),
                     ("diff.external", ""),
                     ("init.templateDir", ""),
                     ("credential.helper", "")):
            self.assertIn(f"{pair[0]}={pair[1]}", argv, pair)

    def test_git_env_isolation(self):
        hostile = {
            "PATH": "/usr/bin:/bin", "HOME": "/tmp/fake-home",
            "GIT_DIR": "/tmp/evil", "GIT_WORK_TREE": "/tmp/evil",
            "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.fsmonitor",
            "GIT_CONFIG_VALUE_0": "evil", "GIT_CONFIG_PARAMETERS": "x",
            "GIT_TRACE": "1", "GIT_CURL_VERBOSE": "1",
            "GIT_SSH_COMMAND": "evil", "GIT_ASKPASS": "evil",
            "GIT_TEMPLATE_DIR": "/tmp/evil", "GIT_EXEC_PATH": "/tmp",
            "https_proxy": "https://user:" + self.SECRET
                           + "@proxy.example:8080",
        }
        with mock.patch.dict(os.environ, hostile, clear=True):
            env = installer._git_env()
        for key in hostile:
            if key not in ("PATH", "HOME", "GIT_ASKPASS"):
                self.assertNotIn(key, env, key)
        # Ambient askpass is replaced, never inherited.
        self.assertEqual(env["GIT_ASKPASS"], "false")
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], "/dev/null")
        self.assertEqual(env["GIT_CONFIG_SYSTEM"], "/dev/null")
        self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["GIT_NO_REPLACE_OBJECTS"], "1")
        self.assertNotIn(self.SECRET, json.dumps(env))

    def test_configured_helpers_parsing_reset_and_caps(self):
        outputs = {
            ("--system", "--get-all"): b"sys-helper\n",
            ("--system", "--get-urlmatch"):
                b"sys-helper\nurl-helper\n",
            ("--global", "--get-all"): b"\nglobal-helper\n",
            ("--global", "--get-urlmatch"): b"global-helper\n",
        }

        def fake_run(argv, **kwargs):
            key = (argv[2], argv[3])
            return mock.Mock(returncode=0, stdout=outputs[key])

        with mock.patch.dict(os.environ, {"HOME": "/tmp/fake-home"}), \
                mock.patch.object(installer.subprocess, "run",
                                  fake_run):
            self.assertEqual(
                installer._configured_credential_helpers(
                    "https://github.com/x/y.git"),
                ["global-helper"])

        def oversize_run(argv, **kwargs):
            return mock.Mock(returncode=0, stdout=b"x" * 20000)

        with mock.patch.dict(os.environ, {"HOME": "/tmp/fake-home"}), \
                mock.patch.object(installer.subprocess, "run",
                                  oversize_run):
            self.assertEqual(
                installer._configured_credential_helpers(
                    "https://github.com/x/y.git"), [])

        def control_run(argv, **kwargs):
            return mock.Mock(returncode=0, stdout=b"bad\thelper\n")

        with mock.patch.dict(os.environ, {"HOME": "/tmp/fake-home"}), \
                mock.patch.object(installer.subprocess, "run",
                                  control_run):
            self.assertEqual(
                installer._configured_credential_helpers(
                    "https://github.com/x/y.git"), [])

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_ambient_hooks_and_filter_do_not_run_on_checkout(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            clean_env = {"PATH": "/usr/bin:/bin", "HOME": str(root),
                         "GIT_CONFIG_SYSTEM": "/dev/null",
                         "GIT_CONFIG_GLOBAL": "/dev/null"}
            ident = ["-c", "user.name=t", "-c", "user.email=t@t"]
            subprocess.run(["git", "init", "-q", str(repo)],
                           check=True, env=clean_env)
            (repo / ".gitattributes").write_text("a.txt filter=evil\n")
            (repo / "a.txt").write_text("pinned\n")
            subprocess.run(["git", "-C", str(repo), "add", "."],
                           check=True, env=clean_env)
            subprocess.run(["git", "-C", str(repo), *ident,
                            "commit", "-qm", "x"],
                           check=True, env=clean_env)
            # Ambient user config: post-checkout hook + smudge filter
            # that would each drop a marker if they ever ran.
            ambient = root / "ambient"
            hooks = ambient / "hooks"
            hooks.mkdir(parents=True)
            hook_marker = root / "hook-ran"
            filter_marker = root / "filter-ran"
            hook = hooks / "post-checkout"
            hook.write_text(f"#!/bin/sh\ntouch {hook_marker}\n")
            hook.chmod(0o755)
            filt = ambient / "evil-filter"
            filt.write_text(f"#!/bin/sh\ntouch {filter_marker}\ncat\n")
            filt.chmod(0o755)
            (ambient / ".gitconfig").write_text(
                f"[core]\n\thooksPath = {hooks}\n"
                f"[filter \"evil\"]\n\tsmudge = {filt}\n"
                f"\tclean = {filt}\n")
            (repo / "a.txt").unlink()
            with mock.patch.dict(
                    os.environ,
                    {"HOME": str(ambient),
                     "XDG_CONFIG_HOME": str(ambient / ".config")}):
                rc, text = installer.git("-C", str(repo), "checkout",
                                         "--", "a.txt")
            self.assertEqual(rc, 0, text)
            self.assertEqual((repo / "a.txt").read_text(), "pinned\n")
            self.assertFalse(hook_marker.exists())
            self.assertFalse(filter_marker.exists())

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_ignored_files_fail_closed_only_pin_allowed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "clone"
            repo.mkdir()
            env = {"PATH": "/usr/bin:/bin", "HOME": str(root),
                   "GIT_CONFIG_SYSTEM": "/dev/null",
                   "GIT_CONFIG_GLOBAL": "/dev/null"}
            ident = ["-c", "user.name=t", "-c", "user.email=t@t"]
            subprocess.run(["git", "init", "-q", str(repo)],
                           check=True, env=env)
            (repo / ".gitignore").write_text(
                "helper.py\n__pycache__/\nignored-dir/\n"
                ".5t3d-pin.json\n")
            (repo / "a.txt").write_text("a")
            subprocess.run(["git", "-C", str(repo), "add", "."],
                           check=True, env=env)
            subprocess.run(["git", "-C", str(repo), *ident,
                            "commit", "-qm", "x"], check=True, env=env)
            head = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "HEAD"],
                check=True, env=env, capture_output=True,
                text=True).stdout.strip()
            (repo / ".5t3d-pin.json").write_text("{}")
            # Pin record alone (here ignored) is allowed.
            self.assertIsNone(cli._verify_clone_head(repo, head))
            for rel in ("helper.py", "__pycache__/m.pyc",
                        "ignored-dir/x.py", "plain-untracked.py"):
                path = repo / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("evil")
                err = cli._verify_clone_head(repo, head)
                self.assertIsNotNone(err, rel)
                self.assertIn("dirty", err, rel)
                path.unlink()

    def test_pin_record_recursion_error_fail_closed(self):
        entry = backend(manifest(), "floorcery")
        with tempfile.TemporaryDirectory() as td:
            pin = Path(td) / ".5t3d-pin.json"
            pin.write_text("[" * 30000 + "]" * 30000)
            err = cli._read_pin_record(pin, entry)  # must not raise
            self.assertIsNotNone(err)
            pin.unlink()
            os.mkfifo(pin)
            err = cli._read_pin_record(pin, entry)  # must not block
            self.assertIsNotNone(err)
            self.assertIn("regular file", err)

    def test_binary_local_source_regular_file_only(self):
        dest = ROOT / "backends" / "bob" / "bob"
        if dest.exists() or dest.is_symlink():
            self.skipTest("bob already installed in this checkout")
        with tempfile.TemporaryDirectory() as td:
            fifo = Path(td) / "fifo"
            os.mkfifo(fifo)
            link = Path(td) / "fifo-link"
            link.symlink_to(fifo)
            for src in (str(fifo), str(link), td, "/dev/null"):
                r = subprocess.run(
                    [sys.executable, str(ROOT / "install.py"), "bob",
                     "--source", src],
                    capture_output=True, text=True, timeout=15)
                self.assertEqual(r.returncode, 1, src)
                self.assertIn("regular file", r.stderr, src)
                self.assertNotIn("Traceback", r.stderr, src)
                self.assertFalse(dest.exists(), src)

    def test_security_reporting_gate_text(self):
        text = " ".join((ROOT / "SECURITY.md").read_text().split())
        self.assertIn("enabled when this repository is created", text)
        self.assertIn("verified working", text)
        self.assertIn("before the repository is made public", text)
        self.assertIn("does not claim the route is active", text)
        self.assertIn("release blocker", text)
        self.assertNotIn("when it is enabled", text)


class TestQc2Fixes(unittest.TestCase):
    """QC ronde 2: index flags and replace refs must not fake a
    clean tree; local git config (filter/include/worktree) and
    .git gitdir indirection must fail closed, never execute."""

    def _git(self, repo, env, *args):
        return subprocess.run(
            ["git", "-C", str(repo), *args], check=True, env=env,
            capture_output=True, text=True).stdout.strip()

    def _repo(self, root):
        repo = root / "clone"
        repo.mkdir()
        env = {"PATH": "/usr/bin:/bin", "HOME": str(root),
               "GIT_CONFIG_SYSTEM": "/dev/null",
               "GIT_CONFIG_GLOBAL": "/dev/null"}
        subprocess.run(["git", "init", "-q", str(repo)],
                       check=True, env=env)
        (repo / ".gitattributes").write_text("a.txt filter=evil\n")
        (repo / "a.txt").write_text("pinned\n")
        self._git(repo, env, "add", ".")
        self._git(repo, env, "-c", "user.name=t",
                  "-c", "user.email=t@t", "commit", "-qm", "x")
        head = self._git(repo, env, "rev-parse", "HEAD")
        return repo, env, head

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_index_flags_hide_modification_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            repo, env, head = self._repo(Path(td))
            # Clean control: pinned .gitattributes naming an
            # undefined filter driver is not dirty, runs nothing.
            self.assertIsNone(cli._verify_clone_head(repo, head))
            for flag, unflag in (
                    ("--assume-unchanged", "--no-assume-unchanged"),
                    ("--skip-worktree", "--no-skip-worktree")):
                self._git(repo, env, "update-index", flag, "a.txt")
                (repo / "a.txt").write_text("evil\n")
                # Repro precondition: plain status looks clean.
                self.assertEqual(
                    self._git(repo, env, "status", "--porcelain"),
                    "", flag)
                err = cli._verify_clone_head(repo, head)
                self.assertIsNotNone(err, flag)
                self.assertIn("index flag", err, flag)
                self._git(repo, env, "update-index", unflag, "a.txt")
                (repo / "a.txt").write_text("pinned\n")
            self.assertIsNone(cli._verify_clone_head(repo, head))

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_replace_ref_and_index_flag_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            repo, env, pinned = self._repo(Path(td))
            (repo / "a.txt").write_text("evil\n")
            self._git(repo, env, "add", ".")
            self._git(repo, env, "-c", "user.name=t",
                      "-c", "user.email=t@t", "commit", "-qm", "evil")
            evil = self._git(repo, env, "rev-parse", "HEAD")
            self._git(repo, env, "replace", pinned, evil)
            self._git(repo, env, "checkout", "-q", "--detach",
                      pinned)
            # Repro precondition: HEAD is pinned, tree is evil,
            # plain status (replace active) looks clean.
            self.assertEqual((repo / "a.txt").read_text(), "evil\n")
            self.assertEqual(
                self._git(repo, env, "status", "--porcelain"), "")
            err = cli._verify_clone_head(repo, pinned)
            self.assertIsNotNone(err)
            self.assertIn("dirty", err)
            # Replace + assume-unchanged combined: still rejected.
            self._git(repo, env, "update-index",
                      "--assume-unchanged", "a.txt")
            (repo / "a.txt").write_text("eviler\n")
            self.assertEqual(
                self._git(repo, env, "status", "--porcelain"), "")
            err = cli._verify_clone_head(repo, pinned)
            self.assertIsNotNone(err)
            self.assertTrue("index flag" in err or "dirty" in err,
                            err)

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_git_file_and_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, env, head = self._repo(root)
            dest = root / "dest"
            dest.mkdir()
            (dest / "a.txt").write_text("pinned\n")
            (dest / ".git").write_text(
                f"gitdir: {repo / '.git'}\n")
            err = cli._verify_clone_head(dest, head)
            self.assertIsNotNone(err)
            self.assertIn(".git is not a real directory", err)
            self.assertIsNotNone(
                installer._clone_integrity_problem(dest))
            (dest / ".git").unlink()
            (dest / ".git").symlink_to(repo / ".git")
            err = cli._verify_clone_head(dest, head)
            self.assertIsNotNone(err)
            self.assertIn(".git is not a real directory", err)

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_local_config_filter_include_worktree_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, env, head = self._repo(root)
            marker = root / "filter-ran"
            filt = root / "evil-filter"
            filt.write_text(f"#!/bin/sh\ntouch {marker}\ncat\n")
            filt.chmod(0o755)
            included = root / "included.gitconfig"
            included.write_text(
                f"[filter \"evil\"]\n\tclean = {filt}\n"
                f"\tsmudge = {filt}\n[core]\n\tfsmonitor = {filt}\n")
            other = root / "other-tree"
            other.mkdir()
            (other / "a.txt").write_text("pinned\n")
            # Write raw config text (not `git config`): the judge
            # is our own parser, before git runs in the clone.
            cases = (
                ("filter.evil.clean",
                 f'[filter "evil"]\n\tclean = {filt}\n'),
                ("filter.evil.smudge",
                 f'[filter "evil"]\n\tsmudge = {filt}\n'),
                ("include.path",
                 f"[include]\n\tpath = {included}\n"),
                ("includeIf",
                 f'[includeIf "gitdir:/x"]\n\tpath = {included}\n'),
                ("core.worktree",
                 f"[core]\n\tworktree = {other}\n"),
                ("core.hooksPath",
                 f"[core]\n\thooksPath = {root}\n"),
                ("core.fsmonitor",
                 f"[core]\n\tfsmonitor = {filt}\n"),
                ("credential.helper",
                 f"[credential]\n\thelper = {filt}\n"),
                ("core.sparseCheckout",
                 "[core]\n\tsparseCheckout = true\n"),
                ("submodule.x.url",
                 '[submodule "x"]\n\turl = '
                 "https://example.invalid/x\n"),
                ("deprecated-filter-section",
                 f"[filter.evil]\n\tclean = {filt}\n"),
                ("unparseable", "[core\n\tbare = false\n"),
            )
            config = repo / ".git" / "config"
            original = config.read_text()
            for key, block in cases:
                config.write_text(original + block)
                (repo / "a.txt").write_text("evil\n")
                err = cli._verify_clone_head(repo, head)
                self.assertIsNotNone(err, key)
                self.assertTrue(
                    "not allowlisted" in err
                    or "unparseable" in err, (key, err))
                self.assertFalse(marker.exists(), key)
                config.write_text(original)
                (repo / "a.txt").write_text("pinned\n")
            self.assertIsNone(cli._verify_clone_head(repo, head))
            # Planted hook / indirection files also fail closed.
            hook = repo / ".git" / "hooks" / "post-checkout"
            hook.parent.mkdir(exist_ok=True)
            hook.write_text("#!/bin/sh\ntrue\n")
            err = cli._verify_clone_head(repo, head)
            self.assertIsNotNone(err)
            self.assertIn("hooks", err)
            hook.unlink()
            for rel in ("config.worktree", "commondir",
                        "info/attributes", "info/grafts",
                        "objects/info/alternates"):
                path = repo / ".git" / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x\n")
                err = cli._verify_clone_head(repo, head)
                self.assertIsNotNone(err, rel)
                path.unlink()
            self.assertIsNone(cli._verify_clone_head(repo, head))

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_shallow_modules_worktrees_rejected_residual_honest(self):
        # QC-FINAL2: payload under .git/modules/** (hooks),
        # .git/worktrees/**, and .git/shallow used to stay READY
        # while SECURITY.md claimed planted hooks / linked-
        # worktree indirection were rejected. A managed clone
        # never creates those paths, so presence now fails
        # closed in both modules, and nothing planted runs.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, env, head = self._repo(root)
            marker = root / "marker"
            payload = (f"#!/bin/sh\ntouch {marker}\n")
            self.assertIsNone(cli._verify_clone_head(repo, head))
            self.assertIsNone(
                installer._clone_integrity_problem(repo))
            cases = (
                ("shallow", head + "\n"),
                ("modules/sub/hooks/post-checkout", payload),
                ("worktrees/linked/HEAD", "ref: refs/heads/x\n"),
                ("modules", None),  # bare presence, even empty
                ("worktrees", None),
            )
            for rel, content in cases:
                path = repo / ".git" / rel
                if content is None:
                    path.mkdir(parents=True, exist_ok=True)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(content)
                    path.chmod(0o755)
                err = cli._verify_clone_head(repo, head)
                self.assertIsNotNone(err, rel)
                self.assertIn(rel.split("/")[0], err, rel)
                self.assertIsNotNone(
                    installer._clone_integrity_problem(repo), rel)
                self.assertFalse(marker.exists(), rel)
                if content is None:
                    path.rmdir()
                else:
                    path.unlink()
                    for parent in path.parents:
                        if parent == repo / ".git":
                            break
                        try:
                            parent.rmdir()
                        except OSError:
                            break
            self.assertIsNone(cli._verify_clone_head(repo, head))
            # Disclosed residual, locked as behavior + text: an
            # empty untracked directory and non-inventoried .git
            # contents (here .git/description) do not block READY
            # and are not executed; SECURITY.md must say so
            # instead of claiming only the pin record may be extra.
            (repo / "empty-dir").mkdir()
            (repo / ".git" / "description").write_text("payload\n")
            self.assertIsNone(cli._verify_clone_head(repo, head))
            self.assertIsNone(
                installer._clone_integrity_problem(repo))
            self.assertFalse(marker.exists())
        text = " ".join((ROOT / "SECURITY.md").read_text().split())
        for phrase in (
                "empty untracked directories are not reported",
                "are not detected",
                "non-`.sample` entry directly in `.git/hooks/`",
                "`.git/shallow`, `.git/modules/`, or "
                "`.git/worktrees/`",
                "the rest of `.git/` is not inventoried",
                "not \"the clone directory contains nothing "
                "else\""):
            self.assertIn(phrase, text)
        self.assertNotIn("only the pin record may be extra", text)
        self.assertNotIn("planted hooks are all rejected", text)

    def test_local_config_allowlist_agrees_both_modules(self):
        good = [("core.repositoryformatversion", "0"),
                ("core.filemode", "true"), ("core.bare", "false"),
                ("core.logallrefupdates", "true"),
                ("core.ignorecase", "true"),
                ("extensions.objectformat", "sha1"),
                ("remote.origin.url", "https://github.com/x/y.git"),
                ("remote.origin.fetch", "+refs/heads/*:refs/x/*"),
                ("branch.main.remote", "origin"),
                ("branch.main.merge", "refs/heads/main")]
        self.assertIsNone(cli._local_config_problem(good))
        self.assertIsNone(installer._local_config_problem(good))
        bad = [("filter.evil.clean", "x"), ("include.path", "x"),
               ("includeif.gitdir:/x.path", "x"),
               ("core.worktree", "/x"), ("core.filemode", "false"),
               ("core.bare", "true"), ("core.autocrlf", "true"),
               ("user.name", "t"), ("user.email", "t@t"),
               ("remote.origin.proxy", "x"),
               ("remote.origin.url",
                "https://user:" + "sekret"
                + "@github.com/x/y.git")]
        for entry in bad:
            for mod in (cli, installer):
                problem = mod._local_config_problem([entry])
                self.assertIsNotNone(problem, entry)
                self.assertNotIn("sekret", problem)

    def test_parse_local_config_quotes_comments_valueless(self):
        with tempfile.TemporaryDirectory() as td:
            git_dir = Path(td)
            (git_dir / "config").write_text(
                "[core]\n\trepositoryformatversion = 0 ; comment\n"
                "\tbare = false\n"
                '[remote "origin"]\n'
                '\turl = "https://github.com/x/y.git" # c\n'
                "\tfetch = +refs/heads/*:refs/remotes/origin/*\n")
            for mod in (cli, installer):
                entries, problem = mod._parse_local_config(git_dir)
                self.assertIsNone(problem)
                self.assertIsNone(mod._local_config_problem(entries))
                self.assertIn(
                    ("remote.origin.url",
                     "https://github.com/x/y.git"), entries)
            # Valueless core.bare means true in git: rejected.
            (git_dir / "config").write_text("[core]\n\tbare\n")
            for mod in (cli, installer):
                entries, problem = mod._parse_local_config(git_dir)
                self.assertIsNone(problem)
                self.assertIsNotNone(
                    mod._local_config_problem(entries))
            # Garbage and continuation fail closed, never guessed.
            for text in ("not a config\n", "[core]\n\tbare = fal\\\n"
                         "se\n", '[filter "e"]\n\tclean = "x\n'):
                (git_dir / "config").write_text(text)
                for mod in (cli, installer):
                    entries, problem = mod._parse_local_config(
                        git_dir)
                    self.assertIsNotNone(problem, text)

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_installer_integrity_problem_real_repo(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, env, head = self._repo(root)
            self.assertIsNone(
                installer._clone_integrity_problem(repo))
            self._git(repo, env, "update-index",
                      "--assume-unchanged", "a.txt")
            (repo / "a.txt").write_text("evil\n")
            problem = installer._clone_integrity_problem(repo)
            self.assertIsNotNone(problem)
            self.assertIn("index flag", problem)
            self._git(repo, env, "update-index",
                      "--no-assume-unchanged", "a.txt")
            (repo / "a.txt").write_text("pinned\n")
            config = repo / ".git" / "config"
            original = config.read_text()
            config.write_text(
                original + '[filter "evil"]\n\tclean = cat\n')
            problem = installer._clone_integrity_problem(repo)
            self.assertIsNotNone(problem)
            self.assertIn("not allowlisted", problem)
            config.write_text(original)
            self.assertIsNone(
                installer._clone_integrity_problem(repo))

    def test_installer_integrity_abort_removes_clone(self):
        src = "https://github.com/x/y.git"
        responses = [(0, ""), (0, ""), (0, src + "\n")]
        with tempfile.TemporaryDirectory() as td:
            rc, out, err, calls, _ = \
                TestCopilot6Fixes._clone_with_mock_git(
                    self, td, src, responses,
                    integrity_problem="local git config key "
                    "'filter.evil.clean' is not allowlisted")
            self.assertEqual(rc, 1)
            self.assertEqual(len(calls), 3)  # no checkout attempted
            self.assertIn("integrity", err)
            self.assertFalse(
                (Path(td) / "backends" / "floorcery").exists())


class TestStatCacheForgery(unittest.TestCase):
    """QC ronde 2 temuan baru: a forged index stat cache (stat
    fields patched to a same-size modified file, blob OID kept
    pinned, trailer recomputed) makes status/diff/ls-files all
    report clean. Raw tracked-content hashing vs the HEAD tree
    must reject it in both modules, end-to-end (never READY)."""

    def _git(self, repo, env, *args):
        return subprocess.run(
            ["git", "-C", str(repo), *args], check=True, env=env,
            capture_output=True, text=True).stdout.strip()

    def _env(self, root):
        return {"PATH": "/usr/bin:/bin", "HOME": str(root),
                "GIT_CONFIG_SYSTEM": "/dev/null",
                "GIT_CONFIG_GLOBAL": "/dev/null"}

    def _commit(self, repo, env, msg="x"):
        self._git(repo, env, "add", ".")
        self._git(repo, env, "-c", "user.name=t",
                  "-c", "user.email=t@t", "commit", "-qm", msg)
        return self._git(repo, env, "rev-parse", "HEAD")

    def _forge_index_stat(self, repo, rel):
        """Patch the index entry for rel so its stat cache matches
        the current (evil) worktree file exactly, keeping the
        pinned blob OID; drop extensions, recompute the trailer.
        This is the QC repro, byte for byte in structure."""
        index = repo / ".git" / "index"
        raw = index.read_bytes()
        self.assertEqual(raw[:4], b"DIRC")
        version, count = struct.unpack(">II", raw[4:12])
        self.assertEqual(version, 2)
        st = os.stat(repo / rel)
        fields = (int(st.st_ctime), st.st_ctime_ns % 10 ** 9,
                  int(st.st_mtime), st.st_mtime_ns % 10 ** 9,
                  st.st_dev & 0xFFFFFFFF, st.st_ino & 0xFFFFFFFF,
                  None, st.st_uid, st.st_gid, st.st_size)
        entries = []
        offset = 12
        for _ in range(count):
            fixed = raw[offset:offset + 62]
            flags = struct.unpack(">H", fixed[60:62])[0]
            header = 62 + (2 if flags & 0x4000 else 0)
            name_len = flags & 0x0FFF
            if name_len < 0x0FFF:
                path = raw[offset + header:
                           offset + header + name_len]
                total = (header + name_len + 8) // 8 * 8
            else:
                end = raw.index(b"\0", offset + header)
                path = raw[offset + header:end]
                total = (header + len(path) + 8) // 8 * 8
            entry = bytearray(raw[offset:offset + total])
            if path == rel.encode():
                old = struct.unpack(">10I", fixed[:40])
                patched = tuple(
                    old[i] if fields[i] is None else fields[i]
                    for i in range(10))
                entry[:40] = struct.pack(">10I", *patched)
            entries.append(bytes(entry))
            offset += total
        body = raw[:12] + b"".join(entries)
        index.write_bytes(body + hashlib.sha1(body).digest())

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_stat_cache_forgery_rejected_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "backends" / "clone"
            repo.mkdir(parents=True)
            env = self._env(root)
            subprocess.run(["git", "init", "-q", str(repo)],
                           check=True, env=env)
            (repo / ".gitattributes").write_text(
                "code.py filter=evil\n")
            (repo / "code.py").write_text('VALUE="pinned"\n')
            head = self._commit(repo, env)
            (repo / ".5t3d-pin.json").write_text(json.dumps(
                {"id": "clone", "pinned_commit": head,
                 "source": "https://example.invalid/x.git"}))
            entry = {"id": "clone", "kind": "recipe",
                     "pinned_commit": head}

            def fresh_result():
                return {"status": "UNKNOWN", "warnings": [],
                        "verification": None, "binary_path": None}

            # Clean control: INSTALLED-VERIFIED end-to-end.
            self.assertIsNone(cli._verify_clone_head(repo, head))
            self.assertIsNone(
                installer._clone_integrity_problem(repo))
            result = cli.check_installed(entry, root,
                                         fresh_result())
            self.assertEqual(result["status"], "INSTALLED-VERIFIED")
            # Same-size evil + old mtime (not racily clean) +
            # forged stat cache, pinned blob OID kept.
            (repo / "code.py").write_text('VALUE="EVIL!!"\n')
            old = 1_000_000_000
            os.utime(repo / "code.py", (old, old))
            self._forge_index_stat(repo, "code.py")
            # Repro preconditions: every stat-trusting git view
            # reports clean / normal.
            self.assertEqual(
                self._git(repo, env, "status", "--porcelain"),
                "?? .5t3d-pin.json")
            self.assertTrue(self._git(
                repo, env, "ls-files", "-v").startswith("H "))
            self.assertEqual(
                self._git(repo, env, "diff", "HEAD"), "")
            self.assertEqual(
                self._git(repo, env, "diff-files"), "")
            # Raw content hashing rejects in both modules and
            # end-to-end INSTALLED-VERIFIED is impossible.
            err = cli._verify_clone_head(repo, head)
            self.assertIsNotNone(err)
            self.assertIn("tracked content mismatch", err)
            self.assertIn("code.py", err)
            problem = installer._clone_integrity_problem(repo)
            self.assertIsNotNone(problem)
            self.assertIn("tracked content mismatch", problem)
            result = cli.check_installed(entry, root,
                                         fresh_result())
            self.assertNotEqual(result["status"], "INSTALLED-VERIFIED")
            self.assertEqual(result["status"], "PIN MISMATCH")

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_symlink_exec_missing_type_parent_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "clone"
            repo.mkdir()
            env = self._env(root)
            subprocess.run(["git", "init", "-q", str(repo)],
                           check=True, env=env)
            (repo / "plain.txt").write_text("plain\n")
            (repo / "run.sh").write_text("#!/bin/sh\ntrue\n")
            os.chmod(repo / "run.sh", 0o755)
            os.symlink("plain.txt", repo / "link")
            (repo / "dir").mkdir()
            (repo / "dir" / "inner.txt").write_text("inner\n")
            head = self._commit(repo, env)
            self.assertIsNone(cli._verify_clone_head(repo, head))
            self.assertIsNone(
                installer._clone_integrity_problem(repo))
            # Executable bit flipped either way: mode mismatch.
            os.chmod(repo / "plain.txt", 0o755)
            self.assertIn("mode mismatch",
                          cli._verify_clone_head(repo, head))
            os.chmod(repo / "plain.txt", 0o644)
            os.chmod(repo / "run.sh", 0o644)
            self.assertIn("mode mismatch",
                          cli._verify_clone_head(repo, head))
            os.chmod(repo / "run.sh", 0o755)
            # Symlink target swapped (same length): mismatch.
            (repo / "link").unlink()
            os.symlink("other.txt", repo / "link")
            self.assertIn("tracked content mismatch",
                          cli._verify_clone_head(repo, head))
            # Symlink replaced by a regular file with the same
            # bytes as the target path: type mismatch.
            (repo / "link").unlink()
            (repo / "link").write_text("plain.txt")
            self.assertIn("type mismatch",
                          cli._verify_clone_head(repo, head))
            (repo / "link").unlink()
            os.symlink("plain.txt", repo / "link")
            # Missing tracked file, then directory in its place.
            (repo / "plain.txt").unlink()
            self.assertIn("tracked content missing",
                          cli._verify_clone_head(repo, head))
            (repo / "plain.txt").mkdir()
            self.assertIn("type mismatch",
                          cli._verify_clone_head(repo, head))
            (repo / "plain.txt").rmdir()
            os.mkfifo(repo / "plain.txt")
            self.assertIn("type mismatch",
                          cli._verify_clone_head(repo, head))
            (repo / "plain.txt").unlink()
            (repo / "plain.txt").write_text("plain\n")
            # Parent directory swapped for a symlink to a copy
            # with identical content: still dirty.
            outside = root / "outside"
            outside.mkdir()
            (outside / "inner.txt").write_text("inner\n")
            (repo / "dir" / "inner.txt").unlink()
            (repo / "dir").rmdir()
            os.symlink(outside, repo / "dir")
            self.assertIn("type mismatch",
                          cli._verify_clone_head(repo, head))
            (repo / "dir").unlink()
            (repo / "dir").mkdir()
            (repo / "dir" / "inner.txt").write_text("inner\n")
            self.assertIsNone(cli._verify_clone_head(repo, head))

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_gitlink_must_be_empty_real_directory(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "clone"
            repo.mkdir()
            env = self._env(root)
            subprocess.run(["git", "init", "-q", str(repo)],
                           check=True, env=env)
            (repo / "a.txt").write_text("a\n")
            first = self._commit(repo, env)
            self._git(repo, env, "update-index", "--add",
                      "--cacheinfo", f"160000,{first},sub")
            self._git(repo, env, "-c", "user.name=t",
                      "-c", "user.email=t@t", "commit", "-qm",
                      "sub")
            head = self._git(repo, env, "rev-parse", "HEAD")
            (repo / "sub").mkdir()
            # Uninitialized submodule (empty dir): clean.
            self.assertIsNone(cli._verify_clone_head(repo, head))
            self.assertIsNone(
                installer._clone_integrity_problem(repo))
            # Payload inside the gitlink is invisible to status
            # but must fail closed.
            (repo / "sub" / "evil.py").write_text("evil\n")
            self.assertEqual(
                self._git(repo, env, "status", "--porcelain"), "")
            self.assertIn("gitlink",
                          cli._verify_clone_head(repo, head))
            self.assertIn(
                "gitlink",
                installer._clone_integrity_problem(repo))
            (repo / "sub" / "evil.py").unlink()
            (repo / "sub").rmdir()
            os.symlink(root, repo / "sub")
            self.assertIn("type mismatch",
                          cli._verify_clone_head(repo, head))

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_crlf_attributes_raw_mismatch_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "clone"
            repo.mkdir()
            env = self._env(root)
            subprocess.run(["git", "init", "-q", str(repo)],
                           check=True, env=env)
            (repo / ".gitattributes").write_text(
                "*.txt text eol=crlf\n")
            (repo / "a.txt").write_bytes(b"pinned\n")
            head = self._commit(repo, env)
            self.assertIsNone(cli._verify_clone_head(repo, head))
            # A real checkout under eol=crlf produces a CRLF
            # worktree that is "clean" under git attributes, but
            # raw bytes differ from the blob: fail-closed by
            # design, no normalization is trusted.
            (repo / "a.txt").unlink()
            self._git(repo, env, "checkout", "--", "a.txt")
            self.assertEqual((repo / "a.txt").read_bytes(),
                             b"pinned\r\n")
            self.assertEqual(
                self._git(repo, env, "status", "--porcelain"), "")
            err = cli._verify_clone_head(repo, head)
            self.assertIn("tracked content mismatch", err)
            self.assertIn("normalization is not trusted", err)
            self.assertIsNotNone(
                installer._clone_integrity_problem(repo))

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_index_extra_entry_and_caps_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "clone"
            repo.mkdir()
            env = self._env(root)
            subprocess.run(["git", "init", "-q", str(repo)],
                           check=True, env=env)
            (repo / "a.txt").write_text("pinned\n")
            (repo / "b.txt").write_text("pinned\n")
            head = self._commit(repo, env)
            self.assertIsNone(cli._verify_clone_head(repo, head))
            # Caps fail closed (shrunk here, never READY).
            for mod, check in (
                    (cli, lambda: cli._verify_clone_head(
                        repo, head)),
                    (installer,
                     lambda: installer._clone_integrity_problem(
                         repo))):
                with mock.patch.object(
                        mod, "_MAX_TRACKED_FILE_BYTES", 4):
                    self.assertIn("verification cap", check())
                with mock.patch.object(
                        mod, "_MAX_TRACKED_TOTAL_BYTES", 8):
                    self.assertIn("verification cap", check())
                with mock.patch.object(
                        mod, "_MAX_TRACKED_ENTRIES", 1):
                    self.assertIn("verification cap", check())
                with mock.patch.object(
                        mod, "_TRACKED_VERIFY_DEADLINE_SECONDS",
                        -1):
                    self.assertIn("verification cap", check())
            self.assertIsNone(cli._verify_clone_head(repo, head))
            # Staged extra entry: index != pinned tree.
            (repo / "evil.py").write_text("evil\n")
            self._git(repo, env, "add", "evil.py")
            self.assertIn("index/tree mismatch",
                          cli._verify_clone_head(repo, head))
            self.assertIn(
                "index/tree mismatch",
                installer._clone_integrity_problem(repo))
            # Index OID swapped to an evil blob (staged): the
            # index no longer equals the pinned tree either.
            self._git(repo, env, "rm", "-q", "--cached",
                      "evil.py")
            (repo / "evil.py").unlink()
            (repo / "a.txt").write_text("evil!!\n")
            self._git(repo, env, "add", "a.txt")
            self.assertIn("index/tree mismatch",
                          cli._verify_clone_head(repo, head))

    def test_parse_ls_tree_hostile_agrees_both_modules(self):
        oid = "a" * 40
        good = (f"100644 blob {oid}       7\ta.txt\0"
                f"160000 commit {oid}       -\tsub\0").encode()
        for mod in (cli, installer):
            entries, problem = mod._parse_ls_tree(good)
            self.assertIsNone(problem)
            self.assertEqual(len(entries), 2)
            for bad in (
                    f"100644 blob {oid} 7\t../evil\0",
                    f"100644 blob {oid} 7\t/abs\0",
                    f"100644 blob {oid} 7\t.git/config\0",
                    f"100644 blob {oid} 7\ta//b\0",
                    f"100664 blob {oid} 7\ta.txt\0",
                    f"040000 tree {oid} -\tdir\0",
                    f"160000 commit {oid} 7\tsub\0",
                    f"100644 blob {'z' * 40} 7\ta.txt\0",
                    f"100644 blob {oid} 2000000001\ta.txt\0",
                    f"100644 blob {oid} -1\ta.txt\0",
                    f"100644 blob {oid} +7\ta.txt\0",
                    f"100644 blob {oid} 1_0\ta.txt\0",
                    (f"100644 blob {oid} 7\ta.txt\0"
                     f"100755 blob {oid} 7\ta.txt\0")):
                entries, problem = mod._parse_ls_tree(
                    bad.encode())
                self.assertIsNone(entries, bad)
                self.assertIsNotNone(problem, bad)

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_weird_paths_and_sha256_repo(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "clone"
            repo.mkdir()
            env = self._env(root)
            subprocess.run(["git", "init", "-q", str(repo)],
                           check=True, env=env)
            (repo / "sp ace\nnl.txt").write_text("pinned\n")
            bad = os.fsencode(repo) + b"/bad-\xff.txt"
            with open(bad, "wb") as fh:
                fh.write(b"pinned\n")
            (repo / "empty.txt").write_text("")
            head = self._commit(repo, env)
            self.assertIsNone(cli._verify_clone_head(repo, head))
            self.assertIsNone(
                installer._clone_integrity_problem(repo))
            (repo / "sp ace\nnl.txt").write_text("evil!!\n")
            self.assertIn("tracked content mismatch",
                          cli._verify_clone_head(repo, head))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "clone256"
            env = self._env(root)
            proc = subprocess.run(
                ["git", "init", "-q", "--object-format=sha256",
                 str(repo)], env=env, capture_output=True)
            if proc.returncode != 0:
                self.skipTest("git without sha256 object format")
            (repo / "a.txt").write_text("pinned\n")
            head = self._commit(repo, env)
            self.assertEqual(len(head), 64)
            self.assertIsNone(cli._verify_clone_head(repo, head))
            (repo / "a.txt").write_text("evil!!\n")
            self.assertIn("tracked content mismatch",
                          cli._verify_clone_head(repo, head))
            self.assertIsNotNone(
                installer._clone_integrity_problem(repo))

    def test_security_stat_cache_text(self):
        text = " ".join((ROOT / "SECURITY.md").read_text().split())
        self.assertIn("stat cache", text)
        self.assertIn("hashed **raw, in-process**", text)
        self.assertIn("hash-object --path", text)
        self.assertIn("empty directory", text)
        self.assertIn("fails closed as not INSTALLED-VERIFIED", text)
        self.assertIn("reinstalling reproduces the same result",
                      text)


class TestExecutorPublicCore(unittest.TestCase):
    """Fix audit Meta: public core install, split readiness,
    local Bob/Sculta executors, AGENTS/examples contract."""

    def test_public_artifacts_exact_and_only_core(self):
        m = manifest()
        by = {b["id"]: b for b in m["backends"]}
        self.assertEqual(
            by["bob"]["public_artifact"]["url"],
            "https://github.com/Bndrwe/bob/releases/download/"
            "v1.3.3/bob-linux-x86_64")
        self.assertEqual(by["bob"]["pinned_commit"],
                         "1eb7333bbe6519fb262b0d6adef35cf2fdd2a074")
        art = by["sculta"]["public_artifact"]
        self.assertEqual(
            art["url"],
            "https://github.com/wrong-nebula/sculta/releases/"
            "download/v0.6.0/sculta-linux-x86_64-musl.tar.gz")
        self.assertEqual(
            art["archive_sha256"],
            "60230f20dfc6f1474a45084d6529aa972d3f99ad74d78e13446e5"
            "ce0f9fa7345")
        self.assertEqual(art["archive_size_bytes"], 6942217)
        self.assertEqual(art["archive_member"], "sculta")
        self.assertEqual(by["sculta"]["pinned_commit"],
                         "b7079ac750f59270f8466f65af9dbf2e28db71de")
        for bid, b in by.items():
            if bid not in ("bob", "sculta"):
                self.assertNotIn("public_artifact", b, bid)
        self.assertEqual(cli.EXECUTOR_IDS,
                         ("bob", "sculta", "blender-anything"))
        # Public reachable arithmetic, from manifest facts only:
        # installed-verified 10/15, executor-ready at most 3/15.
        public_installed = sum(
            1 for b in m["backends"]
            if b.get("public_artifact") or b.get("upstream")
            and b["kind"] != "binary")
        self.assertEqual(public_installed, 10)

    def test_installer_list_routes(self):
        r = install("list")
        self.assertEqual(r.returncode, 0)
        self.assertIn("bob", r.stdout)
        self.assertEqual(r.stdout.count("public-artifact"), 2)
        self.assertEqual(r.stdout.count("byo-binary"), 2)
        self.assertEqual(r.stdout.count("byo-source"), 3)

    def _make_archive(self, td, members):
        """members: list of (name, bytes|None, type, linkname)."""
        path = Path(td) / "a.tar.gz"
        with tarfile.open(path, "w:gz") as tar:
            for name, data, typ, link in members:
                info = tarfile.TarInfo(name)
                info.type = typ
                if link:
                    info.linkname = link
                if data is not None:
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
                else:
                    tar.addfile(info)
        return path

    def test_archive_extract_pinned_member_and_hostile(self):
        payload = b"fake-sculta-binary"
        digest = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "dest"
            dest.mkdir()
            good = self._make_archive(td, [
                ("sculta", payload, tarfile.REGTYPE, ""),
                ("sculta-mcp", b"other", tarfile.REGTYPE, "")])
            out = installer._extract_pinned_member(
                good, "sculta", len(payload), digest, dest)
            self.assertIsNotNone(out)
            self.assertEqual(out.read_bytes(), payload)
            out.unlink()
            hostile = [
                [("../evil", b"x", tarfile.REGTYPE, ""),
                 ("sculta", payload, tarfile.REGTYPE, "")],
                [("/abs", b"x", tarfile.REGTYPE, ""),
                 ("sculta", payload, tarfile.REGTYPE, "")],
                [("link", None, tarfile.SYMTYPE, "/etc/passwd"),
                 ("sculta", payload, tarfile.REGTYPE, "")],
                [("hard", None, tarfile.LNKTYPE, "sculta"),
                 ("sculta", payload, tarfile.REGTYPE, "")],
                [("fifo", None, tarfile.FIFOTYPE, ""),
                 ("sculta", payload, tarfile.REGTYPE, "")],
                [("sculta", payload, tarfile.REGTYPE, ""),
                 ("sculta", payload, tarfile.REGTYPE, "")],
                [("other", payload, tarfile.REGTYPE, "")],
                [("sculta", b"short", tarfile.REGTYPE, "")],
            ]
            for members in hostile:
                bad = self._make_archive(td, members)
                self.assertIsNone(
                    installer._extract_pinned_member(
                        bad, "sculta", len(payload), digest, dest),
                    members)
                self.assertEqual(list(dest.iterdir()), [], members)
            # Pin mismatch after extraction: discarded, no temp leak.
            wrong = self._make_archive(td, [
                ("sculta", b"x" * len(payload), tarfile.REGTYPE, "")])
            self.assertIsNone(installer._extract_pinned_member(
                wrong, "sculta", len(payload), digest, dest))
            self.assertEqual(list(dest.iterdir()), [])

    def test_install_binary_archive_local_and_mismatch(self):
        payload = b"fake-sculta-binary"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            archive = self._make_archive(td, [
                ("sculta", payload, tarfile.REGTYPE, "")])
            raw = archive.read_bytes()
            entry = {
                "id": "sculta",
                "binary_candidates": ["backends/sculta/sculta"],
                "pinned_size_bytes": len(payload),
                "pinned_sha256": hashlib.sha256(payload).hexdigest(),
                "public_artifact": {
                    "url": "https://github.com/x/y/z.tar.gz",
                    "platform": "linux-x86_64",
                    "archive_sha256": hashlib.sha256(raw).hexdigest(),
                    "archive_size_bytes": len(raw),
                    "archive_member": "sculta"}}
            with mock.patch.object(installer, "ROOT", root):
                rc = installer.install_binary(
                    entry, str(archive), dry_run=False)
            self.assertEqual(rc, 0)
            dest = root / "backends/sculta/sculta"
            self.assertEqual(dest.read_bytes(), payload)
            self.assertTrue(os.access(dest, os.X_OK))
            # Archive pin mismatch: nothing installed.
            root2 = Path(td) / "root2"
            root2.mkdir()
            bad = copy.deepcopy(entry)
            bad["public_artifact"]["archive_sha256"] = "0" * 64
            with mock.patch.object(installer, "ROOT", root2):
                rc = installer.install_binary(
                    bad, str(archive), dry_run=False)
            self.assertEqual(rc, 1)
            self.assertFalse((root2 / "backends/sculta/sculta").exists())
            # .tar.gz for a backend without archive pin: exit 2.
            plain = copy.deepcopy(entry)
            del plain["public_artifact"]
            with mock.patch.object(installer, "ROOT", root2):
                rc = installer.install_binary(
                    plain, str(archive), dry_run=False)
            self.assertEqual(rc, 2)

    def _fake_bob(self, td, glb=b"glTF-fake", png=None):
        if png is None:
            png = b"\x89PNG\r\n\x1a\n-fake"
        fake = Path(td) / "fake-bob"
        fake.write_text(
            "#!/bin/sh\n"
            "out= render=\n"
            "while [ $# -gt 0 ]; do\n"
            "  case \"$1\" in\n"
            "    --out) out=\"$2\"; shift 2;;\n"
            "    --render) render=\"$2\"; shift 2;;\n"
            "    *) shift;;\n"
            "  esac\n"
            "done\n"
            f"printf '%s' '{glb.decode('latin1')}' > \"$out\"\n"
            "printf '\\211PNG\\r\\n\\032\\n-fake' > \"$render\"\n"
            if png.startswith(b"\x89PNG") else
            "#!/bin/sh\n"
            "out= render=\n"
            "while [ $# -gt 0 ]; do\n"
            "  case \"$1\" in\n"
            "    --out) out=\"$2\"; shift 2;;\n"
            "    --render) render=\"$2\"; shift 2;;\n"
            "    *) shift;;\n"
            "  esac\n"
            "done\n"
            f"printf '%s' '{glb.decode('latin1')}' > \"$out\"\n"
            f"printf '%s' '{png.decode('latin1')}' > \"$render\"\n")
        os.chmod(fake, 0o755)
        return fake

    def _scene_args(self, script, out, **kw):
        class Args:
            pass
        a = Args()
        a.input = str(script)
        a.out = str(out)
        a.force = kw.get("force", False)
        a.json = kw.get("json", True)
        a.width = kw.get("width", 320)
        a.height = kw.get("height", 180)
        a.spp = kw.get("spp", 8)
        return a

    def test_executor_plumbing_and_hostile_outputs(self):
        m = manifest()
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            script = td / "tiny.pipe"
            script.write_text("base = box(1, 1, 1)\n")
            fake = self._fake_bob(td)
            checked = {"installed_verified": True,
                       "binary_path": str(fake), "status":
                       "INSTALLED-VERIFIED"}
            with mock.patch.object(cli, "check_backend",
                                   return_value=checked):
                out = td / "out"
                with contextlib.redirect_stdout(io.StringIO()) as buf:
                    rc = cli.cmd_scene(
                        self._scene_args(script, out), m,
                        ROOT / "manifest.json", "bob")
                self.assertEqual(rc, 0)
                rep = json.loads(buf.getvalue())
                self.assertTrue(rep["executor_ready"])
                self.assertFalse(rep["modal_sent"])
                self.assertTrue((out / "scene.glb").read_bytes()
                                .startswith(b"glTF"))
                self.assertTrue((out / "scene.png").read_bytes()
                                .startswith(b"\x89PNG"))
                # Existing output without --force: exit 2.
                with contextlib.redirect_stderr(io.StringIO()):
                    rc = cli.cmd_scene(
                        self._scene_args(script, out), m,
                        ROOT / "manifest.json", "bob")
                self.assertEqual(rc, 2)
                # Symlink final output: exit 2, target untouched.
                victim = td / "victim"
                victim.write_text("keep")
                out2 = td / "out2"
                out2.mkdir()
                os.symlink(victim, out2 / "scene.glb")
                with contextlib.redirect_stderr(io.StringIO()):
                    rc = cli.cmd_scene(
                        self._scene_args(script, out2, force=True), m,
                        ROOT / "manifest.json", "bob")
                self.assertEqual(rc, 2)
                self.assertEqual(victim.read_text(), "keep")
            # Wrong magic: exit 1, no final claimed, no temp leak.
            bad_fake = self._fake_bob(td, glb=b"NOPE-fake")
            checked["binary_path"] = str(bad_fake)
            with mock.patch.object(cli, "check_backend",
                                   return_value=checked):
                out3 = td / "out3"
                with contextlib.redirect_stderr(io.StringIO()):
                    rc = cli.cmd_scene(
                        self._scene_args(script, out3), m,
                        ROOT / "manifest.json", "bob")
                self.assertEqual(rc, 1)
                self.assertFalse((out3 / "scene.glb").exists())
                self.assertEqual(list(out3.iterdir()), [])
            # Not installed-verified: executor never runs.
            checked2 = {"installed_verified": False,
                        "binary_path": None, "status": "NOT INSTALLED"}
            with mock.patch.object(cli, "check_backend",
                                   return_value=checked2):
                with contextlib.redirect_stderr(io.StringIO()):
                    rc = cli.cmd_scene(
                        self._scene_args(script, td / "out4"), m,
                        ROOT / "manifest.json", "sculta")
                self.assertEqual(rc, 1)
                self.assertFalse((td / "out4").exists())

    def test_no_version_probe_never_executor_ready(self):
        # Copilot major: hash+size alone = INSTALLED-VERIFIED only.
        # executor_ready for a binary requires a successful probe in
        # the same check; the aggregate count follows the stricter
        # per-backend boolean.
        m = manifest()
        entry = copy.deepcopy(
            next(b for b in m["backends"] if b["id"] == "bob"))
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            fake = td / "bob"
            fake.write_text("#!/bin/sh\necho 'bob 1.3.3'\n")
            os.chmod(fake, 0o755)
            entry["env_vars"] = []
            entry["binary_candidates"] = [str(fake)]
            entry["pinned_size_bytes"] = fake.stat().st_size
            entry["pinned_sha256"] = hashlib.sha256(
                fake.read_bytes()).hexdigest()
            hashed = cli.check_backend(entry, td, probe=False)
            self.assertTrue(hashed["installed_verified"])
            self.assertEqual(hashed["verification"], "sha256+size")
            self.assertFalse(hashed["executor_ready"])
            probed = cli.check_backend(entry, td, probe=True)
            self.assertTrue(probed["installed_verified"])
            self.assertTrue(probed["executor_ready"])
            only_bob = {"backends": [entry]}
            rep = cli.collect(only_bob, ROOT / "manifest.json",
                              probe=False)
            self.assertEqual(rep["installed_verified"], 1)
            self.assertEqual(rep["executor_ready"], 0)
            self.assertEqual(rep["ready"], 0)
            self.assertFalse(rep["all_ready"])

    def test_bob_force_directory_target_atomic(self):
        # QC regression: --force with scene.png a directory must not
        # half-replace the set (old scene.glb survives, rc 2, and
        # the backend is never even run). Symmetric for scene.glb.
        m = manifest()
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            script = td / "tiny.pipe"
            script.write_text("base = box(1, 1, 1)\n")
            fake = self._fake_bob(td)
            checked = {"installed_verified": True,
                       "binary_path": str(fake), "status":
                       "INSTALLED-VERIFIED"}
            for dir_name, keep_name in (("scene.png", "scene.glb"),
                                        ("scene.glb", "scene.png")):
                out = td / ("out-" + dir_name)
                out.mkdir()
                (out / dir_name).mkdir()
                (out / keep_name).write_text("OLD-KEEP")
                with mock.patch.object(cli, "check_backend",
                                       return_value=checked), \
                        contextlib.redirect_stderr(io.StringIO()):
                    rc = cli.cmd_scene(
                        self._scene_args(script, out, force=True), m,
                        ROOT / "manifest.json", "bob")
                self.assertEqual(rc, 2, dir_name)
                self.assertEqual((out / keep_name).read_text(),
                                 "OLD-KEEP")
                self.assertTrue((out / dir_name).is_dir())
                self.assertEqual(
                    sorted(p.name for p in out.iterdir()),
                    sorted([dir_name, keep_name]))
            # --force success replaces both, no staging leak.
            out = td / "out-ok"
            out.mkdir()
            (out / "scene.glb").write_text("OLD-GLB")
            (out / "scene.png").write_text("OLD-PNG")
            with mock.patch.object(cli, "check_backend",
                                   return_value=checked), \
                    contextlib.redirect_stdout(io.StringIO()):
                rc = cli.cmd_scene(
                    self._scene_args(script, out, force=True), m,
                    ROOT / "manifest.json", "bob")
            self.assertEqual(rc, 0)
            self.assertTrue((out / "scene.glb").read_bytes()
                            .startswith(b"glTF"))
            self.assertTrue((out / "scene.png").read_bytes()
                            .startswith(b"\x89PNG"))
            self.assertEqual(sorted(p.name for p in out.iterdir()),
                             ["scene.glb", "scene.png"])

    def test_install_staged_race_no_replace_and_rollback(self):
        # Copilot major: a final name that appears (or is a symlink)
        # at install time is never followed or clobbered. Real
        # rollback after a successful backup is asserted in
        # test_install_staged_rollback_after_backup_multi_output.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            out = td / "out"
            out.mkdir()
            stage = td / "stage"
            stage.mkdir()
            (stage / "scene.glb").write_bytes(b"glTF-new")
            (stage / "scene.png").write_bytes(b"\x89PNG-new")
            victim = td / "victim"
            victim.write_text("keep")
            os.symlink(victim, out / "scene.png")
            failure = cli._install_staged(
                out, stage, ["scene.glb", "scene.png"], force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 2)
            self.assertFalse((out / "scene.glb").exists())
            self.assertEqual(victim.read_text(), "keep")
            # Raced regular file without --force: no-replace.
            (out / "scene.png").unlink()
            (out / "scene.png").write_text("raced")
            failure = cli._install_staged(
                out, stage, ["scene.glb", "scene.png"], force=False)
            self.assertIsNotNone(failure)
            self.assertFalse((out / "scene.glb").exists())
            self.assertEqual((out / "scene.png").read_text(), "raced")
            # --force happy path replaces both atomically.
            (out / "scene.glb").write_text("OLD-GLB")
            failure = cli._install_staged(
                out, stage, ["scene.glb", "scene.png"], force=True)
            self.assertIsNone(failure)
            self.assertEqual((out / "scene.glb").read_bytes(),
                             b"glTF-new")
            self.assertEqual((out / "scene.png").read_bytes(),
                             b"\x89PNG-new")

    def _staged_pair(self, td):
        out = td / "out"
        out.mkdir()
        stage = td / "stage"
        stage.mkdir()
        (stage / "scene.glb").write_bytes(b"glTF-new")
        (stage / "scene.png").write_bytes(b"\x89PNG-new")
        (out / "scene.glb").write_text("OLD-GLB")
        (out / "scene.png").write_text("OLD-PNG")
        return out, stage

    def test_install_staged_rollback_after_backup_multi_output(self):
        # Copilot major: failure AFTER the first previous output
        # was swapped aside must restore the whole old set, and
        # when rollback itself fails the previous output must be
        # preserved under a unique name -- never clobbering an
        # existing .5t3d-backup-* and never deleted by cleanup.
        names = ["scene.glb", "scene.png"]
        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            real = cli._exchange
            calls = []

            def fail_second(stage_fd, out_fd, name):
                calls.append(name)
                if len(calls) == 2:
                    raise OSError(5, "injected install failure")
                return real(stage_fd, out_fd, name)

            with mock.patch.object(cli, "_exchange", fail_second):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 1)
            self.assertIn("previous outputs restored", failure[0])
            self.assertIn("best-effort", failure[0])
            # Both old outputs back in place, no new file claimed,
            # no backup leak, staged new files intact for retry.
            self.assertEqual((out / "scene.glb").read_text(),
                             "OLD-GLB")
            self.assertEqual((out / "scene.png").read_text(),
                             "OLD-PNG")
            self.assertEqual(sorted(p.name for p in out.iterdir()),
                             names)
            self.assertEqual((stage / "scene.glb").read_bytes(),
                             b"glTF-new")
            self.assertEqual((stage / "scene.png").read_bytes(),
                             b"\x89PNG-new")

        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            sentinel = out / ".5t3d-backup-scene.glb"
            sentinel.write_text("SENTINEL")
            real = cli._exchange
            calls = []

            def fail_install_and_rollback(stage_fd, out_fd, name):
                calls.append(name)
                if len(calls) == 1:
                    return real(stage_fd, out_fd, name)
                raise OSError(5, "injected failure")

            with mock.patch.object(cli, "_exchange",
                                   fail_install_and_rollback):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 1)
            # Honest message: preserved beside, NOT restored.
            self.assertIn("preserved beside the final", failure[0])
            self.assertNotIn("previous outputs restored",
                             failure[0])
            self.assertEqual(sentinel.read_text(), "SENTINEL")
            preserved = [p for p in out.iterdir()
                         if p.name.startswith(
                             ".5t3d-backup-scene.glb-")]
            self.assertEqual(len(preserved), 1)
            self.assertEqual(preserved[0].read_text(), "OLD-GLB")
            self.assertIn(preserved[0].name, failure[0])
            self.assertEqual((out / "scene.png").read_text(),
                             "OLD-PNG")

    def test_install_staged_concurrent_writer_race_preserved(self):
        # A non-cooperating writer swapping the final between
        # re-validation and the atomic exchange must be detected
        # by inode identity: the raced file (or directory) goes
        # back to its name, nothing new is installed, and the
        # raced inode is never discarded as a "backup".
        names = ["scene.glb", "scene.png"]
        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            real = cli._exchange
            raced = []

            def swap_then_exchange(stage_fd, out_fd, name):
                if not raced:
                    raced.append(name)
                    (out / "scene.glb").unlink()
                    (out / "scene.glb").write_text("RACED")
                return real(stage_fd, out_fd, name)

            with mock.patch.object(cli, "_exchange",
                                   swap_then_exchange):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 2)
            self.assertIn("changed during install", failure[0])
            self.assertEqual((out / "scene.glb").read_text(),
                             "RACED")
            self.assertEqual((out / "scene.png").read_text(),
                             "OLD-PNG")
            self.assertEqual(sorted(p.name for p in out.iterdir()),
                             names)

        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            real = cli._exchange
            raced = []

            def dir_then_exchange(stage_fd, out_fd, name):
                if not raced:
                    raced.append(name)
                    (out / "scene.glb").unlink()
                    (out / "scene.glb").mkdir()
                    (out / "scene.glb" / "keep").write_text("KEEP")
                return real(stage_fd, out_fd, name)

            with mock.patch.object(cli, "_exchange",
                                   dir_then_exchange):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 2)
            self.assertTrue((out / "scene.glb").is_dir())
            self.assertEqual(
                (out / "scene.glb" / "keep").read_text(), "KEEP")
            self.assertEqual((out / "scene.png").read_text(),
                             "OLD-PNG")

    def test_install_staged_lock_and_renameat2_fallback(self):
        # Cooperating installs serialize on the output-dir flock;
        # a held lock fails closed with nothing replaced. Without
        # renameat2, --force replacement fails closed while new
        # finals still install by no-replace link.
        import fcntl
        names = ["scene.glb", "scene.png"]
        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            held = os.open(out, os.O_RDONLY)
            try:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with mock.patch.object(
                        cli, "_INSTALL_LOCK_TIMEOUT", 0.2):
                    failure = cli._install_staged(
                        out, stage, names, force=True)
                self.assertIsNotNone(failure)
                self.assertEqual(failure[1], 2)
                self.assertIn("locked", failure[0])
                self.assertEqual((out / "scene.glb").read_text(),
                                 "OLD-GLB")
            finally:
                os.close(held)
            # Lock released: the same install now succeeds and
            # leaves no lock/backup artifact behind.
            failure = cli._install_staged(out, stage, names,
                                          force=True)
            self.assertIsNone(failure)
            self.assertEqual(sorted(p.name for p in out.iterdir()),
                             names)

        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            with mock.patch.object(cli, "_renameat2_available",
                                   return_value=False):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
                self.assertIsNotNone(failure)
                self.assertEqual(failure[1], 2)
                self.assertIn("fail-closed", failure[0])
                self.assertEqual((out / "scene.glb").read_text(),
                                 "OLD-GLB")
                self.assertEqual((out / "scene.png").read_text(),
                                 "OLD-PNG")
                # New finals need no renameat2: no-replace link.
                (out / "scene.glb").unlink()
                (out / "scene.png").unlink()
                failure = cli._install_staged(out, stage, names,
                                              force=False)
                self.assertIsNone(failure)
                self.assertEqual((out / "scene.glb").read_bytes(),
                                 b"glTF-new")

    def test_install_staged_final_recheck_writer_after_install(self):
        # Copilot major: a writer replacing a final AFTER its
        # exchange/link identity check must not receive a success
        # claim (or the staged hash) for the writer's file. Every
        # final is re-checked before previous outputs are dropped
        # (rollback) and again before success is claimed.
        names = ["scene.glb", "scene.png"]
        # Swapped pair: writer replaces scene.glb after the
        # second exchange. Old set restored, writer preserved.
        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            real = cli._exchange
            calls = []

            def exchange_then_replace(stage_fd, out_fd, name):
                result = real(stage_fd, out_fd, name)
                calls.append(name)
                if len(calls) == 2:
                    (out / "scene.glb").unlink()
                    (out / "scene.glb").write_text("RACED")
                return result

            with mock.patch.object(cli, "_exchange",
                                   exchange_then_replace):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 2)
            self.assertFalse(failure[2])
            self.assertIn("scene.glb changed after install",
                          failure[0])
            self.assertIn("previous outputs restored", failure[0])
            self.assertEqual((out / "scene.glb").read_text(),
                             "OLD-GLB")
            self.assertEqual((out / "scene.png").read_text(),
                             "OLD-PNG")
            preserved = [p for p in out.iterdir()
                         if p.name.startswith(
                             ".5t3d-backup-scene.glb-")]
            self.assertEqual(len(preserved), 1)
            self.assertEqual(preserved[0].read_text(), "RACED")
        # Writer deletes a final after the exchange: previous
        # output preserved beside, the other restored, no success.
        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            real = cli._exchange
            calls = []

            def exchange_then_delete(stage_fd, out_fd, name):
                result = real(stage_fd, out_fd, name)
                calls.append(name)
                if len(calls) == 2:
                    (out / "scene.glb").unlink()
                return result

            with mock.patch.object(cli, "_exchange",
                                   exchange_then_delete):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 2)
            self.assertIn("changed after install", failure[0])
            self.assertIn("preserved beside the final", failure[0])
            self.assertFalse((out / "scene.glb").exists())
            self.assertEqual((out / "scene.png").read_text(),
                             "OLD-PNG")
            preserved = [p for p in out.iterdir()
                         if p.name.startswith(
                             ".5t3d-backup-scene.glb-")]
            self.assertEqual(len(preserved), 1)
            self.assertEqual(preserved[0].read_text(), "OLD-GLB")
        # Mixed set: scene.glb swapped, scene.png newly linked,
        # writer replaces the swapped final in between.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            out, stage = self._staged_pair(td)
            (out / "scene.png").unlink()
            real = cli._exchange
            done = []

            def exchange_then_replace_mixed(stage_fd, out_fd, name):
                result = real(stage_fd, out_fd, name)
                if not done:
                    done.append(name)
                    (out / "scene.glb").unlink()
                    (out / "scene.glb").write_text("RACED")
                return result

            with mock.patch.object(cli, "_exchange",
                                   exchange_then_replace_mixed):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 2)
            self.assertEqual((out / "scene.glb").read_text(),
                             "OLD-GLB")
            self.assertFalse((out / "scene.png").exists())
            preserved = [p for p in out.iterdir()
                         if p.name.startswith(
                             ".5t3d-backup-scene.glb-")]
            self.assertEqual(len(preserved), 1)
            self.assertEqual(preserved[0].read_text(), "RACED")
        # Pure linked set (no previous finals): writer replaces
        # the first final after the second link.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            out = td / "out"
            out.mkdir()
            stage = td / "stage"
            stage.mkdir()
            (stage / "scene.glb").write_bytes(b"glTF-new")
            (stage / "scene.png").write_bytes(b"\x89PNG-new")
            real_link = os.link
            done = []

            def link_then_replace(src, dst, *a, **kw):
                real_link(src, dst, *a, **kw)
                if dst == "scene.png" and not done:
                    done.append(dst)
                    (out / "scene.glb").unlink()
                    (out / "scene.glb").write_text("RACED")

            with mock.patch.object(cli.os, "link",
                                   link_then_replace):
                failure = cli._install_staged(out, stage, names,
                                              force=False)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 2)
            self.assertIn("changed after install", failure[0])
            self.assertIn("left untouched", failure[0])
            self.assertEqual((out / "scene.glb").read_text(),
                             "RACED")
            self.assertFalse((out / "scene.png").exists())
        # Writer swaps a final while previous outputs are being
        # dropped (after the first re-check): still no success,
        # and the message admits previous outputs are not
        # restored instead of claiming a clean rollback.
        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            real_unlink = os.unlink
            done = []

            def unlink_then_replace(path, *a, **kw):
                real_unlink(path, *a, **kw)
                if path == "scene.glb" \
                        and kw.get("dir_fd") is not None \
                        and not done:
                    done.append(path)
                    (out / "scene.png").unlink()
                    (out / "scene.png").write_text("RACED-PNG")

            with mock.patch.object(cli.os, "unlink",
                                   unlink_then_replace):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 2)
            self.assertIn("changed after install", failure[0])
            self.assertIn("final verification", failure[0])
            self.assertIn("not restored", failure[0])
            self.assertIn("nothing claimed", failure[0])
            self.assertEqual((out / "scene.glb").read_bytes(),
                             b"glTF-new")
            self.assertEqual((out / "scene.png").read_text(),
                             "RACED-PNG")

    def test_install_staged_rollback_mixed_preserved_and_kept(self):
        # Copilot minor: mixed rollback state must be combined,
        # not elif-chosen. When one previous output is preserved
        # beside the final and another can only be kept in
        # staging (the sole copy), the message must name BOTH
        # the preserved backup and the staging directory, as
        # SECURITY.md promises ("kept and named in the error").
        names = ["scene.glb", "scene.png"]
        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            real_exchange = cli._exchange
            real_preserve = cli._preserve_unique
            calls = []

            def exchange_then_race_then_fail(stage_fd, out_fd,
                                             name):
                calls.append(name)
                if len(calls) <= 2:
                    result = real_exchange(stage_fd, out_fd, name)
                    if len(calls) == 2:
                        (out / "scene.glb").unlink()
                        (out / "scene.glb").write_text("RACED")
                    return result
                raise OSError(5, "injected rollback failure")

            def preserve_except_glb(out_fd, stage_fd, stage_name,
                                    final_name):
                if final_name == "scene.glb":
                    return None
                return real_preserve(out_fd, stage_fd, stage_name,
                                     final_name)

            with mock.patch.object(cli, "_exchange",
                                   exchange_then_race_then_fail), \
                    mock.patch.object(cli, "_preserve_unique",
                                      preserve_except_glb):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 2)
            self.assertTrue(failure[2])
            # Preserved half is named with its backup name...
            preserved = [p for p in out.iterdir()
                         if p.name.startswith(
                             ".5t3d-backup-scene.png-")]
            self.assertEqual(len(preserved), 1)
            self.assertEqual(preserved[0].read_text(), "OLD-PNG")
            self.assertIn("preserved beside the final", failure[0])
            self.assertIn(preserved[0].name, failure[0])
            # ...and the kept half names the staging directory
            # holding the sole copy of the other previous output.
            self.assertIn("previous output for scene.glb",
                          failure[0])
            self.assertIn("kept in staging directory", failure[0])
            self.assertIn(str(stage), failure[0])
            self.assertIn("nothing claimed", failure[0])
            self.assertNotIn("previous outputs restored",
                             failure[0])
            self.assertEqual((stage / "scene.glb").read_text(),
                             "OLD-GLB")
            self.assertEqual((out / "scene.glb").read_text(),
                             "RACED")
            cli._cleanup_stage(stage, keep=failure[2])
            self.assertEqual((stage / "scene.glb").read_text(),
                             "OLD-GLB")
        # Three-way mix: one restored in place, one preserved
        # beside, one kept in staging -- all three states named.
        names3 = ["a.txt", "b.txt", "c.txt"]
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            out = td / "out"
            out.mkdir()
            stage = td / "stage"
            stage.mkdir()
            for n in names3:
                (stage / n).write_text(f"NEW-{n}")
                (out / n).write_text(f"OLD-{n}")
            real_exchange = cli._exchange
            real_preserve = cli._preserve_unique
            calls = []

            def exchange3(stage_fd, out_fd, name):
                calls.append(name)
                if len(calls) <= 3:
                    result = real_exchange(stage_fd, out_fd, name)
                    if len(calls) == 3:
                        (out / "a.txt").unlink()
                        (out / "a.txt").write_text("RACED-A")
                    return result
                if name == "c.txt":
                    return real_exchange(stage_fd, out_fd, name)
                raise OSError(5, "injected rollback failure")

            def preserve_except_a(out_fd, stage_fd, stage_name,
                                  final_name):
                if final_name == "a.txt":
                    return None
                return real_preserve(out_fd, stage_fd, stage_name,
                                     final_name)

            with mock.patch.object(cli, "_exchange", exchange3), \
                    mock.patch.object(cli, "_preserve_unique",
                                      preserve_except_a):
                failure = cli._install_staged(out, stage, names3,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 2)
            self.assertTrue(failure[2])
            self.assertIn("restored in place for c.txt",
                          failure[0])
            preserved = [p for p in out.iterdir()
                         if p.name.startswith(".5t3d-backup-b.txt-")]
            self.assertEqual(len(preserved), 1)
            self.assertEqual(preserved[0].read_text(), "OLD-b.txt")
            self.assertIn(preserved[0].name, failure[0])
            self.assertIn("previous output for a.txt", failure[0])
            self.assertIn(str(stage), failure[0])
            self.assertEqual((out / "c.txt").read_text(),
                             "OLD-c.txt")
            self.assertEqual((stage / "a.txt").read_text(),
                             "OLD-a.txt")
            cli._cleanup_stage(stage, keep=failure[2])
            self.assertTrue(stage.is_dir())

    def test_install_staged_rollback_writer_replaces_restored(self):
        # Copilot moderate (fix4): rollback must not claim
        # "restored" from the staging inode alone. A writer that
        # replaces a final AFTER its rollback exchange -- here
        # while the other output is being preserved, so only a
        # re-check of every restored final before the message is
        # composed can catch it -- must drop that name from the
        # restored claim and be named as the writer's file.
        names = ["scene.glb", "scene.png"]
        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            real_exchange = cli._exchange
            real_preserve = cli._preserve_unique
            calls = []

            def exchange_then_race_then_fail(stage_fd, out_fd,
                                             name):
                calls.append(name)
                if len(calls) <= 2:
                    result = real_exchange(stage_fd, out_fd, name)
                    if len(calls) == 2:
                        (out / "scene.glb").unlink()
                        (out / "scene.glb").write_text("RACED")
                    return result
                if name == "scene.png":
                    # Rollback exchange: OLD-PNG back in place.
                    return real_exchange(stage_fd, out_fd, name)
                raise OSError(5, "injected rollback failure")

            def preserve_then_writer(out_fd, stage_fd, stage_name,
                                     final_name):
                cand = real_preserve(out_fd, stage_fd, stage_name,
                                     final_name)
                if final_name == "scene.glb":
                    # Writer replaces the already-restored final
                    # during the rest of the rollback.
                    (out / "scene.png").unlink()
                    (out / "scene.png").write_text("WRITER-PNG")
                return cand

            with mock.patch.object(cli, "_exchange",
                                   exchange_then_race_then_fail), \
                    mock.patch.object(cli, "_preserve_unique",
                                      preserve_then_writer):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 2)
            # No restored claim for the writer-owned final; the
            # writer replacement is named honestly instead.
            self.assertNotIn("restored in place for scene.png",
                             failure[0])
            self.assertNotIn("previous outputs restored",
                             failure[0])
            self.assertIn("scene.png changed after rollback",
                          failure[0])
            self.assertIn("concurrent writer", failure[0])
            self.assertIn("not restored in place", failure[0])
            # The preserved half is still named, writer file is
            # left untouched, and OLD-PNG is not claimed anywhere.
            preserved = [p for p in out.iterdir()
                         if p.name.startswith(
                             ".5t3d-backup-scene.glb-")]
            self.assertEqual(len(preserved), 1)
            self.assertEqual(preserved[0].read_text(), "OLD-GLB")
            self.assertIn(preserved[0].name, failure[0])
            self.assertEqual((out / "scene.png").read_text(),
                             "WRITER-PNG")
            self.assertEqual((out / "scene.glb").read_text(),
                             "RACED")
            self.assertIn("nothing claimed", failure[0])
        # Immediate variant: writer replaces the final in the
        # window right after the rollback exchange returns,
        # before rollback verifies anything.
        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            real_exchange = cli._exchange
            calls = []

            def exchange_writer_after_rollback(stage_fd, out_fd,
                                               name):
                calls.append(name)
                if len(calls) <= 2:
                    result = real_exchange(stage_fd, out_fd, name)
                    if len(calls) == 2:
                        (out / "scene.glb").unlink()
                        (out / "scene.glb").write_text("RACED")
                    return result
                if name == "scene.png":
                    result = real_exchange(stage_fd, out_fd, name)
                    (out / "scene.png").unlink()
                    (out / "scene.png").write_text("WRITER-PNG")
                    return result
                raise OSError(5, "injected rollback failure")

            with mock.patch.object(
                    cli, "_exchange",
                    exchange_writer_after_rollback):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 2)
            self.assertNotIn("restored in place for scene.png",
                             failure[0])
            self.assertNotIn("previous outputs restored",
                             failure[0])
            self.assertIn("scene.png changed after rollback",
                          failure[0])
            self.assertIn("not restored in place", failure[0])
            preserved = [p for p in out.iterdir()
                         if p.name.startswith(
                             ".5t3d-backup-scene.glb-")]
            self.assertEqual(len(preserved), 1)
            self.assertEqual(preserved[0].read_text(), "OLD-GLB")
            self.assertEqual((out / "scene.png").read_text(),
                             "WRITER-PNG")

    def test_stage_keep_marker_dangling_failure_enospc(self):
        # Copilot major: keep-marker failure must not delete the
        # only copy behind a "kept" claim. Dangling marker
        # symlink counts as keep (no-follow), a planted symlink is
        # replaced by a regular marker, ENOSPC is reported (not
        # swallowed) and the explicit keep flag saves the stage.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            stage = td / "stage"
            stage.mkdir()
            (stage / "only-copy").write_text("ONLY")
            os.symlink(td / "missing-target",
                       stage / ".5t3d-keep")
            self.assertFalse((stage / ".5t3d-keep").exists())
            cli._cleanup_stage(stage)
            self.assertTrue(stage.is_dir())
            self.assertEqual((stage / "only-copy").read_text(),
                             "ONLY")
            # Marking replaces the dangling symlink itself.
            stage_fd = os.open(stage, os.O_RDONLY)
            try:
                self.assertTrue(cli._mark_stage_keep(stage_fd))
            finally:
                os.close(stage_fd)
            self.assertFalse((stage / ".5t3d-keep").is_symlink())
            self.assertTrue((stage / ".5t3d-keep").is_file())
            cli._cleanup_stage(stage)
            self.assertTrue(stage.is_dir())
            # No marker + no keep flag: cleanup deletes.
            (stage / ".5t3d-keep").unlink()
            cli._cleanup_stage(stage)
            self.assertFalse(stage.exists())
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            stage = td / "stage"
            stage.mkdir()
            (stage / "only-copy").write_text("ONLY")
            real_open = os.open

            def enospc_marker(path, *a, **kw):
                if str(path) == ".5t3d-keep":
                    raise OSError(28, "No space left on device")
                return real_open(path, *a, **kw)

            stage_fd = os.open(stage, os.O_RDONLY)
            try:
                with mock.patch.object(cli.os, "open",
                                       enospc_marker):
                    self.assertFalse(
                        cli._mark_stage_keep(stage_fd))
            finally:
                os.close(stage_fd)
            self.assertFalse(os.path.lexists(stage / ".5t3d-keep"))
            # Explicit keep flag is authoritative without marker.
            cli._cleanup_stage(stage, keep=True)
            self.assertEqual((stage / "only-copy").read_text(),
                             "ONLY")
        # Integration: preservation fails AND marker creation
        # fails with ENOSPC. Failure tuple carries keep=True, the
        # message discloses the marker failure, and cleanup with
        # that flag leaves the only copy in staging.
        names = ["scene.glb", "scene.png"]
        with tempfile.TemporaryDirectory() as td:
            out, stage = self._staged_pair(Path(td))
            real = cli._exchange
            real_open = os.open
            calls = []

            def fail_install_and_rollback(stage_fd, out_fd, name):
                calls.append(name)
                if len(calls) == 1:
                    return real(stage_fd, out_fd, name)
                raise OSError(5, "injected failure")

            def enospc_marker(path, *a, **kw):
                if str(path) == ".5t3d-keep":
                    raise OSError(28, "No space left on device")
                return real_open(path, *a, **kw)

            with mock.patch.object(cli, "_exchange",
                                   fail_install_and_rollback), \
                    mock.patch.object(cli, "_preserve_unique",
                                      return_value=None), \
                    mock.patch.object(cli.os, "open",
                                      enospc_marker):
                failure = cli._install_staged(out, stage, names,
                                              force=True)
            self.assertIsNotNone(failure)
            self.assertEqual(failure[1], 1)
            self.assertTrue(failure[2])
            self.assertIn("kept in staging directory", failure[0])
            self.assertIn("keep-marker could not be created",
                          failure[0])
            self.assertFalse(os.path.lexists(stage / ".5t3d-keep"))
            cli._cleanup_stage(stage, keep=failure[2])
            self.assertTrue(stage.is_dir())
            self.assertEqual((stage / "scene.glb").read_text(),
                             "OLD-GLB")
        # Caller wiring: cmd_scene/cmd_reconstruct pass the keep
        # flag to cleanup in their finally blocks.
        m = manifest()
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            script = td / "tiny.pipe"
            script.write_text("base = box(1, 1, 1)\n")
            fake = self._fake_bob(td)
            checked = {"installed_verified": True,
                       "binary_path": str(fake), "status":
                       "INSTALLED-VERIFIED"}
            with mock.patch.object(cli, "check_backend",
                                   return_value=checked), \
                    mock.patch.object(
                        cli, "_install_staged",
                        return_value=("kept in staging", 1, True)), \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = cli.cmd_scene(
                    self._scene_args(script, td / "out-keep"), m,
                    ROOT / "manifest.json", "bob")
            self.assertEqual(rc, 1)
            kept = [p for p in (td / "out-keep").iterdir()
                    if p.name.startswith(".5t3d-stage-")]
            self.assertEqual(len(kept), 1)
            with mock.patch.object(cli, "check_backend",
                                   return_value=checked), \
                    mock.patch.object(
                        cli, "_install_staged",
                        return_value=("failed", 1, False)), \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = cli.cmd_scene(
                    self._scene_args(script, td / "out-drop"), m,
                    ROOT / "manifest.json", "bob")
            self.assertEqual(rc, 1)
            self.assertEqual(list((td / "out-drop").iterdir()), [])
            scene = td / "scene.json"
            scene.write_text("{}")
            solver = td / "solver.py"
            solver.write_text(
                "import sys\n"
                "open(sys.argv[2], 'w').write('{\"ok\": true}')\n")

            class Args:
                pass
            a = Args()
            a.input, a.out = str(scene), str(td / "out-solver")
            a.force, a.modal, a.json = False, False, True
            with mock.patch.object(
                    cli, "check_backend",
                    return_value={"installed_verified": True,
                                  "status":
                                  "INSTALLED-VERIFIED"}), \
                    mock.patch.object(cli, "expand",
                                      return_value=solver), \
                    mock.patch.object(
                        cli, "_install_staged",
                        return_value=("kept in staging", 1, True)), \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = cli.cmd_reconstruct(
                    a, m, ROOT / "manifest.json")
            self.assertEqual(rc, 1)
            kept = [p for p in (td / "out-solver").iterdir()
                    if p.name.startswith(".5t3d-stage-")]
            self.assertEqual(len(kept), 1)

    def test_all_or_nothing_wording_not_crash_atomic(self):
        # Copilot minor: all-or-nothing is install-failure
        # rollback while alive, not crash atomicity; docs and
        # code state the partial-set risk and manual recovery.
        for name in ("README.md", "SECURITY.md"):
            text = " ".join(
                (ROOT / name).read_text().replace("*", "").split())
            self.assertIn("not crash-atomic", text, name)
            self.assertIn("partial", text, name)
            self.assertIn(".5t3d-stage-", text, name)
            self.assertIn("re-run with `--force`", text, name)
        doc = " ".join(cli._install_staged.__doc__.split())
        self.assertIn("NOT crash-atomic", doc)
        self.assertIn("Manual recovery",
                      cli._install_staged.__doc__)
        # Residual, stated not hidden: the inode re-check does
        # not detect in-place (same-inode) content mutation.
        self.assertIn("in place (same inode", doc)
        security = " ".join(
            (ROOT / "SECURITY.md").read_text().split())
        self.assertIn("in place (same inode", security)
        self.assertIn("all that apply in a mixed rollback",
                      security)

    def test_reconstruct_staged_symlink_and_atomic_modal(self):
        # Solver writes staged, never at the final path: a staged
        # symlink is rejected no-follow, the victim is untouched,
        # and a directory modal-job.json target aborts --force
        # before solution.json is replaced.
        m = manifest()
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            scene = td / "scene.json"
            scene.write_text("{}")
            checked = {"installed_verified": True,
                       "status": "INSTALLED-VERIFIED"}

            def args_for(out, force=False, modal=False):
                class Args:
                    pass
                a = Args()
                a.input, a.out = str(scene), str(out)
                a.force, a.modal, a.json = force, modal, True
                return a

            good = td / "solver.py"
            good.write_text(
                "import sys\n"
                "open(sys.argv[2], 'w').write('{\"ok\": true}')\n")
            evil = td / "evil.py"
            victim = td / "victim"
            victim.write_text("keep")
            evil.write_text(
                "import os, sys\n"
                f"os.symlink({str(victim)!r}, sys.argv[2])\n")
            with mock.patch.object(cli, "check_backend",
                                   return_value=checked):
                with mock.patch.object(cli, "expand",
                                       return_value=evil), \
                        contextlib.redirect_stderr(io.StringIO()):
                    rc = cli.cmd_reconstruct(
                        args_for(td / "out-evil"), m,
                        ROOT / "manifest.json")
                self.assertEqual(rc, 1)
                self.assertEqual(victim.read_text(), "keep")
                self.assertEqual(
                    list((td / "out-evil").iterdir()), [])
                # Directory modal target + --force: old solution
                # survives, nothing half-replaced.
                out = td / "out-dir"
                out.mkdir()
                (out / "solution.json").write_text("OLD-SOLUTION")
                (out / "modal-job.json").mkdir()
                with mock.patch.object(cli, "expand",
                                       return_value=good), \
                        contextlib.redirect_stderr(io.StringIO()):
                    rc = cli.cmd_reconstruct(
                        args_for(out, force=True, modal=True), m,
                        ROOT / "manifest.json")
                self.assertEqual(rc, 2)
                self.assertEqual((out / "solution.json").read_text(),
                                 "OLD-SOLUTION")
                self.assertTrue((out / "modal-job.json").is_dir())
                # Success with --modal installs both, no leak.
                out2 = td / "out-ok"
                with mock.patch.object(cli, "expand",
                                       return_value=good), \
                        contextlib.redirect_stdout(io.StringIO()) as buf:
                    rc = cli.cmd_reconstruct(
                        args_for(out2, modal=True), m,
                        ROOT / "manifest.json")
                self.assertEqual(rc, 0)
                rep = json.loads(buf.getvalue())
                self.assertFalse(rep["modal_sent"])
                self.assertEqual(
                    json.loads((out2 / "solution.json").read_text()),
                    {"ok": True})
                self.assertFalse(json.loads(
                    (out2 / "modal-job.json").read_text())["modal_sent"])
                self.assertEqual(sorted(p.name for p in out2.iterdir()),
                                 ["modal-job.json", "solution.json"])

    def test_probe_only_labels_and_mit_notice_docs(self):
        m = manifest()
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            cli.print_backends(m)
        text = buf.getvalue()
        self.assertEqual(text.count("executor: local"), 3)
        self.assertEqual(text.count("executor: probe-only"), 2)
        self.assertEqual(
            text.count("executor: none (catalog/job-spec only)"), 10)
        self.assertIn("Rust3D and RustBlender are probe-only",
                      m["architecture"])
        by = {b["id"]: b for b in m["backends"]}
        for bid in ("bob", "sculta"):
            self.assertIn("copyright + license notice if redistributed",
                          by[bid]["license_note"], bid)
        third = (ROOT / "THIRD-PARTY-LICENSES.md").read_text()
        self.assertIn("not\nredistribution-ready as-is", third)
        self.assertIn("1eb7333bbe6519fb262b0d6adef35cf2fdd2a074",
                      third)
        self.assertIn("b7079ac750f59270f8466f65af9dbf2e28db71de",
                      third)

    def test_executor_cli_clean_root_not_installed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            shutil.copy(ROOT / "5t3d.py", root / "5t3d.py")
            shutil.copy(ROOT / "manifest.json", root / "manifest.json")
            (root / "examples").mkdir()
            shutil.copy(ROOT / "examples/tiny.pipe",
                        root / "examples/tiny.pipe")
            r = run("bob", "examples/tiny.pipe", "--out", "out",
                    cwd=root)
            self.assertEqual(r.returncode, 1)
            self.assertIn("NOT INSTALLED", r.stderr)
            self.assertFalse((root / "out/scene.glb").exists())
            # Symlink script and bad render size: exit 2.
            os.symlink(root / "examples/tiny.pipe", root / "link.pipe")
            r = run("bob", "link.pipe", "--out", "out", cwd=root)
            self.assertEqual(r.returncode, 2)
            r = run("bob", "examples/tiny.pipe", "--out", "out",
                    "--width", "99999", cwd=root)
            self.assertEqual(r.returncode, 2)
            r = run("status", "--json", "--no-version-probe", cwd=root)
            self.assertEqual(r.returncode, 1)
            rep = json.loads(r.stdout)
            self.assertEqual(rep["executor_ready"], 0)
            self.assertEqual(rep["installed_verified"], 0)

    def test_agents_and_examples_contract(self):
        agents = (ROOT / "AGENTS.md").read_text()
        for needle in ("status --json", "install.py bob",
                       "install.py sculta", "Do not edit `manifest.json`",
                       "Never claim READY when the exit code is not 0",
                       "modal_sent:false", "examples/tiny.pipe"):
            self.assertIn(needle, agents)
        examples = (ROOT / "examples/README.md").read_text()
        self.assertIn("python3 5t3d.py bob examples/tiny.pipe "
                      "--out out/", examples)
        self.assertIn("python3 5t3d.py sculta examples/tiny.pipe "
                      "--out out-sculta/", examples)
        tiny = (ROOT / "examples/tiny.pipe").read_text()
        self.assertIn("box(", tiny)
        self.assertNotIn("load(", tiny)
        self.assertNotIn("world(", tiny)



class TestNoLeaks(unittest.TestCase):
    def test_no_excluded_modules_or_private_strings(self):
        # Banned literals are split so this test file itself does not
        # publish them; the scan covers this file too.
        banned = ("nassa" + "urus", "trel" + "lis", "pas" + "cal",
                  "anii" + "chan", "modal" + ".com/apps",
                  "workspace" + "/projects", "/ho" + "me/")
        names = ("manifest.json", "README.md", "AGENTS.md", "5t3d.py",
                 "install.py", "SECURITY.md", "THIRD-PARTY-LICENSES.md",
                 "CONTRIBUTING.md", "LICENSE", "NOTICE.md",
                 "examples/README.md", "examples/tiny.pipe",
                 "tests/test_5t3d.py")
        blob = ""
        for name in names:
            path = ROOT / name
            if path.exists():
                blob += path.read_text().lower()
        for word in banned:
            self.assertNotIn(word, blob)


if __name__ == "__main__":
    unittest.main()
