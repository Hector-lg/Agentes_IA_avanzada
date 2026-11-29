"""Fixtures del cliente LLM: transporte httpx simulado para Ollama.

No se habla con un Ollama real. ``transporte_ollama`` responde a ``/api/generate``,
``/api/ps`` y ``/api/show`` con payloads realistas, y el contexto asignado por
``/api/ps`` es parametrizable para probar la verificación de ventana (RP-09).
"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

MODELO = "qwen3.5:9b"


def _respuesta_ps(ctx_asignado: int, modelo: str = MODELO) -> dict:
    return {
        "models": [
            {
                "name": modelo,
                "model": modelo,
                "size": 7_600_000_000,
                "size_vram": 7_600_000_000,
                "context_length": ctx_asignado,
            }
        ]
    }


def _respuesta_show(ctx_declarado: int) -> dict:
    return {
        "model_info": {
            "general.architecture": "qwen3",
            "qwen3.context_length": ctx_declarado,
        }
    }


@pytest.fixture
def construir_transporte() -> Callable[..., httpx.MockTransport]:
    """Devuelve una fábrica de ``httpx.MockTransport`` parametrizable.

    Parámetros de la fábrica: ``ctx_asignado`` (lo que reporta ``/api/ps``),
    ``ctx_declarado`` (lo que reporta ``/api/show``), ``modelo_en_ps`` (si el
    modelo aparece en ``/api/ps``) y ``peticiones`` (lista donde se registran
    las peticiones vistas, para inspeccionar el payload).
    """

    def fabrica(
        *,
        ctx_asignado: int = 16384,
        ctx_declarado: int = 262144,
        modelo_en_ps: bool = True,
        peticiones: list[httpx.Request] | None = None,
    ) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            if peticiones is not None:
                peticiones.append(request)
            ruta = request.url.path
            if ruta == "/api/generate":
                return httpx.Response(
                    200,
                    json={"model": MODELO, "response": "ok", "done": True, "prompt_eval_count": 3},
                )
            if ruta == "/api/ps":
                modelos = _respuesta_ps(ctx_asignado) if modelo_en_ps else {"models": []}
                return httpx.Response(200, json=modelos)
            if ruta == "/api/show":
                return httpx.Response(200, json=_respuesta_show(ctx_declarado))
            return httpx.Response(404, json={"error": f"ruta no simulada: {ruta}"})

        return httpx.MockTransport(handler)

    return fabrica


@pytest.fixture
def cliente_ollama(construir_transporte):
    """``httpx.Client`` con transporte simulado y contexto suficiente por defecto."""
    transporte = construir_transporte(ctx_asignado=16384, ctx_declarado=262144)
    with httpx.Client(transport=transporte, base_url="http://ollama:11434") as cliente:
        yield cliente
