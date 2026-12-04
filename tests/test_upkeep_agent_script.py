"""Скрипт ночного разбора: выбор документов и задание агенту."""

from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "upkeep_agent.py"
spec = importlib.util.spec_from_file_location("upkeep_agent", SCRIPT)
upkeep_agent = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(upkeep_agent)


def _task(path: str, created: str, detail: str = "срок прошёл", escalated: bool = False) -> dict:
    return {"path": path, "created_at": created, "detail": detail, "escalated": escalated}


def test_group_by_doc_escalated_first_and_limited() -> None:
    tasks = [
        _task("docs/new.md", "2026-12-04"),
        _task("docs/old.md", "2026-11-20"),
        _task("docs/hot.md", "2026-12-01", escalated=True),
        _task("docs/old.md", "2026-11-25", "решение изменилось"),
        _task("docs/extra.md", "2026-12-05"),
    ]
    docs = upkeep_agent.group_by_doc(tasks, limit=3)
    assert list(docs) == ["docs/hot.md", "docs/old.md", "docs/new.md"]
    assert docs["docs/old.md"] == ["срок прошёл", "решение изменилось"]


def test_build_prompt_lists_docs_and_code() -> None:
    docs = upkeep_agent.group_by_doc([_task("docs/a.md", "2026-12-01")], limit=5)
    prompt = upkeep_agent.build_prompt(docs, ["/src/repo"], "2026-12-04")
    assert "- docs/a.md: срок прошёл" in prompt
    assert "- /src/repo" in prompt
    assert "notes/2026-12-04-upkeep.md" in prompt
    assert "confirm_fresh" in prompt


def test_build_prompt_without_code() -> None:
    docs = upkeep_agent.group_by_doc([_task("docs/a.md", "2026-12-01")], limit=5)
    assert "не указан" in upkeep_agent.build_prompt(docs, [], "2026-12-04")
