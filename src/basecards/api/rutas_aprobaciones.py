"""``POST /aprobaciones/{id}`` reanuda una pausa de ``interrupt()``.

El cuerpo solo trae la decisión. ``user_id``, roles y área salen del JWT,
dentro del ``RunContext``. La cola y el grafo viven en
``basecards.plataforma.aprobacion``. Si el proceso no registró el grafo de
ese agente, la ruta responde 503: el stub de ``/copiloto/preguntar`` todavía
no lo carga.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from basecards.api.auth import DETALLE_NO_ENCONTRADO, exigir_agentes
from basecards.plataforma.aprobacion import (
    AprobacionNegada,
    AprobacionNoEncontrada,
    AprobacionSinGrafo,
    AprobacionYaResuelta,
    reanudar,
)
from basecards.plataforma.contexto import RunContext

router = APIRouter()


class DecisionCuerpo(BaseModel):
    """Decisión humana. Los campos de identidad del body se ignoran."""

    model_config = ConfigDict(extra="ignore")

    decision: Literal["aprobar", "rechazar"]


@router.post("/aprobaciones/{aprobacion_id}")
def resolver_aprobacion(
    aprobacion_id: str,
    cuerpo: DecisionCuerpo,
    contexto: Annotated[RunContext, Depends(exigir_agentes)],
) -> dict[str, Any]:
    """Valida el rol, reanuda el hilo y devuelve el estado de la fila."""
    try:
        reanudar(aprobacion_id, cuerpo.decision, contexto)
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
