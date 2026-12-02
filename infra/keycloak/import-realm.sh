#!/bin/bash
# Sustituye los placeholders del realm, lo carga y arranca Keycloak en modo desarrollo.
# El JSON versionado no lleva el secreto del cliente ni la contraseña resueltos.
#
# Carga de roles y usuarios en cada arranque: `kc.sh import --override true` reemplaza el realm
# `basecards` con el JSON versionado. `--import-realm` solo lo importa si no existe, y como
# Keycloak guarda el realm en Postgres, sin esto los cambios al JSON (roles, usuarios, duración
# de la sesión) nunca llegaban al Keycloak que ya corría. Los usuarios llevan `id` fijo para que
# su `sub` no cambie entre arranques (los trabajos de E6 se guardan por `sub`). Un usuario creado
# a mano en la consola se pierde al reiniciar: los usuarios se dan de alta en el JSON.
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

/opt/keycloak/bin/kc.sh import --file "$dst" --override true
exec /opt/keycloak/bin/kc.sh start-dev
