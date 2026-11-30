"""Pipeline E4: tickets + dictamen a partir de hallazgos enriquecidos."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from basecards.soporte.enriquecer import enriquecer_hallazgos
from basecards.soporte.hallazgos import Hallazgo
from basecards.soporte.pipeline_e3 import ResultadoE3, validar_corte_e1_e3
from basecards.soporte.tickets import BandejaTickets, aplicar_acciones_politica


@dataclass
class ResultadoE4:
    fecha_corte: int
    dictamen_e1: str
    dictamen_final: str | None
    hallazgos: list[Hallazgo] = field(default_factory=list)
    tickets: list[dict[str, Any]] = field(default_factory=list)
    acciones: list[dict[str, Any]] = field(default_factory=list)
    detalle: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "fecha_corte": self.fecha_corte,
            "dictamen_e1": self.dictamen_e1,
            "dictamen_final": self.dictamen_final,
            "hallazgos": [h.to_dict() for h in self.hallazgos],
            "tickets": self.tickets,
            "acciones": self.acciones,
            "detalle": self.detalle,
        }


def ejecutar_e4(
    hallazgos: list[Hallazgo],
    *,
    corte: int = 202609,
    bandeja: BandejaTickets | None = None,
) -> ResultadoE4:
    """Crea tickets / aplica política para cada hallazgo enriquecido."""
    caja = bandeja or BandejaTickets(memoria=True)
    acciones = []
    for h in hallazgos:
        acciones.append(aplicar_acciones_politica(caja, h, corte=corte))

    dictamen = caja.obtener_dictamen(corte)
    return ResultadoE4(
        fecha_corte=corte,
        dictamen_e1="n/d",
        dictamen_final=dictamen.dictamen if dictamen else None,
        hallazgos=hallazgos,
        tickets=[t.to_dict() for t in caja.listar(corte=corte)],
        acciones=acciones,
        detalle={"n_tickets": len(caja.listar(corte=corte))},
    )


def validar_corte_e1_e4(
    cubo: pd.DataFrame,
    *,
    fecha_corte: int = 202609,
    predicciones: pd.DataFrame | None = None,
    bandeja: BandejaTickets | None = None,
) -> ResultadoE4:
    """E1+E3 enriquecido + E4 tickets/dictamen."""
    e3: ResultadoE3 = validar_corte_e1_e3(
        cubo,
        fecha_corte=fecha_corte,
        predicciones=predicciones,
        derivar_corte_anterior=False,
        enriquecer=True,
    )
    # Si E3 no enriqueció (flag), asegurar
    hallazgos = e3.hallazgos
    if hallazgos and "prioridad" not in (hallazgos[0].detalle or {}):
        hallazgos = enriquecer_hallazgos(hallazgos, fecha_corte=fecha_corte)

    e4 = ejecutar_e4(hallazgos, corte=fecha_corte, bandeja=bandeja)
    e4.dictamen_e1 = e3.dictamen_e1
    e4.detalle["e3"] = e3.detalle
    return e4
