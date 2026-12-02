"""Grafo completo del Copiloto: Triage, Análisis, Reporte y Cierre.

``fuera_de_alcance`` sale por el texto fijo y no llama herramientas.
``consulta_general_o_ayuda`` responde en el nodo de ayuda, también sin
herramientas y sin revisión humana. ``exploracion_cubo`` consulta el cubo
y cierra con texto, sin el JSON de dictamen. El checkpointer se inyecta
para que la API use Postgres. Las pruebas que no pausan compilan sin él;
la pausa de revisión humana sí lo necesita.
La identidad sigue en ``RunContext``, dentro de ``config``.
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from basecards.copiloto.estado import EstadoCopiloto
from basecards.copiloto.nodos.analisis import construir_analisis, nodo_analisis
from basecards.copiloto.nodos.cierre import nodo_cierre
from basecards.copiloto.nodos.reporte import ReporteError, nodo_reporte
from basecards.copiloto.nodos.triage import (
    LLMInvocable,
    nodo_ayuda,
    nodo_fuera_de_alcance,
    nodo_triage,
    ruta_tras_triage,
)
from basecards.plataforma.aprobacion import esperar_aprobacion, ruta_si_aprueba
from basecards.plataforma.config import Settings, obtener_settings


def construir_grafo_copiloto(
    llm: LLMInvocable,
    herramientas: list[Any],
    checkpointer: Any = None,
    *,
    settings: Settings | None = None,
) -> CompiledStateGraph:
    """Compila el grafo del Copiloto a partir de Triage.

    ``fuera_de_alcance`` y ``ayuda`` terminan antes de Análisis. El dictamen
    sigue a Análisis, Reporte y Cierre. La exploración también consulta el
    cubo, pero Cierre publica texto y no pide revisión humana. Si el Reporte
    de un dictamen agota sus dos intentos, el grafo no propaga
    ``ReporteError``: Cierre marca revisión humana. En ese caso el grafo
    pausa en ``esperar_aprobacion`` (sin efectos) y ``entregar`` solo corre
    si la decisión fue aprobar. ``entregar`` no publica archivos.
    """
    cfg = settings or obtener_settings()
    num_ctx = int(cfg.llm_num_ctx or 0)
    analisis = nodo_analisis(construir_analisis(llm, herramientas, settings=cfg), settings=cfg)

    def reporte(estado: EstadoCopiloto) -> dict[str, Any]:
        try:
            return nodo_reporte(llm, num_ctx)(estado)
        except ReporteError:
            return {"salida": None}

    grafo = StateGraph(EstadoCopiloto)
    grafo.add_node("triage", nodo_triage(llm, num_ctx))
    grafo.add_node("fuera_de_alcance", nodo_fuera_de_alcance)
    grafo.add_node("ayuda", nodo_ayuda(llm, num_ctx))
    grafo.add_node("analisis", analisis)
    grafo.add_node("reporte", reporte)
    grafo.add_node("cierre", nodo_cierre(cfg))
    grafo.add_node(
        "esperar_aprobacion",
        esperar_aprobacion(
            rol_requerido="analista",
            agente="copiloto",
            motivo_de=lambda estado: estado.get("motivo_cierre"),
        ),
    )
    grafo.add_node("entregar", _entregar)
    grafo.add_edge(START, "triage")
    grafo.add_conditional_edges(
        "triage",
        ruta_tras_triage,
        {
            "fuera_de_alcance": "fuera_de_alcance",
            "ayuda": "ayuda",
            "analisis": "analisis",
        },
    )
    grafo.add_edge("fuera_de_alcance", END)
    grafo.add_edge("ayuda", END)
    grafo.add_edge("analisis", "reporte")
    grafo.add_edge("reporte", "cierre")
    grafo.add_conditional_edges(
        "cierre",
        _ruta_tras_cierre,
        {"esperar_aprobacion": "esperar_aprobacion", "fin": END},
    )
    grafo.add_conditional_edges(
        "esperar_aprobacion",
        ruta_si_aprueba,
        {"aprobar": "entregar", "terminar": END},
    )
    grafo.add_edge("entregar", END)
    return grafo.compile(checkpointer=checkpointer)


def _ruta_tras_cierre(estado: EstadoCopiloto) -> str:
    """Los casos con revisión humana entran a la pausa. El resto termina."""
    if estado.get("requiere_revision_humana"):
        return "esperar_aprobacion"
    return "fin"


def _entregar(estado: EstadoCopiloto) -> dict[str, Any]:
    """Suelta el memo ya aprobado. No escribe archivos ni la cola."""
    salida = dict(estado.get("salida") or {})
    salida["entregada"] = True
    return {"salida": salida, "entregada": True}


__all__ = ["construir_grafo_copiloto"]
