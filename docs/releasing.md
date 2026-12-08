# Как выпустить v0.3.0 в GitHub

Релиз — проверенный коммит `main`, неизменяемый тег `v0.3.0` и страница GitHub
Release. Коммит и push сами по себе релиз не создают. Подготовка файлов не означает,
что релиз опубликован. Опубликованные `v0.1.0` и `v0.2.0` не нужно изменять.

## 1. Проверить релизную ветку

Ветка подготовки: `chore/prepare-v0.3.0`. В неё входят версии, документация,
описание CLI RAG и запись фактических проверок. Существующая схема API v0.2
остаётся исторической; актуальный отдельный RAG-поток показан в README.

```bash
git branch --show-current
git status --short
git diff --check
git diff
```

Версия продукта `0.3.0` указана в `pyproject.toml`, `uv.lock`,
`frontend/package.json` и `frontend/package-lock.json`. FastAPI берёт версию из
метаданных установленного Python-пакета; после смены версии выполни
`uv sync --locked --dev --extra ingestion --extra retrieval`. Версия Java-демо независима. `schema_version: 1` у
снимков и экспорта — версия формата данных, её не нужно заменять на `0.3.0`.

Запусти проверки из README **Checks and CI**,
[проверки PostgreSQL](persistence.md#test-databases) и
[браузерные проверки](ui-development.md#browser-end-to-end-checks).
Дополнительно проверь offline evaluation:

```bash
uv run --locked python scripts/evaluate_investigations.py
uv run --locked python scripts/evaluate_investigations.py \
  --dataset evals/metric-boundaries.json --output data/metric-boundary-results.json
```

Live LLM не запускается обычными тестами или CI. Последний [RAG-прогон и выбор
параметров](validation/2026-12-07-rag-budgets.json) сохраняют результаты двух
наборов по два раза: 16 генераций и четыре ожидаемых пропуска. Ревью выполнено
Codex; это не независимое человеческое одобрение и не production accuracy.
Для изменения только версий и документации новый платный запрос не требуется.
Если меняются промпт, корпус, правила или параметры RAG, выполни новый явный
прогон и сохрани его результаты, включая ошибки.

## 2. Проверить собранное приложение

На локальном демонстрационном окружении с выключенной моделью:

```bash
docker compose -f compose.yaml -f compose.persistence.yaml config --quiet
docker compose -f compose.yaml -f compose.persistence.yaml up -d --build --wait --wait-timeout 180
uv run --locked python scripts/check_compose_demo.py
uv run --locked python scripts/check_investigation_metrics.py
uv run --locked python scripts/check_investigation_context.py
uv run --locked python scripts/check_investigation_storage.py
uv run --locked python scripts/check_investigation_storage.py --investigator-url http://127.0.0.1:3000/api
```

В `frontend/` выполни `npm run test:e2e:compose` и `npm run test:e2e:history`.
Проверь историю, страницу сохранённого отчёта после обновления браузера и Usage.
Без вызовов модели Usage показывает отсутствие использования, а не выдуманные
токены. После обычного перезапуска снимок должен остаться доступен. Тестовую БД
для pytest используй отдельно от БД демо.

Не запускай `down --volumes` на окружении с нужной историей: эта команда удаляет
данные. Для остановки достаточно:

```bash
docker compose -f compose.yaml -f compose.persistence.yaml stop
```

## 3. Проверить CLI RAG

```bash
uv sync --locked --dev --extra ingestion --extra retrieval
uv run --locked python scripts/prepare_knowledge.py > /tmp/knowledge-approved.json
uv run --locked python scripts/recommend_knowledge.py --help
uv run --locked python scripts/run_knowledge_baseline.py --help
docker compose -f compose.yaml -f compose.knowledge.yaml config --quiet
```

Подготовка должна выбрать три approved runbook. HTML/PDF остаются draft и
появляются только при явном `--include-drafts`. Индексация и реальные рекомендации
вызывают OpenAI и оплачиваются отдельно; команды и границы приведены в
[knowledge guide](knowledge.md). Проверки формата не подтверждают смысл ответа.
RAG ещё не подключён к HTTP/UI; базовый Docker-образ не содержит дополнительные
CLI, исходный корпус и optional ingestion/retrieval зависимости.

## 4. Закоммитить и открыть PR

В Source Control проверь и добавь только файлы этой доработки. Приватный `.env`,
API-ключи, `data/`, кеши, `node_modules/` и результаты тестов в коммит не входят.

```bash
git diff --cached --check
git diff --cached --stat
git commit -m "chore: prepare v0.3.0 release"
git push -u origin HEAD
```

Создай PR с base `main` и заголовком **Prepare v0.3.0 release**. Укажи
возможности, выполненные проверки и ссылку на
[запись проверки](validation/2026-12-08-v0.3.0.md).

Дождись всех обязательных проверок. В workflow **CI** выполняются `checks`,
`storage`, `knowledge-search`, `frontend`, `java-demo` и зависящий от них `docker-demo`.
**Security scan** работает отдельным workflow. **Publish Python coverage badge**
пропускается на PR намеренно и публикует бейдж после Python-проверок push в `main`;
его пропуск на PR не является ошибкой.

## 5. Слить PR и выбрать проверенный коммит

Проверь финальный diff и используй **Squash and merge**. Дождись успешных **CI**
и **Security scan** для нового коммита `main`, затем обнови локальную ветку:

```bash
git switch main
git pull --ff-only origin main
git log -1 --oneline
```

Рабочие изменения перед переключением должны быть сохранены в коммите.
Тег ставится на SHA, который прошёл проверки. Если после проверки в `main`
появился новый коммит, дождись его проверок или выбери проверенный SHA явно.

## 6. Опубликовать GitHub Release

1. Открой **Releases → Draft a new release**.
2. В **Choose a tag** введи `v0.3.0` и выбери создание нового тега.
3. В **Target** выбери проверенный коммит `main` из предыдущего шага.
4. Название: **v0.3.0 — Reviewed runbook RAG through CLI**.
5. Скопируй [docs/releases/v0.3.0.md](releases/v0.3.0.md) в описание.
6. Проверь ссылки в preview. Ссылки на тег `v0.3.0` заработают после публикации.
   Старое видео остаётся подписанным как демонстрация `v0.1.0`; оно уже доступно
   по ссылке и не должно представляться новой записью.
7. Для стабильного `v0.3.0` не включай prerelease. Для отдельного тестового
   кандидата используй `v0.3.0-rc.1` и отметку prerelease.
8. Нажми **Publish release**, когда описание и target проверены.

Не создавай тот же тег заранее в терминале, если создаёшь его через форму.
После публикации проверь страницу релиза, тег, badge Release в README, ссылки
на инструкции и видео. Задержка обновления бейджа возможна из-за кеша.

Публикация тега в этом проекте не запускает отдельную сборку, деплой или
публикацию Docker-образов. GitHub приложит архив исходников. Обнаруженную после
релиза ошибку исправляй обычным PR и новой версией `v0.3.1`; опубликованный тег
`v0.3.0` не передвигай.
