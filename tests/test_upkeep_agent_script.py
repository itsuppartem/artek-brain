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


def test_owner_only_doc_with_proposal_is_skipped() -> None:
    tasks = [_task("README.md", "2026-12-01"), _task("docs/a.md", "2026-12-01"),
             _task("rules/x.md", "2026-12-01")]
    inbox = [{"path": "owner/inbox/2026-12-05-upkeep-readme.md", "kind": "file",
              "ts": "2026-12-05T03:40:00+00:00"}]
    kept = upkeep_agent.skip_already_proposed(tasks, inbox)
    assert [t["path"] for t in kept] == ["docs/a.md", "rules/x.md"]


def test_bloated_docs_become_tasks_biggest_first() -> None:
    files = [
        {"path": "docs/small.md", "kind": "file", "size": 10 * 1024},
        {"path": "docs/big.md", "kind": "file", "size": 60 * 1024},
        {"path": "docs/huge.md", "kind": "file", "size": 139 * 1024},
    ]
    tasks = upkeep_agent.bloated_tasks(files, 40, "2026-12-12T00:00:00+00:00")
    assert [t["path"] for t in tasks] == ["docs/huge.md", "docs/big.md"]
    assert "archive/huge-history.md" in tasks[0]["detail"]


def test_is_owner_only() -> None:
    assert upkeep_agent.is_owner_only("README.md")
    assert upkeep_agent.is_owner_only("owner/inbox/a.md")
    assert not upkeep_agent.is_owner_only("docs/README.md")


def test_decisions_are_never_bloat_tasks() -> None:
    files = [{"path": "docs/decisions.md", "kind": "file", "size": 90 * 1024}]
    assert upkeep_agent.bloated_tasks(files, 40, "2026-12-12T00:00:00+00:00") == []


def test_work_log_is_never_bloat_task() -> None:
    files = [{"path": "projects/x/work-log.md", "kind": "file", "size": 170 * 1024}]
    assert upkeep_agent.bloated_tasks(files, 50, "2026-12-12T00:00:00+00:00") == []


def test_journal_headings_counts_log_style_sections() -> None:
    text = """# Задачи
## Виды задач
## Раздача
## Старший объясняет просрочку (PR #176, 02.12.2026)
## Личная страница /m (07.12.2026, PR #242)
## Обновление 11.12.2026 ~16:50 (перекрывает строку выше)
## Права кнопок бота (решение 11.12.2026, ветка fix/bot-assign-perm)
### 11.12.2026: жалобы старшего
"""
    assert upkeep_agent.journal_headings(text) == 5


def test_journal_tasks_skip_logs_and_small_counts() -> None:
    log = "\n".join(f"## {d:02d}.12.2026: работа" for d in range(1, 12))
    docs = {"docs/a.md": log, "projects/x/work-log.md": log, "docs/b.md": "## Тема\n## PR #1"}
    tasks = upkeep_agent.journal_tasks(docs, 5, "2026-12-12T00:00:00+00:00")
    assert [t["path"] for t in tasks] == ["docs/a.md"]
    assert "archive/a-history.md" in tasks[0]["detail"]


def test_history_docs_are_logs() -> None:
    log = "\n".join(f"## {d:02d}.12.2026: работа" for d in range(1, 12))
    docs = {"docs/history.md": log, "archive/schedule-history.md": log}
    assert upkeep_agent.journal_tasks(docs, 5, "2026-12-12T00:00:00+00:00") == []
    files = [{"path": "docs/history.md", "kind": "file", "size": 90 * 1024}]
    assert upkeep_agent.bloated_tasks(files, 50, "2026-12-12T00:00:00+00:00") == []


def test_history_path_and_dated_decision_logs() -> None:
    assert upkeep_agent.history_path("docs/tasks.md") == "archive/tasks-history.md"
    assert upkeep_agent.history_path("projects/ae/infra/net.md") == "archive/ae/net-history.md"
    assert upkeep_agent.is_log("projects/ae/decisions-2026-11-10.md", upkeep_agent.JOURNAL_SKIP)
    assert not upkeep_agent.is_log("docs/decision-tree.md", upkeep_agent.JOURNAL_SKIP)


def test_closed_prefix_rule_in_prompt() -> None:
    docs = upkeep_agent.OrderedDict([("projects/ae/closed/x.md", ["устарел"])])
    plain = upkeep_agent.build_prompt(docs, [], "2026-12-14")
    assert "Закрытые папки" not in plain
    prompt = upkeep_agent.build_prompt(docs, [], "2026-12-14", ["projects/ae/closed"])
    assert "Закрытые папки: projects/ae/closed/." in prompt
    assert "<папка>/notes/2026-12-14-upkeep.md" in prompt
    assert upkeep_agent.history_path(
        "projects/ae/closed/net.md", ("projects/ae/closed",)
    ) == "projects/ae/closed/archive/net-history.md"
    assert upkeep_agent.history_path("projects/ae/net.md", ("projects/ae/closed",)) == (
        "archive/ae/net-history.md"
    )
