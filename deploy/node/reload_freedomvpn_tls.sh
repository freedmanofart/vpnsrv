#!/usr/bin/env bash
# Обновляет копию IP-сертификата для Nginx и KIT на Fedora с SELinux.
set -euo pipefail

install -d -m 0750 /etc/pki/tls/freedomvpn
install -m 0644 /root/cert/kit-ip/fullchain.pem /etc/pki/tls/freedomvpn/fullchain.pem
install -m 0600 /root/cert/kit-ip/privkey.pem /etc/pki/tls/freedomvpn/privkey.pem
restorecon -RF /etc/pki/tls/freedomvpn
if systemctl is-active --quiet x-ui; then systemctl restart x-ui; fi
if systemctl is-active --quiet nginx; then nginx -t && systemctl reload nginx; fi
if systemctl is-active --quiet kit-sub; then systemctl restart kit-sub; fi
