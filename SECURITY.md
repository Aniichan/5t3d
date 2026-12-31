# Security

## Reporting

Report security issues privately through this repository on GitHub:
Security tab → "Report a vulnerability" (GitHub private vulnerability
reporting). Do not post exploit details in a public issue first. For
non-sensitive hardening suggestions, a regular GitHub issue is fine.
There is no separate security mailbox.

Release gate for maintainers: private vulnerability reporting must be
enabled when this repository is created and the reporting route must
be verified working (the Security tab offers "Report a vulnerability"
to a non-maintainer) before the repository is made public or any
release is announced. Until that verification has happened, this file
does not claim the route is active; a missing reporting route is a
release blocker, not something reporters should work around by
disclosing publicly. If the route is ever missing on the public
repository, open a public issue saying only that the private reporting
route is unavailable — no exploit details — so it can be restored.

## Trust boundary

- `manifest.json` is trusted config, and the validator in `5t3d.py` locks
  every security-relevant field per backend (kind, tier, license and
  license note, scope, forbidden, untested, proven_runs, readiness gate,
  upstream, pinned commit/version, pinned SHA-256 and size,
  binary_candidates, solver_script, env_vars, version_args, probe,
  public artifact URL/archive pin).
  Editing the manifest to widen scope, swap a hash/binary/solver/upstream/artifact,
  drop a forbidden entry, or invent a proven run is rejected (exit 2).
  A pin proves integrity against that manifest, not provenance.
- INSTALLED-VERIFIED means the pin verifies; EXECUTOR-READY
  additionally means this CLI executes the backend locally (Bob,
  Sculta, blender-anything solver only). Job-spec and probe-only
  backends are never executor-ready here, and their commands exit 1.
- Never run probing `status`/`doctor` against an untrusted manifest; use
  `backends` (no execution) or `--no-version-probe` (no backend
  execution; git HEAD re-verification still runs). Hash-only
  (`--no-version-probe`) verification never makes a binary
  EXECUTOR-READY; that requires a successful probe in the same check.

## Execution

- Binary backends execute only after size + SHA-256 pin verification.
  Version/probe runs use a minimal environment (no inherited tokens),
  closed stdin, a private temp cwd/HOME, a hard timeout with
  process-group kill, and output capped while reading.
- The local solver (`reconstruct`) runs under the same isolation:
  minimal env, private temp cwd, closed stdin, capped output, caught
  timeout, isolated interpreter (`python -I`). Its script hash is
  verified first, and sibling modules are covered by the clone
  HEAD + clean-tree check below.
- The Bob/Sculta scene executors run only after the binary is
  INSTALLED-VERIFIED (size + SHA-256 pin + version probe) under the
  same isolation. Scene scripts are code: run only trusted scripts.
  Sculta is invoked with `--strict --no-fs`; Bob has no proven
  no-fs flag here, so a Bob script's `load()` paths can read what
  the invoking user can read — that is the script author's
  responsibility, disclosed in README/AGENTS. Outputs are written
  into a private (0700) staging directory inside `--out`, never at
  a final path; staged files are magic-checked (GLB/PNG) through
  no-follow fds and installed as one set under an flock held on
  the output-directory fd (cooperating 5T3D processes serialize;
  no lock file is left behind). New finals install by atomic
  no-replace hard link. `--force` replacement of an existing final
  swaps staged and final atomically with renameat2
  `RENAME_EXCHANGE` and identity-checks the swapped-out inode
  against the verified previous output; where renameat2 is
  unavailable that replacement is refused fail-closed rather than
  falling back to a racy rename. Within the lock an install
  failure rolls back all-or-nothing while the process is alive;
  it is not crash-atomic — a process killed (or power lost)
  after the first of several links/exchanges leaves a partial
  set and possibly a leftover `.5t3d-stage-*` directory in
  `--out`, with no journal or automatic recovery. Manual
  recovery: inspect the finals plus any `.5t3d-stage-*` /
  `.5t3d-backup-*` entries beside them, decide which set you
  want, then re-run with `--force`. Against a non-cooperating
  concurrent writer (one ignoring the lock and renaming finals
  directly) rollback is best-effort, not a guarantee: a raced
  inode is swapped back or preserved beside the final under a
  unique `.5t3d-backup-<name>-<random>` name (never clobbering
  an existing backup, never deleted by staging cleanup). Before
  success is claimed — and before any previous output is
  dropped — every final is re-checked to still hold its staged
  inode, and again after the drop; a final replaced by a writer
  in between is rejected nonzero (rolled back while previous
  outputs still exist), never reported as success with the
  staged hash. That identity re-check proves the final name
  still holds the staged inode; it does not detect a writer
  mutating the file's contents in place (same inode, opened
  through the final name), before or after the check — the
  reported staged hash may then not match the final bytes. A
  writer acting after that last check is likewise
  indistinguishable from one overwriting the output after exit.
  If preservation itself fails, the staging directory is kept
  and named in the error: cleanup is told explicitly to keep it
  (the `.5t3d-keep` marker is a second signal, checked no-follow
  so even a dangling marker symlink keeps the stage; if marker
  creation itself fails, e.g. ENOSPC, the error discloses that
  instead of claiming the marker protects it). The failure
  message states what was restored, preserved, and/or kept
  (all that apply in a mixed rollback). Symlink scripts/outputs,
  non-regular `--force` targets (e.g. a directory named
  `scene.png`), and overwrites without `--force` are rejected
  before anything is replaced. The solver's `solution.json`
  (and `--modal` job spec) uses the same staging + locked
  no-follow/no-replace install.
- Clone backends (recipe/material/generator/solver) are
  INSTALLED-VERIFIED only when
  the pin record is valid **and** `HEAD` equals the pinned commit
  **and** the working tree has no tracked modification and no
  untracked or ignored **file** other than the pin record
  (`git status --porcelain --untracked-files=all
  --ignored=traditional`), re-verified at status time. That is a
  file-level claim, not a claim that nothing else exists in the
  clone: empty untracked directories are not reported by
  `git status` and are not detected, and parts of `.git/` are not
  inventoried (both disclosed under Residuals). A forged
  `.5t3d-pin.json` alone is never INSTALLED-VERIFIED. Index flags cannot hide a
  modification: every tracked path must carry the normal `H` tag in
  `git ls-files -v` (assume-unchanged lowercase tags and
  skip-worktree `S` count as dirty), the index entries
  (mode/OID/path) must equal the pinned commit's tree exactly, and
  every tracked worktree entry is hashed **raw, in-process** and
  compared to its tree blob — type, executable bit, size, and bytes
  for regular files, target bytes for tracked symlinks. A forged
  index stat cache (stat fields patched to a same-size modified
  file, trailer recomputed) makes `git status`/`diff` report clean
  but cannot fake the raw hash, so it reads not INSTALLED-VERIFIED. No
  text/eol conversion and no clean/smudge filter is applied or
  trusted during this hashing (`git hash-object --path` is
  deliberately not used: it would run the very normalization being
  checked). A tracked gitlink/submodule path must be a real, empty
  directory — submodules are never initialized or verified here,
  and any content inside one is unverifiable payload that status
  cannot see. Missing, type-changed, or parent-symlinked tracked
  paths are dirty. Verification is capped (100,000 tracked
  entries, 2 GB per file, 8 GB total, 16 MiB tree listing, 300 s
  hashing deadline); over a cap fails closed as not INSTALLED-VERIFIED, never
  as probably-clean. Replace refs are disabled
  (`GIT_NO_REPLACE_OBJECTS=1`) so HEAD's tree cannot be swapped
  under a clean status. `.git` must be a real directory. Rejected
  outright, before git runs in the clone: a `.git` file with a
  `gitdir:` pointer, a `.git` symlink, the indirection files
  `.git/commondir`, `.git/config.worktree`, and `.git/gitdir`,
  grafts (`.git/info/grafts`), object alternates
  (`.git/objects/info/alternates`), `.git/info/attributes`, any
  non-`.sample` entry directly in `.git/hooks/` (a planted hook
  there, or a `.git/hooks` symlink), and the mere presence of
  `.git/shallow`, `.git/modules/`, or `.git/worktrees/`. A
  managed clone never creates those last three — the installer
  does no shallow clone, never initializes submodules, and
  creates no linked worktree — so hooks or other payload planted
  under `.git/modules/**` or `.git/worktrees/**`, and a shallow
  boundary, are rejected rather than merely ignored; a clone you
  shallow-cloned, submodule-initialized, or added a linked
  worktree to yourself will read as not INSTALLED-VERIFIED, so reinstall it.
  What is **not** claimed: the rest of `.git/` is not
  inventoried, and `.sample` hook files are allowed (git does
  not run them). See Residuals for exactly what may still be
  present in an INSTALLED-VERIFIED clone. The clone's local git config is
  allowlisted (only the
  keys a managed clone needs: core format/filemode/bare/log/ignorecase,
  object format, remote url/fetch, branch remote/merge) before status runs, so a locally planted filter
  driver, `include.path`, `core.worktree`, hooks path, fsmonitor, or
  credential helper makes the clone not INSTALLED-VERIFIED instead of executing
  or redirecting verification. A clone whose local config you
  customized beyond that allowlist will read as not INSTALLED-VERIFIED;
  reinstall it rather than widening the allowlist.
- Recipe/material/generator commands execute no backend; they print a
  job spec (`modal_sent:false`, `executor_ready:false`, exit 1). Run those backends isolated
  (no network, non-root) inside the manifest's forbidden boundaries.

## Installer

- Clone sources are `https://` URLs only: `ext::`/`fd::` transports,
  ssh/git/file schemes, local paths, and leading-dash argument injection
  are rejected, and git is invoked with `--` before the source.
- Any URL userinfo (even password-only or empty) counts as credentials.
  Credentials in a clone URL are never printed or stored: git output
  from a credential-bearing clone is withheld entirely, other
  diagnostics are redacted, output and the pin record carry only the
  redacted URL, and the clone's origin is rewritten to the redacted
  form and verified — failure aborts and removes the clone. Prefer a
  git credential helper — a token in the URL is visible in the process
  list during the clone.
- Git clone/checkout/status runs with isolated configuration:
  system/global config, ambient hooks, fsmonitor, template dir, and
  filter drivers from ambient config are disabled, so a
  source-controlled `.gitattributes` cannot select a locally
  configured filter and configured hooks cannot run. The only ambient
  behavior retained is deliberate: credential helpers from the user's
  system/global git config (generic or URL-matched) are read explicitly
  and re-injected only for a clone whose URL carries no userinfo.
  The fresh clone's own local config/structure/index are checked
  against the same allowlist as status-time verification before
  checkout (structure/config/index flags only — a `--no-checkout`
  clone has no worktree yet) and again after HEAD + clean-tree
  verification, the second time including the raw tracked-content
  hash against the pinned commit's tree; failure
  aborts and removes the clone. Replace refs are disabled for every
  installer git invocation too.
- Binary downloads are https-only with https-only redirects, streamed
  under a cap equal to the pinned size, and hash-verified before
  placement. A local binary source must be a regular file
  (FIFO/device/directory rejected before streaming). Symlink
  destinations and pin records are rejected
  (pin record written `O_EXCL|O_NOFOLLOW`).
- Pinned public artifacts (Bob, Sculta; linux-x86_64 only) download
  from the upstream release URL locked in the manifest; the pin,
  not the URL, is the trust anchor. Sculta's `.tar.gz` verifies the
  pinned archive size + SHA-256 before extraction. Extraction is
  manual and member-by-member (never `extractall`): any member with
  a traversal/absolute path, symlink/hardlink, device, or FIFO entry
  anywhere in the archive aborts the install; exactly one regular
  member with the pinned name and size is streamed out under a cap
  and must match the binary pin before placement.

## Residuals (known, not hidden)

- 3D New Era accepts query-token auth by design: wrappers must use the
  Bearer-header only, loopback + token only, never a token in a URL.
  This repository contains no 3D New Era wrapper or token handling.
- Process-group kill is best-effort containment, not a sandbox: a
  descendant that calls `setsid()` can escape it.
- Hash-then-exec has a TOCTOU window on a hostile local filesystem;
  a pin binds the file checked, not its shared libraries/interpreter.
- An INSTALLED-VERIFIED clone may still contain things verification does not
  inventory: empty untracked directories in the working tree
  (git status does not report them, so they are not detected),
  and `.git/` contents beyond the structural checks above —
  for example extra objects or refs, reflogs, `.git/description`,
  `.git/info/exclude`, `FETCH_HEAD`-style state files, index
  extensions, and `.sample` files in `.git/hooks/`. (`.git/shallow`,
  `.git/modules/`, and `.git/worktrees/` are the exception:
  their presence is rejected, as stated above.) None of that
  residual payload is executed by this tool: verification runs
  git with hooks/fsmonitor/attributes/excludes neutralized
  (`core.hooksPath=/dev/null` and friends), replace refs
  disabled, protocols denied, and the local config allowlisted
  before git runs; backend execution runs only tracked files
  whose raw bytes hashed to the pinned tree (and, for the
  solver, the hash-verified script). An empty directory contains
  no code, and ignored/untracked **files** — the sibling-module
  case — are still caught. So the execution impact of this
  residual inside this tool is low, but it is a real limit:
  INSTALLED-VERIFIED means "tracked content and extra files verified as
  described", not "the clone directory contains nothing else".
  If you run git or backend code in the clone yourself, outside
  this tool, ordinary git risks are yours again.
- Git itself is trusted for HEAD/tree re-verification; repository
  config hooks/fsmonitor are neutralized, but this is not a proof
  against a malicious git installation. Tracked-content
  verification is deliberately stricter than git's own semantics:
  raw worktree bytes must equal the pinned tree blob, so an
  upstream whose pinned `.gitattributes` text/eol rules make
  checkout produce different raw bytes (e.g. CRLF) will read as
  not INSTALLED-VERIFIED and the installer will abort and remove the clone —
  reinstalling reproduces the same result until the upstream pin
  or this policy changes; the allowlist is not widened to accept
  normalization. The same fail-closed outcome applies to clones
  over the tracked-content caps above and to clones whose
  submodule directories contain anything. A same-user attacker who
  can rewrite the clone between verification and execution
  (TOCTOU above) is out of scope.
