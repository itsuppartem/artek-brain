#!/usr/bin/env python3
"""Ночной разбор задач на обновление памяти силами агента.

Берёт открытые задачи upkeep (устарел по сроку, изменилось решение, отстал от
заметок), группирует по документу и отдаёт агенту (по умолчанию opencode).
Агент сверяет каждый документ с заметками после его правки и с кодом, затем
либо переписывает документ под текущее состояние (brain_write с base_version),
либо подтверждает актуальность с конкретной причиной (confirm_fresh). Итог —
заметка notes/<дата>-upkeep.md.

Скрипт вне ядра: ядро мозга не зовёт LLM, этот файл только запускает агента.

Пример:
    scripts/upkeep_agent.py --project "/путь/к/проекту" \
        --code /путь/к/репо --limit 6
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path

PROMPT = """\
Ты разбираешь задачи на обновление общей памяти проекта (MCP-сервер brain).
Владелец спит, спросить некого. Сегодня {today}.

Сначала: brain_op(action="brief").

Документы на разбор (по порядку, каждый до конца):
{docs}

Код проекта для сверки (только чтение, ничего не меняй и не коммить):
{code}

Для КАЖДОГО документа:
1. Прочитай его целиком через brain_read (дочитай, если ответ обрезан).
   Запомни версию — она нужна как base_version.
2. Узнай, что менялось после его последней правки:
   - заметки: brain_op(action="changes") и brain_search по теме документа,
     прочитай заметки из notes/ за период после правки, которые касаются темы;
   - решения: если причина «Решение изменилось», прочитай указанный раздел
     docs/decisions.md;
   - код: `git -C <репо> log --since=<дата правки> --oneline` и нужные файлы,
     если документ описывает код, сервер или процесс.
3. Реши:
   а) Факты устарели или противоречат заметкам/коду/решению — перепиши
      документ так, чтобы он описывал, КАК ЕСТЬ СЕЙЧАС: исправь нужные места
      в тексте, устаревшее убери. Не дописывай «обновление от …» в конец и
      не заводи разделов «PR #N, дата»: правка вплетается в раздел своей темы.
      Если причина «Разросся» — перепиши документ по темам как текущее
      состояние, а хронологию (что и когда менялось, номера PR) перенеси в
      archive/<имя>-history.md по строке на изменение, свежее сверху.
      Ничего содержательного не теряй: факт либо в документе, либо в истории.
      brain_write(path, content, reason, base_version=<версия из шага 1>).
      Причина — коротко, что поправлено и по какому источнику.
   б) Всё верно — brain_op(action="confirm_fresh", path=..., reason=...).
      В причине назови, что именно сверил (заметки, коммиты, файлы).
      Подтверждать без проверки нельзя.
   в) Документ меняет только владелец (README.md, rules/, approved/, owner/)
      или правка требует его решения — не правь, а положи предложение в
      owner/inbox/{today}-upkeep-<имя>.md: что устарело и готовый текст правки.
   г) Не хватает данных, чтобы проверить, — ничего не подтверждай, опиши в
      итоговой заметке, чего не хватило.
4. Конфликт версий при записи — перечитай документ и повтори правку.

Не трогай другие документы, кроме разбираемых, их задач и итоговой заметки.
Секреты (ключи, пароли, токены) в память не пиши.

В конце запиши заметку notes/{today}-upkeep.md: по каждому документу одна
строка — «исправлен: что», «подтверждён: что сверено», «предложение
владельцу» или «не разобран: почему».
"""


def run(cmd: list[str], cwd: Path, **kw) -> subprocess.CompletedProcess:
    """Запустить команду и вернуть результат (вывод как текст)."""
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, **kw)


def open_tasks(brain: str, project: Path) -> list[dict]:
    """Открытые задачи upkeep из мозга проекта."""
    res = run([brain, "--json", "upkeep", "list", "--status", "open",
               "--limit", "500"], project)
    if res.returncode != 0:
        raise SystemExit(f"brain upkeep list: {res.stderr.strip()}")
    return json.loads(res.stdout)["items"]


OWNER_ONLY = ("README.md", "rules/", "approved/", "owner/")
BLOAT_REASON = ("Разросся ({kb} КБ): перепиши как текущее состояние по темам, "
                "хронологию изменений вынеси в {history}")


def is_owner_only(path: str) -> bool:
    """Путь, который меняет только владелец."""
    return any(path == p or (p.endswith("/") and path.startswith(p)) for p in OWNER_ONLY)


def list_files(brain: str, project: Path, prefix: str) -> list[dict]:
    """Все файлы под префиксом (рекурсивно) из `brain ls --json`."""
    res = run([brain, "--json", "ls", prefix], project)
    if res.returncode != 0:
        return []
    files: list[dict] = []
    for node in json.loads(res.stdout).get("nodes", []):
        if node["kind"] == "dir":
            files += list_files(brain, project, node["path"])
        else:
            files.append(node)
    return files


def proposed_stems(inbox: list[dict]) -> dict[str, str]:
    """Для каждого имени документа — время последнего предложения upkeep во входящих."""
    out: dict[str, str] = {}
    for node in inbox:
        name = node["path"].rsplit("/", 1)[-1].removesuffix(".md")
        if "-upkeep-" in name:
            stem = name.split("-upkeep-", 1)[1]
            out[stem] = max(out.get(stem, ""), node.get("ts") or "")
    return out


def is_log(path: str, skip: tuple[str, ...]) -> bool:
    """Журнал по природе: решения, журнал работ, история — их не переписывают в темы."""
    stem = stem_of(path)
    return (any(stem == k or stem.startswith(k + "-") for k in skip)
            or stem == "history" or stem.endswith("-history"))


def history_path(path: str, closed: tuple[str, ...] = ()) -> str:
    """Куда писать хронологию документа: archive/<проект>/<имя>-history.md.

    docs/x.md → archive/x-history.md; projects/p/…/x.md → archive/p/x-history.md.
    Документ из закрытой папки — в её же archive/, чтобы хронология не открылась.
    """
    for prefix in closed:
        prefix = prefix.strip("/")
        if path.startswith(prefix + "/"):
            return f"{prefix}/archive/{stem_of(path)}-history.md"
    parts = path.split("/")
    sub = f"{parts[1]}/" if parts[0] == "projects" and len(parts) > 2 else ""
    return f"archive/{sub}{stem_of(path)}-history.md"


def stem_of(path: str) -> str:
    """Короткое имя документа: docs/modules/extension.md → extension."""
    return path.rsplit("/", 1)[-1].removesuffix(".md").lower()


def skip_already_proposed(tasks: list[dict], inbox: list[dict]) -> list[dict]:
    """Убрать задачи по документам владельца, если предложение по ним уже лежит.

    Агент не может менять документы владельца, а входящие — только создавать,
    поэтому без этой проверки каждую ночь появлялось новое одинаковое предложение.
    """
    proposed = proposed_stems(inbox)
    return [t for t in tasks
            if not (is_owner_only(t["path"]) and stem_of(t["path"]) in proposed)]


JOURNAL_SKIP = ("decisions", "work-log")
JOURNAL_HEADING = re.compile(
    r"^#{2,4} .*("
    r"\b\d{1,2}\.\d{1,2}\.(?:20)?\d{2}\b|\b20\d{2}-\d{2}-\d{2}\b"  # дата
    r"|\bPR\s*#?\d+|pull/\d+|#\d{2,4}\b"                         # номер PR
    r"|ветк[аеи]\b|\bкоммит|\bbranch\b|\bcommit\b"                 # ветка, коммит
    r"|обновлени[ея]|перекрывает|\bupdate\b"                        # приписки
    r")",
    re.IGNORECASE | re.MULTILINE,
)
JOURNAL_REASON = ("Похож на журнал ({n} разделов с датой, PR, веткой или «обновлением»): "
                  "вплети их в разделы по темам как текущее состояние, хронологию — "
                  "в {history}")


def journal_headings(text: str) -> int:
    """Сколько заголовков разделов выглядят как запись журнала, а не тема."""
    return len(JOURNAL_HEADING.findall(text))


def journal_tasks(docs: dict[str, str], limit: int, now: str,
                  closed: tuple[str, ...] = ()) -> list[dict]:
    """Псевдозадачи «вплести журнал в темы» для документов с журнальными разделами.

    Ловит разрастание задолго до порога размера: документ на 20 КБ из разделов
    «PR #N, дата» агенты читают так же плохо, как на 100 КБ.
    """
    out = []
    for path, text in docs.items():
        if is_log(path, JOURNAL_SKIP) or is_owner_only(path):
            continue
        n = journal_headings(text)
        if n > limit:
            out.append({"path": path, "created_at": now, "escalated": False,
                        "detail": JOURNAL_REASON.format(n=n, history=history_path(path, closed))})
    return sorted(out, key=lambda t: -int(t["detail"].split("(")[1].split()[0]))


def read_text(brain: str, project: Path, path: str) -> str:
    """Текст текущей версии документа (пусто, если не прочитался)."""
    res = run([brain, "--json", "read", path], project)
    if res.returncode != 0:
        return ""
    return json.loads(res.stdout).get("content") or ""


def bloated_tasks(files: list[dict], limit_kb: int, now: str,
                  skip: tuple[str, ...] = ("decisions", "work-log"),
                  closed: tuple[str, ...] = ()) -> list[dict]:
    """Псевдозадачи «сжать» для разросшихся справочных документов.

    Журналы (``skip``) не трогаем: в журнале решений слова владельца, а журнал
    работ по природе хронологический — его не сжимают, а архивируют по датам.
    """
    out = []
    for node in files:
        size = node.get("size") or 0
        if (size > limit_kb * 1024 and not is_owner_only(node["path"])
                and not is_log(node["path"], skip)):
            out.append({"path": node["path"], "created_at": now, "escalated": False,
                        "detail": BLOAT_REASON.format(kb=size // 1024,
                                                      history=history_path(node["path"], closed))})
    return sorted(out, key=lambda t: -int(t["detail"].split("(")[1].split()[0]))


def group_by_doc(tasks: list[dict], limit: int) -> "OrderedDict[str, list[str]]":
    """Задачи по документам: сначала эскалированные, потом самые старые."""
    tasks = sorted(tasks, key=lambda t: (not t.get("escalated"), t["created_at"]))
    docs: OrderedDict[str, list[str]] = OrderedDict()
    for t in tasks:
        if t["path"] not in docs and len(docs) >= limit:
            continue
        docs.setdefault(t["path"], []).append(t["detail"])
    return docs


CLOSED_RULE = """
Закрытые папки: {closed}. Их не видят часть агентов (токены с deny).
Итоги по документам из них пиши в заметку <папка>/notes/{today}-upkeep.md внутри
той же закрытой папки, а в открытые документы и notes/ их содержание, названия
и причины правок не переноси. Хронология закрытого документа — тоже внутри
его папки: <папка>/archive/<имя>-history.md.
"""


def build_prompt(
    docs: "OrderedDict[str, list[str]]",
    code: list[str],
    today: str,
    closed: list[str] | None = None,
) -> str:
    """Собрать задание агенту; closed — папки, закрытые для части агентов."""
    lines = [f"- {p}: " + "; ".join(reasons) for p, reasons in docs.items()]
    code_lines = [f"- {c}" for c in code] or ["- (не указан: сверяй только с заметками)"]
    prompt = PROMPT.format(today=today, docs="\n".join(lines), code="\n".join(code_lines))
    if closed:
        prompt += CLOSED_RULE.format(
            closed=", ".join(c.rstrip("/") + "/" for c in closed), today=today
        )
    return prompt


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True, type=Path,
                    help="папка проекта с .brain и opencode.json")
    ap.add_argument("--code", action="append", default=[],
                    help="репозиторий кода для сверки (можно несколько)")
    ap.add_argument("--limit", type=int, default=6, help="документов за запуск")
    ap.add_argument("--model", default="opencode-go/deepseek-v4.1-flash")
    ap.add_argument("--variant", default="high")
    ap.add_argument("--timeout", type=int, default=3600, help="секунд на запуск")
    ap.add_argument("--brain", default=shutil.which("brain") or "brain")
    ap.add_argument("--opencode", default=shutil.which("opencode") or "opencode")
    ap.add_argument("--bloat-kb", type=int, default=50,
                    help="документы docs/ больше этого размера отдать на сжатие (0 — выкл.)")
    ap.add_argument("--journal-headings", type=int, default=5,
                    help="больше стольких журнальных заголовков — отдать на переписывание (0 — выкл.)")
    ap.add_argument("--closed-prefix", action="append", default=[],
                    help="папка памяти, закрытая для части агентов (scope deny): "
                         "итоги по ней не попадут в открытые заметки")
    ap.add_argument("--bloat-prefix", action="append",
                    help="папка со справочными документами для проверки размера (по умолчанию docs)")
    ap.add_argument("--dry-run", action="store_true", help="только показать задание")
    args = ap.parse_args()

    project = args.project.resolve()
    # Хранилище может жить вне проекта (BRAIN_HOME): тогда замок — во временной папке.
    store_dir = project / ".brain"
    lock_dir = store_dir if store_dir.is_dir() else Path(os.environ.get("TMPDIR", "/tmp"))
    lock_path = lock_dir / f"upkeep-agent-{hashlib.sha1(str(project).encode()).hexdigest()[:10]}.lock"
    lock = open(lock_path, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("уже идёт другой разбор, выхожу")
        return 0

    now = dt.datetime.now(dt.timezone.utc).isoformat()
    tasks = skip_already_proposed(open_tasks(args.brain, project),
                                  list_files(args.brain, project, "owner/inbox"))
    if args.bloat_kb:
        files = [f for prefix in (args.bloat_prefix or ["docs"])
                 for f in list_files(args.brain, project, prefix)]
        tasks += bloated_tasks(files, args.bloat_kb, now, closed=tuple(args.closed_prefix))
    if args.journal_headings:
        files = [f for prefix in (args.bloat_prefix or ["docs"])
                 for f in list_files(args.brain, project, prefix)]
        files += list_files(args.brain, project, "status.md") + list_files(args.brain, project, "backlog.md")
        texts = {f["path"]: read_text(args.brain, project, f["path"])
                 for f in files if f["path"].endswith(".md")}
        tasks += journal_tasks(texts, args.journal_headings, now, tuple(args.closed_prefix))
    docs = group_by_doc(tasks, args.limit)
    if not docs:
        print("открытых задач нет")
        return 0
    today = dt.datetime.now().strftime("%Y-%m-%d")
    prompt = build_prompt(docs, args.code, today, args.closed_prefix)
    print(f"{today}: на разбор {len(docs)} док.: {', '.join(docs)}", flush=True)
    if args.dry_run:
        print(prompt)
        return 0

    cmd = [args.opencode, "run", "--auto", "--dir", str(project), "-m", args.model,
           "--title", f"upkeep {today}"]
    if args.variant:
        cmd += ["--variant", args.variant]
    env = dict(os.environ, BRAIN_CLIENT="opencode", BRAIN_SESSION=f"upkeep-{today}")
    try:
        res = subprocess.run(cmd + [prompt], cwd=project, env=env, text=True,
                             timeout=args.timeout)
    except subprocess.TimeoutExpired:
        print(f"агент не уложился в {args.timeout} с", file=sys.stderr)
        return 2

    left = {t["path"] for t in open_tasks(args.brain, project)} & set(docs)
    print(f"готово: разобрано {len(docs) - len(left)} из {len(docs)}; "
          f"остались открытыми: {', '.join(sorted(left)) or 'нет'}")
    return res.returncode


if __name__ == "__main__":
    sys.exit(main())
