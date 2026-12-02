"""Lectura de la bitácora. No depende del LLM: solo JWT y ``policy.check``.

Cada consulta se audita. La fila de esa consulta no entra en la misma respuesta.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from basecards.api.auth import obtener_contexto
from basecards.plataforma.auditoria import consultar, filas, verificar_cadena
from basecards.plataforma.contexto import RunContext
from basecards.plataforma.policy import check

router = APIRouter()

_TOPE = 200


def _exigir(contexto: RunContext, herramienta: str, argumentos: dict[str, Any]) -> None:
    veredicto = check(contexto, herramienta, argumentos)
    if not veredicto.permitida:
        raise HTTPException(status_code=403, detail=veredicto.mensaje)


def _contenido(fila: dict[str, Any]) -> dict[str, Any]:
    crudo = fila.get("contenido")
    if isinstance(crudo, str):
        crudo = json.loads(crudo)
    if isinstance(crudo, dict):
        return crudo
    return {}


def _es_esta_consulta(fila: dict[str, Any], contexto: RunContext, herramienta: str) -> bool:
    contenido = _contenido(fila)
    return (
        contenido.get("run_id") == str(contexto.run_id)
        and contenido.get("herramienta") == herramienta
    )


def _vista(fila: dict[str, Any]) -> dict[str, Any]:
    contenido = _contenido(fila)
    decision = contenido.get("decision") if isinstance(contenido.get("decision"), dict) else {}
    return {
        "id": fila.get("id"),
        "fecha": contenido.get("fecha"),
        "run_id": contenido.get("run_id"),
        "usuario": contenido.get("usuario"),
        "agente": contenido.get("agente"),
        "actuando_por": contenido.get("actuando_por"),
        "herramienta": contenido.get("herramienta"),
        "entrada_resumen": contenido.get("entrada_resumen"),
        "salida_resumen": contenido.get("salida_resumen"),
        "permitida": decision.get("permitida"),
        "codigo": decision.get("codigo"),
        "mensaje": decision.get("mensaje"),
        "hash_anterior": fila.get("hash_anterior"),
        "hash": fila.get("hash"),
    }


def _linea(fila: dict[str, Any]) -> str:
    return json.dumps(
        {
            "id": fila.get("id"),
            "hash_anterior": fila.get("hash_anterior"),
            "hash": fila.get("hash"),
            "contenido": _contenido(fila),
        },
        ensure_ascii=False,
        default=str,
    )


@router.get("/auditoria")
def leer_auditoria(
    contexto: Annotated[RunContext, Depends(obtener_contexto)],
    limite: Annotated[int, Query(ge=1, le=_TOPE)] = 50,
    desde_id: int | None = None,
    usuario: str | None = None,
    agente: str | None = None,
    desde: datetime | None = None,
    hasta: datetime | None = None,
) -> dict[str, Any]:
    """Página de la bitácora, de la más nueva a la más vieja."""
    argumentos = {
        "limite": limite,
        "desde_id": desde_id,
        "usuario": usuario,
        "agente": agente,
    }
    _exigir(contexto, "auditoria_leer", argumentos)
    pagina = consultar(
        usuario=usuario,
        agente=agente,
        desde=desde,
        hasta=hasta,
        limite=limite,
        desde_id=desde_id,
    )
    visibles = [
        fila
        for fila in pagina["filas"]
        if not _es_esta_consulta(fila, contexto, "auditoria_leer")
    ]
    return {
        "filas": [_vista(fila) for fila in visibles],
        "siguiente_id": pagina["siguiente_id"],
    }


@router.get("/auditoria/verificar")
def verificar_auditoria(
    contexto: Annotated[RunContext, Depends(obtener_contexto)],
) -> dict[str, Any]:
    """Recorre la cadena y dice si cierra."""
    _exigir(contexto, "auditoria_verificar", {})
    cadena = filas()
    rota = verificar_cadena(cadena)
    fila_rota = None
    if rota is not None:
        fila_rota = {"indice": rota.indice, "id": rota.id, "motivo": rota.motivo}
    return {
        "integra": rota is None,
        "filas_revisadas": len(cadena),
        "fila_rota": fila_rota,
        "verificado_en": datetime.now(UTC).isoformat(timespec="seconds"),
    }


@router.get("/auditoria/exportar")
def exportar_auditoria(
    contexto: Annotated[RunContext, Depends(obtener_contexto)],
) -> Response:
    """JSONL de la cadena. Solo el rol ``auditor``."""
    _exigir(contexto, "auditoria_exportar", {})
    lineas = [
        _linea(fila)
        for fila in filas()
        if not _es_esta_consulta(fila, contexto, "auditoria_exportar")
    ]
    cuerpo = ("\n".join(lineas) + "\n") if lineas else ""
    return Response(content=cuerpo, media_type="application/x-ndjson")
