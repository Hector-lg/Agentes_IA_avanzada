"""El portal llama a la API con el token del usuario como Bearer."""

from __future__ import annotations

import httpx
import pytest

from basecards.portal import cliente


def _api(codigo: int, cuerpo: dict | None = None, vistos: list | None = None) -> httpx.Client:
    def responder(peticion: httpx.Request) -> httpx.Response:
        if vistos is not None:
            vistos.append(peticion)
        return httpx.Response(codigo, json=cuerpo or {})

    return httpx.Client(transport=httpx.MockTransport(responder))


def test_cada_peticion_lleva_el_token():
    vistos: list[httpx.Request] = []
    api = cliente.ClienteAPI("tkn", "http://api:8000/", cliente=_api(200, {"ok": 1}, vistos))
    respuesta = api.pedir("POST", "/copiloto/preguntar", json={"pregunta": "hola"})
    assert respuesta.json() == {"ok": 1}
    (peticion,) = vistos
    assert str(peticion.url) == "http://api:8000/copiloto/preguntar"
    assert peticion.headers["Authorization"] == "Bearer tkn"


@pytest.mark.parametrize(
    ("codigo", "error"), [(401, cliente.SesionExpirada), (403, cliente.SinPermiso)]
)
def test_401_y_403_son_errores_de_sesion(codigo, error):
    api = cliente.ClienteAPI(
        "tkn", "http://api", cliente=_api(codigo, {"detail": "El token expiró."})
    )
    with pytest.raises(error, match="El token expiró."):
        api.pedir("GET", "/modelo")


@pytest.mark.parametrize(
    ("codigo", "cuerpo", "esperado"),
    [
        (200, {}, ("aceptado", "ok")),
        (503, {"detail": "sin modelo"}, ("aceptado", "ok")),
        (401, {"detail": "El token expiró."}, ("El token expiró.", "error")),
        (403, {"detail": "El token no incluye un rol de la plataforma."}, None),
    ],
)
def test_verificar_token(codigo, cuerpo, esperado):
    resultado = cliente.verificar_token("tkn", "http://api", cliente=_api(codigo, cuerpo))
    assert resultado == (esperado or (cuerpo["detail"], "error"))


def test_verificar_token_sin_token_o_sin_api():
    assert cliente.verificar_token("") == ("sin token", "omitido")

    def caida(peticion: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sin conexión", request=peticion)

    caido = httpx.Client(transport=httpx.MockTransport(caida))
    assert cliente.verificar_token("tkn", "http://api", cliente=caido) == ("sin respuesta", "error")
