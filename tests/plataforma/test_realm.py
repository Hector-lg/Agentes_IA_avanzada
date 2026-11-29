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
    "admin1": "admin",
}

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
    assert "start-dev --import-realm" in texto


def test_src_no_fija_usuarios_de_prueba() -> None:
    for path in (RAIZ / "src").rglob("*.py"):
        texto = path.read_text(encoding="utf-8")
        for usuario in USUARIOS_HUMANOS:
            assert re.search(rf"\b{re.escape(usuario)}\b", texto) is None, usuario
