"""Prioridad de hallazgos — fase 1 por reglas (Manual §5.6, RA-07)."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

from basecards.soporte.config import cargar_politica
from basecards.soporte.hallazgos import SEVERIDAD_ORDEN, Hallazgo, es_critico


@dataclass
class ResultadoPrioridad:
    puntaje: float
    prioridad: str  # baja | media | alta | critica
    factores: dict[str, float]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _meses_antiguedad(vintage: int | None, fecha_corte: int) -> float:
    if vintage is None:
        return 0.0
    try:
        vy, vm = divmod(int(vintage), 100)
        cy, cm = divmod(int(fecha_corte), 100)
        return max(0.0, (cy - vy) * 12 + (cm - vm))
    except (TypeError, ValueError):
        return 0.0


def _vintage_de_hallazgo(h: Hallazgo) -> int | None:
    cohorte = h.detalle.get("cohorte") or {}
    if "VINTAGE" in cohorte:
        return int(cohorte["VINTAGE"])
    for fila in h.muestra:
        if "VINTAGE" in fila and fila["VINTAGE"] is not None:
            return int(fila["VINTAGE"])
    return None


def calcular_prioridad(
    hallazgo: Hallazgo,
    *,
    fecha_corte: int = 202609,
    politica: dict[str, Any] | None = None,
) -> ResultadoPrioridad:
    """puntaje = severidad × (1 + log10(1+filas)) × factor_monto × factor_antigüedad."""
    cfg = politica or cargar_politica()
    pesos = cfg.get("peso_severidad", {})
    sev = hallazgo.severidad.lower()
    severidad_regla = float(pesos.get(sev, SEVERIDAD_ORDEN.get(sev, 1)))

    filas = max(0, int(hallazgo.filas_afectadas))
    factor_filas = 1.0 + math.log10(1.0 + filas)

    monto_ref = float(cfg.get("monto_ref", 10_000.0))
    monto = max(0.0, float(hallazgo.monto_involucrado))
    factor_monto = 1.0 + math.log10(1.0 + monto / max(monto_ref, 1.0))

    ant = cfg.get("antiguedad", {})
    meses_ref = float(ant.get("meses_ref", 12.0))
    incremento_max = float(ant.get("incremento_max", 0.5))
    meses = _meses_antiguedad(_vintage_de_hallazgo(hallazgo), fecha_corte)
    factor_antiguedad = 1.0 + incremento_max * min(1.0, meses / max(meses_ref, 1.0))

    puntaje = severidad_regla * factor_filas * factor_monto * factor_antiguedad

    cortes = cfg.get("cortes_prioridad", {})
    baja_max = float(cortes.get("baja", 2.0))
    media_max = float(cortes.get("media", 4.0))
    alta_max = float(cortes.get("alta", 7.0))

    if es_critico(hallazgo.severidad) or puntaje >= alta_max:
        prioridad = "critica"
    elif puntaje >= media_max:
        prioridad = "alta"
    elif puntaje >= baja_max:
        prioridad = "media"
    else:
        prioridad = "baja"

    return ResultadoPrioridad(
        puntaje=round(puntaje, 4),
        prioridad=prioridad,
        factores={
            "severidad_regla": severidad_regla,
            "factor_filas": round(factor_filas, 4),
            "factor_monto": round(factor_monto, 4),
            "factor_antiguedad": round(factor_antiguedad, 4),
        },
    )
