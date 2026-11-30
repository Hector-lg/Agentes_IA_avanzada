"""Grafo LangGraph del Agente de Soporte (E1→E4, Manual §3)."""

from __future__ import annotations

from typing import Any, Literal

import pandas as pd
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send

from basecards.soporte.consolidar import consolidar_hallazgos
from basecards.soporte.enriquecer import enriquecer_hallazgo
from basecards.soporte.estado import EstadoSoporte
from basecards.soporte.grafo_diagnosticar import diagnosticar_hallazgo
from basecards.soporte.hallazgos import Hallazgo
from basecards.soporte.pipeline_e1 import validar_dataframe
from basecards.soporte.politica import aplicar_politica
from basecards.soporte.predicciones import cargar_predicciones
from basecards.soporte.reglas.k_reglas import evaluar_k01
from basecards.soporte.tickets import BandejaTickets, aplicar_acciones_politica


def _hallazgo_from_dict(data: dict[str, Any]) -> Hallazgo:
    return Hallazgo(
        regla_id=data["regla_id"],
        severidad=data["severidad"],
        descripcion=data["descripcion"],
        filas_afectadas=int(data.get("filas_afectadas") or 0),
        total_filas=int(data.get("total_filas") or 0),
        pct_filas=float(data.get("pct_filas") or 0.0),
        monto_involucrado=float(data.get("monto_involucrado") or 0.0),
        muestra=list(data.get("muestra") or []),
        detalle=dict(data.get("detalle") or {}),
    )


def _nodo_e1(estado: EstadoSoporte) -> dict[str, Any]:
    cubo = estado["cubo"]
    corte = int(estado.get("fecha_corte") or 202609)
    e1 = validar_dataframe(cubo, fecha_corte=corte, derivar_corte_anterior=False)
    return {
        "dictamen_e1": e1.dictamen,
        "hallazgos": [h.to_dict() for h in e1.hallazgos],
        "detalle": {"etapa": "e1", "n_e1": len(e1.hallazgos)},
    }


def _ruta_tras_e1(estado: EstadoSoporte) -> Literal["k01", "tickets_esquema"]:
    if estado.get("dictamen_e1") == "no apto":
        return "tickets_esquema"
    return "k01"


def _nodo_k01(estado: EstadoSoporte) -> dict[str, Any]:
    corte = int(estado.get("fecha_corte") or 202609)
    pred = estado.get("predicciones")
    if pred is None:
        pred = cargar_predicciones(corte, fuente=estado.get("fuente_predicciones") or "mock")
    k01 = evaluar_k01(pred)
    e1 = [_hallazgo_from_dict(h) for h in (estado.get("hallazgos") or [])]
    consolidados = consolidar_hallazgos([*e1, *k01], corte=corte)
    return {
        "predicciones": pred,
        "hallazgos": [h.to_dict() for h in consolidados],
        "hallazgos_k01": [h.to_dict() for h in consolidados if h.regla_id == "K-01"],
        "detalle": {
            **(estado.get("detalle") or {}),
            "etapa": "k01",
            "n_k01": len(k01),
            "n_consolidado": len(consolidados),
        },
    }


def _preparar_diagnosticos(estado: EstadoSoporte) -> list[Send]:
    hallazgos = list(estado.get("hallazgos") or [])
    if not hallazgos:
        return [Send("sin_hallazgos", dict(estado))]
    return [Send("diagnosticar_uno", {**estado, "hallazgo_actual": h}) for h in hallazgos]


def _nodo_diagnosticar_uno(estado: EstadoSoporte, *, llm: Any | None = None) -> dict[str, Any]:
    data = estado.get("hallazgo_actual") or {}
    h = _hallazgo_from_dict(data)
    corte = int(estado.get("fecha_corte") or 202609)
    h = enriquecer_hallazgo(h, fecha_corte=corte)
    usar_llm = bool(estado.get("usar_llm"))
    diag = diagnosticar_hallazgo(
        h,
        llm=llm if usar_llm else None,
        forzar_determinista=not usar_llm,
    )
    detalle = dict(h.detalle)
    detalle["diagnostico"] = diag.to_dict()
    prio = (detalle.get("prioridad") or {}).get("prioridad") or "media"
    conf = float((detalle.get("confianza") or {}).get("confianza") or 0.0)
    decision = aplicar_politica(
        prioridad=prio,
        confianza=conf,
        requiere_revision_humana=diag.requiere_revision_humana,
    )
    detalle["politica"] = decision.to_dict()
    h_final = Hallazgo(
        regla_id=h.regla_id,
        severidad=h.severidad,
        descripcion=h.descripcion,
        filas_afectadas=h.filas_afectadas,
        total_filas=h.total_filas,
        pct_filas=h.pct_filas,
        monto_involucrado=h.monto_involucrado,
        muestra=list(h.muestra),
        detalle=detalle,
    )
    return {"hallazgos_diagnosticados": [h_final.to_dict()]}


def _nodo_sin_hallazgos(estado: EstadoSoporte) -> dict[str, Any]:
    return {
        "hallazgos_diagnosticados": [],
        "detalle": {**(estado.get("detalle") or {}), "sin_hallazgos": True},
    }


def _nodo_reunir(estado: EstadoSoporte) -> dict[str, Any]:
    diagnosticados = list(estado.get("hallazgos_diagnosticados") or [])
    return {
        "hallazgos": diagnosticados or list(estado.get("hallazgos") or []),
        "detalle": {**(estado.get("detalle") or {}), "etapa": "diagnosticado"},
    }


def _nodo_tickets(estado: EstadoSoporte, *, bandeja: BandejaTickets | None = None) -> dict[str, Any]:
    corte = int(estado.get("fecha_corte") or 202609)
    caja = bandeja or BandejaTickets(memoria=True)
    acciones: list[dict[str, Any]] = []
    notifs: list[str] = []
    for data in estado.get("hallazgos") or []:
        h = _hallazgo_from_dict(data)
        if "prioridad" not in (h.detalle or {}):
            h = enriquecer_hallazgo(h, fecha_corte=corte)
        res = aplicar_acciones_politica(caja, h, corte=corte)
        acciones.append(res)
        notifs.extend(res.get("notificaciones") or [])
    dictamen = caja.obtener_dictamen(corte)
    return {
        "tickets": [t.to_dict() for t in caja.listar(corte=corte)],
        "acciones": acciones,
        "notificaciones": notifs,
        "dictamen_final": dictamen.dictamen
        if dictamen
        else ("no_apto" if estado.get("dictamen_e1") == "no apto" else "apto"),
        "detalle": {
            **(estado.get("detalle") or {}),
            "etapa": "e4",
            "n_tickets": len(caja.listar(corte=corte)),
        },
    }


def construir_grafo_soporte(
    *,
    llm: Any | None = None,
    bandeja: BandejaTickets | None = None,
) -> CompiledStateGraph:
    """Compila el StateGraph E1 → K-01 → diagnosticar(Send) → tickets."""

    def diagnosticar_uno(estado: EstadoSoporte) -> dict[str, Any]:
        return _nodo_diagnosticar_uno(estado, llm=llm)

    def tickets(estado: EstadoSoporte) -> dict[str, Any]:
        return _nodo_tickets(estado, bandeja=bandeja)

    def tickets_esquema(estado: EstadoSoporte) -> dict[str, Any]:
        corte = int(estado.get("fecha_corte") or 202609)
        enriquecidos = [
            enriquecer_hallazgo(_hallazgo_from_dict(h), fecha_corte=corte).to_dict()
            for h in (estado.get("hallazgos") or [])
        ]
        return tickets({**estado, "hallazgos": enriquecidos})

    builder = StateGraph(EstadoSoporte)
    builder.add_node("e1", _nodo_e1)
    builder.add_node("k01", _nodo_k01)
    builder.add_node("diagnosticar_uno", diagnosticar_uno)
    builder.add_node("sin_hallazgos", _nodo_sin_hallazgos)
    builder.add_node("reunir", _nodo_reunir)
    builder.add_node("tickets", tickets)
    builder.add_node("tickets_esquema", tickets_esquema)

    builder.add_edge(START, "e1")
    builder.add_conditional_edges(
        "e1", _ruta_tras_e1, {"k01": "k01", "tickets_esquema": "tickets_esquema"}
    )
    builder.add_conditional_edges("k01", _preparar_diagnosticos)
    builder.add_edge("diagnosticar_uno", "reunir")
    builder.add_edge("sin_hallazgos", "reunir")
    builder.add_edge("reunir", "tickets")
    builder.add_edge("tickets", END)
    builder.add_edge("tickets_esquema", END)
    return builder.compile()


def correr_soporte(
    cubo: pd.DataFrame,
    *,
    fecha_corte: int = 202609,
    predicciones: pd.DataFrame | None = None,
    fuente_predicciones: str = "mock",
    llm: Any | None = None,
    usar_llm: bool = False,
    bandeja: BandejaTickets | None = None,
) -> dict[str, Any]:
    """Ejecuta el grafo de Soporte y devuelve el estado final."""
    grafo = construir_grafo_soporte(llm=llm, bandeja=bandeja)
    estado_inicial: EstadoSoporte = {
        "fecha_corte": fecha_corte,
        "cubo": cubo,
        "predicciones": predicciones,
        "fuente_predicciones": fuente_predicciones,
        "usar_llm": usar_llm,
        "hallazgos": [],
        "hallazgos_diagnosticados": [],
        "tickets": [],
        "acciones": [],
        "notificaciones": [],
        "detalle": {},
    }
    return grafo.invoke(estado_inicial)
