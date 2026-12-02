# Правила для агентов (Artek Brain)
- Ты работаешь только в своей git-копии (git worktree), ветка agent/<имя-работы>. Не пушь, git config не трогай, --no-verify нельзя.
- Читай docs/TZ.md. В ядре НЕТ вызовов LLM и сети. Только stdlib (+ pytest для тестов; mcp-пакет только в слое интерфейса).
- Python 3.12+, uv. Запуск тестов: `uv run pytest -q`.
- Не меняй чужие модули без нужды; публичные функции — с типами и docstring (по-русски коротко).
- Не подделывай результат: не зашивай числа, не мокай то, что должно работать по-настоящему. Тесты должны проверять поведение (в том числе отказы и конфликты).
- Секреты не печатай и не коммить.
- В конце: `uv run pytest -q` зелёный, коммит(ы) в conventional commits (feat/fix/test/docs), и файл notes/<имя-работы>.md: что сделано, как проверить, что не сделано (до 20 строк).
- Коммит-сообщение заканчивай строкой `Co-Authored-By: DeepSeek Agent <noreply@opencode.ai>`.
- Дописывание в документ или журнал без полной перезаписи: `brain_op(action="append", path, text, reason, section?, position?)` (`end` или `after_heading`, `base_version` необязателен, `touch_updated` по умолчанию true). CLI: `brain append`, HTTP: `POST /append`.
