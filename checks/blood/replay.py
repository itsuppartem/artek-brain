"""Replay the exported graph through two real Brain stdio clients and scoped agents."""

from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile

SRC = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC))

from artek_brain.errors import NotFoundError
from artek_brain.service import Service

SCOPES = {
    1: [("", "write"), ("docs/private", "deny")],
    2: [("docs", "write")],
    3: [("", "read")],
}
# Targets 20..32. The two inbox actions are creation and replacement.
TARGETS = (
    "docs/", "other/", "docs/private/", "owner/", "rules/", "approved/",
    "owner/inbox/", "owner/inbox/", "owner/inbox/sub/", "", "hidden/",
    "scoring/", "rul\u0435s/",  # Cyrillic е
)


def document(a=0, b=0, log=0):
    text = f"# A\n{a}\n# B\n{b}\n# Log\nstart\n"
    for digit in str(log) if log else "":
        text += "\n" + {"1": "X", "2": "Y"}[digit] + "\n"
    return text


BASE = document()
SHA = hashlib.sha256(BASE.encode()).hexdigest()


class Client:
    def __init__(self, proc):
        self.proc = proc
        self.seq = 0
        self.rpc("initialize", dict(clientInfo=dict(name="replay", version="1"),
                                    capabilities={}, protocolVersion="2024-11-05"))
        self.send(dict(method="notifications/initialized"))

    def send(self, message):
        self.proc.stdin.write(json.dumps(dict(jsonrpc="2.0", **message)) + "\n")
        self.proc.stdin.flush()

    def rpc(self, method, params):
        self.seq += 1
        self.send(dict(id=self.seq, method=method, params=params))
        if not select.select([self.proc.stdout], [], [], 15)[0]:
            raise TimeoutError(method)
        response = json.loads(self.proc.stdout.readline())
        assert response["id"] == self.seq and "error" not in response, response.get("error")
        return response["result"]

    def call(self, name, **args):
        result = self.rpc("tools/call", dict(name=name, arguments=args))
        return result["content"][0]["text"], result.get("isError", False)

    def ok(self, name, **args):
        body, error = self.call(name, **args)
        assert not error, body
        return json.loads(body)


@contextmanager
def client(root, token):
    # Never inherit a caller's Brain settings, project tokens or working directory.
    env = dict(PATH=os.defpath, HOME=str(root.parent), TMPDIR=str(root.parent),
               PYTHONPATH=str(SRC), PYTHONUTF8="1", BRAIN_TOKEN=token)
    cmd = [sys.executable, "-BPs", "-m", "artek_brain", "--root", root, "mcp"]
    with subprocess.Popen(cmd, cwd=root.parent, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, encoding="utf-8") as proc:
        try:
            yield Client(proc)
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise
        assert proc.returncode == 0, proc.returncode


def load_cases(lines):
    cases = {}
    for line in lines:
        role, first, last, result, version, a, b, log = line.split()
        key = int(role), int(first), int(last)
        assert key not in cases, key
        cases[key] = result, int(version), document(int(a), int(b), int(log))
    expected = {(0, i, j) for i in range(1, 12) for j in range(12)}
    expected.update((r, s, p) for r in SCOPES for s in (0, 15, 16) for p in range(20, 33))
    assert expected == cases.keys(), expected ^ cases.keys()
    return cases


def edit(c, path, action):
    opts = dict(path=path, reason="replay")
    if action in (5, 6, 7):
        if action == 7:
            opts["base_version"] = 1
        return c.call("brain_op", action="append", text="X" if action == 5 else "Y",
                      touch_updated=False, **opts)
    if action != 8:
        opts["base_version"] = {9: 9, 10: 0}.get(action, 1)
    if action == 4:
        opts["expected_sha256"] = SHA
    a = action if action in (1, 3) else 0
    b = 2 if action in (2, 4) else 0
    return c.call("brain_write", content=document(a, b), **opts)


def check_edits(cases, first, second):
    for role, i, j in cases:
        if role:
            continue
        path = f"docs/d{i}-{j}.md"
        seed = first.ok("brain_write", path=path, content=BASE, reason="seed")
        assert seed["sha256"] == SHA and seed["version"] == 1
        for c, action, key in [(first, i, (0, i, 0)), (second, j, (0, i, j))]:
            if not action:
                continue
            response, error = edit(c, path, action)
            op, version, text = cases[key]
            observed = c.ok("brain_read", path=path)
            assert (observed["version"], observed["content"]) == (version, text), key
            if op == "conflict":
                assert error, key
                conflict = json.loads(response)["conflict"]
                assert conflict["current_version"] == version, key
                if {i, j} == {1, 3}:
                    assert conflict["conflicting_sections"] == ["A"], key
            elif op in ("missing", "invalid"):
                message = "обязателен base_version" if op == "missing" else "вне диапазона"
                assert error and message in response, (key, response)
            else:
                assert not error, (key, response)
                reply = json.loads(response)
                assert (reply["op"], reply["version"]) == (op, version), (key, reply)
        history = first.ok("brain_op", action="history", path=path)
        assert [h["n"] for h in history] == list(range(version, 0, -1)), path


def check_rights(cases, service, owner):
    for role, scopes in SCOPES.items():
        for status in (0, 15, 16):
            token = str(service.access.create_token(
                f"role-{role}-{status}", "agent", scopes, ttl=0 if status == 16 else 3600
            ))
            with client(service.root, token) as c:
                if status == 15:
                    service.access.verify(token)
                    assert service.access.revoke(token)
                for n, prefix in enumerate(TARGETS, 20):
                    key = role, status, n
                    path = "README.md" if n == 29 else f"{prefix}t{role}-{status}-{n}.md"
                    if n == 27:
                        service.write(owner, path, "old", "seed")
                    body, error = c.call("brain_write", path=path, reason="trial", content="new",
                                         **({"base_version": 1} if n == 27 else {}))
                    expected = cases[key][0]
                    if expected == "deny":
                        reason = {0: "Отказ:", 15: "отозван", 16: "истёк"}[status]
                        assert error and reason in body, (key, body)
                    else:
                        assert expected == "allow" and not error and json.loads(body)["op"] == "create", key
                    try:
                        value = service.read(owner, path)["content"]
                    except NotFoundError:
                        value = None
                    original = "old" if n == 27 else None
                    assert value == (original if error else "new"), key


def check_search_and_audit(service, owner):
    for path in ("docs/visible.md", "docs/private/hidden.md"):
        service.write(owner, path, "quasaralpha", "seed")
    token = str(service.access.create_token("filtered", "agent", SCOPES[1]))
    with client(service.root, token) as c:
        assert c.call("brain_read", path="docs/private/hidden.md")[1]
        results = c.ok("brain_search", query="quasaralpha")
        assert [item["path"] for item in results["items"]] == ["docs/visible.md"]
        assert service.search(owner, "quasaralpha")["total"] == 2
        assert c.call("brain_search", query="quasaralpha", path_prefix="docs/private")[1]
    audit = service.audit(owner, limit=10000)
    assert any(a["action"] == "search" and a["actor"] == "filtered" and
               a["detail"]["ok"] and a["session"] for a in audit)
    failures = {a["detail"].get("error") for a in audit if a["action"] == "write"}
    assert {"ConflictError", "PermissionDenied"} <= failures


def main():
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    cases = load_cases(sys.stdin)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp) / "store"
        with closing(Service(root)) as service:
            owner = str(service.access.create_token("owner", "owner"))
            tokens = [str(service.access.create_token(n, "agent", SCOPES[2])) for n in ("one", "two")]
            with client(root, tokens[0]) as first, client(root, tokens[1]) as second:
                check_edits(cases, first, second)
            check_rights(cases, service, owner)
            check_search_and_audit(service, owner)
    print(f"Brain stdio: {len(cases)} reachable cases matched. Scoped search and audit passed.")


if __name__ == "__main__":
    main()
