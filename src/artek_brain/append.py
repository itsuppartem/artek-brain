"""Дописывание куска Markdown в документ: чистая функция без доступа к хранилищу."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .errors import NotFoundError, ValidationError
from .store import _split_sections

POSITIONS = ("end", "after_heading", "before_heading")
_UPDATED_RE = re.compile(r"^(updated:[ \t]*)(.*?)[ \t]*$")


@dataclass(frozen=True)
class AppendPlan:
    """Результат вставки: новый текст и куда попал кусок."""

    content: str
    line: int
    lines_added: int
    touched_updated: bool


def _normalize_heading(title: str) -> str:
    return title.strip().lstrip("#").strip()


def _find_section(text: str, section: str) -> tuple[int, int, int]:
    """Вернуть смещения: начало раздела, после строки заголовка, конец с подразделами."""
    sections = _split_sections(text)
    target = _normalize_heading(section)
    index: int | None = None
    for i, item in enumerate(sections):
        if item.title and item.title == target:
            index = i
            break
    if index is None:
        for i, item in enumerate(sections):
            if item.title and item.title.lower() == target.lower():
                index = i
                break
    if index is None:
        titles = [item.title for item in sections if item.title]
        listing = ", ".join(f"«{t}»" for t in titles[:40]) or "нет заголовков"
        raise NotFoundError(
            f"Раздел «{section}» не найден. Доступные разделы: {listing}.",
            hint="Передайте section с точным заголовком (символы # необязательны).",
        )
    offset = sum(len(item.text) for item in sections[:index])
    head_end = offset + len(sections[index].text.splitlines(keepends=True)[0])
    level = sections[index].level
    end = offset
    for j in range(index, len(sections)):
        item = sections[j]
        if j > index and item.title and item.level <= level:
            break
        end += len(item.text)
    return offset, head_end, end


def touch_updated(text: str, date: str) -> tuple[str, bool]:
    """Поставить дату в поле updated: frontmatter, если оно там есть."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return text, False
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return text, False
        match = _UPDATED_RE.match(lines[i].rstrip("\r\n"))
        if match:
            if match.group(2) == date:
                return text, False
            ending = lines[i][len(lines[i].rstrip("\r\n")):]
            lines[i] = f"{match.group(1)}{date}{ending}"
            return "".join(lines), True
    return text, False


def plan_append(
    text: str,
    chunk: str,
    *,
    section: str | None = None,
    position: str = "end",
    touch: bool = True,
    date: str = "",
) -> AppendPlan:
    """Вставить chunk в text: в конец документа/раздела или сразу после заголовка."""
    if position not in POSITIONS:
        raise ValidationError(
            f"Неизвестная позиция «{position}».",
            hint='position: "end" (по умолчанию), "after_heading" или "before_heading".',
        )
    if not isinstance(chunk, str) or not chunk.strip():
        raise ValidationError("Пустой text: нечего дописывать.", hint="Передайте text.")
    if position != "end" and not section:
        raise ValidationError(
            f"position={position} требует section.",
            hint="Передайте section с заголовком раздела.",
        )
    body = chunk.strip("\n").rstrip() + "\n"
    if section:
        start, head_end, sec_end = _find_section(text, section)
    else:
        start, head_end, sec_end = 0, 0, len(text)
    if position == "before_heading":
        before, rest = text[:start], text[start:]
        if before and not before.endswith("\n"):
            before += "\n"
        if before.strip() and not before.endswith("\n\n"):
            before += "\n"
        new = before + body + "\n" + rest
        line = before.count("\n") + 1
    elif position == "after_heading":
        before, rest = text[:head_end], text[head_end:]
        if before and not before.endswith("\n"):
            before += "\n"
        block = "\n" + body
        if rest and not rest.startswith("\n"):
            block += "\n"
        new = before + block + rest
        line = before.count("\n") + 2
    else:
        before, rest = text[:sec_end], text[sec_end:]
        if before and not before.endswith("\n"):
            before += "\n"
        if before.strip() and not before.endswith("\n\n"):
            before += "\n"
        tail = body
        if rest and not rest.startswith("\n"):
            tail += "\n"
        new = before + tail + rest
        line = before.count("\n") + 1
    touched = False
    if touch and date:
        new, touched = touch_updated(new, date)
    return AppendPlan(new, line, body.count("\n"), touched)
