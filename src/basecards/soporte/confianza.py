"""Confianza del diagnóstico y bandera de revisión humana (Manual §5.6, RA-07)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from basecards.soporte.config import cargar_politica
from basecards.soporte.hallazgos import Hallazgo


@dataclass
class ResultadoConfianza:
    confianza: float
    evidencia_cuantitativa: float
    similitud_max_incidente: float
    consistencia: float
    requiere_revision_humana: bool
    motivos_revision: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evidencia_cuantitativa(hallazgo: Hallazgo) -> float:
    """1.0 en reglas deterministas; K-01 = min(1, desviacion/2.5)."""
    if hallazgo.regla_id == "K-01":
        desv = abs(float(hallazgo.detalle.get("desviacion", 0.0) or 0.0))
        return min(1.0, desv / 2.5)
    return 1.0


def calcular_confianza(
    hallazgo: Hallazgo,
    *,
    similitud_max_incidente: float = 0.0,
    consistencia: float = 1.0,
    llm_pide_revision: bool = False,
    pasos_agotados: bool = False,
    esquema_invalido: bool = False,
    evidencia_invalida: bool = False,
    politica: dict[str, Any] | None = None,
) -> ResultadoConfianza:
    """confianza = 0.4·evidencia + 0.3·similitud + 0.3·consistencia."""
    cfg = politica or cargar_politica()
    umbral = float(cfg.get("confianza_min", 0.6))

    ev = evidencia_cuantitativa(hallazgo)
    sim = max(0.0, min(1.0, float(similitud_max_incidente)))
    cons = max(0.0, min(1.0, float(consistencia)))
    confianza = round(0.4 * ev + 0.3 * sim + 0.3 * cons, 4)

    motivos: list[str] = []
    if llm_pide_revision:
        motivos.append("llm_pide_revision")
    if confianza < umbral:
        motivos.append("confianza_bajo_umbral")
    if pasos_agotados:
        motivos.append("pasos_agotados")
    if esquema_invalido:
        motivos.append("esquema_invalido")
    if evidencia_invalida:
        motivos.append("evidencia_invalida")

    return ResultadoConfianza(
        confianza=confianza,
        evidencia_cuantitativa=round(ev, 4),
        similitud_max_incidente=round(sim, 4),
        consistencia=round(cons, 4),
        requiere_revision_humana=bool(motivos),
        motivos_revision=motivos,
    )
