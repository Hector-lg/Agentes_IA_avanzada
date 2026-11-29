"""``POST /copiloto/preguntar``.

Arma ``config["configurable"]`` con el ``RunContext`` del JWT y el
``thread_id``. El grafo del Copiloto (issues 09–11) todavía no existe: la
invocación por defecto es un stub. El stream SSE queda para una iteración
posterior; ``sse-starlette`` ya está en las dependencias.
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from basecards.api.auth import DETALLE_NO_ENCONTRADO, exigir_agentes
from basecards.plataforma.config import Settings
from basecards.plataforma.contexto import RunContext
from basecards.plataforma.loop_react import config_loop

router = APIRouter()


class Pregunta(BaseModel):
    """Cuerpo del chat. La identidad del body se ignora: manda el JWT."""

    model_config = ConfigDict(extra="ignore")

    pregunta: str = Field(min_length=1)
    session_id: UUID | None = None
    thread_id: str | None = None

    @field_validator("pregunta")
    @classmethod
    def _sin_blanco(cls, valor: str) -> str:
        texto = valor.strip()
        if not texto:
            raise ValueError("pregunta vacía")
        return texto


def invocar_copiloto(pregunta: str, config: dict[str, Any]) -> dict[str, Any]:
    """Stub hasta que exista el grafo. Devuelve la pregunta y el hilo ya armado."""
    configurable = config.get("configurable") or {}
    return {"respuesta": pregunta, "thread_id": configurable.get("thread_id", "")}


def _session_del_hilo(hilo: str, user_id: str) -> UUID:
    """Acepta ``{user_id}:{session_id}:copiloto``. Cualquier otro hilo es 404.

    404, y no 403, para no revelar si el recurso de otro usuario existe.
    """
    partes = hilo.split(":")
    if len(partes) != 3 or partes[0] != user_id or partes[2] != "copiloto":
        raise HTTPException(status_code=404, detail=DETALLE_NO_ENCONTRADO)
    try:
        return UUID(partes[1])
    except ValueError:
        raise HTTPException(status_code=404, detail=DETALLE_NO_ENCONTRADO) from None


@router.post("/copiloto/preguntar")
def preguntar(
    cuerpo: Pregunta,
    request: Request,
    contexto: Annotated[RunContext, Depends(exigir_agentes)],
) -> dict[str, Any]:
    """Valida el JWT, confirma la ventana del LLM y llama al grafo (o al stub)."""
    session_id = cuerpo.session_id or contexto.session_id
    hilo = (cuerpo.thread_id or "").strip()
    if hilo:
        session_id = _session_del_hilo(hilo, contexto.user_id)
    contexto = contexto.model_copy(update={"session_id": session_id})
    settings: Settings = request.app.state.settings
    config = config_loop(settings, contexto=contexto)
    return request.app.state.invocar(cuerpo.pregunta, config)
