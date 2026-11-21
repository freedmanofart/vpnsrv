#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run this script as root on the VPN node." >&2
  exit 1
fi

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source_conf="${1:-${script_dir}/freedomvpn_ip_cabinet.conf}"
nginx_cert_dir="${THREEXUI_IP_CERT_NGINX_DIR:-/root/cert/kit-ip}"
if [[ -d /etc/pki/tls/freedomvpn && -z "${THREEXUI_IP_CERT_NGINX_DIR:-}" ]]; then
  nginx_cert_dir=/etc/pki/tls/freedomvpn
fi
main_conf="/etc/nginx/conf.d/kit.conf"
proxy_conf="/etc/nginx/conf.d/zz-freedomvpn-ip-cabinet.conf"
private_dir="/etc/nginx/private"
panel_conf="${private_dir}/freedomvpn-threexui-relay-location.conf"
backup_dir="/var/backups/freedomvpn-nginx/$(date -u +%Y%m%dT%H%M%SZ)"
panel_conf_existed=0

if [[ ! -s "${nginx_cert_dir}/fullchain.pem" || ! -s "${nginx_cert_dir}/privkey.pem" ]]; then
  echo "The IP TLS certificate is missing from ${nginx_cert_dir}." >&2
  exit 1
fi
if [[ ! -s "${source_conf}" || ! -f "${main_conf}" ]]; then
  echo "The cabinet Nginx fragment or node Nginx configuration is missing." >&2
  exit 1
fi

install -d -m 0700 "${backup_dir}"
cp -p "${main_conf}" "${backup_dir}/kit.conf"
if [[ -f "${proxy_conf}" ]]; then
  cp -p "${proxy_conf}" "${backup_dir}/zz-freedomvpn-ip-cabinet.conf"
fi
if [[ -f "${panel_conf}" ]]; then
  cp -p "${panel_conf}" "${backup_dir}/freedomvpn-threexui-relay-location.conf"
  panel_conf_existed=1
fi

rollback() {
  cp -p "${backup_dir}/kit.conf" "${main_conf}"
  if [[ -f "${backup_dir}/zz-freedomvpn-ip-cabinet.conf" ]]; then
    cp -p "${backup_dir}/zz-freedomvpn-ip-cabinet.conf" "${proxy_conf}"
  else
    rm -f "${proxy_conf}"
  fi
  if (( panel_conf_existed )); then
    install -d -o root -g root -m 0700 "${private_dir}"
    cp -p "${backup_dir}/freedomvpn-threexui-relay-location.conf" "${panel_conf}"
  else
    rm -f "${panel_conf}"
  fi
}

panel_base_path="${THREEXUI_BASE_PATH:-}"
if [[ -n "${panel_base_path}" ]]; then
  panel_base_path="/${panel_base_path#/}"
  panel_base_path="${panel_base_path%/}/"
  if [[ ! "${panel_base_path}" =~ ^/[A-Za-z0-9_-]+/$ ]]; then
    echo "THREEXUI_BASE_PATH must contain only letters, digits, underscores, and dashes." >&2
    exit 1
  fi
  install -d -o root -g root -m 0700 "${private_dir}"
  panel_tmp="${panel_conf}.tmp"
  cat >"${panel_tmp}" <<EOF
location ^~ ${panel_base_path} {
    proxy_pass http://100.102.21.123:41027;
    proxy_http_version 1.1;
    proxy_set_header Upgrade \$http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host \$host;
    proxy_set_header X-Real-IP \$proxy_protocol_addr;
    proxy_set_header X-Forwarded-For \$proxy_protocol_addr;
    proxy_set_header X-Forwarded-Host \$host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_redirect off;
    proxy_connect_timeout 10s;
    proxy_read_timeout 300s;
    proxy_send_timeout 300s;
    access_log off;
    error_log /var/log/nginx/freedomvpn-threexui-panel-error.log crit;
}
EOF
  chown root:root "${panel_tmp}"
  chmod 0600 "${panel_tmp}"
  mv -f "${panel_tmp}" "${panel_conf}"
elif [[ ! -s "${panel_conf}" ]]; then
  echo "Set THREEXUI_BASE_PATH or install ${panel_conf} before enabling the relay." >&2
  exit 1
fi

if grep -q '/root/cert/kit-nipio/fullchain.pem' "${main_conf}"; then
  sed -i 's#/root/cert/kit-nipio/fullchain.pem#/root/cert/kit-ip/fullchain.pem#' "${main_conf}"
  sed -i 's#/root/cert/kit-nipio/privkey.pem#/root/cert/kit-ip/privkey.pem#' "${main_conf}"
fi
install -o root -g root -m 0644 "${source_conf}" "${proxy_conf}"
THREEXUI_RENDER_CONF="${proxy_conf}" THREEXUI_RENDER_CERT_DIR="${nginx_cert_dir}" python3 - <<'PY'
import os
from pathlib import Path

path = Path(os.environ["THREEXUI_RENDER_CONF"])
path.write_text(path.read_text().replace("/root/cert/kit-ip/", os.environ["THREEXUI_RENDER_CERT_DIR"].rstrip("/") + "/"))
PY

if ! nginx -t; then
  rollback
  exit 1
fi
if ! systemctl reload nginx; then
  rollback
  nginx -t || true
  systemctl reload nginx || true
  exit 1
fi

echo "Cabinet proxy enabled for https://153.51.36.122/"
echo "3x-ui panel is relayed over HTTPS using its private base path."
echo "Nginx backup: ${backup_dir}"
