"""Loader intercambiable mock | parquet | postgres (tabla `predicciones_cohorte` de E2)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from basecards.soporte.config import ROOT, cargar_predicciones_cfg
from basecards.soporte.predicciones.esquema import validar_esquema_predicciones
from basecards.soporte.predicciones.mock import leer_predicciones_mock
from basecards.soporte.predicciones.real import (
    leer_predicciones_parquet,
    leer_predicciones_postgres,
    ruta_parquet,
)


def cargar_predicciones(
    corte: int | None = None,
    *,
    fuente: str | None = None,
    ruta: str | Path | None = None,
) -> pd.DataFrame:
    """Carga predicciones_cohorte según config o override explícito.

    Misma interfaz para mock / parquet / postgres. ``ruta`` solo aplica a parquet
    (tests con fixture o artefacto fuera de la ruta contractual).
    """
    cfg = cargar_predicciones_cfg()
    corte_id = int(corte or cfg.get("corte_default", 202609))
    origen = (fuente or cfg.get("fuente", "mock")).lower()

    if origen == "mock":
        df = leer_predicciones_mock(corte_id)
        validar_esquema_predicciones(df)
        return df
    if origen == "parquet":
        return leer_predicciones_parquet(corte_id, ruta=ruta, validar=True)
    if origen == "postgres":
        return leer_predicciones_postgres(corte_id, validar=True)

    raise ValueError(f"fuente de predicciones desconocida: {origen!r}")


def ruta_mock(corte: int | None = None) -> Path:
    cfg = cargar_predicciones_cfg()
    corte_id = int(corte or cfg.get("corte_default", 202609))
    return ROOT / str(cfg.get("ruta_mock", "data/predicciones/mock")) / f"{corte_id}.parquet"


__all__ = [
    "cargar_predicciones",
    "ruta_mock",
    "ruta_parquet",
]
