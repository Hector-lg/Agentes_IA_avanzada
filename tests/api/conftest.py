"""Cliente de prueba de la API.

La clave RSA se genera en cada test. No hay literales junto a nombres
``PASSWORD``, ``SECRET`` o ``TOKEN``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey
from fastapi.testclient import TestClient

from basecards.api.app import crear_app
from basecards.api.rutas_salud import Sonda
from basecards.plataforma.config import Settings

EMISOR = "http://localhost:8080/realms/basecards"


def sondas_fijas(**estados: str) -> dict[str, Sonda]:
    """Sondas que devuelven un estado fijo, sin hablar con la red."""
    valores = {"postgres": "ok", "redis": "ok", "ollama": "ok", "mlflow": "omitido"}
    valores.update(estados)

    def fija(valor: str) -> Sonda:
        def _sonda(_settings: Settings) -> str:
            return valor

        return _sonda

    return {nombre: fija(valor) for nombre, valor in valores.items()}


def _ventana_ok(_settings: Settings, cliente: Any = None) -> int:
    return 1


@pytest.fixture
def par_claves() -> tuple[RSAPrivateKey, RSAPublicKey]:
    privada = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return privada, privada.public_key()


@pytest.fixture
def firmar(par_claves: tuple[RSAPrivateKey, RSAPublicKey]) -> Callable[..., str]:
    """Firma un JWT RS256. ``None`` quita el claim; el resto lo reemplaza."""
    privada, _publica = par_claves

    def _firmar(**claims: Any) -> str:
        ahora = datetime.now(UTC)
        cuerpo: dict[str, Any] = {
            "iss": EMISOR,
            "sub": "usr-1",
            "area": "riesgo",
            "roles": ["analista"],
            "iat": ahora,
            "exp": ahora + timedelta(minutes=5),
        }
        for clave, valor in claims.items():
            if valor is None:
                cuerpo.pop(clave, None)
            else:
                cuerpo[clave] = valor
        return jwt.encode(cuerpo, privada, algorithm="RS256")

    return _firmar


@pytest.fixture
def fabrica(par_claves: tuple[RSAPrivateKey, RSAPublicKey]):
    """Abre un ``TestClient`` con la clave pública de la prueba."""
    _privada, publica = par_claves

    @contextmanager
    def _abrir(**kwargs: Any) -> Iterator[TestClient]:
        settings = kwargs.pop("settings", Settings(_env_file=None, perfil="S"))
        aplicacion = crear_app(
            settings,
            verificar=kwargs.pop("verificar", _ventana_ok),
            sondas=kwargs.pop("sondas", sondas_fijas()),
            clave_jwt=kwargs.pop("clave_jwt", publica),
            **kwargs,
        )
        with TestClient(aplicacion) as cliente_http:
            yield cliente_http

    return _abrir
