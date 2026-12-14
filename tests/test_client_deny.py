"""Закрытая папка для токена (scope deny): не читается, не ищется, не видна в брифе."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from artek_brain import Access, PermissionDenied, Scope
from artek_brain.errors import ValidationError
from artek_brain.service import Service

CLOSED = "projects/ae/closed"


def test_deny_overrides_wider_write(access: Access) -> None:
    issued = access.create_token("claude", "human", [("", "write"), (CLOSED, "deny")])
    assert Scope(CLOSED, "deny") in issued.record.scopes
    principal = access.verify(str(issued))
    assert principal.can_read("projects/ae/site.md")
    assert principal.can_write("projects/ae/site.md")
    assert not principal.can_read(f"{CLOSED}/parser.md")
    assert not principal.can_write(f"{CLOSED}/parser.md")
    assert not principal.can_read(CLOSED)
    assert principal.can_read("projects/ae/closed-other.md")
    assert principal.has_any_write()


def test_deny_on_whole_store_and_bad_level_are_refused(access: Access) -> None:
    with pytest.raises(ValidationError):
        access.create_token("x", "agent", [("", "deny")])
    with pytest.raises(ValidationError):
        access.create_token("x", "agent", ["docs:nope"])


def test_deny_scope_from_cli_string(access: Access) -> None:
    issued = access.create_token("x", "human", [":write", f"{CLOSED}:deny"])
    assert Scope(CLOSED, "deny") in issued.record.scopes


def _service(tmp_path: Path) -> tuple[Service, str, str]:
    service = Service(tmp_path / "brain")
    owner = str(service.access.create_token("owner", "owner"))
    claude = str(
        service.access.create_token("claude", "human", [("", "write"), (CLOSED, "deny")])
    )
    return service, owner, claude


def test_closed_folder_is_invisible_to_denied_token(tmp_path: Path) -> None:
    service, owner, claude = _service(tmp_path)
    try:
        service.write(owner, "README.md", "# Проект\n", "старт")
        service.write(owner, f"{CLOSED}/parser.md", "# Парсер\n\nтайныйпарсер правила\n", "правила парсинга")
        service.write(owner, "projects/ae/site.md", "# Сайт\n\nоткрытый текст\n", "сайт")

        for call in (
            lambda: service.read(claude, f"{CLOSED}/parser.md"),
            lambda: service.history(claude, f"{CLOSED}/parser.md"),
            lambda: service.write(claude, f"{CLOSED}/parser.md", "# x\n", "правка"),
            lambda: service.write(claude, f"{CLOSED}/new.md", "# x\n", "новый"),
            lambda: service.delete(claude, f"{CLOSED}/parser.md", "убрать"),
            lambda: service.search(claude, "тайныйпарсер", path_prefix=CLOSED),
        ):
            with pytest.raises(PermissionDenied):
                call()

        assert service.search(claude, "тайныйпарсер")["items"] == []
        assert service.search(owner, "тайныйпарсер")["items"]
        paths = [node["path"] for node in service.ls(claude, "projects/ae")["nodes"]]
        assert "projects/ae/site.md" in paths
        assert not any(path.startswith(CLOSED) for path in paths)
        assert service.who_knows(claude, f"{CLOSED}/parser.md") is None
        assert service.coord_action(claude, "who", path=f"{CLOSED}/parser.md") is None

        brief = service.coord_action(claude, "brief")["brief"]
        assert "parser.md" not in brief and "правила парсинга" not in brief
        assert "projects/ae/site.md" in brief
        assert "parser.md" in service.coord_action(owner, "brief")["brief"]
    finally:
        service.close()


def test_upkeep_tasks_of_closed_folder_are_hidden(tmp_path: Path) -> None:
    root = tmp_path / "brain"
    root.mkdir()
    (root / "settings.json").write_text(
        json.dumps({"decisions": {"require_owner": False}}), encoding="utf-8"
    )
    service = Service(root)
    owner = str(service.access.create_token("owner", "owner"))
    claude = str(
        service.access.create_token("claude", "human", [("", "write"), (CLOSED, "deny")])
    )
    decision = "# Решения\n\n## Релиз\n- Держим релиз.\n"
    try:
        service.write(owner, "docs/decisions.md", decision, "старт")
        service.write(owner, f"{CLOSED}/parser.md", "# Парсер\n\nСм. docs/decisions.md#релиз\n", "п")
        service.write(owner, "projects/ae/site.md", "# Сайт\n\nСм. docs/decisions.md#релиз\n", "с")
        service.upkeep.sync(force=True)
        service.write(
            owner, "docs/decisions.md", decision.replace("Держим", "Выпускаем"), "смена",
            base_version=1,
        )
        service.upkeep.sync(force=True)
        owner_paths = {item["path"] for item in service.upkeep_list(owner)["items"]}
        claude_paths = {item["path"] for item in service.upkeep_list(claude)["items"]}
        assert f"{CLOSED}/parser.md" in owner_paths
        assert f"{CLOSED}/parser.md" not in claude_paths
        assert "projects/ae/site.md" in claude_paths
        brief = service.coord_action(claude, "brief")["brief"]
        assert "parser.md" not in brief
        assert "Задачи на обновление памяти: 1" in brief
    finally:
        service.close()
