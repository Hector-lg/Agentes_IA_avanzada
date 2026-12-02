"""Datos del Agente de Soporte para el portal (hallazgos K-01 y bandeja local).

La página `dashboard/paginas/tickets.py` (E4) solo acomoda; aquí se leen predicciones,
corren K-01/enriquecer y se sincronizan tickets. Misma separación página/lógica que
`basecards.portal.presentaciones` para E6.
"""

from __future__ import annotations

import os
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd

from basecards.ingesta.corte import NOMBRE_MANIFIESTO, ruta_corte
from basecards.soporte.consolidar import consolidar_hallazgos
from basecards.soporte.enriquecer import enriquecer_hallazgos
from basecards.soporte.hallazgos import Hallazgo
from basecards.soporte.pipeline_e3 import comparar_curva_esperada
from basecards.soporte.tickets import DEFAULT_DB, BandejaTickets, Ticket, aplicar_acciones_politica

SEVERIDADES = ["critica", "alta", "media", "baja", "info"]
NOMBRE_SEVERIDAD = {"critica": "crítica"}


def ruta_bandeja() -> Path:
    """SQLite de la bandeja; override con `BANDEJA_TICKETS` (tests / demo)."""
    override = os.environ.get("BANDEJA_TICKETS", "").strip()
    return Path(override) if override else DEFAULT_DB


def dir_predicciones_corte(
    corte: int, dir_predicciones: str | Path | None = None
) -> Path:
    """Misma convención que E2 / portal: `DIR_PREDICCIONES/{corte}/`."""
    base = Path(dir_predicciones or os.environ.get("DIR_PREDICCIONES") or "data/predicciones")
    return base / str(int(corte))


def por_severidad(severidades: list[str]) -> str:
    cuenta = Counter(severidades)
    orden = SEVERIDADES + sorted(set(cuenta) - set(SEVERIDADES))
    partes = [f"{cuenta[s]} {NOMBRE_SEVERIDAD.get(s, s)}" for s in orden if cuenta[s]]
    return " · ".join(partes) or "ninguno"


def cortes_disponibles(dir_cortes: str | Path | None = None) -> list[int]:
    """Cortes con manifiesto de ingesta (más reciente primero)."""
    base = ruta_corte(0, dir_cortes or os.environ.get("DIR_CORTES") or None).parent
    if not base.is_dir():
        return []
    cortes = [
        int(d.name)
        for d in base.iterdir()
        if d.name.isdigit() and (d / NOMBRE_MANIFIESTO).exists()
    ]
    return sorted(cortes, reverse=True)


def predicciones_corte(
    corte: int, *, dir_predicciones: str | Path | None = None
) -> pd.DataFrame:
    """Parquet publicado por E2; FileNotFoundError si falta."""
    ruta = dir_predicciones_corte(corte, dir_predicciones) / "predicciones.parquet"
    if not ruta.exists():
        raise FileNotFoundError(
            f"No hay predicciones en {ruta}. Corre "
            f"`python -m basecards.modelo.puntuar --corte {corte}` o publica el artefacto E2."
        )
    return pd.read_parquet(ruta)


def hallazgos_k01_detalle(
    corte: int, *, dir_predicciones: str | Path | None = None
) -> list[Hallazgo]:
    """K-01 consolidados (un hallazgo por cohorte fuera de intervalo)."""
    pred = predicciones_corte(corte, dir_predicciones=dir_predicciones)
    crudos = comparar_curva_esperada(predicciones=pred, corte=corte)
    return consolidar_hallazgos(crudos, corte=corte)


def filas_hallazgos(hallazgos: list[Hallazgo]) -> pd.DataFrame:
    """Tabla compacta para el portal."""
    filas: list[dict[str, Any]] = []
    for h in hallazgos:
        det = h.detalle or {}
        cohorte = det.get("cohorte") or {}
        filas.append(
            {
                "hallazgo_id": det.get("hallazgo_id") or h.regla_id,
                "regla": h.regla_id,
                "severidad": h.severidad,
                "descripcion": h.descripcion,
                "filas": h.filas_afectadas,
                "monto_ncl": h.monto_involucrado,
                "vintage": cohorte.get("VINTAGE"),
                "strategy": cohorte.get("STRATEGY"),
                "mob": det.get("MOB"),
                "indicador": det.get("indicador"),
            }
        )
    return pd.DataFrame(filas)


def bandeja(*, memoria: bool = False) -> BandejaTickets:
    if memoria:
        return BandejaTickets(memoria=True)
    return BandejaTickets(ruta=ruta_bandeja())


def sincronizar_tickets(
    corte: int,
    *,
    dir_predicciones: str | Path | None = None,
    bandeja_obj: BandejaTickets | None = None,
) -> dict[str, Any]:
    """Enriquece hallazgos K-01 (RA-13) y crea tickets faltantes según la política."""
    hallazgos = hallazgos_k01_detalle(corte, dir_predicciones=dir_predicciones)
    enriquecidos = enriquecer_hallazgos(hallazgos, fecha_corte=corte)
    caja = bandeja_obj or bandeja()
    existentes = {t.hallazgo_id for t in caja.listar(corte=corte)}
    creados: list[str] = []
    omitidos = 0
    for h in enriquecidos:
        hid = str((h.detalle or {}).get("hallazgo_id") or "")
        if hid and hid in existentes:
            omitidos += 1
            continue
        res = aplicar_acciones_politica(caja, h, corte=corte)
        if res.get("ticket_id"):
            creados.append(str(res["ticket_id"]))
            if hid:
                existentes.add(hid)
    dictamen = caja.obtener_dictamen(corte)
    return {
        "hallazgos": len(enriquecidos),
        "tickets_creados": creados,
        "tickets_omitidos": omitidos,
        "tickets_totales": len(caja.listar(corte=corte)),
        "dictamen": dictamen.to_dict() if dictamen else None,
    }


def filas_tickets(tickets: list[Ticket]) -> pd.DataFrame:
    filas = [
        {
            "ticket_id": t.ticket_id,
            "prioridad": t.prioridad,
            "estado": t.estado,
            "regla": t.regla_id,
            "titulo": t.titulo,
            "confianza": round(t.confianza, 3),
            "causa": t.causa_probable or "",
            "solucion": t.solucion_sugerida or "",
            "feedback": t.feedback or "",
            "hallazgo_id": t.hallazgo_id,
        }
        for t in tickets
    ]
    return pd.DataFrame(filas)
