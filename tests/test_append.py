"""Действие append: безопасное дописывание без полной перезаписи."""

from __future__ import annotations

import threading

import pytest

from artek_brain import ConflictError, NotFoundError, SecretDetectedError
from artek_brain.service import Service
from artek_brain.mcp_server import BrainMCP

LOG = """---
type: reference
updated: 2020-01-01
---
# Журнал

## 02.12: вторая запись
текст 2

## 01.12: первая запись
текст 1

# Хвост
конец
"""


@pytest.fixture()
def svc(tmp_path):
    service = Service(tmp_path / "svc")
    token = str(service.access.create_token("root", "owner"))
    service.write(token, "notes/log.md", LOG, "старт")
    try:
        yield service, token
    finally:
        service.close()


def _read(svc_tok):
    service, token = svc_tok
    return service.read(token, "notes/log.md")["content"]


def test_append_to_end_of_document(svc) -> None:
    service, token = svc
    res = service.append(token, "notes/log.md", "## новая\nабв", "итог")
    text = _read(svc)
    assert text.endswith("конец\n\n## новая\nабв\n")
    assert res["version"] == 2 and res["inserted_at_line"] == text.splitlines().index("## новая") + 1
    assert res["touched_updated"] is True and "updated: 2020-01-01" not in text
    assert text.startswith("---\ntype: reference\nupdated: 20")


def test_append_end_of_section_includes_subsections(svc) -> None:
    service, token = svc
    service.append(token, "notes/log.md", "добавка", "итог", section="Журнал", touch_updated=False)
    text = _read(svc)
    assert "текст 1\n\nдобавка\n\n# Хвост" in text
    assert "updated: 2020-01-01" in text


def test_append_after_heading(svc) -> None:
    service, token = svc
    res = service.append(
        token, "notes/log.md", "## 03.12: новая\nпункт", "итог",
        section="## Журнал", position="after_heading",
    )
    lines = _read(svc).splitlines()
    i = lines.index("# Журнал")
    assert lines[i + 1] == "" and lines[i + 2] == "## 03.12: новая"
    assert lines[i + 3] == "пункт" and lines[i + 4] == "" and lines[i + 5] == "## 02.12: вторая запись"
    assert res["inserted_at_line"] == i + 3


def test_append_missing_section_is_clear_error(svc) -> None:
    service, token = svc
    with pytest.raises(NotFoundError) as err:
        service.append(token, "notes/log.md", "x", "r", section="Нет такого")
    assert "Журнал" in str(err.value)
    assert _read(svc) == LOG


def test_append_after_heading_needs_section(svc) -> None:
    service, token = svc
    with pytest.raises(Exception):
        service.append(token, "notes/log.md", "x", "r", position="after_heading")


def test_append_rejects_secret(svc) -> None:
    service, token = svc
    with pytest.raises(SecretDetectedError):
        service.append(token, "notes/log.md", "ключ AKIA" + "ABCDEFGHIJKLMNOP", "r")
    assert _read(svc) == LOG


def test_append_stale_base_version_conflicts(svc) -> None:
    service, token = svc
    service.append(token, "notes/log.md", "первое", "r")
    with pytest.raises(ConflictError):
        service.append(token, "notes/log.md", "второе", "r", base_version=1)
    assert "второе" not in _read(svc)
    service.append(token, "notes/log.md", "второе", "r", base_version=2)
    assert "второе" in _read(svc)


def test_concurrent_appends_without_base_version_lose_nothing(svc) -> None:
    service, token = svc
    errors: list[Exception] = []

    def work(n: int) -> None:
        try:
            service.append(token, "notes/log.md", f"запись-{n}", f"r{n}")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    text = _read(svc)
    assert all(f"запись-{n}" in text for n in range(8))
    assert "текст 1" in text


def test_append_does_not_clobber_foreign_edit(svc) -> None:
    service, token = svc
    # Чужая правка между «чтением» и записью: append читает свежую версию.
    service.write(token, "notes/log.md", LOG + "\nчужое\n", "чужая", base_version=1)
    service.append(token, "notes/log.md", "моё", "r")
    text = _read(svc)
    assert "чужое" in text and "моё" in text


def test_append_creates_missing_document(svc) -> None:
    service, token = svc
    res = service.append(token, "notes/new.md", "# Новый\nтекст", "создание")
    assert res["version"] == 1
    assert service.read(token, "notes/new.md")["content"] == "# Новый\nтекст\n"


def test_append_through_mcp_op(svc) -> None:
    service, token = svc
    app = BrainMCP(service, token)
    text, is_error = app.call("brain_op", {
        "action": "append", "path": "notes/log.md", "text": "через mcp",
        "reason": "r", "section": "Журнал", "position": "after_heading",
    })
    assert not is_error, text
    assert "через mcp" in _read(svc)
    assert "append" in app.call("brain_help", {"topic": "append"})[0]
    assert "append" in app.call("brain_help", {})[0]


def test_append_before_heading(svc) -> None:
    service, token = svc
    service.append(
        token, "notes/log.md", "## 03.12: перед\nпункт", "итог",
        section="02.12: вторая запись", position="before_heading",
    )
    lines = _read(svc).splitlines()
    i = lines.index("## 03.12: перед")
    assert lines[i - 1] == "" and lines[i + 1] == "пункт"
    assert lines[i + 2] == "" and lines[i + 3] == "## 02.12: вторая запись"
    assert "текст 2" in lines
