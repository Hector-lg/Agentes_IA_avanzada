"""Adapter de predicciones reales del MPDC (parquet | postgres) — issue #23."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from basecards.soporte.config import ROOT, cargar_predicciones_cfg
from basecards.soporte.predicciones.esquema import validar_esquema_predicciones


def ruta_parquet(corte: int | None = None, *, plantilla: str | None = None) -> Path:
    """Ruta contractual `data/predicciones/{corte}/predicciones.parquet`."""
    cfg = cargar_predicciones_cfg()
    corte_id = int(corte or cfg.get("corte_default", 202609))
    plantilla = plantilla or str(
        cfg.get("ruta_parquet", "data/predicciones/{corte}/predicciones.parquet")
    )
    return ROOT / plantilla.format(corte=corte_id)


def leer_predicciones_parquet(
    corte: int | None = None,
    *,
    ruta: str | Path | None = None,
    validar: bool = True,
) -> pd.DataFrame:
    """Lee el Parquet de scoring E2; error explícito si falta o rompe el contrato."""
    path = Path(ruta) if ruta is not None else ruta_parquet(corte)
    if not path.exists():
        raise FileNotFoundError(
            f"No hay predicciones parquet en {path}. "
            "Genera el artefacto con `python -m basecards.modelo.puntuar --corte "
            f"{corte or cargar_predicciones_cfg().get('corte_default', 202609)}` "
            "o usa fuente='mock'."
        )
    df = pd.read_parquet(path)
    if validar:
        validar_esquema_predicciones(df)
    return df


def leer_predicciones_postgres(
    corte: int | None = None,
    *,
    dsn: str | None = None,
    validar: bool = True,
) -> pd.DataFrame:
    """Lee `predicciones_cohorte` en Postgres (APP_DB_URL / issue #12)."""
    from basecards.modelo.persistencia import leer_predicciones
    from basecards.plataforma.config import obtener_settings

    cfg = cargar_predicciones_cfg()
    corte_id = int(corte or cfg.get("corte_default", 202609))
    url = dsn if dsn is not None else obtener_settings().app_db_url
    if not url:
        raise FileNotFoundError(
            "APP_DB_URL no configurada; no se pueden leer predicciones desde Postgres. "
            "Usa fuente='parquet' o fuente='mock'."
        )
    df = leer_predicciones(url, corte_id)
    if validar:
        validar_esquema_predicciones(df)
    return df
