#!/usr/bin/env python3
"""Install 5T3D backends externally, pinned and hash-verified.

Nothing is bundled in this repository. This installer either:
  * clones a backend repository over HTTPS only and checks out the
    exact pinned commit, verifying HEAD + a clean tree afterwards,
  * downloads a pinned public upstream release artifact recorded
    in the manifest (Bob, Sculta; linux-x86_64 only) and verifies
    the pinned size + SHA-256 BEFORE placing it under
    backends/<id>/ -- for Sculta the pinned .tar.gz archive hash
    verifies first, then only the pinned member is extracted and
    its binary pin verifies, or
  * copies/downloads a binary you point it at (--source) and
    verifies the same pins before placement.
No backend binary is republished by this repository; public
artifacts come from the upstream release recorded in the manifest.

Fail-closed gates:
  * optional-gpl backends (RustBlender, Blosm) need --accept-gpl:
    they stay external; distributing them triggers GPL duties.
  * PartCrafter (hold-commercial) needs --accept-hold: internal
    evaluation only, commercial use/bundling is on HOLD.
  * Infinigen (output license unclear) needs --accept-internal:
    outputs internal-only, do not distribute/commercialize.
  * 3D New Era / GNM (optional-conditional) need
    --accept-conditional: read the residual/conditions first
    (3D New Era: query-token auth exists by design, any wrapper
    must be Bearer-header-only; GNM: pin deps + full root scan).

Source rules (hostile-source safe):
  * Clone sources: https:// URLs only. ext::/fd:: transports,
    ssh/git/file schemes, local paths, and leading-dash argument
    injection are rejected; git is invoked with `--` before the
    source and protocol allowlisting.
  * Any URL userinfo (even password-only or empty) counts as
    credentials. Credentials in a clone URL are never printed and
    never stored: git output from a credential-bearing clone is
    withheld entirely, every other diagnostic is redacted, stdout
    and the pin record carry only the redacted URL
    (scheme://host/path), and the clone's origin is rewritten to
    the redacted form and verified -- failure aborts and removes
    the clone. Prefer a git credential helper over putting a token
    in the URL (argv is visible in the process list).
  * Git runs with isolated configuration: system/global config,
    ambient hooks, fsmonitor, external diff, template dir, and
    filter drivers from ambient config are disabled for
    clone/checkout/status, so a source-controlled .gitattributes
    cannot select a locally configured filter and configured hooks
    cannot run. The only ambient behavior retained is deliberate:
    credential helpers from the user's system/global git config
    (generic or URL-matched) are read explicitly and re-injected
    for a clone whose URL carries no userinfo. Local repository
    config is never consulted for helpers, and no helper runs for
    checkout/status or a credential-bearing URL. The clone's own
    local config is allowlisted before checkout and again after
    HEAD+clean-tree verification (.git must be a real directory;
    filter/include/worktree/hooks/fsmonitor keys, planted hooks,
    gitdir indirection, and non-normal index flags abort and
    remove the clone), every tracked worktree entry is hashed raw
    in-process against the pinned commit's tree after checkout
    (a forged index stat cache cannot fake a clean tree; no
    text/eol/filter normalization is applied or trusted), and
    replace refs are disabled
    (GIT_NO_REPLACE_OBJECTS=1) for every git invocation.
  * Binary downloads: https only, redirects https-only, stream
    capped at the pinned size while reading. A local binary source
    must be a regular file (FIFO/device/directory rejected before
    streaming, verified on the opened fd).
  * Archive artifacts (.tar.gz) verify the pinned archive size +
    SHA-256 before anything is extracted. Extraction is manual,
    member-by-member, never extractall: every member must be a
    plain relative path with no traversal, symlink/hardlink,
    device, or FIFO entries anywhere in the archive; exactly one
    regular member with the pinned name and pinned binary size is
    streamed out under a cap and must match the binary pin.
  * Symlink destinations (backends/, clone dir, binary dest, pin
    record) are rejected; the pin record is written O_EXCL|O_NOFOLLOW.

Python 3.10+ stdlib only. No shell.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import selectors
import platform
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GATES = {
    "optional-gpl": ("accept_gpl",
                     "GPL backend: external only, distributing it "
                     "triggers GPL source/license duties"),
    "hold-commercial": ("accept_hold",
                        "commercial HOLD: internal evaluation only"),
    "internal-output-license-unclear": (
        "accept_internal",
        "output license unclear: outputs internal-only"),
    "optional-conditional": (
        "accept_conditional",
        "conditional backend: read scope/forbidden/untested first"),
}
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_TRANSPORT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*::")


def clean(value: object) -> str:
    return _CONTROL_RE.sub(" ", "" if value is None else str(value))


def load_manifest() -> dict:
    # Reuse the CLI validator so installer and CLI agree on pins.
    import importlib.util
    spec = importlib.util.spec_from_file_location("five_t3d",
                                                  ROOT / "5t3d.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    manifest, error = mod.load_manifest(ROOT / "manifest.json")
    if error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2)
    return manifest


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def redact_source(source: str) -> str:
    """Strip credentials/query/fragment from a URL for display and
    storage. Local paths are reduced to their basename."""
    try:
        parts = urllib.parse.urlsplit(source)
    except ValueError:
        return "<unparseable source redacted>"
    if parts.scheme and parts.netloc:
        host = parts.hostname or ""
        if ":" in host:  # IPv6 literal needs brackets to stay a URL
            host = f"[{host}]"
        try:
            port = parts.port
        except ValueError:
            port = None
        netloc = host + (f":{port}" if port else "")
        return urllib.parse.urlunsplit(
            (parts.scheme, netloc, parts.path, "", ""))
    return f"<local file: {Path(source).name}>"


def _has_userinfo(source: object) -> bool:
    """True when a URL carries ANY userinfo -- username,
    password-only, or even empty userinfo before the host. Checking
    only a truthy username would miss the password-only form."""
    if not isinstance(source, str):
        return False
    try:
        return "@" in urllib.parse.urlsplit(source).netloc
    except ValueError:
        return False


def _redact_diagnostic(text: str, source: str | None) -> str:
    """Remove a source URL and its credential/query components from a
    diagnostic string. The exact URL is replaced by its redacted
    form; userinfo, username/password (raw, percent-decoded, and
    percent-encoded spellings), and query/fragment values are
    replaced wherever they appear on their own."""
    if not source:
        return text
    text = text.replace(source, redact_source(source))
    try:
        parts = urllib.parse.urlsplit(source)
    except ValueError:
        return text
    secrets: set[str] = set()
    if "@" in parts.netloc:
        secrets.add(parts.netloc.rpartition("@")[0])
    for component in (parts.username, parts.password):
        if component:
            secrets.add(component)
            decoded = urllib.parse.unquote(component)
            secrets.add(decoded)
            secrets.add(urllib.parse.quote(decoded, safe=""))
    for _key, value in urllib.parse.parse_qsl(parts.query):
        if value:
            secrets.add(value)
    if parts.fragment:
        secrets.add(parts.fragment)
    for secret in sorted(secrets, key=len, reverse=True):
        if secret:
            text = text.replace(secret, "<redacted>")
    return text


def validate_clone_source(source: object) -> str | None:
    """Clone sources are https:// URLs only. Returns an error string
    or None. Rejects argument injection (leading -), ext::/fd::
    transports, other schemes, local paths, whitespace/control
    characters, and query/fragment (tokens belong in a credential
    helper, not a URL). Userinfo is allowed but always redacted
    before printing/storage (see redact_source)."""
    if not isinstance(source, str) or not source:
        return "clone source must be a non-empty https:// URL"
    if source.startswith("-"):
        return "clone source starting with '-' rejected (argument injection)"
    if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7f for c in source):
        return "clone source contains whitespace/control characters"
    if _TRANSPORT_RE.match(source):
        return "git transport syntax (ext::/fd::/...) rejected"
    try:
        parts = urllib.parse.urlsplit(source)
    except ValueError:
        return "clone source is not a parseable URL"
    if parts.scheme != "https":
        return ("clone source must be an https:// URL "
                f"(got scheme {parts.scheme!r}); ssh/git/file/local "
                "paths are rejected")
    if not parts.hostname:
        return "clone source URL has no host"
    try:
        parts.port
    except ValueError:
        return "clone source URL has an invalid port"
    if parts.query or parts.fragment:
        return ("clone source URL must not carry query/fragment "
                "(token-in-URL rejected; use a credential helper)")
    if not parts.path or parts.path == "/":
        return "clone source URL has no repository path"
    return None


def validate_binary_source(source: object) -> str | None:
    """Binary sources: an https:// URL (no userinfo; signed query is
    allowed but redacted in output) or a local file path."""
    if not isinstance(source, str) or not source:
        return "binary source must be a local path or https:// URL"
    if source.startswith("-"):
        return "binary source starting with '-' rejected"
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in source):
        return "binary source contains control characters"
    if _TRANSPORT_RE.match(source):
        return "git transport syntax (ext::/fd::/...) rejected"
    if _SCHEME_RE.match(source):
        try:
            parts = urllib.parse.urlsplit(source)
        except ValueError:
            return "binary source is not a parseable URL"
        if parts.scheme != "https":
            return "only https:// downloads allowed"
        if not parts.hostname:
            return "binary download URL has no host"
        try:
            parts.port
        except ValueError:
            return "binary download URL has an invalid port"
        if _has_userinfo(source):
            return ("binary download URL must not carry userinfo "
                    "credentials")
    return None


class HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirects may only stay on https (no https->http downgrade)."""
    max_redirections = 5
    max_repeats = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        scheme = urllib.parse.urlsplit(newurl).scheme
        if scheme != "https":
            raise urllib.error.URLError(
                f"redirect to non-https URL rejected ({scheme!r})")
        return super().redirect_request(req, fp, code, msg, headers,
                                        newurl)


def _git_env() -> dict:
    """Isolated environment for git clone/checkout/status.

    Built from a whitelist so ambient GIT_* state (GIT_DIR, config
    injection via GIT_CONFIG_COUNT/KEY/VALUE or GIT_CONFIG_PARAMETERS,
    GIT_SSH_COMMAND, GIT_ASKPASS, GIT_TRACE/GIT_CURL_VERBOSE which can
    echo credentials, template/exec paths, proxy commands) cannot
    leak in. System and global git config are pointed at /dev/null:
    ambient hooks, fsmonitor, filter drivers, attributes/excludes
    files, and credential helpers from user config do not apply.
    HOME is kept only so an explicitly re-injected credential helper
    (see _configured_credential_helpers) can find its own store;
    git itself reads no config from it under this env."""
    env = {k: os.environ[k] for k in
           ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ",
            "SSL_CERT_FILE", "SSL_CERT_DIR", "GIT_SSL_CAINFO")
           if k in os.environ}
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        # Replace refs must never swap HEAD's tree under a clean
        # status/checkout verification.
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "false",
        "SSH_ASKPASS": "false",
        "GIT_PAGER": "cat",
        "PAGER": "cat",
    })
    return env


def _configured_credential_helpers(redacted_url: str) -> list[str]:
    """Deliberate credential helpers from the user's system/global
    git config, for explicit re-injection into a clone whose URL
    carries no userinfo. This is the ONLY ambient git behavior the
    installer retains. Generic (credential.helper) and URL-matched
    (credential.<url>.helper) values are read; an empty value resets
    the accumulated list, matching git semantics. Local repository
    config is never consulted. Reading config executes nothing.
    Any failure, oversize, or malformed value fails closed to no
    helpers (the clone then simply cannot authenticate)."""
    env = {k: os.environ[k] for k in
           ("PATH", "HOME", "XDG_CONFIG_HOME", "LANG", "LC_ALL")
           if k in os.environ}
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    if "HOME" not in env:
        return []
    helpers: list[str] = []
    for scope in ("--system", "--global"):
        for query in (["--get-all", "credential.helper"],
                      ["--get-urlmatch", "credential.helper",
                       redacted_url]):
            try:
                proc = subprocess.run(
                    ["git", "config", scope, *query],
                    stdin=subprocess.DEVNULL, capture_output=True,
                    timeout=10, env=env, cwd=str(ROOT))
            except (OSError, subprocess.TimeoutExpired):
                continue
            if proc.returncode != 0:
                continue  # 1 = unset; other = unreadable scope
            if len(proc.stdout) > 16384:
                return []
            for line in proc.stdout.decode("utf-8", "replace") \
                    .splitlines():
                value = line.strip()
                if not value:
                    helpers.clear()
                    continue
                if len(value) > 1024 or _CONTROL_RE.search(value):
                    return []
                if value not in helpers:
                    helpers.append(value)
                if len(helpers) > 8:
                    return []
    return helpers


def run_capped(argv: list[str], timeout: float = 600,
               output_cap: int = 262144,
               ) -> tuple[int | None, bytes, bool, bool]:
    """Run git with closed stdin, own process group, hard timeout,
    and output capped while reading. Returns
    (returncode|None, output, truncated, timed_out)."""
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT,
                                env=_git_env(), start_new_session=True)
    except OSError as exc:
        return None, f"cannot run {argv[0]}: {exc}".encode(), False, False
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
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    pass
                break
            events = sel.select(timeout=min(0.2, remaining))
            if not events:
                if proc.poll() is not None:
                    try:
                        chunk = os.read(proc.stdout.fileno(), 65536)
                    except OSError:
                        chunk = b""
                    if chunk:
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
                # Keep draining (discarding) so git is not killed by
                # SIGPIPE mid-clone; only the stored copy is capped.
                continue
            out.extend(chunk)
    finally:
        sel.close()
        if proc.poll() is None:
            if timed_out:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        try:
            proc.stdout.close()
        except OSError:
            pass
    rc = None if timed_out else proc.returncode
    return rc, bytes(out), truncated, timed_out


def _git_argv(*args: str) -> list[str]:
    return ["git", "--no-optional-locks",
            "-c", "protocol.allow=never",
            "-c", "protocol.https.allow=always",
            "-c", "protocol.ext.allow=never",
            "-c", "protocol.file.allow=never",
            "-c", "protocol.fd.allow=never",
            "-c", "core.hooksPath=/dev/null",
            "-c", "core.fsmonitor=false",
            "-c", "core.untrackedCache=false",
            "-c", "core.attributesFile=/dev/null",
            "-c", "core.excludesFile=/dev/null",
            "-c", "core.pager=cat",
            "-c", "diff.external=",
            "-c", "init.templateDir=",
            "-c", "credential.helper=",
            *args]


def git(*args: str, timeout: float = 600,
        redact_source_url: str | None = None,
        ) -> tuple[int | None, str]:
    """Run git with isolated config (see _git_env) plus explicit
    neutralization: https-only transport, no hooks/fsmonitor/external
    diff/template dir, no global attributes/excludes files, and
    credential.helper reset (a clone re-adds only the deliberate
    helpers after this reset). With config isolated, no ambient
    filter driver exists for a source-controlled .gitattributes to
    select during checkout. Diagnostics are redacted against
    redact_source_url when given."""
    rc, out, _truncated, timed_out = run_capped(
        _git_argv(*args), timeout=timeout)
    text = clean(out.decode("utf-8", "replace"))
    text = _redact_diagnostic(text, redact_source_url)
    if timed_out:
        text += "\n[git timed out; killed]"
    return rc, text


# Local git config in a managed clone is allowlisted, not
# denylisted (keep in sync with 5t3d.py): filter drivers,
# include.path/includeIf, core.worktree, hooksPath, fsmonitor,
# credential helpers, sparse checkout, proxy/upload-pack commands,
# and submodule/worktree config make checkout/status honor local
# config a source or local attacker planted -- a clean filter can
# run a command and normalize a modified file back to "clean".
_LOCAL_CONFIG_ALLOWED = {
    "core.repositoryformatversion", "core.filemode", "core.bare",
    "core.logallrefupdates", "core.ignorecase",
    "core.precomposeunicode", "extensions.objectformat",
}
_LOCAL_CONFIG_ALLOWED_SUFFIX = (
    ("remote.", (".url", ".fetch")),
    ("branch.", (".remote", ".merge")),
)


def _local_config_problem(entries: list[tuple[str, str | None]],
                          ) -> str | None:
    """Allowlist check over entries parsed from .git/config
    (include.path itself is not allowlisted). Values never
    echoed."""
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
                    "not allowlisted in a managed clone")
        val = (value or "").strip().lower()
        if lowered == "core.bare" and val not in ("false", "no",
                                                  "off", "0"):
            return "local git config core.bare is not false"
        if lowered == "core.filemode" and val in ("false", "no",
                                                  "off", "0"):
            return "local git config core.filemode=false"
        if lowered == "core.repositoryformatversion" \
                and val not in ("0", "1"):
            return "local git config repositoryformatversion bad"
        if lowered == "extensions.objectformat" \
                and val not in ("sha1", "sha256"):
            return "local git config extensions.objectformat bad"
        if lowered.startswith("remote.") \
                and lowered.endswith(".url") and value:
            if "?" in value or "#" in value \
                    or re.search(r"://[^/]*@", value):
                return ("local git config remote URL carries "
                        "credentials/query")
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


def _clone_integrity_problem(dest: Path,
                             verify_content: bool = True,
                             expected_commit: str | None = None,
                             ) -> str | None:
    """Fail-closed clone structure/config/index/content check.
    .git must be a real directory (no gitdir pointer file/symlink,
    no commondir/config.worktree indirection, no grafts/alternates/
    info-attributes, no non-sample entry directly in .git/hooks,
    and no .git/shallow, .git/modules, or .git/worktrees — a
    managed clone never creates those, so payload planted under
    modules/worktrees is rejected; the rest of .git is not
    inventoried, see SECURITY.md residuals), local config must
    pass the allowlist, and every tracked path must carry the
    normal `H`
    index tag (assume-unchanged/skip-worktree hide modifications
    from status). With verify_content (the default, and always
    after checkout), the index must equal the tree of
    expected_commit (or HEAD) exactly and every tracked worktree
    entry is hashed raw in-process against its tree blob (see
    _verify_tracked_entries), so a forged index stat cache that
    makes status/diff report clean is still caught. The single
    pre-checkout call passes verify_content=False: a fresh
    --no-checkout clone has no worktree to hash yet, and nothing
    from it is trusted or executed before the post-checkout
    content verification. Replace refs are disabled in _git_env."""
    git_dir = dest / ".git"
    if git_dir.is_symlink() or not git_dir.is_dir():
        return ".git is not a real directory (gitdir pointer rejected)"
    for rel in ("config.worktree", "commondir", "gitdir",
                "info/attributes", "info/grafts",
                "objects/info/alternates", "shallow", "modules",
                "worktrees"):
        if (git_dir / rel).exists() or (git_dir / rel).is_symlink():
            return (f".git/{rel} present (repository indirection "
                    "or state a managed clone never creates)")
    for rel in ("config", "index", "HEAD", "packed-refs"):
        path = git_dir / rel
        if path.is_symlink():
            return f".git/{rel} is a symlink"
        if path.exists() and not path.is_file():
            return f".git/{rel} is not a regular file"
    hooks = git_dir / "hooks"
    if hooks.is_symlink():
        return ".git/hooks is a symlink"
    if hooks.is_dir():
        for hook in hooks.iterdir():
            if not hook.name.endswith(".sample"):
                return f".git/hooks/{clean(hook.name)[:60]} present"
    # Judge local config ourselves before git runs in the clone
    # (see _parse_local_config).
    entries, problem = _parse_local_config(git_dir)
    if problem:
        return problem
    problem = _local_config_problem(entries)
    if problem:
        return problem
    rc, out, truncated, timed_out = run_capped(
        _git_argv("-C", str(dest), "ls-files", "-v", "--stage",
                  "-z"),
        timeout=120, output_cap=16777216)
    if timed_out or truncated or rc != 0:
        return "git ls-files failed/timed out"
    index_entries = {}
    for chunk in out.split(b"\0"):
        if not chunk:
            continue
        if chunk[:1] != b"H":
            return (f"index flag "
                    f"{chunk[:1].decode('utf-8', 'replace')!r} on a "
                    "tracked path hides modifications")
        meta, sep, path = chunk[2:].partition(b"\t")
        fields = meta.split(b" ")
        if not sep or len(fields) != 3 or fields[2] != b"0" \
                or not path or path in index_entries:
            return ("tracked content index listing "
                    "malformed/unmerged")
        try:
            index_entries[path] = (fields[0],
                                   fields[1].decode("ascii"))
        except UnicodeDecodeError:
            return "tracked content index OID malformed"
    if not verify_content:
        return None
    if expected_commit is not None and not re.fullmatch(
            r"[0-9a-f]{40}|[0-9a-f]{64}", expected_commit):
        return "tracked content expected commit malformed"
    treeish = expected_commit or "HEAD"
    rc, out, truncated, timed_out = run_capped(
        _git_argv("-C", str(dest), "ls-tree", "-r", "-l", "-z",
                  treeish),
        timeout=120, output_cap=16777216)
    if timed_out or truncated or rc != 0:
        return "git ls-tree failed/timed out"
    entries, problem = _parse_ls_tree(out)
    if problem:
        return problem
    tree_entries = {path: (mode, oid)
                    for mode, oid, _size, path in entries}
    if index_entries != tree_entries:
        return ("tracked content index/tree mismatch: index "
                "entries differ from the pinned commit tree")
    return _verify_tracked_entries(dest, entries)


def _dest_problem(dest: Path) -> str | None:
    """Reject symlink destinations/parents before writing anything."""
    backends_dir = ROOT / "backends"
    if backends_dir.is_symlink():
        return "backends/ is a symlink; refusing to write through it"
    if dest.is_symlink():
        return f"{dest} is a symlink; refusing to write through it"
    parent = dest.parent
    if parent != backends_dir and parent.is_symlink():
        return f"{parent} is a symlink; refusing to write through it"
    return None


def _remove_clone(dest: Path, backend_id: str) -> None:
    """Remove a failed clone, but only a real directory we created
    directly under backends/. Never follow a symlink."""
    if dest.is_symlink() or not dest.is_dir():
        return
    if dest.name != backend_id or dest.parent.name != "backends":
        return
    shutil.rmtree(dest, ignore_errors=True)


def install_clone(entry: dict, source: str, dry_run: bool) -> int:
    err = validate_clone_source(source)
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2
    dest = ROOT / "backends" / entry["id"]
    commit = entry["pinned_commit"]
    redacted = redact_source(source)
    has_credentials = _has_userinfo(source)
    print(f"{entry['id']}: clone {redacted} -> {dest} @ {commit}")
    if has_credentials:
        print("  note: URL carries credentials; they are redacted in "
              "output/records, but argv is visible in the process "
              "list - prefer a git credential helper")
    problem = _dest_problem(dest)
    if problem:
        print(f"ERROR: {problem}", file=sys.stderr)
        return 1
    if dest.exists():
        print(f"ERROR: {dest} already exists; refusing to overwrite "
              "(remove it yourself to reinstall)", file=sys.stderr)
        return 1
    if dry_run:
        print("  dry-run: nothing cloned")
        return 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    if _dest_problem(dest):
        print(f"ERROR: {_dest_problem(dest)}", file=sys.stderr)
        return 1
    # Credential handling: git() already resets credential.helper.
    # A credential-bearing URL must not be handed to a helper for
    # storage, so nothing is re-added. Without userinfo, only the
    # user's deliberate system/global helpers are re-injected --
    # ambient config otherwise stays isolated (see _git_env).
    clone_args = ["-c", "credential.helper="]
    if not has_credentials:
        for helper in _configured_credential_helpers(redacted):
            clone_args += ["-c", f"credential.helper={helper}"]
    clone_args += ["clone", "--no-checkout", "--no-recurse-submodules",
                   "--template=", "--", source, str(dest)]
    rc, text = git(*clone_args, timeout=1800,
                   redact_source_url=source)
    if rc != 0 or dest.is_symlink() or not dest.is_dir():
        if has_credentials:
            # Never print raw git output from a credential-bearing
            # clone: it can echo the source URL with credentials.
            print(f"ERROR: clone failed (rc={rc}; git output withheld "
                  "because the source URL carries credentials)",
                  file=sys.stderr)
        else:
            print(f"ERROR: clone failed: {text.strip()[-500:]}",
                  file=sys.stderr)
        _remove_clone(dest, entry["id"])
        return 1
    # Never persist a credential-bearing origin URL in .git/config.
    # The rewrite is checked and verified; any failure aborts and
    # removes the clone rather than leaving credentials on disk.
    rc, text = git("-C", str(dest), "remote", "set-url", "origin",
                   redacted, timeout=60, redact_source_url=source)
    if rc != 0:
        if has_credentials:
            print("ERROR: rewriting origin to the redacted URL "
                  "failed (git output withheld); removing clone",
                  file=sys.stderr)
        else:
            print(f"ERROR: rewriting origin failed: "
                  f"{text.strip()[-500:]}; removing clone",
                  file=sys.stderr)
        _remove_clone(dest, entry["id"])
        return 1
    # Compare the stored origin WITHOUT redaction (redacting first
    # would mask a still-credential-bearing origin); the raw value
    # is never printed.
    rc, origin = git("-C", str(dest), "remote", "get-url", "origin",
                     timeout=60)
    if rc != 0 or origin.strip() != redacted:
        print("ERROR: stored origin is not the redacted URL; "
              "removing clone", file=sys.stderr)
        _remove_clone(dest, entry["id"])
        return 1
    # Local config/structure must pass the allowlist BEFORE
    # checkout honors it (filter driver / include / worktree).
    # No worktree exists yet (--no-checkout), so content hashing
    # runs after checkout below, before anything is trusted.
    problem = _clone_integrity_problem(dest, verify_content=False)
    if problem:
        print(f"ERROR: clone integrity check failed: {problem}; "
              "removing clone", file=sys.stderr)
        _remove_clone(dest, entry["id"])
        return 1
    rc, text = git("-C", str(dest), "checkout", "--detach", commit,
                   timeout=600, redact_source_url=source)
    head_rc, head = git("-C", str(dest), "rev-parse", "HEAD",
                        timeout=60, redact_source_url=source)
    if rc != 0 or head_rc != 0 or head.strip() != commit:
        print("ERROR: pinned commit checkout/HEAD verification failed; "
              "removing clone", file=sys.stderr)
        _remove_clone(dest, entry["id"])
        return 1
    rc, status = git("-C", str(dest), "status", "--porcelain=v1",
                     "--untracked-files=all", "--ignored=traditional",
                     "--no-renames", timeout=120,
                     redact_source_url=source)
    if rc != 0 or status.strip():
        print("ERROR: clone working tree is not clean after checkout; "
              "removing clone", file=sys.stderr)
        _remove_clone(dest, entry["id"])
        return 1
    # Re-check after checkout: index flags/config must still be
    # normal and every tracked entry must hash raw to the pinned
    # commit's tree, or the clean status above proves nothing
    # (a forged index stat cache fakes status/diff clean).
    problem = _clone_integrity_problem(dest,
                                       expected_commit=commit)
    if problem:
        print(f"ERROR: clone integrity check failed: {problem}; "
              "removing clone", file=sys.stderr)
        _remove_clone(dest, entry["id"])
        return 1
    pin_file = dest / ".5t3d-pin.json"
    if pin_file.is_symlink() or pin_file.exists():
        print("ERROR: clone already contains .5t3d-pin.json "
              "(possible symlink attack); removing clone",
              file=sys.stderr)
        _remove_clone(dest, entry["id"])
        return 1
    record = {
        "id": entry["id"], "pinned_commit": commit, "source": redacted,
        "note": "local record written after HEAD + clean-tree "
                "verification; not proof of origin"}
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(
        os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(pin_file, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(record, indent=2) + "\n")
    except OSError as exc:
        print(f"ERROR: cannot write pin record: {clean(exc)}; "
              "removing clone", file=sys.stderr)
        _remove_clone(dest, entry["id"])
        return 1
    print(f"  OK: HEAD == {commit}, clean tree, pin record written "
          f"(source stored redacted: {redacted})")
    return 0


def _stream_capped(src, tmp, cap: int, deadline: float) -> int | None:
    """Copy src->tmp, aborting as soon as cap bytes are exceeded.
    Returns total bytes, or None when the cap/deadline is exceeded."""
    total = 0
    while True:
        if time.monotonic() > deadline:
            return None
        chunk = src.read(65536)
        if not chunk:
            return total
        total += len(chunk)
        if total > cap:
            return None
        tmp.write(chunk)


def _open_regular_file(path: Path) -> int:
    """Open a local source and require a regular file on the opened
    fd. O_NONBLOCK makes opening a FIFO return immediately instead
    of blocking for a writer (the streaming deadline cannot
    interrupt a blocking open/read); fstat on the fd then rejects
    FIFO/device/directory/socket with no stat-then-open race.
    Raises OSError for missing/unreadable/non-regular sources."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_CLOEXEC", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("local binary source is not a regular file "
                          "(FIFO/device/directory rejected)")
        os.set_blocking(fd, True)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _public_artifact_supported(entry: dict) -> bool:
    """Pinned public artifacts are linux-x86_64 builds. On any
    other platform the default download would install a binary
    that cannot run, so refuse it and let --source decide."""
    art = entry.get("public_artifact") or {}
    if art.get("platform") != "linux-x86_64":
        return False
    return (platform.system() == "Linux"
            and platform.machine() in ("x86_64", "amd64"))


def _extract_pinned_member(archive_path: Path, member_name: str,
                           pinned_size: int, pinned_sha256: str,
                           dest_dir: Path) -> Path | None:
    """Extract exactly one pinned regular member from a verified
    .tar.gz archive into a temp file in dest_dir. Returns the temp
    path, or None (printing the reason) on any violation: unsafe
    member paths/types anywhere in the archive, a missing or
    duplicate pinned member, a size mismatch, or a binary pin
    mismatch. Never uses extractall; the member is streamed under
    the pinned-size cap."""
    tmp_path: Path | None = None
    keep = False
    try:
        with tarfile.open(archive_path, "r:gz") as tar:
            found = None
            for member in tar:
                name = member.name
                parts = name.split("/")
                if (not name or name.startswith("/")
                        or "\\" in name
                        or any(part in ("", ".", "..") for part in parts)
                        or member.issym() or member.islnk()
                        or member.isdev() or member.isfifo()):
                    print(f"ERROR: unsafe archive member {clean(name)!r}; "
                          "nothing installed", file=sys.stderr)
                    return None
                if name == member_name:
                    if found is not None:
                        print("ERROR: duplicate pinned archive member; "
                              "nothing installed", file=sys.stderr)
                        return None
                    found = member
            if found is None or not found.isfile():
                print(f"ERROR: pinned archive member {member_name!r} "
                      "missing or not a regular file; nothing "
                      "installed", file=sys.stderr)
                return None
            if found.size != pinned_size:
                print(f"ERROR: archive member size {found.size} != "
                      f"pinned {pinned_size}; nothing installed",
                      file=sys.stderr)
                return None
            src = tar.extractfile(found)
            if src is None:
                print("ERROR: cannot read pinned archive member; "
                      "nothing installed", file=sys.stderr)
                return None
            with tempfile.NamedTemporaryFile(
                    dir=dest_dir, prefix=".5t3d-", delete=False) as tmp:
                tmp_path = Path(tmp.name)
                total = _stream_capped(src, tmp, pinned_size,
                                       time.monotonic() + 600)
            if total != pinned_size:
                print("ERROR: archive member extraction truncated or "
                      "oversize; nothing installed", file=sys.stderr)
                return None
        if sha256_file(tmp_path) != pinned_sha256:
            print("ERROR: extracted binary pin mismatch; file "
                  "discarded, nothing installed", file=sys.stderr)
            return None
        keep = True
        return tmp_path
    except (tarfile.TarError, OSError, EOFError, ValueError) as exc:
        print(f"ERROR: archive extraction failed: {clean(exc)}; "
              "nothing installed", file=sys.stderr)
        return None
    finally:
        if tmp_path is not None and not keep:
            tmp_path.unlink(missing_ok=True)


def install_binary(entry: dict, source: str, dry_run: bool) -> int:
    err = validate_binary_source(source)
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2
    dest = ROOT / entry["binary_candidates"][0]
    pinned_size = entry["pinned_size_bytes"]
    art = entry.get("public_artifact") or {}
    source_path = urllib.parse.urlsplit(source).path \
        if source.startswith("https://") else source
    is_archive = bool(art.get("archive_member")) and \
        source_path.endswith(".tar.gz")
    if source_path.endswith(".tar.gz") and not is_archive:
        print("ERROR: .tar.gz source but no pinned archive artifact "
              "is recorded for this backend; supply the extracted "
              "binary matching the pin", file=sys.stderr)
        return 2
    fetch_size = art["archive_size_bytes"] if is_archive else pinned_size
    fetch_sha = art["archive_sha256"] if is_archive else \
        entry["pinned_sha256"]
    kind = (f"archive member {art['archive_member']!r} from "
            if is_archive else "binary ")
    print(f"{entry['id']}: {kind}{redact_source(source)} -> {dest} "
          f"(pin sha256 {entry['pinned_sha256'][:12]}..., "
          f"{pinned_size} bytes)")
    problem = _dest_problem(dest)
    if problem:
        print(f"ERROR: {problem}", file=sys.stderr)
        return 1
    if dest.is_symlink() or dest.exists():
        print(f"ERROR: {dest} already exists; refusing to overwrite",
              file=sys.stderr)
        return 1
    if dry_run:
        print("  dry-run: nothing fetched or written")
        return 0
    # Local source: open + regular-file check BEFORE creating the
    # destination or streaming anything; the fd stays open so the
    # checked file is the streamed file.
    local_fd: int | None = None
    if not source.startswith("https://"):
        try:
            local_fd = _open_regular_file(
                Path(source).expanduser())
        except OSError as exc:
            print(f"ERROR: {clean(exc.strerror or exc)}",
                  file=sys.stderr)
            return 1
    tmp_path: Path | None = None
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if _dest_problem(dest):
            print(f"ERROR: {_dest_problem(dest)}", file=sys.stderr)
            return 1
        with tempfile.NamedTemporaryFile(
                dir=dest.parent, prefix=".5t3d-", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            deadline = time.monotonic() + 1800
            if source.startswith("https://"):
                opener = urllib.request.build_opener(
                    HttpsOnlyRedirectHandler())
                request = urllib.request.Request(
                    source, headers={"User-Agent": "5t3d-installer"})
                with opener.open(request, timeout=30) as resp:
                    if urllib.parse.urlsplit(resp.geturl()).scheme \
                            != "https":
                        print("ERROR: final download URL is not https",
                              file=sys.stderr)
                        return 1
                    length = resp.headers.get("Content-Length")
                    if length is not None:
                        try:
                            if int(length) > fetch_size:
                                print("ERROR: Content-Length exceeds "
                                      "pinned size; aborted",
                                      file=sys.stderr)
                                return 1
                        except ValueError:
                            pass
                    total = _stream_capped(resp, tmp, fetch_size,
                                           deadline)
            else:
                with os.fdopen(local_fd, "rb") as fh:
                    local_fd = None  # fdopen owns the fd now
                    total = _stream_capped(fh, tmp, fetch_size, deadline)
            if total is None:
                print(f"ERROR: source exceeds pinned size "
                      f"({fetch_size} bytes) or timed out; aborted, "
                      "nothing installed", file=sys.stderr)
                return 1
        size = tmp_path.stat().st_size
        digest = sha256_file(tmp_path)
        if size != fetch_size or digest != fetch_sha:
            label = "archive pin" if is_archive else "pin"
            print(f"ERROR: {label} mismatch (size {size}, "
                  f"sha256 {digest}); file discarded, nothing "
                  "installed", file=sys.stderr)
            return 1
        if is_archive:
            extracted = _extract_pinned_member(
                tmp_path, art["archive_member"], pinned_size,
                entry["pinned_sha256"], dest.parent)
            tmp_path.unlink(missing_ok=True)
            tmp_path = extracted
            if tmp_path is None:
                return 1
        if dest.is_symlink() or dest.exists():
            print(f"ERROR: {dest} appeared during install; refusing "
                  "to overwrite", file=sys.stderr)
            return 1
        os.chmod(tmp_path, 0o755)
        tmp_path.replace(dest)
        tmp_path = None
        print("  OK: size + SHA-256 pin verified before placement"
              + (" (archive pin + member binary pin)"
                 if is_archive else ""))
        if entry.get("id") in ("bob", "sculta"):
            print("  NOTE: only the binary was installed; no upstream "
                  "MIT notice sits beside it. Before redistributing "
                  "this binary, obtain the upstream copyright + "
                  "license notice for the pinned version (see "
                  "THIRD-PARTY-LICENSES.md) and include it with "
                  "every copy.")
        return 0
    except (OSError, urllib.error.URLError, ValueError,
            http.client.HTTPException) as exc:
        print("ERROR: fetch failed: "
              f"{_redact_diagnostic(clean(exc), source)}",
              file=sys.stderr)
        return 1
    finally:
        if local_fd is not None:
            os.close(local_fd)
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="install.py",
        description="Install pinned external 5T3D backends (nothing bundled)")
    parser.add_argument("backend", nargs="?", help="backend id, or 'list'")
    parser.add_argument("--source", default=None,
                        help="https git URL (clone backends) or binary "
                             "path / https URL (binary backends); "
                             "default: pinned public upstream artifact "
                             "where recorded (bob, sculta), else the "
                             "recorded upstream clone URL")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--accept-gpl", action="store_true")
    parser.add_argument("--accept-hold", action="store_true")
    parser.add_argument("--accept-internal", action="store_true")
    parser.add_argument("--accept-conditional", action="store_true")
    args = parser.parse_args(argv)
    manifest = load_manifest()
    if not args.backend or args.backend == "list":
        for b in manifest["backends"]:
            pin = b.get("pinned_commit") or b.get("pinned_version")
            if b.get("public_artifact"):
                route = "public-artifact"
            elif b["kind"] == "binary":
                route = "byo-binary"
            elif b.get("upstream"):
                route = "clone-upstream"
            else:
                route = "byo-source"
            print(f"{b['id']:<18} {b['kind']:<9} {b['tier']:<34} "
                  f"{route:<16} {b['license']} @ {str(pin)[:12]}")
        return 0
    entry = next((b for b in manifest["backends"]
                  if b["id"] == args.backend), None)
    if entry is None:
        print(f"ERROR: unknown backend {args.backend!r}; try 'list'",
              file=sys.stderr)
        return 2
    gate = GATES.get(entry["tier"])
    if gate and not getattr(args, gate[0]):
        print(f"ERROR: {entry['id']} is {entry['tier']}: {gate[1]}. "
              f"Re-run with --{gate[0].replace('_', '-')} if you accept.",
              file=sys.stderr)
        return 1
    print(f"{entry['name']} [{entry['tier']}] {entry['license']}")
    print(f"  scope: {entry['scope']}")
    for f in entry["forbidden"]:
        print(f"  forbidden: {f}")
    if entry["kind"] == "binary":
        source = args.source
        if not source and entry.get("public_artifact"):
            if not _public_artifact_supported(entry):
                print(f"ERROR: pinned public artifact for "
                      f"{entry['id']} is linux-x86_64 only; this "
                      f"platform is {platform.system()}-"
                      f"{platform.machine()}. Supply --source "
                      "<path|https URL> of a build matching the pin "
                      "yourself.", file=sys.stderr)
                return 1
            source = entry["public_artifact"]["url"]
            print(f"  install: pinned public upstream artifact "
                  f"{source}")
        if not source:
            print("ERROR: no public artifact is recorded for this "
                  "binary backend; supply --source <path|https URL> "
                  "of a build matching the pin (BYO). Building from "
                  f"the pinned upstream ({entry.get('upstream')}) is "
                  "legitimate under its license, but a from-source "
                  "build will differ from the pin and be rejected "
                  "until a re-pin passes dummy test + QC.",
                  file=sys.stderr)
            return 2
        return install_binary(entry, source, args.dry_run)
    source = args.source or entry.get("upstream")
    if not source:
        print("ERROR: upstream not recorded for this backend; "
              "supply --source <https git URL> yourself after "
              "verifying it", file=sys.stderr)
        return 2
    return install_clone(entry, source, args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
