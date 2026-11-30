"""Enriquece hallazgos consolidados con contexto, prioridad, confianza, diagnóstico y política."""

from __future__ import annotations

from typing import Any

from basecards.soporte.confianza import calcular_confianza
from basecards.soporte.contexto import precargar_contexto
from basecards.soporte.diagnostico_determinista import Diagnostico, diagnosticar_determinista
from basecards.soporte.hallazgos import Hallazgo
from basecards.soporte.politica import DecisionPolitica, aplicar_politica
from basecards.soporte.prioridad import ResultadoPrioridad, calcular_prioridad


def enriquecer_hallazgo(
    hallazgo: Hallazgo,
    *,
    fecha_corte: int = 202609,
    similitud_max_incidente: float | None = None,
    usar_diagnostico_determinista: bool = True,
    precargar: bool = True,
) -> Hallazgo:
    """Adjunta contexto, prioridad, confianza, diagnóstico y acciones de política."""
    detalle = dict(hallazgo.detalle)
    ctx = None
    sim = 0.0 if similitud_max_incidente is None else float(similitud_max_incidente)

    if precargar:
        ctx = precargar_contexto(hallazgo)
        detalle["contexto_precargado"] = ctx.to_dict()
        if similitud_max_incidente is None:
            sim = ctx.similitud_max

    prio: ResultadoPrioridad = calcular_prioridad(hallazgo, fecha_corte=fecha_corte)

    consistencia = 1.0 if usar_diagnostico_determinista else 0.5
    conf = calcular_confianza(
        hallazgo,
        similitud_max_incidente=sim,
        consistencia=consistencia,
    )

    diag: Diagnostico | None = None
    if usar_diagnostico_determinista:
        ids_inc = [str(i.get("incidente_id")) for i in (ctx.incidentes_similares if ctx else [])]
        diag = diagnosticar_determinista(
            hallazgo,
            requiere_revision_humana=conf.requiere_revision_humana,
            incidentes_similares=ids_inc,
        )
        diag.requiere_revision_humana = conf.requiere_revision_humana

    decision: DecisionPolitica = aplicar_politica(
        prioridad=prio.prioridad,
        confianza=conf.confianza,
        requiere_revision_humana=conf.requiere_revision_humana,
    )

    detalle["prioridad"] = prio.to_dict()
    detalle["confianza"] = conf.to_dict()
    detalle["politica"] = decision.to_dict()
    if diag is not None:
        detalle["diagnostico"] = diag.to_dict()

    return Hallazgo(
        regla_id=hallazgo.regla_id,
        severidad=hallazgo.severidad,
        descripcion=hallazgo.descripcion,
        filas_afectadas=hallazgo.filas_afectadas,
        total_filas=hallazgo.total_filas,
        pct_filas=hallazgo.pct_filas,
        monto_involucrado=hallazgo.monto_involucrado,
        muestra=list(hallazgo.muestra),
        detalle=detalle,
    )


def enriquecer_hallazgos(
    hallazgos: list[Hallazgo],
    *,
    fecha_corte: int = 202609,
) -> list[Hallazgo]:
    return [enriquecer_hallazgo(h, fecha_corte=fecha_corte) for h in hallazgos]


def resumen_enriquecido(hallazgos: list[Hallazgo]) -> list[dict[str, Any]]:
    out = []
    for h in hallazgos:
        out.append(
            {
                "hallazgo_id": h.detalle.get("hallazgo_id"),
                "regla": h.regla_id,
                "prioridad": (h.detalle.get("prioridad") or {}).get("prioridad"),
                "confianza": (h.detalle.get("confianza") or {}).get("confianza"),
                "acciones": (h.detalle.get("politica") or {}).get("acciones"),
                "categoria_causa": (h.detalle.get("diagnostico") or {}).get("categoria_causa"),
                "incidentes": len(
                    (h.detalle.get("contexto_precargado") or {}).get("incidentes_similares") or []
                ),
            }
        )
    return out
