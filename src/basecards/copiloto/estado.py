"""Estado del grafo del Copiloto (PRD §7.3).

El ``TypedDict`` es el contrato que comparten Triage, Análisis, Reporte y
Cierre. La identidad del analista no vive aquí: ``user_id``, ``roles`` y
``area`` viajan en ``RunContext``, dentro de ``config["configurable"]``.

``contexto`` es contexto de negocio (corte, cohortes ya conocidas). Si alguien
copia ahí claves de identidad, ``contexto_de_negocio`` las quita antes de
armar el prompt.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from langgraph.graph.message import add_messages

#: Claves de identidad que nunca se copian al prompt del modelo.
CLAVES_IDENTIDAD = frozenset({"user_id", "roles", "area", "session_id", "actuando_por"})


class EstadoCopiloto(TypedDict, total=False):
    """Estado de una pregunta del Copiloto. Los nodos devuelven actualizaciones parciales.

    ``mensajes`` acumula con ``add_messages`` y ``llamadas`` con ``operator.add``.
    El resto se reemplaza. ``salida`` es el JSON del reporte o el texto fijo de
    ``fuera_de_alcance``.
    """

    run_id: str
    contexto: dict[str, Any]
    entrada: str
    triage: dict[str, Any]
    llamadas: Annotated[list[dict[str, Any]], operator.add]
    evidencia: list[dict[str, Any]]
    mensajes: Annotated[list, add_messages]
    pasos_usados: int
    tokens_leidos: int
    salida: dict[str, Any] | None
    requiere_revision_humana: bool
    #: La llena ``esperar_aprobacion`` al reanudar. El nodo que pausa no escribe.
    decision_aprobacion: str | None
    error_aprobacion: str | None
    #: El nodo ``entregar`` la pone en verdadero solo si la decisión fue aprobar.
    entregada: bool
    #: Valor que escribió el modelo. El Cierre no lo publica en ``salida``.
    confianza_llm: float | None
    motivo_cierre: str


def estado_inicial_copiloto(
    entrada: str,
    run_id: str,
    contexto: dict[str, Any] | None = None,
) -> EstadoCopiloto:
    """Estado listo para ``invoke``: contadores en cero y sin triage ni salida."""
    return {
        "run_id": run_id,
        "contexto": contexto or {},
        "entrada": entrada,
        "triage": {},
        "llamadas": [],
        "evidencia": [],
        "mensajes": [],
        "pasos_usados": 0,
        "tokens_leidos": 0,
        "salida": None,
        "requiere_revision_humana": False,
        "decision_aprobacion": None,
        "error_aprobacion": None,
        "entregada": False,
    }


def contexto_de_negocio(contexto: dict[str, Any] | None) -> dict[str, Any]:
    """Copia el contexto sin las claves de identidad.

    El modelo clasifica y redacta con el corte y los filtros. No necesita,
    ni debe ver, quién está preguntando.
    """
    if not contexto:
        return {}
    return {clave: valor for clave, valor in contexto.items() if clave not in CLAVES_IDENTIDAD}


__all__ = [
    "CLAVES_IDENTIDAD",
    "EstadoCopiloto",
    "contexto_de_negocio",
    "estado_inicial_copiloto",
]
