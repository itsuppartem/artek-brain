"""Откат, удаление и восстановление поверх версий, хранимых дельтой.

Раньше откат записывал только строку в ``versions`` без файла содержимого.
Если целевая версия хранилась дельтой, полного файла с её sha не было, и
следующая правка (дельта от отката) не читалась. Индекс поиска при открытии
читает текущие версии, поэтому один такой документ ронял весь мозг
(инциденты 26.11, 27.11 и 01.12.2026).
"""

from __future__ import annotations

from pathlib import Path

from artek_brain import Store
from artek_brain.search import Search


def _text(tag: str, lines: int = 200) -> str:
    body = "\n".join(f"строка {i}: общий текст графика смен" for i in range(lines))
    return f"# График\n\n{body}\n\n## Хвост\n\n{tag}\n"


def _history_with_delta(store: Store, path: str = "docs/schedule.md") -> None:
    store.write(path, _text("v1"), "agent", "v1")
    store.write(path, _text("v2"), "agent", "v2", base_version=1)
    store.write(path, _text("v3"), "agent", "v3", base_version=2)
    row = store.storage.get_storage(path, 2)
    assert row is not None and row["kind"] == "delta"


def test_write_after_rollback_to_delta_is_readable(store: Store) -> None:
    _history_with_delta(store)
    store.rollback_version("docs/schedule.md", 2, "agent", "затёр документ")
    store.write("docs/schedule.md", _text("v5"), "agent", "правка", base_version=4)

    assert store.read("docs/schedule.md").content == _text("v5")
    assert store.read("docs/schedule.md", version=4).content == _text("v2")


def test_rollback_stores_content_row(store: Store) -> None:
    _history_with_delta(store)
    result = store.rollback_version("docs/schedule.md", 2, "agent", "откат")
    assert store.storage.get_storage("docs/schedule.md", result.version) is not None


def test_delete_restore_then_write_is_readable(store: Store) -> None:
    _history_with_delta(store)
    store.delete("docs/schedule.md", "agent", "удалить")
    store.restore("docs/schedule.md", "agent", "вернуть")
    store.write("docs/schedule.md", _text("v6"), "agent", "правка", base_version=5)
    assert store.read("docs/schedule.md").content == _text("v6")


def _break_like_old_rollback(store: Store, path: str, to_version: int) -> int:
    """Сделать откат так, как его делал старый код: без записи о хранении."""
    current = store.read(path).version
    info = store._version_info(store._version_row_locked(path, to_version))
    with store._conn:
        store._insert_version(
            path, current + 1, current, info.sha256, info.size,
            "agent", "старый откат", "2026-12-01T08:38:59+00:00", None, "rollback",
        )
        store._conn.execute(
            "UPDATE documents SET current_version=? WHERE path=?", (current + 1, path)
        )
    return current + 1


def test_old_broken_rollback_is_read_through_alias(tmp_path: Path) -> None:
    root = tmp_path / "brain"
    store = Store(root)
    _history_with_delta(store)
    n = _break_like_old_rollback(store, "docs/schedule.md", 2)
    # Правка поверх старого отката: дельта от версии без файла.
    store.write("docs/schedule.md", _text("v5"), "agent", "правка", base_version=n)
    store.close()

    reopened = Store(root)
    try:
        assert reopened.read("docs/schedule.md").content == _text("v5")
        assert reopened.read("docs/schedule.md", version=n).content == _text("v2")
        Search(reopened)  # индекс при открытии читает все текущие версии
    finally:
        reopened.close()


def test_repair_materializes_missing_content(store: Store) -> None:
    _history_with_delta(store)
    n = _break_like_old_rollback(store, "docs/schedule.md", 2)
    assert store.storage.get_storage("docs/schedule.md", n) is None

    report = store.repair_storage()
    assert report["repaired"] == [{"path": "docs/schedule.md", "n": n}]
    assert report["failed"] == []
    assert store.storage.get_storage("docs/schedule.md", n) is not None
    assert store.repair_storage()["repaired"] == []


def test_search_skips_unreadable_document(store: Store) -> None:
    store.write("ok.md", "# Ок\n\nграфик смен\n", "agent", "v1")
    store.write("bad.md", "# Плохой\n\nграфик\n", "agent", "v1")
    sha = store._version_info(store._version_row_locked("bad.md", 1)).sha256
    blob = store.blobs_dir / sha[:2] / sha[2:]
    blob.unlink()

    engine = Search(store)
    hits = engine.search("график")
    assert any(hit.path == "ok.md" for hit in hits.items)
    assert "bad.md" in engine.broken_paths
