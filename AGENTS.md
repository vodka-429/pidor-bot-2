# AGENTS.md — Pidor Bot

Telegram-бот «пидор дня» с экономикой пидор-койнов. Python, python-telegram-bot (async), SQLModel + PostgreSQL, alembic. Деплой — GitOps: merge в `main` → CI собирает образ → ArgoCD на vdsina1.

## Неочевидное

- **Python:** прод — 3.13, CI-тесты — 3.10. Синтаксис и stdlib — не новее 3.10.
- **Боевой конфиг чатов** — `gameConfig` в `deploy/charts/app/values.yaml`. Его правка после merge сразу меняет прод. Версию образа в `values*.yaml` ведёт CI — не трогай.
- **Меню команд Telegram** — `bot/setup_commands.py` (выполняется при деплое). `docs/commands.txt` устарел.
- **Тесты без Postgres:** моки из `tests/conftest.py` или in-memory SQLite (пример — `tests/handlers/game/test_draw_schedule.py`). Время — через `current_datetime()` и моки, не хардкоженные даты.
- **CI коммитит в `main`** bump образа после каждого merge → перед push: `git fetch origin main && git rebase origin/main`.

## Чеклист изменения

- Модели (`bot/app/models.py`) → миграция в `migrations/versions/`, `down_revision` = текущий head, head остаётся один. Применяется сама при деплое.
- Новая команда → `bot/dispatcher.py` + `bot/setup_commands.py`.
- Новый параметр или флаг → поле с docstring в `GameConstants` (`bot/handlers/game/config.py`) + `game_config.example.json`. Новая фича по умолчанию выключена и включается через `chat_overrides`, сначала в тестовом чате `-1003932067905`.
- Заметная для игроков фича → «Новые функции» в `README.md`.
- Экономика койнов → `vibe/pidorcoins-economy.md`: механика и статус фичи (IDEA → PILOT → RELEASED). Историю изменений туда не пиши — она в git и PR.
- Анонс в `/pidornews` (`changelog_service.py`) — только по решению человека.
- Тесты на новую логику обязательны.

## Правила

- Ответы — на русском; коммиты и PR — на английском, conventional commits.
- Если у тебя установлен скилл или стиль `pohuy` — используй его в чате всегда, с первого ответа. Нет — отвечай обычно, ничего не ищи и не ставь. Код, комментарии, коммиты, PR и доки — без мата в любом случае. Тексты бота — без мата, кроме конкретных фраз, которые владелец явно утвердил (пример: «дал пизды» в итоге «Раз на раз»).
- Работа — в ветке `feat/<слаг>` или `fix/<слаг>` от `origin/main`; в `main` не коммитить.
- Для задач на изменение репозитория агент сам коммитит правки, открывает PR в `main` и проверяет CI. Владелец смотрит PR по своей явной просьбе.
- Когда владелец поручил merge или выкладку для текущей задачи, агент после успешных проверок сам мержит PR и проверяет сборку образа и готовность новой версии на `vdsina1`.
- Инфраструктуру (k8s, helm, terraform, ansible, ручные миграции) агенты не трогают.

## Агенты и скиллы

- Единый источник субагентов (`architect`, `coder`, `reviewer`) — `.agents/roles/` (`manifest.json` + `<role>.md`). После правки запускай `python3 scripts/sync_agents.py` — скрипт обновляет манифесты для Antigravity (`.agents/agents/`), Claude Code (`.claude/agents/`) и Codex (`.codex/agents/` + `.codex/config.toml`), а `pytest` проверяет, что они не разошлись.
- Единый источник скиллов (`/feature`, `/review` и новых) — `.agents/skills/<name>/SKILL.md` (Antigravity и Codex читают нативно; Claude Code — через симлинки `.claude/skills/<name>`, которые тоже поддерживает `scripts/sync_agents.py`).

