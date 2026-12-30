"""Known failures. Run explicitly with pytest. Only the interleaving is controlled."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier, BrokenBarrierError, local

import pytest

from artek_brain import ConflictError
from artek_brain.service import Service

PATH = "docs/race.md"
BASE = "# A\n0\n# B\n0\n# Log\nstart\n"
EDIT_A = BASE.replace("A\n0", "A\n1")
EDIT_B = BASE.replace("B\n0", "B\n2")


@pytest.fixture
def writers(tmp_path):
    with closing(Service(tmp_path)) as service:
        tokens = [
            str(service.access.create_token(name, "agent", [("docs", "write")]))
            for name in ("first", "second")
        ]
        service.write(tokens[0], PATH, BASE, "seed")
        yield service, tokens


def together(operation):
    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(operation, (0, 1)))


def rendezvous():
    """Pause each caller once. A future serialized implementation can run through."""
    barrier = Barrier(2, timeout=3)
    seen = local()

    def wait_once():
        if not getattr(seen, "waited", False):
            seen.waited = True
            try:
                barrier.wait()
            except BrokenBarrierError:
                # Another writer may be waiting on a transaction held by this one.
                pass

    return wait_once


def test_independent_sections_across_connections(writers, monkeypatch):
    """Two independent connections can both select the same next version."""
    first, tokens = writers
    wait_once = rendezvous()

    def pause_before_storage(put):
        def paused(*args, **kwargs):
            wait_once()
            return put(*args, **kwargs)

        return paused

    with closing(Service(first.root)) as second:
        services = (first, second)
        for service in services:
            storage = service.store.storage
            monkeypatch.setattr(storage, "put_version", pause_before_storage(storage.put_version))

        def edit(i):
            return services[i].write(tokens[i], PATH, (EDIT_A, EDIT_B)[i], "edit", base_version=1)

        replies = together(edit)
        assert sorted(reply["op"] for reply in replies) == ["merge", "write"]
        current = first.read(tokens[0], PATH)
        assert current["version"] == 3
        assert current["content"] == EDIT_A.replace("B\n0", "B\n2")


def test_two_equal_appends_match_serial_execution(writers, monkeypatch):
    """Candidate invariant based on sequential append, not a new API guarantee."""
    service, tokens = writers
    read = service.brain.read
    wait_once = rendezvous()

    def snapshot(*args, **kwargs):
        result = read(*args, **kwargs)
        wait_once()
        return result

    def append(i):
        return service.append(tokens[i], PATH, "X", "separate event")

    with monkeypatch.context() as patch:
        patch.setattr(service.brain, "read", snapshot)
        replies = together(append)
    current = service.read(tokens[0], PATH)
    assert sorted(reply["version"] for reply in replies) == [2, 3], current["content"]
    assert current["content"] == BASE + "\nX\n\nX\n"


def test_explicit_append_base_at_commit(writers, monkeypatch):
    """Candidate strict version check between the read and write inside append."""
    service, tokens = writers
    read = service.brain.read

    def edit_after_read(*args, **kwargs):
        snapshot = read(*args, **kwargs)
        monkeypatch.setattr(service.brain, "read", read)
        service.write(tokens[1], PATH, EDIT_A, "other edit", base_version=1)
        return snapshot

    monkeypatch.setattr(service.brain, "read", edit_after_read)
    with pytest.raises(ConflictError):
        service.append(tokens[0], PATH, "Y", "pinned", base_version=1)
    assert service.read(tokens[0], PATH)["content"] == EDIT_A
