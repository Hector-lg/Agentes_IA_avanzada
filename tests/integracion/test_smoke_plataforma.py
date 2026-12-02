"""Smoke de plataforma sin Docker y, si hay servicios, las sondas en vivo.

Los guardrails corren siempre. Lo marcado con ``integracion`` se salta si
falta la API, Keycloak u Ollama.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from basecards.plataforma.config import obtener_settings

RAIZ = Path(__file__).resolve().parents[2]


def _cargar(ruta: Path):
    spec = importlib.util.spec_from_file_location("smoke_plataforma", ruta)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"no se pudo cargar {ruta}")
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = modulo
    spec.loader.exec_module(modulo)
    return modulo


SMOKE = _cargar(RAIZ / "scripts" / "smoke.py")


def test_guardrails_corren_sin_infraestructura() -> None:
    SMOKE.probar_guardrails()


def test_omitido_no_tumba_el_proceso() -> None:
    assert (
        SMOKE.codigo_de(
            [
                SMOKE.Resultado("health", "OMITIDO", "sin API"),
                SMOKE.Resultado("guardrails", "PASS", ""),
            ]
        )
        == 0
    )
    assert SMOKE.codigo_de([SMOKE.Resultado("guardrails", "FAIL", "x")]) == 1


def _responde(url: str) -> bool:
    import httpx

    try:
        httpx.get(url, timeout=2.0)
    except httpx.HTTPError:
        return False
    return True


@pytest.mark.integracion
def test_sondas_en_vivo_si_hay_infraestructura() -> None:
    settings = obtener_settings()
    issuer = settings.oidc_issuer.rstrip("/")
    if not (
        _responde(f"{SMOKE._API}/health") and _responde(issuer) and SMOKE._ollama_responde(settings)
    ):
        pytest.skip("falta la API, Keycloak u Ollama")
    resultados = SMOKE.sondas_en_vivo(settings)
    omitidos = [item for item in resultados if item.estado == "OMITIDO"]
    if omitidos:
        pytest.skip(", ".join(item.nombre for item in omitidos))
    fallos = [item for item in resultados if item.estado == "FAIL"]
    assert fallos == []
