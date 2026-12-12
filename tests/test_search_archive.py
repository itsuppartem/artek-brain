"""Архив не мешает обычному поиску, справочные документы выше заметок."""

from __future__ import annotations

from artek_brain import Store
from artek_brain.search import Search


def test_archive_hidden_unless_nothing_else(store: Store) -> None:
    store.write("docs/tasks.md", "# Задачи\n\nраздача моек по сменам\n", "agent", "v1")
    store.write("archive/notes/old.md", "# Старое\n\nраздача моек вручную\n", "agent", "v1")
    store.write("archive/only.md", "# Старое\n\nдежурный курьер\n", "agent", "v1")
    engine = Search(store)

    page = engine.search("раздача моек")
    assert [i.path for i in page.items] == ["docs/tasks.md"]
    assert page.archived is False

    page = engine.search("дежурный курьер")
    assert [i.path for i in page.items] == ["archive/only.md"]
    assert page.archived is True
    assert "archive/" in page.as_dict()["note"]

    page = engine.search("раздача", path_prefix="archive/")
    assert [i.path for i in page.items] == ["archive/notes/old.md"]
    assert page.archived is False


def test_reference_docs_rank_above_notes(store: Store) -> None:
    body = "мойка к выдаче назначается старшему смены\n"
    for i in range(3):
        store.write(f"notes/2026-12-0{i + 1}-wash.md", f"# Мойка {i}\n\n{body}", "agent", "v1")
    store.write("docs/tasks.md", f"# Задачи\n\n{body}\nещё текст про смены и окна\n", "agent", "v1")
    page = Search(store).search("мойка к выдаче")
    assert page.items[0].path == "docs/tasks.md"


def test_old_notes_rank_below_fresh_ones() -> None:
    from datetime import datetime, timezone

    from artek_brain.search import SearchItem, _boosted_score

    now = datetime(2026, 12, 12, tzinfo=timezone.utc)

    def note(ts: str) -> SearchItem:
        return SearchItem(path="notes/x.md", version=1, title="", body_snippet="", doc_type="",
                          status="", tags=(), author="", ts=ts, score=-5.0)

    assert _boosted_score(note("2026-12-10T00:00:00+00:00"), now) == -5.0
    assert _boosted_score(note("2026-11-20T00:00:00+00:00"), now) == -3.0
