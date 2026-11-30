"""Stub de ``POST /aprobaciones/{id}``.

Exige el mismo JWT que el resto de las rutas de agentes y responde 501.
El issue 13 lo completa con ``interrupt()`` y la cola de revisión. Aquí no
hay tabla ni reanudación.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from basecards.api.auth import exigir_agentes
from basecards.plataforma.contexto import RunContext

router = APIRouter()


@router.post("/aprobaciones/{aprobacion_id}")
def resolver_aprobacion(
    aprobacion_id: str,
    contexto: Annotated[RunContext, Depends(exigir_agentes)],
) -> None:
    """El id se acepta para fijar la ruta. La reanudación llega en el issue 13."""
    del aprobacion_id, contexto
    raise HTTPException(
        status_code=501,
        detail="La reanudación de una aprobación todavía no está disponible.",
    )
