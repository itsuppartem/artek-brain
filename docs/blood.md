# Optional Blood checks

Run this suite when changing version checks, section merging, append, token validity
or path permissions. It compares a small finite model with the Python code in
this checkout. Brain, the default pytest suite and the Python regression cases
work independently of Blood.

## Run from the repository root

```sh
uv run --frozen python checks/blood/run.py --fetch
uv run --frozen python checks/blood/run.py
```

The first command downloads missing files with system curl over HTTPS. The runner
checks SHA-256 digests on every run. It stops on a mismatch. Delete the named
cached file before retrying with `--fetch`. The second command uses local files
only for Blood. Use `uv run --offline --frozen` if the Python environment is
already available and uv should stay offline too.

The runner supports macOS arm64 and Linux x86-64 or arm64 with native build
tools. It uses the Python standard library and works with Python 3.12+ directly.
Use a separate cache with `--cache DIR`. The default is the git-ignored
`checks/blood/.tools/`. The runner extracts Blood into a temporary directory,
builds there with a private compiler database and removes that directory on exit.
Only the pinned archive and library sources remain in the cache. Nothing is added
to the user's PATH or agent configuration. The checks use no Blood networking,
TLS or cryptography.

```sh
# Model, negative controls and concurrent history fixtures without running Brain
uv run --frozen python checks/blood/run.py --model-only

# Include the optional MCP package in the stdio replay
uv run --frozen --extra mcp python checks/blood/run.py
```

## What passes

1. The [model](../checks/blood/checker/main.blood) starts at four roots, one for
   document operations and three for different agent scopes. The graph must be
   exhausted with `Proved`, 259 states, 255 transitions and depth 2. Shorter
   coverage, `Bounded`, `Sampled` and `Unknown` fail. Each of eight deliberate
   changes must yield a nonempty counterexample for its intended invariant.
   They cover protected paths, invalid tokens, denied prefixes, strict version
   checks, repeated append, no-op writes, conflicting edits and dropped sections.
2. The [history checker](../checks/blood/checker/history.blood) asks whether two
   clients' replies and the final read fit some sequential order consistent with
   call timing. Each [fixture](../checks/blood/histories.json) specifies two
   `[action, reply, version]` triples, a final `[version, A, B, log]` and the
   expected verdict. Action numbers are listed at the top of the model.
   Log digits 1 and 2 represent X and Y. A negative case must fail specifically
   for an impossible ordering. Invalid input or an inconclusive result fails
   the suite.
3. The [replayer](../checks/blood/replay.py) checks all exported reachable
   outcomes against real `brain mcp` subprocesses over standard input and output.
   It uses the built-in transport when the optional MCP package is absent.
   Each run creates a temporary store and issues disposable tokens. It tests
   11 single edits, 121 ordered pairs and 117 access decisions. Checks include
   the full document, versions, conflict details, history, inbox creation versus
   editing, revocation and immediate expiry. Scoped full-text search and audit
   have separate smoke checks.

The model fixes three Markdown sections (A, B, Log), a shared base version 1
for ordinary writes and at most two operations. The history fixtures are
synthetic. Replay applies operations in sequence. A passing run establishes
the model properties and agreement for those inputs only. It cannot establish
correctness under arbitrary process scheduling, Markdown structures, permissions
or crashes.

## Known failures

```sh
uv run --frozen pytest -q checks/regressions/concurrent_writes.py
```

This explicit [Python suite](../checks/regressions/concurrent_writes.py)
exercises real storage and pauses operations at selected boundaries. On the
original revision `1be2072` it exits **1 with three failures**. Keep these
failures visible and separate from normal test discovery.

- Two independent connections can allocate the same version and hit a SQLite
  uniqueness error while editing different sections.
- Two equal appends prepared from one snapshot can produce a write and a no-op.
  Sequential calls produce two entries.
- A pinned append can merge an intervening edit after its initial version check.

The latter two assertions test candidate concurrency semantics based on
sequential behavior. They do not define a new append or idempotency contract.
Review those expectations when the API contract is decided.

## Pins

The [runner's download list](../checks/blood/toolchain.py) uses the archives
from [Blood v0.0.28](https://github.com/anomalyco/blood/releases/tag/v0.0.28)
and [verify at c3b7430](https://github.com/anomalyco/blood/tree/c3b7430d145ebedb7248e0b92a86780d14c8c211/pkg/verify).
[verify.sha256](../checks/blood/verify.sha256) lists the package files used
without upstream tests. Only these files enter the temporary workspace.
For an upgrade, check the release attestation and checksums, update the archive
pins, source revision, file hashes and [workspace version](../checks/blood/workspace.blood)
together, then repeat both commands and the negative controls. Inspect any
change to the reachable set before updating expected counts.
