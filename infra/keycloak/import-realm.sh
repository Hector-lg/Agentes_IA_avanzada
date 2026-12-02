#!/bin/bash
# Sustituye los placeholders del realm, lo carga y arranca Keycloak en modo desarrollo.
# El JSON versionado no lleva el secreto del cliente ni la contraseña resueltos.
#
# Carga de roles y usuarios en cada arranque. `--import-realm` solo crea el realm si no existe, y
# Keycloak lo guarda en Postgres: sin el paso de abajo, los cambios al JSON nunca llegaban al
# Keycloak que ya corría. Por eso, ya arrancado, el script aplica el JSON sobre el realm vivo con
# kcadm: `partialImport` con OVERWRITE para roles, usuarios y clientes, y `update` para los ajustes
# del realm (duración de la sesión, tema del login, idioma). El realm no se borra, así se
# conservan sus llaves de firma y los tokens ya emitidos siguen valiendo tras un reinicio (si se
# regeneraran, Salir fallaría con "id_token_hint" inválido y la API rechazaría las sesiones
# abiertas). Los usuarios llevan `id` fijo para que su `sub` no cambie (E6 guarda los trabajos por
# `sub`). Un usuario creado a mano en la consola se conserva, pero los usuarios del JSON se
# reescriben tal como están ahí.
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

/opt/keycloak/bin/kc.sh start-dev --import-realm &
keycloak=$!
trap 'kill -TERM "$keycloak" 2>/dev/null' TERM INT

kcadm=/opt/keycloak/bin/kcadm.sh
export KCADM_CONFIG=/tmp/kcadm.config
until "$kcadm" config credentials --server http://localhost:8080 --realm master   --user "${KC_BOOTSTRAP_ADMIN_USERNAME:-admin}"   --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" >/dev/null 2>&1; do
  kill -0 "$keycloak" 2>/dev/null || exit 1
  sleep 3
done
"$kcadm" create partialImport -r basecards -s ifResourceExists=OVERWRITE -f "$dst" >/dev/null
"$kcadm" update realms/basecards -f "$dst"
echo "realm basecards sincronizado con el JSON versionado"

wait "$keycloak"
