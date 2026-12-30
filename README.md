# Garmin Health Agent (Python)

Частный сервис для чтения Garmin Connect Personal API: сон и фазы, ночной HRV, пульс в покое, шаги, стресс, калории, тренировки и Body Battery. Нет диагнозов, отправки в сторонние LLM или публикации личной информации. Рабочий сервис развёрнут в Cloudflare и не зависит от ноутбука: Python — основной обработчик данных, TypeScript — шлюз авторизации и доступа к Garmin API, а также резервный обработчик. В комплекте только исходники и синтетические тесты.

Подробная пошаговая инструкция: [INSTRUCTIONS.md](INSTRUCTIONS.md), включая ChatGPT/автономное использование, обновление ключа, версии, диагностику и уведомления.

Готовый [промпт для ИИ-агента](PROMPT.md): интерпретация показателей Garmin с позиции спортивной медицины, оценка восстановления и рекомендации.

## Старт

Требуется Python 3.12 и uv. Node.js 22.18+ необходим только для тестов TypeScript (проверено на Node 26). GNU Make удобен, но необязателен. Из корня проекта.

| Команда | Назначение |
|---|---|
| `make setup` | `uv sync --frozen` — установка по uv.lock |
| `make test` | автономные Python и Node-тесты; API не вызывается |
| `make lint` | Ruff: проверка кода |
| `make format-check` | проверка форматирования |
| `make format` | форматирование Ruff |
| `make demo` | локальный MCP на 127.0.0.1:8765; только условный demo_sleep |
| `make check` | реальная проверка Garmin (нужен настроенный ключ), без записи наблюдений |
| `make collect` | локальная CLI-сборка SQLite/CSV/SVG/Markdown (запускайте только если нужна локальная история) |
| `make stage-worker` | сформировать из исходников закрытый Python Worker в .worker-stage, без публикации |

Без Make: `uv sync --frozen`, `uv run --frozen python -m unittest discover -s tests -v`, `uv run --frozen ruff check .`, `uv run --frozen ruff format --check .`, `uv run --frozen python mcp_server.py --mode demo`. Тесты шлюза: `node --test tests/test_gateway.mjs tests/test_report_binding.mjs`.

### Реальное чтение и секреты

Не вводите ключ в чат, README, аргументы команд или исходники. Personal API Key создаётся на [Garmin Connect](https://connect.garmin.com/app/settings/personalApiToken). Срок ключа ограничен; официальный API выдаёт bearer на 24 часа или до истечения ключа. Для локального Python передайте ключ через защищённую переменную окружения `GARMIN_PERSONAL_API_KEY` или механизм SDK. Токен хранится в исключённом из архива локальном кэше `.secrets/garmin-token.json` (можно задать `GARMIN_TOKEN_CACHE`). Для боевого TS Worker ключ уже настроен как секрет `GARMIN_API_KEY`, при переносе только агрегации повторно вводить его не требуется. Никаких секретов в новом Python Worker.

`uv run --frozen python mcp_server.py --mode garmin` — MCP с реальными данными на loopback. Не выставлять порт в интернет. Режим `--public` требует HTTPS и внешнего OAuth-сервера с проверкой issuer, audience, владельца, scope, срока токена. По умолчанию тестовый режим. Исторический CLI `agent.py` отдельно собирает локальные файлы (не является источником используемых ныне сводок ChatGPT). Автоматический сбор не запрашивает данные цикла.

## Структура

- `agent.py`, `mcp_server.py` — точки входа CLI и MCP.
- `garmin_health_agent/core.py` — SDK, получение токена, чтение официальных источников, независимые статусы источников.
- `garmin_health_agent/normalization.py` — расчёты и преобразование JSON без сети и SDK; общая логика CPython / Python Worker.
- `garmin_health_agent/private_report.py` — адаптация к контракту рабочего TS-сервиса.
- `garmin_health_agent/cli.py` — локальный сбор, SQLite, Markdown/CSV/SVG. Исторические слоты 12:00/20:00 сохраняются для совместимости; не регистрировать параллельный планировщик.
- `garmin_health_agent/mcp/` — транспорт JSON-RPC, OAuth-проверка, схемы read-only tools.
- `deploy/cloudflare/` — локальный синтетический пробник, закрытый Worker для нормализации, отдельный фиксированный lock-файл Worker, staging и отдельный патч шлюза.
- `tests/` — только синтетические фикстуры, формат/приоритеты, границы времени, контракт и безопасность, fallback. Нет личных измерений.

## Данные и Body Battery

Python MCP `garmin_report(days=1..30)` возвращает `days`, `sources`, дату/время получения и отметку неполного сегодняшнего дня; закрытый адаптер возвращает прежние `rows`, `failed`, `optionalFailed`, `asOf`. Ошибка отдельного источника не обнуляет остальное. Отсутствие значения — null; измеренный ноль сохраняется; никакие данные за старые даты не выдаются за сегодняшние.

Body Battery (из измерений, а не min/max или charged/drained):

- `batteryLatest`, `batteryLatestAt`: последнее измерение за календарный день Москвы, время UTC.
- `batterySleepStart`/ `batterySleepStartAt`: ближайшее измерение к началу сна; `batterySleepEnd`/ `batterySleepEndAt`: к концу сна.
- `batterySleepDelta`: разница уровня при пробуждении и начале завершённого сна, только если есть обе упорядоченные точки не далее 30 минут. Запрашивается также предшествующий календарный день. Если данных нет, не угадываем.

Рабочие сводки ChatGPT сейчас установлены на **08:00 и 20:00 Europe/Moscow**; используют действующий OAuth MCP. Они не требуют включённого ноутбука. Старые задачи не дублировать. Планирование в ChatGPT и Python Worker — разные компоненты.

## Миграция Cloudflare: закрытый сервис, без изменения действующего MCP до проверки

```text
ChatGPT -> существующий TS Worker /mcp (OAuth + Garmin API)
                 -> service binding PYTHON_REPORT
                    -> Python Worker /normalize (закрытый)
                 <- TS-совместимый отчёт, без нового API-запроса
```

**Python — основной обработчик**, **TypeScript — постоянно работающий шлюз и резервный обработчик**. TypeScript обеспечивает OAuth, получает данные Garmin, обслуживает исторический KV и расписания, передаёт минимально необходимый снимок во внутренний Python Worker. Python выполняет нормализацию и агрегацию. Для безопасного перехода шлюз также рассчитывает контрольный результат TypeScript на том же снимке; при совпадении отдаёт Python-результат (`processingBackend=python`). Если Python недоступен, ответ ошибочен, превышен допустимый размер или результаты расходятся, шлюз автоматически возвращает контрольный результат (`processingBackend=typescript_fallback`). Повторного запроса к Garmin при этом нет. Это защищает от сбоя Python, но не от отказа самого шлюза или Garmin API. Исходные медицинские данные не логируются и не сохраняются Python Worker. HTTP-клиент Garmin и OAuth в этой версии остаются на TypeScript.

Стоимость: только Free, 10 мс CPU/вызов, проверка фактического Python/WASM времени обязательна. Подробные лимиты и источники в INSTRUCTIONS.md.

Тестовый staging: `make stage-worker` (или `uv run --frozen python deploy/cloudflare/stage_private.py`), затем из `.worker-stage` — `uv sync --frozen`, `uv run --frozen pywrangler --help` и `uv run --frozen pywrangler dev --local --ip 127.0.0.1 --port 8797`. Данные только синтетические. Локальный эмулятор на облачной машине заблокирован системной ошибкой uv_interface_addresses; установка pywrangler, dry-run сборка и Python unit/contract tests успешны. Сквозная проверка в Cloudflare выполнена: `garmin_report(days=7)` вернул `processingBackend=python`, 7 строк, пустые `failed` и `optionalFailed`. При расхождении или ошибке остаётся проверенный TypeScript-резерв. Пример результата не содержит персональных данных.

Публикация **только по отдельному согласованию** после проверки сборки, аккаунта, Free тарифа и отсутствия публичных маршрутов. Конфигурация закрытого Worker: workers_dev=false, preview_urls=false, нет routes, наблюдаемость выключена. Команды Windows PowerShell, из корня Python-копии:

```powershell
uv run --frozen python deploy/cloudflare/stage_private.py
Push-Location .worker-stage
uv sync --frozen
uv run --frozen pywrangler deploy --dry-run
# Только после согласования, с проверенным аккаунтом:
uv run --frozen pywrangler deploy
Pop-Location
# На той же машине, из Python-копии, предварительно сверив исходный TS Worker:
uv run --frozen python deploy/cloudflare/gateway-integration/apply_binding.py "D:\GarminMCP-Test"
Push-Location "D:\GarminMCP-Test"
.\node_modules\.bin\wrangler.cmd deploy --dry-run
# Только после согласования:
.\node_modules\.bin\wrangler.cmd deploy --keep-vars
Pop-Location
```

Скрипт подготовит локальную интеграцию и резервные копии report.ts и wrangler.json, проверив точные исходные строки. Он не публикует код. Никаких новых платежей, изменений токена или OAuth. После публикации проверить `garmin_report(days=1)` и `days=7`, поле processingBackend и актуальные даты. Результат с fallback не считать подтверждением работы Python. Если что-либо не так — восстановить текущий проверенный TS deployment: из TS-каталога `wrangler rollback dd87a25b-2f12-4add-9bda-9b3102f87b1f --name garmin-mcp-test` (сначала убедиться, что ID доступен и сохранены нужные секреты); исходники можно восстановить из резервных копий `report.ts.before-python-binding` и `wrangler.json.before-python-binding`. Перепроверить MCP. Не удалять старый Worker или KV.

Документация: [Garmin Personal API](https://developer.garmin.com/gc-developer-program/personal/personal-api/), [Cloudflare Python Workers](https://developers.cloudflare.com/workers/languages/python/), [Service bindings](https://developers.cloudflare.com/workers/runtime-apis/bindings/service-bindings/).
