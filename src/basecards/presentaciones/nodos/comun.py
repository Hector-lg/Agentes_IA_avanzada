"""Piezas comunes de los nodos del grafo de presentaciones: identidad y errores."""

from __future__ import annotations

from typing import Any, TypedDict

from langchain_core.runnables import RunnableConfig


class RunContext(TypedDict):
    """Identidad confiable de la ejecución, fuera del estado de negocio."""

    user_id: str
    roles: tuple[str, ...]
    area: str


def obtener_run_contexto(config: RunnableConfig) -> RunContext:
    """Lee y valida identidad desde ``config['configurable']``.

    Al reanudar una pausa, el ``config`` es el de quien decide: la identidad que se lee es la
    suya, no la de quien inició la ejecución.
    """
    configurable = config.get("configurable", {}) if config else {}
    user_id = configurable.get("user_id")
    roles = configurable.get("roles", ())
    area = configurable.get("area")
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("falta configurable.user_id")
    if isinstance(roles, str):
        roles = (roles,)
    elif isinstance(roles, list):
        roles = tuple(roles)
    if not isinstance(roles, tuple) or not all(isinstance(rol, str) for rol in roles):
        raise ValueError("configurable.roles debe ser una tupla o lista de textos")
    if not isinstance(area, str) or not area.strip():
        raise ValueError("falta configurable.area")
    return {"user_id": user_id, "roles": roles, "area": area}


def propietario(config: RunnableConfig) -> str:
    """Quién inició el trabajo (``configurable.propietario``); por defecto, quien llama.

    Lo pone el servicio en cada invocación desde su registro, nunca el usuario ni el LLM.
    """
    configurable = config.get("configurable", {}) if config else {}
    valor = configurable.get("propietario")
    if isinstance(valor, str) and valor.strip():
        return valor
    return obtener_run_contexto(config)["user_id"]


def error(codigo: str, mensaje: str, origen: str, *, reintentable: bool = False) -> dict[str, Any]:
    return {
        "codigo": codigo,
        "mensaje": mensaje,
        "origen": origen,
        "reintentable": reintentable,
    }


def capturar_error(exc: Exception, origen: str) -> dict[str, Any]:
    codigo = getattr(exc, "codigo", "E-GRA-001")
    mensaje = getattr(exc, "mensaje", str(exc))
    return error(str(codigo), str(mensaje), origen)


__all__ = ["RunContext", "capturar_error", "error", "obtener_run_contexto", "propietario"]
