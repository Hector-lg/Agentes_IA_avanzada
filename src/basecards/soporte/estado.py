"""Estado del grafo del Agente de Soporte (Manual §3)."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class EstadoSoporte(TypedDict, total=False):
    """Estado serializable del pipeline E1→E4."""

    fecha_corte: int
    cubo: Any  # DataFrame; en tests se pasa en memoria
    predicciones: Any
    fuente_predicciones: str
    dictamen_e1: str
    dictamen_final: str | None
    hallazgos: list[dict[str, Any]]
    hallazgos_diagnosticados: Annotated[list[dict[str, Any]], operator.add]
    hallazgos_k01: list[dict[str, Any]]
    tickets: Annotated[list[dict[str, Any]], operator.add]
    acciones: Annotated[list[dict[str, Any]], operator.add]
    notificaciones: Annotated[list[str], operator.add]
    usar_llm: bool
    perfil: str
    error: str | None
    detalle: dict[str, Any]

    # Claves internas para Send(diagnosticar)
    hallazgo_actual: dict[str, Any]
