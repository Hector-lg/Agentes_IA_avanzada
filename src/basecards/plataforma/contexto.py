"""Contexto de ejecución que la API arma desde el JWT (Manual §4.6.1).

LangGraph lo entrega a las herramientas por ``config["configurable"]``.
La identidad (``user_id``, ``roles``, ``area``) vive aquí: el modelo no la
elige ni la ve como parámetro (RNF-02).
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

AgenteNombre = Literal["soporte", "presentaciones", "copiloto", "tarea"]

#: Cuenta de servicio con la que cada agente actúa en nombre del usuario.
CUENTAS_SERVICIO: dict[str, str] = {
    "soporte": "svc-agente-soporte",
    "presentaciones": "svc-agente-presentaciones",
    "copiloto": "svc-agente-copiloto",
    "tarea": "svc-agente-tarea",
}


class RunContext(BaseModel):
    """Identidad de una ejecución. La construye la API; las herramientas solo la leen."""

    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    user_id: str = Field(min_length=1)
    roles: list[str]
    area: str = Field(min_length=1)
    session_id: UUID
    agente: AgenteNombre
    actuando_por: str = Field(min_length=1)


def thread_id(user_id: str, session_id: str | UUID, agente: str) -> str:
    """Hilo del checkpointer: ``{user_id}:{session_id}:{agente}`` (Manual §4.5)."""
    return f"{user_id}:{session_id}:{agente}"


def contexto_desde_config(config: dict[str, Any] | None) -> RunContext | None:
    """Reconstruye el ``RunContext`` guardado en ``configurable``.

    Acepta el modelo o su ``model_dump(mode="json")``. Si falta o no valida,
    devuelve ``None``: quien llama niega la acción en lugar de inventar un
    ``run_id``.
    """
    if not config:
        return None
    configurable = config.get("configurable") or {}
    if not isinstance(configurable, dict):
        return None
    crudo = configurable.get("contexto")
    if isinstance(crudo, RunContext):
        return crudo
    if isinstance(crudo, dict):
        try:
            return RunContext.model_validate(crudo)
        except ValidationError:
            return None
    return None


__all__ = [
    "CUENTAS_SERVICIO",
    "AgenteNombre",
    "RunContext",
    "contexto_desde_config",
    "thread_id",
]
