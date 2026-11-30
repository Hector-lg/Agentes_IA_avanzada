#!/bin/bash
# Sustituye los placeholders del realm y arranca Keycloak en modo desarrollo.
# El JSON versionado no lleva el secreto del cliente ni la contraseña resueltos.
set -euo pipefail

src=/opt/keycloak/import-src/realm-basecards.json
dst=/opt/keycloak/data/import/realm-basecards.json

if [ -z "${OIDC_CLIENT_SECRET:-}" ]; then
  echo "OIDC_CLIENT_SECRET vacio" >&2
  exit 1
fi
if [ -z "${OIDC_REDIRECT_URI:-}" ]; then
  echo "OIDC_REDIRECT_URI vacio" >&2
  exit 1
fi
if [ -z "${DEV_USER_PASSWORD:-}" ]; then
  DEV_USER_PASSWORD=cambiar_me
fi

mkdir -p /opt/keycloak/data/import

contenido=$(cat "$src")
contenido=${contenido//\$\{OIDC_CLIENT_SECRET\}/$OIDC_CLIENT_SECRET}
contenido=${contenido//\$\{OIDC_REDIRECT_URI\}/$OIDC_REDIRECT_URI}
contenido=${contenido//\$\{DEV_USER_PASSWORD\}/$DEV_USER_PASSWORD}
printf '%s\n' "$contenido" > "$dst"

exec /opt/keycloak/bin/kc.sh start-dev --import-realm
