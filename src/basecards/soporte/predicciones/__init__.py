"""Carga de predicciones_cohorte (mock | parquet | postgres)."""

from basecards.soporte.predicciones.esquema import COLUMNAS_REQUERIDAS, validar_esquema_predicciones
from basecards.soporte.predicciones.loader import cargar_predicciones, ruta_mock, ruta_parquet
from basecards.soporte.predicciones.real import (
    leer_predicciones_parquet,
    leer_predicciones_postgres,
)

__all__ = [
    "COLUMNAS_REQUERIDAS",
    "cargar_predicciones",
    "leer_predicciones_parquet",
    "leer_predicciones_postgres",
    "ruta_mock",
    "ruta_parquet",
    "validar_esquema_predicciones",
]
