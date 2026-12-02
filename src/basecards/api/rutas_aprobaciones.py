"""Cola de aprobación humana.

``GET`` lista y detalla. ``POST /aprobaciones/{id}`` reanuda una pausa de
``interrupt()``. La identidad sale del JWT. Si el proceso no registró el
grafo de ese agente, el ``POST`` responde 503.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, model_validator

from basecards.api.auth import DETALLE_NO_ENCONTRADO, exigir_agentes, obtener_contexto
from basecards.plataforma.aprobacion import (
    AprobacionNegada,
    AprobacionNoEncontrada,
    AprobacionSinGrafo,
    AprobacionYaResuelta,
    listar,
    obtener,
    reanudar,
)
from basecards.plataforma.contexto import RunContext
from basecards.plataforma.policy import check

router = APIRouter()


class DecisionCuerpo(BaseModel):
    """Decisión humana. Los campos de identidad del body se ignoran."""

    model_config = ConfigDict(extra="ignore")

    decision: Literal["aprobar", "rechazar"]
    comentarios: str | None = None

    @model_validator(mode="after")
    def _rechazo_con_comentario(self) -> DecisionCuerpo:
        texto = (self.comentarios or "").strip()
        self.comentarios = texto or None
        if self.decision == "rechazar" and self.comentarios is None:
            raise ValueError("rechazar exige un comentario")
        return self


def _exigir_lectura(contexto: RunContext) -> None:
    veredicto = check(contexto, "aprobaciones_leer", {})
    if not veredicto.permitida:
        raise HTTPException(status_code=403, detail=veredicto.mensaje)


def _visible(contexto: RunContext, fila: dict[str, Any]) -> bool:
    roles = set(contexto.roles)
    if roles & {"auditor", "admin"}:
        return True
    return str(fila.get("rol_requerido") or "") in roles


def _momento(valor: Any) -> str | None:
    if isinstance(valor, datetime):
        return valor.isoformat(timespec="seconds")
    if isinstance(valor, str) and valor:
        return valor
    return None


def _solicitante(thread_id: str) -> str:
    partes = thread_id.split(":")
    return partes[0] if partes else ""


def _resumen(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    motivo = payload.get("motivo")
    borrador = payload.get("borrador")
    if isinstance(motivo, str) and motivo.strip():
        return motivo.strip()
    if isinstance(borrador, dict):
        nivel = borrador.get("nivel_riesgo")
        if isinstance(nivel, str) and nivel:
            return nivel
    if borrador is None:
        return "el modelo no produjo un resultado válido"
    return "borrador"


def _vista_lista(fila: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": fila["id"],
        "agente": fila["agente"],
        "rol_requerido": fila["rol_requerido"],
        "estado": fila["estado"],
        "solicitante": _solicitante(str(fila.get("thread_id") or "")),
        "creado_en": _momento(fila.get("creado_en")),
        "resumen": _resumen(fila.get("payload")),
    }


def _vista_detalle(fila: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": fila["id"],
        "agente": fila["agente"],
        "rol_requerido": fila["rol_requerido"],
        "estado": fila["estado"],
        "thread_id": fila.get("thread_id"),
        "creado_en": _momento(fila.get("creado_en")),
        "payload": fila.get("payload"),
        "resuelto_por": fila.get("resuelto_por"),
        "resuelto_en": _momento(fila.get("resuelto_en")),
        "comentarios": fila.get("comentarios"),
    }


@router.get("/aprobaciones")
def listar_aprobaciones(
    contexto: Annotated[RunContext, Depends(obtener_contexto)],
    estado: Annotated[str, Query()] = "pendiente",
    limite: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[dict[str, Any]]:
    """Bandeja. Analista y líder ven su rol; auditor y admin ven todas."""
    _exigir_lectura(contexto)
    visibles = [
        fila
        for fila in listar()
        if _visible(contexto, fila) and (not estado or fila.get("estado") == estado)
    ]
    visibles.sort(key=lambda fila: str(fila.get("creado_en") or ""), reverse=True)
    return [_vista_lista(fila) for fila in visibles[:limite]]


@router.get("/aprobaciones/{aprobacion_id}")
def leer_aprobacion(
    aprobacion_id: str,
    contexto: Annotated[RunContext, Depends(obtener_contexto)],
) -> dict[str, Any]:
    """Detalle. Si la fila no existe o no le corresponde al rol, 404."""
    _exigir_lectura(contexto)
    fila = obtener(aprobacion_id)
    if fila is None or not _visible(contexto, fila):
        raise HTTPException(status_code=404, detail=DETALLE_NO_ENCONTRADO)
    return _vista_detalle(fila)


@router.post("/aprobaciones/{aprobacion_id}")
def resolver_aprobacion(
    aprobacion_id: str,
    cuerpo: DecisionCuerpo,
    contexto: Annotated[RunContext, Depends(exigir_agentes)],
) -> dict[str, Any]:
    """Valida el rol, reanuda el hilo y devuelve el estado de la fila."""
    try:
        reanudar(aprobacion_id, cuerpo.decision, contexto, comentarios=cuerpo.comentarios)
    except AprobacionNoEncontrada:
        raise HTTPException(status_code=404, detail=DETALLE_NO_ENCONTRADO) from None
    except AprobacionYaResuelta:
        raise HTTPException(
            status_code=409,
            detail="La aprobación ya estaba resuelta.",
        ) from None
    except AprobacionNegada as exc:
        raise HTTPException(status_code=403, detail=exc.decision.mensaje) from None
    except AprobacionSinGrafo:
        raise HTTPException(
            status_code=503,
            detail="El grafo de esta aprobación no está cargado.",
        ) from None
    estado = "aprobada" if cuerpo.decision == "aprobar" else "rechazada"
    return {"id": aprobacion_id, "decision": cuerpo.decision, "estado": estado}
