# Маршрутизация Telegram-бота через каскад RU → BY

После отключения шведской ноды Telegram Bot API работает через каскад
master → RU → BY. Ниже описаны запуск, проверка и возврат на прямое подключение.

Контейнеры `vpn-bot` и `vpn-api` на мастере используют это реле только для
TLS-соединений с `api.telegram.org`.

## Текущая схема

```text
vpn-bot / vpn-api
        |
        | api.telegram.org -> Docker host-gateway:443
        v
master 172.17.0.1:443
        |
        | Tailscale
        v
ru-node 100.83.148.98:18443
        |
        | локальный TCP-туннель Xray
        v
RU 127.0.0.1:18444 → cascade-by
        |
        v
api.telegram.org:443
```

Текущие параметры:

- master: `freedomvpn`;
- RU-нода: публичный IP `153.51.36.122`;
- Tailscale IP RU: `100.83.148.98`;
- вход реле на Tailscale IP RU: `18443/TCP`;
- локальный вход Xray на RU: `127.0.0.1:18444`, тег `telegram-bot-api`;
- правило маршрутизации: `telegram-bot-api-via-by` с выходом `cascade-by`;
- Docker host-gateway master: `172.17.0.1`;
- systemd-unit RU: `telegram-api-ru-relay.service`;
- systemd-unit master: `telegram-api-relay.service`.

RU-реле слушает Tailscale IP, вход Xray доступен по loopback, а реле
на master — по локальному Docker gateway.

## MTProto и Telegram Bot API

Пользовательский MTProto принимает подключения к `153.51.36.122:10445/TCP`.
Nginx на RU передаёт их в локальный MTProto `127.0.0.1:10447` (ID `77`
на мастере). MTProto использует SOCKS5-мост Xray и исходящий `cascade-by`
для выхода через Беларусь. Маршрут задаёт поле `outboundTag` входящего
MTProto на мастере и RU. Для Telegram DC задано `preferIp=prefer-ipv4`.
Действующая ссылка `tg://proxy` сохранена в `TELEGRAM_PROXY_URL` для
[уведомлений](notifications.md) и [страницы импорта](client-import.md).

Для входящих VPN на RU в `sniffing.ipsExcluded` добавлен адрес прокси
`153.51.36.122/32`. Иначе Xray может принять TLS SNI из MTProto за адрес
назначения. Правило Xray для TCP на `153.51.36.122:10445` передаёт соединение во
внутренний слушатель Nginx на RU. Этот же слушатель используется новыми
каскадными профилями WireGuard, AmneziaWG 3.1 и Hysteria2. Для остальных
запросов действует маршрут выбранного профиля.

Исходящее подключение Xray `mtproto-local` использует `freedom` с
`redirect: 10.133.0.25:10445`. В его `finalRules` разрешён только TCP на
`10.133.0.25/32`, порт `10445`. Без этого разрешения Xray блокирует доступ к
частному IP из VLESS и других VPN-входящих. Общие ограничения доступа к
частным сетям действуют для остальных исходящих подключений.

Проверка после исправления получила ответы Telegram DC и HTTPS через десять
профилей, включая Reality, xHTTP, VLESS WebSocket, Trojan gRPC,
VMess WebSocket, Hysteria2, TUIC и каскады США, Швейцарии и Финляндии.
Совместная работа WireGuard и AWG 3.1 с MTProto подтверждена на устройстве.

Бот обращается к Telegram Bot API по отдельному HTTPS-реле. Ссылка
`tg://proxy` предназначена для приложения Telegram.

## Когда нужен перенос

Характерные признаки блокировки прямого маршрута:

```bash
docker inspect vpn-bot --format '{{.State.Status}} restarts={{.RestartCount}}'
docker logs vpn-bot --since 10m 2>&1 | tail -100
curl -4 -sS --connect-timeout 8 -o /dev/null \
  -w 'code=%{http_code} tls=%{time_appconnect}\n' \
  https://api.telegram.org
```

Если в журнале контейнера повторяется `Failed to fetch updates`, проверьте
выход Bot API через локальный туннель на RU:

```bash
curl -4 -sS --connect-timeout 8 --max-time 12 \
  --connect-to api.telegram.org:443:127.0.0.1:18444 \
  -o /dev/null -w 'code=%{http_code} tls=%{ssl_verify_result}\n' \
  https://api.telegram.org/
```

Код `302` для корня `https://api.telegram.org` означает, что TLS и HTTP работают.

## Включение маршрута через RU и Беларусь

### 1. Проверить Tailscale и socat

На master:

```bash
tailscale status
docker network inspect bridge \
  --format '{{(index .IPAM.Config 0).Gateway}}'
command -v socat
```

На RU:

```bash
tailscale ip -4
command -v socat
ss -ltn 'sport = :18443'
```

Ожидаемые адреса для текущей конфигурации: `100.83.148.98` на RU и
`172.17.0.1` на master.

### 2. Настроить локальный туннель Xray на RU

Добавьте этот вход и правило в сохраняемый шаблон Xray на RU.
Остальные записи в `inbounds` и `routing.rules` сохраняются.

```json
{
  "inbounds": [
    {
      "tag": "telegram-bot-api",
      "listen": "127.0.0.1",
      "port": 18444,
      "protocol": "dokodemo-door",
      "settings": {
        "address": "api.telegram.org",
        "port": 443,
        "network": "tcp"
      }
    }
  ],
  "routing": {
    "rules": [
      {
        "type": "field",
        "ruleTag": "telegram-bot-api-via-by",
        "inboundTag": ["telegram-bot-api"],
        "outboundTag": "cascade-by"
      }
    ]
  }
}
```

Проверьте конфигурацию командой Xray `run -test`, затем проверьте
TLS через `127.0.0.1:18444` командой из предыдущего раздела.

### 3. Настроить каскадное реле на RU-нóде

Создать `/etc/systemd/system/telegram-api-ru-relay.service`:

```ini
[Unit]
Description=Telegram Bot API TLS relay through the Belarus outbound
Wants=network-online.target
After=network-online.target tailscaled.service
Requires=tailscaled.service

[Service]
Type=simple
ExecStart=/usr/bin/socat TCP-LISTEN:18443,bind=100.83.148.98,reuseaddr,fork TCP:127.0.0.1:18444
Restart=always
RestartSec=2
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict

[Install]
WantedBy=multi-user.target
```

Открыть порт только для Tailscale-IP master (`100.102.21.123`), затем включить
unit. Публичный TCP-порт RU для этого реле не открывается.

### 4. Настроить ретранслятор на главной ноде

Создать `/etc/systemd/system/telegram-api-relay.service`:

```ini
[Unit]
Description=Telegram API TLS relay for Docker services
Wants=network-online.target
After=network-online.target tailscaled.service docker.service
Requires=tailscaled.service docker.service

[Service]
Type=simple
ExecStart=/usr/bin/socat TCP-LISTEN:443,bind=172.17.0.1,reuseaddr,fork TCP:100.83.148.98:18443
Restart=always
RestartSec=2
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict

[Install]
WantedBy=multi-user.target
```

Включить и проверить:

```bash
systemctl daemon-reload
systemctl enable --now telegram-api-relay.service
systemctl is-enabled telegram-api-relay.service
systemctl is-active telegram-api-relay.service

curl -sS --connect-timeout 8 --max-time 12 \
  --resolve api.telegram.org:443:172.17.0.1 \
  -o /dev/null -w 'code=%{http_code} tls=%{time_appconnect}\n' \
  https://api.telegram.org
```

До изменения контейнеров последняя команда должна вернуть `302`.

### 5. Направить API и бота на локальный ретранслятор

В `/home/freedman/vpn-service/docker-compose.yml` добавить в сервисы `api` и
`bot`:

```yaml
extra_hosts:
  - "api.telegram.org:host-gateway"
```

У сервиса `api` уже может быть секция `extra_hosts`. В таком случае добавить
строку в существующий список, не создавать вторую секцию.

Проверить конфигурацию и пересоздать только API и бот:

```bash
cd /home/freedman/vpn-service
docker compose config -q
docker compose up -d --force-recreate api bot
```

`host-gateway` обычно соответствует `172.17.0.1`. Это нужно проверить после
пересоздания:

```bash
docker exec vpn-bot getent ahostsv4 api.telegram.org
docker exec vpn-api getent ahostsv4 api.telegram.org
```

### 6. Проверить работу

Проверка Telegram API без вывода токена:

```bash
docker exec vpn-bot python -c '
import os, httpx
r = httpx.get(
    "https://api.telegram.org/bot" + os.environ["BOT_TOKEN"] + "/getMe",
    timeout=15,
)
print(r.status_code, r.json().get("ok"))
'
```

Ожидаемый результат: `200 True`.

Проверить polling и API:

```bash
docker inspect vpn-bot vpn-api \
  --format '{{.Name}} status={{.State.Status}} restarts={{.RestartCount}} health={{if .State.Health}}{{.State.Health.Status}}{{else}}n/a{{end}}'
docker logs vpn-bot --since 5m 2>&1 | tail -100
curl -fsS http://127.0.0.1:8000/health
```

После отправки `/start` в Telegram в журнале должна появиться строка
`Update id=... is handled`.

## Смена выходной ноды

1. На RU проверьте HTTPS до `api.telegram.org` через временный локальный
   туннель Xray с нужным исходящим подключением.
2. Сохраните копию шаблона Xray. В правиле `telegram-bot-api-via-by` смените
   `outboundTag` на тег проверенного исходящего подключения.
3. Проверьте конфигурацию командой Xray `run -test` и примените правило.
4. Проверьте TLS через `127.0.0.1:18444` на RU, затем `getMe` из обоих
   контейнеров на мастере и получение обновлений в журнале бота.
5. При сбое верните прежнее правило и повторите проверку.

При смене выхода используется тот же вход Xray и те же systemd-реле.

## Откат на прямой маршрут

Откат выполнять только после восстановления прямого TLS-доступа с master:

```bash
curl -4 -sS --connect-timeout 8 --max-time 12 \
  -o /dev/null -w 'code=%{http_code} tls=%{time_appconnect}\n' \
  https://api.telegram.org
```

Если команда не возвращает `302`, откат остановить: бот снова перестанет
отвечать.

### 1. Убрать DNS-привязку контейнеров

Удалить из сервисов `api` и `bot` в `docker-compose.yml`:

```yaml
- "api.telegram.org:host-gateway"
```

Если после удаления список `extra_hosts` пуст, удалить и сам ключ. Затем:

```bash
cd /home/freedman/vpn-service
docker compose config -q
docker compose up -d --force-recreate api bot
```

Проверить, что контейнер снова получает настоящий адрес Telegram:

```bash
docker exec vpn-bot getent ahostsv4 api.telegram.org
```

### 2. Проверить прямую работу до остановки реле

```bash
docker exec vpn-bot python -c '
import os, httpx
r = httpx.get(
    "https://api.telegram.org/bot" + os.environ["BOT_TOKEN"] + "/getMe",
    timeout=15,
)
print(r.status_code, r.json().get("ok"))
'
docker logs vpn-bot --since 2m 2>&1 | tail -50
```

Если проверка не проходит, вернуть строку `api.telegram.org:host-gateway` в оба
сервиса и снова выполнить `docker compose up -d --force-recreate api bot`.

### 3. Отключить реле

На master:

```bash
systemctl disable --now telegram-api-relay.service
```

На RU:

```bash
systemctl disable --now telegram-api-ru-relay.service
```

Для повторного включения проверьте туннель Xray на RU, запустите оба реле,
верните `extra_hosts` и пересоздайте `api` и `bot`.

## Диагностика реле

```bash
# master
systemctl status telegram-api-relay.service --no-pager
journalctl -u telegram-api-relay.service --since -30m --no-pager
ss -ltn 'sport = :443'
tailscale ping 100.83.148.98

# RU
systemctl status telegram-api-ru-relay.service --no-pager
journalctl -u telegram-api-ru-relay.service --since -30m --no-pager
ss -ltn 'sport = :18443'
ss -ltn 'sport = :18444'
curl -4 -sS --connect-timeout 8 --max-time 12 \
  --connect-to api.telegram.org:443:127.0.0.1:18444 \
  -o /dev/null -w 'code=%{http_code} tls=%{ssl_verify_result}\n' \
  https://api.telegram.org/
```

Частые причины отказа:

- изменился Tailscale IP RU;
- `socat` не установлен или unit не запущен;
- порт `18443` занят другим сервисом;
- `host-gateway` изменился, а master relay остался привязан к старому адресу;
- Xray не слушает `127.0.0.1:18444` или действующий выход не достигает Telegram;
- контейнеры не были пересозданы после изменения `extra_hosts`.

