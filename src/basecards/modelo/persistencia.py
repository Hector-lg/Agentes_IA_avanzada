"""Transporte de las salidas de E2 a la plataforma (issue #12): PostgreSQL y Redis.

El contrato ya lo cubren los Parquet y `evento_predicciones_listas.json`; esto solo cambia el
transporte, para que E3, el Copiloto y los tableros no dependan de archivos compartidos.

- PostgreSQL (`APP_DB_URL`, rol bc_app): tablas `predicciones_cohorte` y `cohortes_horizonte` con
  la columna `corte`, y la vista `ranking_estrategias` (estrategia × segmento por margen esperado,
  ponderado por cuentas originadas, igual que `ranking_estrategias.parquet`). Reescribir un corte
  borra sus filas y las copia en una sola transacción. Las columnas conservan los nombres del
  contrato, así que en SQL van entre comillas ("VINTAGE", "MOB"…).
- Redis (`REDIS_URL`): el evento `predicciones_listas(corte_id, version_modelo)` en el stream
  `basecards:eventos`, para que E3 arranque solo (`leer_eventos`).

`puntuar` usa `persistir` y `publicar`, que no hacen nada si esas variables no están en el
entorno. Si fallan, el scoring sigue: los Parquet y el JSON ya quedaron escritos.
"""

from __future__ import annotations

import io
import json
import logging
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pandas as pd
import psycopg
import redis

log = logging.getLogger("basecards.modelo.persistencia")

TABLAS = {
    "predicciones_cohorte": "predicciones.parquet",
    "cohortes_horizonte": "cohortes_horizonte.parquet",
}
VISTA_RANKING = "ranking_estrategias"
STREAM = "basecards:eventos"
LARGO_STREAM = 1000  # eventos que conserva el stream (aproximado)
LOTE = 200_000
ESPERA_CONEXION_S = 10


def _libpq(dsn: str) -> str:
    # Import diferido: basecards.plataforma.memoria trae LangGraph, que el scoring no necesita
    from basecards.plataforma.memoria import url_libpq

    return url_libpq(dsn)


def _q(nombre: str) -> str:
    """Identificador SQL entre comillas (conserva mayúsculas)."""
    return '"' + nombre.replace('"', '""') + '"'


def _tipo_sql(serie: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(serie):
        return "BOOLEAN"
    if pd.api.types.is_integer_dtype(serie):
        return "BIGINT"
    if pd.api.types.is_float_dtype(serie):
        return "DOUBLE PRECISION"
    return "TEXT"


def ddl_tabla(tabla: str, df: pd.DataFrame) -> str:
    columnas = ", ".join(f"{_q(c)} {_tipo_sql(df[c])}" for c in df.columns)
    return f"CREATE TABLE IF NOT EXISTS {_q(tabla)} (corte INTEGER NOT NULL, {columnas})"


def sql_vista_ranking(columnas: Sequence[str]) -> str:
    """Vista `ranking_estrategias` sobre `cohortes_horizonte`: la agregación de
    `puntuar.ranking_estrategias`, por corte."""
    w = _q("ACCOUNTS_0")
    valores = [c for c in columnas if c.endswith(("_q05", "_q50", "_q95", "_observado"))]
    promedios = ",\n".join(
        f"sum({_q(c)} * {w}) FILTER (WHERE {_q(c)} IS NOT NULL)"
        f" / sum({w}) FILTER (WHERE {_q(c)} IS NOT NULL) AS {_q(c)}"
        for c in valores
    )
    return f"""
        CREATE OR REPLACE VIEW {_q(VISTA_RANKING)} AS
        SELECT row_number() OVER (
                   PARTITION BY corte ORDER BY {_q("margen_por_cuenta_q50")} DESC
               ) AS ranking, t.*
        FROM (
            SELECT corte, "STRATEGY", "STRATEGY_SEGMENT", min("FAMILIA") AS "FAMILIA",
                   count(*) AS cohortes,
                   count("margen_por_cuenta_observado") AS cohortes_con_observado,
                   sum({w})::BIGINT AS cuentas,
                   {promedios}
            FROM {_q("cohortes_horizonte")}
            GROUP BY corte, "STRATEGY", "STRATEGY_SEGMENT"
        ) t
    """


def _copiar(con: psycopg.Connection, tabla: str, df: pd.DataFrame, corte: int) -> None:
    """COPY en CSV por lotes: los NaN quedan como NULL."""
    columnas = ", ".join(["corte", *map(_q, df.columns)])
    with con.cursor().copy(f"COPY {_q(tabla)} ({columnas}) FROM STDIN (FORMAT csv)") as copia:
        for i in range(0, len(df), LOTE):
            lote = df.iloc[i : i + LOTE].copy()
            lote.insert(0, "__corte", corte)
            copia.write(lote.to_csv(index=False, header=False))


def escribir_postgres(dsn: str, salida: Path, corte: int) -> dict[str, int]:
    """Copia los Parquet del corte a sus tablas y recrea la vista, en una transacción."""
    filas = {}
    with psycopg.connect(_libpq(dsn), connect_timeout=ESPERA_CONEXION_S) as con, con.transaction():
        for tabla, archivo in TABLAS.items():
            df = pd.read_parquet(Path(salida) / archivo)
            con.execute(ddl_tabla(tabla, df))
            con.execute(f"CREATE INDEX IF NOT EXISTS {_q(tabla + '_corte')} ON {_q(tabla)} (corte)")
            con.execute(f"DELETE FROM {_q(tabla)} WHERE corte = %s", (int(corte),))
            _copiar(con, tabla, df, int(corte))
            filas[tabla] = len(df)
            if tabla == "cohortes_horizonte":
                con.execute(sql_vista_ranking(df.columns))
    return filas


def leer_predicciones(dsn: str, corte: int) -> pd.DataFrame:
    """`predicciones_cohorte` de un corte, con las columnas y tipos del contrato."""
    consulta = (
        f"COPY (SELECT * FROM {_q('predicciones_cohorte')} WHERE corte = {int(corte)}) "
        "TO STDOUT (FORMAT csv, HEADER)"
    )
    with (
        psycopg.connect(_libpq(dsn), connect_timeout=ESPERA_CONEXION_S) as con,
        con.cursor().copy(consulta) as copia,
    ):
        datos = b"".join(bytes(b) for b in copia)
    df = pd.read_csv(io.BytesIO(datos), true_values=["t"], false_values=["f"])
    if df.empty:
        raise FileNotFoundError(
            f"No hay predicciones del corte {corte} en Postgres. Corre "
            f"python -m basecards.modelo.puntuar --corte {corte} con APP_DB_URL configurada."
        )
    return df.drop(columns="corte")


def publicar_evento(url: str, evento: Mapping[str, Any], *, cliente: Any = None) -> str:
    """XADD del evento al stream; devuelve el id del mensaje."""
    r = cliente if cliente is not None else redis.Redis.from_url(url, decode_responses=True)
    campos = {
        "evento": str(evento["evento"]),
        "corte_id": str(evento["corte_id"]),
        "version_modelo": str(evento["version_modelo"]),
        "datos": json.dumps(evento, ensure_ascii=False, default=str),
    }
    try:
        return str(r.xadd(STREAM, campos, maxlen=LARGO_STREAM, approximate=True))
    finally:
        if cliente is None:
            r.close()


def leer_eventos(
    url: str,
    *,
    desde: str = "0-0",
    evento: str = "predicciones_listas",
    bloquear_ms: int | None = None,
    cliente: Any = None,
) -> list[dict[str, Any]]:
    """Eventos del stream posteriores a `desde` (para E3). Cada uno trae su `id` de Redis."""
    r = cliente if cliente is not None else redis.Redis.from_url(url, decode_responses=True)
    try:
        respuesta = r.xread({STREAM: desde}, block=bloquear_ms) or []
    finally:
        if cliente is None:
            r.close()
    return [
        {"id": id_, **json.loads(campos["datos"])}
        for _, mensajes in respuesta
        for id_, campos in mensajes
        if campos.get("evento") == evento
    ]


def _fallo(destino: str, ex: Exception) -> dict[str, Any]:
    # El detalle va al log; el resultado no lleva el texto de la excepción (puede traer el host)
    log.warning("No se pudo escribir en %s: %s: %s", destino, type(ex).__name__, ex)
    return {"ok": False, "error": type(ex).__name__}


def persistir(salida: Path, corte: int, entorno: Mapping[str, str] | None = None) -> dict | None:
    """Postgres si `APP_DB_URL` está en el entorno; si no, None."""
    dsn = (os.environ if entorno is None else entorno).get("APP_DB_URL")
    if not dsn:
        return None
    try:
        return {"ok": True, "filas": escribir_postgres(dsn, salida, corte)}
    except Exception as ex:  # noqa: BLE001 - los Parquet ya cubren el contrato
        return _fallo("Postgres", ex)


def publicar(
    evento: Mapping[str, Any], entorno: Mapping[str, str] | None = None, *, cliente: Any = None
) -> dict | None:
    """Redis si `REDIS_URL` está en el entorno; si no, None."""
    url = (os.environ if entorno is None else entorno).get("REDIS_URL")
    if not url:
        return None
    try:
        return {"ok": True, "id": publicar_evento(url, evento, cliente=cliente), "stream": STREAM}
    except Exception as ex:  # noqa: BLE001 - el JSON del evento ya cubre el contrato
        return _fallo("Redis", ex)
