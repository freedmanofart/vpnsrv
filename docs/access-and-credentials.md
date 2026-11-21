# Доступы и переменные

Секреты хранятся только в `/home/freedman/vpn-service/.env` с правами `0600`.
Не помещайте в Git токены, пароли, закрытые base path, полный VLESS URI и
закрытый ключ Reality.

## Админка VPN-сервиса

Основной внешний адрес операторской админки —
`https://153.51.36.122/admin`: запрос проходит через HTTPS-прокси на
российской ноде к API мастера. Для входа используется HTTP Basic с действующими
`ADMIN_USERNAME` и `ADMIN_PASSWORD` из `.env` мастера. Не храните их значения в
репозитории.

На самом мастере API также доступен через loopback:

| Адрес | Назначение | Доступ |
|---|---|---|
| `http://127.0.0.1:8000/` | публичный лендинг | без авторизации |
| `http://127.0.0.1:8000/admin` | админка | HTTP Basic |
| `http://127.0.0.1:8000/docs` | Swagger UI | без авторизации в текущей реализации |
| `http://127.0.0.1:8000/openapi.json` | схема OpenAPI | без авторизации в текущей реализации |
| `http://127.0.0.1:8000/health` | состояние API | без авторизации |
| `http://127.0.0.1:8000/db-health` | состояние PostgreSQL | авторизация |

Если внешний маршрут недоступен, откройте SSH-туннель с операторской машины:

```bash
ssh -N -L 8000:127.0.0.1:8000 codex@<master-host>
```

Затем откройте `http://localhost:8000/admin`.

HTTP Basic передаёт логин и пароль в обратимо кодированном заголовке, поэтому
за пределами SSH-туннеля или loopback используйте только HTTPS. Если OpenAPI не
должен быть публичным, закройте `/docs`, `/redoc` и `/openapi.json` на reverse
proxy: само FastAPI-приложение сейчас их не защищает.

```dotenv
ADMIN_USERNAME=<admin-login>
ADMIN_PASSWORD=<long-random-password>
```

## Панель 3x-ui через RU HTTPS relay

Панель 3x-ui открывается через HTTPS-адрес RU-ноды:
`https://153.51.36.122/<private-3x-ui-base-path>/panel/clients`.
Пользователь вводит логин и пароль панели 3x-ui. Главная страница,
веб-кабинет и операторская админка `/admin` остаются на прежних маршрутах.

RU Nginx пересылает только запросы по приватному base path панели мастеру через
Tailscale. На мастере relay слушает только его Tailscale IP и принимает
соединения только от RU-ноды. Сам base path хранится в файле
`/etc/nginx/private/freedomvpn-threexui-relay-location.conf` на RU-нóде; не
помещайте его в Git или общую документацию.

Если HTTPS relay недоступен, можно открыть резервный SSH-туннель:

```bash
ssh -L 2222:127.0.0.1:41026 root@freedomvpn
```

Затем откройте `http://localhost:2222/<private-3x-ui-base-path>/panel/clients`.
Локальный адрес доступен только пока работает SSH-команда.

## PostgreSQL

Используется один внешний контейнер `postgres` (`postgres:16-alpine`) и
отдельная БД `vpn`. Compose приложения PostgreSQL не запускает.

```dotenv
POSTGRES_CONTAINER=postgres
VPN_DATABASE_NAME=vpn
DATABASE_URL=postgresql+asyncpg://<user>:<password>@host.docker.internal:6432/vpn
```

Не меняйте БД `mydb`: она принадлежит другому приложению в том же экземпляре.

## Остальные переменные

| Группа | Переменные |
|---|---|
| 3x-ui | `THREEXUI_API_TOKEN`, `THREEXUI_VERIFY_TLS` |
| Telegram | `BOT_TOKEN`, `BOT_USERNAME`, `BOT_ADMIN_CHAT_ID`, `TELEGRAM_CHANNEL_URL`, `SUPPORT_URL`, `BOT_PLAN_CODES` |
| API | `API_URL`, `SERVICE_API_TOKEN` |
| Платежи | `PAYMENT_PROVIDER`, `PAYMENT_WEBHOOK_SECRET`, `YOOMONEY_*` |
| Уведомления | `ADMIN_NOTIFICATION_EMAIL`, `BOT_ADMIN_CHAT_ID` |
| Worker | `LIFECYCLE_INTERVAL_SECONDS`, `LIFECYCLE_ADVISORY_LOCK_KEY` |
| Admin | `ADMIN_USERNAME`, `ADMIN_PASSWORD` |

`SERVICE_API_TOKEN` является общим высокопривилегированным секретом: его
держат API, бот и операторские скрипты. Он не идентифицирует конечного Telegram-
пользователя и не имеет срока действия; при компрометации сгенерируйте новый и
одновременно пересоздайте все использующие его контейнеры. Для этого используйте
единую команду `configctl rotate --all-internal`; она также меняет
`ADMIN_PASSWORD`, не печатает значения и перезапускает `api`, `bot` и `worker`.

Redis, Grafana, Loki, Alloy, собственный Xray и node-agent удалены. Их
переменные больше не используются.

## Безопасное изменение

```bash
cd /home/freedman/vpn-service
python3 scripts/configctl.py validate
python3 scripts/configctl.py get ADMIN_USERNAME
python3 scripts/configctl.py rotate --all-internal --dry-run
python3 scripts/configctl.py rotate --all-internal
```

Обычный `get` маскирует секреты. Ротация `PAYMENT_WEBHOOK_SECRET` требует
отдельного обновления у платёжного провайдера: внесите выданное им значение
через `configctl set`, затем выполните `configctl apply --services api worker`.
См. полный порядок и границы автоматической ротации в
[maintenance-scripts.md](maintenance-scripts.md#ротация-секретов).

Проверка:

```bash
curl -sS -o /dev/null -w '%{http_code}\n' \
  -u "$ADMIN_USERNAME:$ADMIN_PASSWORD" http://127.0.0.1:8000/admin
curl -fsS -u "$ADMIN_USERNAME:$ADMIN_PASSWORD" \
  http://127.0.0.1:8000/db-health
```
