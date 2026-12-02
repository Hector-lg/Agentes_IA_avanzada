"""Lectura HTTP de la bitácora.

No usa el LLM: un auditor lee aunque la ventana no se haya verificado.
La fila de la propia consulta no vuelve en esa respuesta.
"""

from __future__ import annotations

from typing import Any

from basecards.plataforma.auditoria import filas, registrar, reiniciar_auditoria
from basecards.plataforma.llm import LLMError
from basecards.plataforma.policy import reiniciar_politica


def _cabecera(credencial: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credencial}"}


def _evento() -> dict[str, Any]:
    return {
        "run_id": "00000000-0000-0000-0000-0000000000aa",
        "usuario": "analista-1",
        "agente": "copiloto",
        "actuando_por": "svc-agente-copiloto",
        "herramienta": "docs_buscar",
        "entrada": {"consulta": "reglas"},
        "salida": "ok",
        "decision": {"permitida": True, "codigo": "ok", "mensaje": "permitida"},
    }


def _ventana_caida(_settings: Any, cliente: Any = None) -> int:
    raise LLMError("LLM_CTX_INSUFICIENTE", "ventana no verificada")


def setup_function() -> None:
    reiniciar_auditoria()
    reiniciar_politica()


def test_auditor_lee_aunque_el_llm_este_caido_y_analista_no(fabrica, firmar) -> None:
    registrar(_evento())
    with fabrica(verificar=_ventana_caida) as cliente:
        lectura = cliente.get("/auditoria", headers=_cabecera(firmar(roles=["auditor"])))
        negada = cliente.get("/auditoria", headers=_cabecera(firmar()))
        sin_token = cliente.get("/auditoria")
        verifica = cliente.get(
            "/auditoria/verificar",
            headers=_cabecera(firmar(roles=["admin"])),
        )
        exporta = cliente.get(
            "/auditoria/exportar",
            headers=_cabecera(firmar(roles=["auditor"])),
        )
        admin_no_exporta = cliente.get(
            "/auditoria/exportar",
            headers=_cabecera(firmar(roles=["admin"])),
        )
    assert lectura.status_code == 200
    herramientas = [fila["herramienta"] for fila in lectura.json()["filas"]]
    assert "docs_buscar" in herramientas
    assert "auditoria_leer" not in herramientas
    assert negada.status_code == 403
    assert sin_token.status_code == 401
    assert verifica.status_code == 200
    assert verifica.json()["integra"] is True
    assert exporta.status_code == 200
    assert "docs_buscar" in exporta.text
    assert admin_no_exporta.status_code == 403
    consultas = [
        fila["contenido"]["herramienta"]
        for fila in filas()
        if fila["contenido"]["herramienta"] == "auditoria_leer"
    ]
    assert consultas
    assert any(fila["contenido"]["usuario"] == "usr-1" for fila in filas() if fila["contenido"]["herramienta"] == "auditoria_leer")
