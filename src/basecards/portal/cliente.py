"""Llamadas del portal a la API de la plataforma con el token del usuario (Manual §3.4).

Cada petición lleva el access token de Keycloak como Bearer. La API lo valida y saca de ahí la
identidad (RP-03); el portal nunca manda `user_id`, roles ni área en el cuerpo.
"""

from __future__ import annotations

from typing import Any

import httpx

from basecards.portal.estado import url_api


class ErrorSesion(Exception):
    """La API no aceptó el token. `str(e)` es el detalle que respondió."""


class SesionExpirada(ErrorSesion):
    """401: el token expiró o no es válido; hay que volver a entrar."""


class SinPermiso(ErrorSesion):
    """403: el token es válido, pero el rol no alcanza."""


def _detalle(respuesta: httpx.Response) -> str:
    try:
        return str(respuesta.json().get("detail") or respuesta.reason_phrase)
    except (ValueError, AttributeError):
        return respuesta.reason_phrase


class ClienteAPI:
    """Cliente HTTP con el token del usuario. 401 y 403 se vuelven excepciones."""

    def __init__(
        self,
        token: str,
        url: str | None = None,
        *,
        cliente: httpx.Client | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.base = url_api(url)
        self._token = token
        self._cliente = cliente or httpx.Client(timeout=timeout)

    def pedir(self, metodo: str, ruta: str, **kwargs: Any) -> httpx.Response:
        cabeceras = {**kwargs.pop("headers", {}), "Authorization": f"Bearer {self._token}"}
        respuesta = self._cliente.request(metodo, self.base + ruta, headers=cabeceras, **kwargs)
        if respuesta.status_code == 401:
            raise SesionExpirada(_detalle(respuesta))
        if respuesta.status_code == 403:
            raise SinPermiso(_detalle(respuesta))
        return respuesta

    def cerrar(self) -> None:
        self._cliente.close()


def verificar_token(
    token: str, url: str | None = None, *, cliente: httpx.Client | None = None
) -> tuple[str, str]:
    """(texto, nivel) de si la API acepta el token, con `GET /modelo` (pide JWT).

    Un 503 sin modelo cuenta como aceptado: la API valida el token antes de ver el modelo.
    """
    if not token:
        return "sin token", "omitido"
    api = ClienteAPI(token, url, cliente=cliente, timeout=10.0)
    try:
        api.pedir("GET", "/modelo")
    except ErrorSesion as e:
        return str(e), "error"
    except httpx.HTTPError:
        return "sin respuesta", "error"
    finally:
        if cliente is None:
            api.cerrar()
    return "aceptado", "ok"
