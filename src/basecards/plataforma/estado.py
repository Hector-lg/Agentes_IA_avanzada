"""Estado del loop ReAct compartido por los agentes (Manual §3.6.1).

El ``TypedDict`` sigue el esqueleto del manual y agrega el libro que los
guardrails necesitan para ser nodos testeables: cuántas veces se intentó
cerrar sin evidencia, cuántos reintentos de validación van, si el historial
ya se resumió y por qué cerró el grafo.

Reglas aplicadas:

- RP-02: el estado es el de un ``StateGraph`` explícito, no el del agente
  prefabricado.
- RP-10: los contadores viven en el estado para que el código, no el prompt,
  aplique tope, evidencia y validación.
"""

from __future__ import annotations

import operator
from dataclasses import dataclass
from typing import Annotated, Any, TypedDict

from langgraph.graph.message import add_messages


class EstadoReAct(TypedDict, total=False):
    """Estado de una corrida del loop. Los nodos devuelven actualizaciones parciales.

    ``mensajes`` acumula con ``add_messages`` y ``llamadas`` con ``operator.add``
    (cada nodo entrega solo las llamadas nuevas). El resto se reemplaza.
    """

    mensajes: Annotated[list, add_messages]
    llamadas: Annotated[list[dict[str, Any]], operator.add]
    contexto_precargado: dict[str, Any]
    pasos_usados: int
    tokens_leidos: int
    salida: dict[str, Any] | None
    requiere_revision_humana: bool
    intentos_cierre_sin_evidencia: int
    reintentos_validacion: int
    historial_resumido: bool
    motivo_cierre: str | None


@dataclass(frozen=True)
class ResultadoValidacion:
    """Resultado del validador de cierre que inyecta cada agente.

    ``valido=False`` devuelve el error al modelo (máximo dos reintentos).
    ``requiere_revision=True`` pide revisión humana aunque el esquema pase:
    así el agente puede marcar confianza baja o una ``llamada_id`` inexistente
    sin que este loop conozca su esquema.
    """

    valido: bool
    error: str | None = None
    requiere_revision: bool = False


def estado_inicial(
    mensajes: list,
    contexto_precargado: dict[str, Any] | None = None,
) -> EstadoReAct:
    """Estado listo para ``invoke``: contadores en cero y sin salida."""
    return {
        "mensajes": mensajes,
        "llamadas": [],
        "contexto_precargado": contexto_precargado or {},
        "pasos_usados": 0,
        "tokens_leidos": 0,
        "salida": None,
        "requiere_revision_humana": False,
        "intentos_cierre_sin_evidencia": 0,
        "reintentos_validacion": 0,
        "historial_resumido": False,
        "motivo_cierre": None,
    }
