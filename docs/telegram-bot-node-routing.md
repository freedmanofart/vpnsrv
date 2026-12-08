# Маршрутизация Telegram и Telegram Proxy

В проекте это два разных соединения:

1. `vpn-bot` и `vpn-api` обращаются к Telegram Bot API по HTTPS через relay на
   новой RU-нode.
2. Пользовательский Telegram Proxy (MTProto) выдаётся клиентам отдельно.

## Telegram Bot API relay

```text
vpn-bot / vpn-api
  → master Docker gateway 172.17.0.1:443
  → Tailscale 100.71.118.51:18443
  → RU cascade proxy на 194.67.66.82
  → api.telegram.org:443
```

На master работает `telegram-api-relay.service`. В проектном unit-файле
`deploy/systemd/telegram-api-relay.service` указан текущий Tailscale endpoint.
На RU listener `18443/TCP` опубликован сервисом `freedomvpn-ru-kit-cascade-proxy`.
Проверяйте TCP/TLS через master и код HTTP для корня Telegram API; `302` от
`https://api.telegram.org/` подтверждает рабочий TLS/HTTP маршрут.

```bash
systemctl is-active telegram-api-relay.service
ss -ltn 'sport = :443'
docker exec -i vpn-bot python - <<'PY'
import http.client
import socket
import ssl

class RelayHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        raw = socket.create_connection(("172.17.0.1", 443), timeout=10)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)

connection = RelayHTTPSConnection(
    "api.telegram.org", context=ssl.create_default_context(), timeout=12
)
connection.request("GET", "/", headers={"Host": "api.telegram.org"})
response = connection.getresponse()
print(f"code={response.status} tls_verified=true")
connection.close()
PY
```

В `.env` публичные ссылки бота задаются через `PUBLIC_BASE_URL`,
`WEB_CABINET_URL` и `WEB_SITE_URL`; текущий host —
`freedomvpn.taile485ac.ts.net` через Tailscale Funnel. При изменении этих
значений пересоздайте `api` и `bot`: API формирует ссылки подписок, бот — сайт,
кабинет и меню Telegram. Проверяйте доступность Funnel и URL с обычной TLS
валидацией, не печатая другие переменные окружения.

## Пользовательский MTProto

MTProto публикуется по адресу `194.67.66.82:10445/TCP`; master inbound `144`
называется `BY-MTProto`, внутренний порт — `10447`. На RU работает управляемый
sidecar `mtg-multi`; сам протокол не является inbound Xray. Приложение берёт
ссылку из `TELEGRAM_PROXY_URL`, а API использует
`telegram_proxy_inbound_id=144` для выдачи доступа.

MTProto FakeTLS secret содержит домен camouflage. При смене публичного IP меняйте
только host ссылки, если действующий secret уже прошёл handshake и запрос к
Telegram DC. Не выводите secret в терминал, логи, документацию или Git.

## Смена relay

Перед переносом relay проверьте `telegram-api.org` из контейнера и через новый
RU listener. Сначала переключите только target master relay, затем подтвердите
TLS и ответ Bot API. Старый Telegram route удаляйте после успешной проверки
нового. Не останавливайте весь RU server: на старом host может работать
отдельный OpenClaw relay.

Текущая реализация нового RU endpoint и порты импортов описаны в
[`cascade-profile-routing.md`](cascade-profile-routing.md). Секреты и полные
`tg://proxy` ссылки в документацию не копируются.
