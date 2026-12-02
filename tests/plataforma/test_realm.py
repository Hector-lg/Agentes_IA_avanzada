"""Realm de Keycloak (issue 06).

No levanta Docker. Comprueba el JSON versionado: roles, usuarios de prueba,
mappers y que el secreto y la contraseña siguen como placeholders.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from basecards.plataforma.contexto import CUENTAS_SERVICIO

RAIZ = Path(__file__).resolve().parents[2]
REALM = RAIZ / "infra" / "keycloak" / "realm-basecards.json"

ROLES = (
    "analista",
    "dueno_datos",
    "lider_riesgo",
    "admin",
    "auditor",
    *CUENTAS_SERVICIO.values(),
)

#: Los cinco del issue. Las cuentas de servicio también son usuarios, pero
#: sus nombres sí viven en el código (``CUENTAS_SERVICIO``).
USUARIOS_HUMANOS = {
    "analista1": "analista",
    "analista2": "analista",
    "lider1": "lider_riesgo",
    "auditor1": "auditor",
    "dueno1": "dueno_datos",
    "admin1": "admin",
}

#: Una jornada: el access token dura lo mismo que la sesión porque `st.login` no lo renueva.
JORNADA = 8 * 60 * 60

PASSWORD = "${DEV_USER_PASSWORD}"


def _realm() -> dict:
    return json.loads(REALM.read_text(encoding="utf-8"))


def _cliente(realm: dict) -> dict:
    clientes = [c for c in realm["clients"] if c["clientId"] == "basecards-portal"]
    assert len(clientes) == 1
    return clientes[0]


def test_realm_roles_y_usuarios() -> None:
    realm = _realm()
    assert realm["realm"] == "basecards"
    assert realm["enabled"] is True

    nombres = {rol["name"] for rol in realm["roles"]["realm"]}
    assert set(ROLES) <= nombres

    usuarios = {u["username"]: u for u in realm["users"]}
    esperados = {
        **USUARIOS_HUMANOS,
        **{cuenta: cuenta for cuenta in CUENTAS_SERVICIO.values()},
    }
    assert set(esperados) <= set(usuarios)
    for username, rol in esperados.items():
        usuario = usuarios[username]
        assert usuario["enabled"] is True
        assert rol in usuario["realmRoles"]
        assert usuario["attributes"]["area"] == ["data-science-cards"]
        valores = [cred["value"] for cred in usuario["credentials"]]
        assert valores == [PASSWORD]


def test_mappers_y_placeholders() -> None:
    cliente = _cliente(_realm())
    assert cliente["secret"] == "${OIDC_CLIENT_SECRET}"
    assert cliente["redirectUris"] == ["${OIDC_REDIRECT_URI}"]
    assert cliente["directAccessGrantsEnabled"] is True
    assert cliente["publicClient"] is False

    mappers = {m["name"]: m for m in cliente["protocolMappers"]}
    roles = mappers["roles"]
    assert roles["protocolMapper"] == "oidc-usermodel-realm-role-mapper"
    assert roles["config"]["claim.name"] == "roles"
    assert roles["config"]["multivalued"] == "true"
    assert roles["config"]["access.token.claim"] == "true"

    area = mappers["area"]
    assert area["protocolMapper"] == "oidc-usermodel-attribute-mapper"
    assert area["config"]["user.attribute"] == "area"
    assert area["config"]["claim.name"] == "area"
    assert area["config"]["access.token.claim"] == "true"

    texto = REALM.read_text(encoding="utf-8")
    assert "cambiar_me" not in texto


def test_script_resuelve_dev_user_password() -> None:
    script = (RAIZ / "infra" / "keycloak" / "import-realm.sh").read_bytes()
    assert b"\r" not in script
    texto = script.decode("utf-8")
    assert "DEV_USER_PASSWORD=cambiar_me" in texto
    assert "OIDC_CLIENT_SECRET" in texto
    assert "OIDC_REDIRECT_URI" in texto
    # Cada arranque aplica el JSON sobre el realm vivo (roles, usuarios, clientes y ajustes),
    # aunque ya exista en Postgres. No lo borra: así se conservan las llaves de firma y los
    # tokens emitidos antes del reinicio siguen valiendo (Salir manda id_token_hint).
    assert "start-dev --import-realm &" in texto
    assert "partialImport -r basecards -s ifResourceExists=OVERWRITE" in texto
    assert 'update realms/basecards -f "$dst"' in texto
    assert "--override true" not in texto
    assert texto.rstrip().endswith('wait "$keycloak"')


def test_sesion_de_una_jornada() -> None:
    realm = _realm()
    assert realm["accessTokenLifespan"] == JORNADA
    assert realm["ssoSessionIdleTimeout"] == JORNADA
    assert realm["ssoSessionMaxLifespan"] == JORNADA


def test_salir_regresa_al_portal() -> None:
    # "+" reutiliza las redirect URIs: Streamlit manda /oauth2callback como
    # post_logout_redirect_uri y Keycloak 26 la rechaza si no está permitida.
    assert _cliente(_realm())["attributes"]["post.logout.redirect.uris"] == "+"


def test_usuarios_con_id_fijo() -> None:
    # El reimport en cada arranque no debe cambiar el `sub`: E6 guarda los trabajos por él.
    usuarios = _realm()["users"]
    ids = [u.get("id") for u in usuarios]
    assert all(ids)
    assert len(set(ids)) == len(ids)


def test_src_no_fija_usuarios_de_prueba() -> None:
    for path in (RAIZ / "src").rglob("*.py"):
        texto = path.read_text(encoding="utf-8")
        for usuario in USUARIOS_HUMANOS:
            assert re.search(rf"\b{re.escape(usuario)}\b", texto) is None, usuario


def test_login_con_el_tema_del_portal() -> None:
    realm = _realm()
    assert realm["loginTheme"] == "basecards"
    assert realm["defaultLocale"] == "es"
    tema = RAIZ / "infra" / "keycloak" / "themes" / "basecards" / "login"
    propiedades = (tema / "theme.properties").read_text(encoding="utf-8")
    assert "parent=keycloak" in propiedades
    assert "styles=css/basecards.css" in propiedades
    css = (tema / "resources" / "css" / "basecards.css").read_text(encoding="utf-8")
    for imagen in re.findall(r'url\("\.\./img/([^"]+)"\)', css):
        assert (tema / "resources" / "img" / imagen).is_file(), imagen
    compose = (RAIZ / "docker-compose.yml").read_text(encoding="utf-8")
    assert "./infra/keycloak/themes/basecards:/opt/keycloak/themes/basecards:ro" in compose
