# Контейнерный proxy edge на backup-сервере

`compose.yaml` запускает Tailscale, HTTP proxy и MTProto proxy на
`194.67.66.82`. Сервисы используют host networking; HTTP proxy и MTG слушают
только loopback. Сервисы из стека `imba-backup` не меняются.

HTTP proxy пересылает сайт и `/admin` на master Funnel
`freedomvpn.taile485ac.ts.net`. TLS проверяется по имени upstream и системной
цепочке сертификатов; IP-адрес RU-ноды как upstream не используется. gRPC
передаётся по HTTP/2. Этот необязательный контейнер сейчас остановлен; публичный
сайт и кабинет обслуживает Nginx на RU-ноде.
Контейнер собран из статического Go binary; проверка TLS не отключена. MTG
использует SOCKS bridge на RU-ноде; его конфигурация хранится в
`/opt/freedomvpn-edge/secrets/mtg-31.toml` с правами `0600`.

Публичный HTTPS и MTProto публикуются через Tailscale Funnel. HTTPS Funnel
завершает TLS и передаёт HTTP/1.1 или h2c в контейнер; MTProto использует
TCP port `10000`. Состояние Tailscale хранится в
`/opt/freedomvpn-edge/tailscale-state` с доступом только для root.

Используется `network_mode: host`: Docker bridge на этом сервере имеет MTU
`1500`, тогда как внешний интерфейс — `1450`, из-за чего HTTPS-запросы из
bridge зависали. Tailscale запускается в контейнере и не устанавливается как
host-служба.

Запуск на сервере:

```bash
install -d -m 700 /opt/freedomvpn-edge /opt/freedomvpn-edge/tailscale-state
cp compose.yaml /opt/freedomvpn-edge/compose.yaml
docker compose -f /opt/freedomvpn-edge/compose.yaml config -q
docker compose -f /opt/freedomvpn-edge/compose.yaml up -d
docker exec freedomvpn-edge-tailscale-1 tailscale status
```

Для пересборки proxy создайте статический binary для Linux x86-64:

```bash
cd deploy/edge-proxy/http-proxy
CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -ldflags='-s -w' -o edge-proxy .
```

Скопируйте binary в `/opt/freedomvpn-edge/http-proxy/edge-proxy`, а исходники
`Dockerfile`, `go.mod` и `go.sum` — в ту же папку. Dockerfile использует
CA bundle из уже установленного Nginx image и не скачивает базовые образы.

При первом запуске контейнер выдаёт ссылку для входа в tailnet. Узел
регистрируется под именем `regru-relay-ru`. Не копируйте состояние Tailscale
с действующей RU-ноды: две машины с одной идентичностью одновременно
запускать нельзя.

Tailscale SSH в этом deployment открывает shell внутри Alpine-контейнера
Tailscale, а не в Fedora host. Для host SSH используйте `sshd` Fedora по
Tailscale IP и ограничьте вход firewalld только интерфейсом `tailscale0` и
нужными tailnet-адресами. Не публикуйте SSH на публичном интерфейсе ради
доступа из tailnet.

Публичные Funnel маршруты:

```bash
docker exec freedomvpn-edge-tailscale-1 tailscale funnel --bg --tls-terminated-tcp=443 tcp://127.0.0.1:18080
docker exec freedomvpn-edge-tailscale-1 tailscale funnel --bg --tcp=10000 tcp://127.0.0.1:10447
```
