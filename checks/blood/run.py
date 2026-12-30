"""Opt-in Blood checks. No network unless --fetch is requested."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from toolchain import HERE, VERSION, prepare

# Codes emitted by outcome() in checker/main.blood. 8 is a refusal outside
# the legal responses to document edits. A failed RPC is not a conflict.
REPLY = {"write": 1, "merge": 2, "noop": 3, "conflict": 4, "sqlite-error": 8}


def events(case: dict) -> list[dict]:
    """Две операции разных клиентов, затем чтение завершённого документа."""
    def event(start, end, op, reply, version, a=0, b=0, log=0):
        obs = dict(op=op, reply=reply, version=version, a=a, b=b, log=log)
        return dict(start=start, end=end, obs=obs)

    (x, r, v), (y, s, w) = case["calls"]
    if not (1 <= x <= 7 and 1 <= y <= 7):
        raise ValueError(f"Unknown history action in {case['name']}")
    return [
        event(1, 3, x, REPLY[r], v),
        event(2 if case.get("overlap", True) else 4, 5, y, REPLY[s], w),
        event(6, 7, 0, 9, *case["final"]),
    ]


def check_histories(run, binary: Path) -> None:
    cases = json.loads((HERE / "histories.json").read_text())
    if {c["expect"] for c in cases} != {"Proved", "Violated"}:
        raise SystemExit("Missing positive or negative histories")
    lines = "".join(json.dumps(events(case)) + "\n" for case in cases)
    result = run(binary, "history", input=lines, stdout=subprocess.PIPE)
    for case, line in zip(cases, result.stdout.splitlines(), strict=True):
        if json.loads(line) != case["expect"]:
            raise SystemExit(f"{case['name']}: expected {case['expect']}, got {line}")
    print(f"Histories: {len(cases)} matched (including impossible orders)", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="download missing pinned files")
    parser.add_argument("--cache", type=Path, default=HERE / ".tools")
    parser.add_argument("--model-only", action="store_true", help="skip Python Brain replay")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="brain-check-") as temp:
        root = Path(temp)
        blood = prepare(root, args.cache.resolve(), args.fetch)
        workspace = root / "workspace"
        shutil.copy(HERE / "workspace.blood", workspace)
        shutil.copytree(HERE / "checker", workspace / "checker")
        env = dict(PATH=os.environ.get("PATH", os.defpath), HOME=temp, TMPDIR=temp,
                   BLOOD_DB=str(root / "store"), BLOOD_OFFLINE="1", RAYON_NUM_THREADS="2",
                   LANG="C", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")

        def run(*command, **kwargs):
            return subprocess.run(command, env=env, cwd=workspace, check=True,
                                  text=True, encoding="utf-8", timeout=180, **kwargs)

        version = run(blood, "--version", stdout=subprocess.PIPE).stdout
        if version.split()[:2] != ["blood", VERSION]:
            raise SystemExit(f"Unexpected compiler version: {version}")
        print(version.strip(), flush=True)
        run(blood, "check")
        run(blood, "lint", "checker/main.blood", "checker/history.blood")
        run(blood, "test", "--engine", "native")
        binary = root / "checker"
        run(blood, "build", "checker.main", "-o", binary)
        graph, _, rows = run(binary, stdout=subprocess.PIPE).stdout.partition("\n")
        if not graph.startswith("Proved:") or len(rows.splitlines()) != 249:
            raise SystemExit("Incomplete reachable state export")
        print(graph, flush=True)
        check_histories(run, binary)
        if not args.model_only:
            run(sys.executable, "-I", "-B", HERE / "replay.py", input=rows)


if __name__ == "__main__":
    main()
