"""JWT de la API (issue 08).

Firma con una clave RSA generada en el test. Cubre 401, 403 y un token válido.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from basecards.api.auth import url_jwks
from basecards.plataforma.config import Settings
from tests.api.conftest import EMISOR


def _cabecera(credencial: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credencial}"}


def _cuerpo_base() -> dict:
    ahora = datetime.now(UTC)
    return {
        "iss": EMISOR,
        "sub": "usr-1",
        "area": "riesgo",
        "roles": ["analista"],
        "iat": ahora,
        "exp": ahora + timedelta(minutes=5),
    }


def test_token_valido_llega_al_copiloto(fabrica, firmar) -> None:
    with fabrica() as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "hola"},
            headers=_cabecera(firmar()),
        )
    assert respuesta.status_code == 202
    assert respuesta.json()["estado"] == "en_proceso"
    assert respuesta.json()["thread_id"].startswith("usr-1:")


def test_sin_credencial_responde_401(fabrica) -> None:
    with fabrica() as cliente:
        respuesta = cliente.post("/copiloto/preguntar", json={"pregunta": "hola"})
    assert respuesta.status_code == 401


def test_credencial_ilegible_responde_401(fabrica) -> None:
    with fabrica() as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "hola"},
            headers=_cabecera("abc"),
        )
    assert respuesta.status_code == 401


def test_credencial_expirada_responde_401(fabrica, firmar) -> None:
    vencida = firmar(exp=datetime.now(UTC) - timedelta(minutes=5))
    with fabrica() as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "hola"},
            headers=_cabecera(vencida),
        )
    assert respuesta.status_code == 401
    assert "expir" in respuesta.json()["detail"].lower()


def test_firma_incorrecta_responde_401(fabrica) -> None:
    otra = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    credencial = jwt.encode(_cuerpo_base(), otra, algorithm="RS256")
    with fabrica() as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "hola"},
            headers=_cabecera(credencial),
        )
    assert respuesta.status_code == 401


def test_emisor_distinto_responde_401(fabrica, firmar) -> None:
    credencial = firmar(iss="http://otro.example/realms/basecards")
    with fabrica() as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "hola"},
            headers=_cabecera(credencial),
        )
    assert respuesta.status_code == 401


def test_sin_area_responde_401(fabrica, firmar) -> None:
    with fabrica() as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "hola"},
            headers=_cabecera(firmar(area="")),
        )
    assert respuesta.status_code == 401


@pytest.mark.parametrize("roles", [None, [], ["svc-agente-copiloto"]])
def test_sin_rol_humano_responde_403(fabrica, firmar, roles) -> None:
    with fabrica() as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "hola"},
            headers=_cabecera(firmar(roles=roles)),
        )
    assert respuesta.status_code == 403


def test_rol_como_texto_se_acepta(fabrica, firmar) -> None:
    with fabrica() as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "hola"},
            headers=_cabecera(firmar(roles="analista")),
        )
    assert respuesta.status_code == 202


def test_hmac_no_pasa_como_rs256(fabrica) -> None:
    material = "".join(chr(97 + (indice % 26)) for indice in range(32))
    credencial = jwt.encode(_cuerpo_base(), material, algorithm="HS256")
    with fabrica() as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "hola"},
            headers=_cabecera(credencial),
        )
    assert respuesta.status_code == 401


def test_url_jwks_sale_del_issuer_o_de_la_variable() -> None:
    derivado = Settings(
        _env_file=None,
        perfil="S",
        oidc_issuer="http://kc:8080/realms/basecards",
        oidc_jwks_url="",
    )
    assert url_jwks(derivado) == "http://kc:8080/realms/basecards/protocol/openid-connect/certs"

    explicita = "http://keycloak:8080/realms/basecards/protocol/openid-connect/certs"
    fijada = Settings(_env_file=None, perfil="S", oidc_jwks_url=explicita)
    assert url_jwks(fijada) == explicita
