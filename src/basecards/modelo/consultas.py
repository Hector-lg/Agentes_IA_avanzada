"""Consultas de los tableros del MPDC: agregaciones DuckDB sobre las salidas de E2 (issue #11).

Leen en solo lectura las salidas del scoring (`data/predicciones/{corte}/`), el Parquet del corte
(`data/cortes/{corte}/base_cards.parquet`) y el bundle del modelo que puntuó. Todas las cifras de
los tableros salen de aquí; las páginas de `dashboard/paginas/` solo filtran y dibujan.

Agregado de un grupo de cohortes (por ejemplo, estrategia × cosecha en un MOB):
- observado: razón de sumas, Σ numerador / Σ denominador del corte;
- q05, q50 y q95: promedio de las bandas de las cohortes ponderado por esa misma exposición. La q50
  es la tasa esperada del grupo; la banda es una aproximación conservadora, porque la del grupo
  sería más angosta (los errores de las cohortes se compensan en parte).

Variables: FECHA_CORTE, DIR_PREDICCIONES, DIR_CORTES y MPDC_DIR_MODELOS, como la API.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from basecards.ingesta.corte import NOMBRE_PARQUET, ruta_corte
from basecards.modelo.bundle import ruta_version
from basecards.modelo.config import LLAVE_COHORTE, LLAVE_FILA, cargar_config
from basecards.modelo.features import familia_y_orden
from basecards.modelo.puntuar import NOMBRE_EVENTO, dir_predicciones
from basecards.soporte.config import cargar_predicciones_cfg

CORTE_DEFAULT = 202609
COLUMNAS_FUERA = [
    *LLAVE_FILA,
    "PERF_MONTH",
    "indicador",
    "observado",
    "q05",
    "q50",
    "q95",
    "desviacion",
    "enraccts",
    "nclamts",
    "driver_1",
    "driver_2",
    "driver_3",
]


class DatosNoDisponibles(FileNotFoundError):
    """Faltan las salidas del scoring o tienen un formato anterior al contrato E2 → E3."""


@dataclass(frozen=True)
class Fuentes:
    """Rutas de un corte puntuado. `creado` cambia con cada scoring (sirve de llave de caché)."""

    corte: int
    dir_predicciones: Path
    corte_parquet: Path
    bundle: Path
    version_modelo: int
    creado: str

    @property
    def predicciones(self) -> Path:
        return self.dir_predicciones / "predicciones.parquet"

    @property
    def horizonte(self) -> Path:
        return self.dir_predicciones / "cohortes_horizonte.parquet"

    @property
    def ranking(self) -> Path:
        return self.dir_predicciones / "ranking_estrategias.parquet"


def fuentes(
    corte: int | None = None,
    *,
    dir_predicciones: str | Path | None = None,
    dir_cortes: str | Path | None = None,
    dir_modelos: str | Path | None = None,
) -> Fuentes:
    """Rutas del corte; el bundle es el que puntuó (`version_modelo` del evento)."""
    corte = int(corte or os.environ.get("FECHA_CORTE") or CORTE_DEFAULT)
    salida = dir_predicciones_corte(corte, dir_predicciones)
    comando = f"python -m basecards.modelo.puntuar --corte {corte}"
    if not (salida / NOMBRE_EVENTO).exists():
        raise DatosNoDisponibles(f"No hay salidas del scoring en {salida}. Corre: {comando}")
    evento = json.loads((salida / NOMBRE_EVENTO).read_text(encoding="utf-8"))
    version = int(evento["version_modelo"])
    f = Fuentes(
        corte=corte,
        dir_predicciones=salida,
        corte_parquet=ruta_corte(corte, dir_cortes or os.environ.get("DIR_CORTES") or None)
        / NOMBRE_PARQUET,
        bundle=ruta_version(version, dir_modelos or os.environ.get("MPDC_DIR_MODELOS") or None),
        version_modelo=version,
        creado=str(evento.get("creado", "")),
    )
    rutas = [f.predicciones, f.horizonte, f.ranking, f.corte_parquet, f.bundle / "bundle.json"]
    faltan = [str(p) for p in rutas if not p.exists()]
    if faltan:
        raise DatosNoDisponibles(f"Faltan {', '.join(faltan)}. Corre: {comando}")
    return f


def dir_predicciones_corte(corte: int, dir_base: str | Path | None = None) -> Path:
    return dir_predicciones(corte, dir_base or os.environ.get("DIR_PREDICCIONES") or None)


def _literal(ruta: Path) -> str:
    return ruta.resolve().as_posix().replace("'", "''")


@contextmanager
def conexion(f: Fuentes) -> Iterator[duckdb.DuckDBPyConnection]:
    """DuckDB en memoria con vistas `predicciones`, `horizonte` y `corte` y la tabla `familias`."""
    con = duckdb.connect()
    try:
        vistas = {
            "predicciones": f.predicciones,
            "horizonte": f.horizonte,
            "corte": f.corte_parquet,
        }
        for vista, ruta in vistas.items():
            con.execute(f"CREATE VIEW {vista} AS SELECT * FROM read_parquet('{_literal(ruta)}')")
        con.execute("CREATE TABLE familias (STRATEGY VARCHAR, FAMILIA VARCHAR)")
        con.executemany("INSERT INTO familias VALUES (?, ?)", sorted(familia_y_orden()[0].items()))
        columnas = {c[0] for c in con.execute("DESCRIBE predicciones").fetchall()}
        if "indicador" not in columnas:
            raise DatosNoDisponibles(
                f"{f.predicciones} tiene el formato anterior al contrato E2 → E3. "
                f"Corre: python -m basecards.modelo.puntuar --corte {f.corte}"
            )
        yield con
    finally:
        con.close()


def indicadores() -> list[str]:
    """Indicadores de `predicciones.parquet`: los del contrato (`config/predicciones.yaml`)."""
    return list(cargar_predicciones_cfg().get("indicadores") or [])


def enraccts_min() -> int:
    return int(cargar_predicciones_cfg().get("enraccts_min", 200))


def _objetivo(indicador: str) -> dict[str, str]:
    objetivos = cargar_config()["modelo"]["objetivos"]
    if indicador not in objetivos or indicador not in indicadores():
        raise ValueError(f"Indicador desconocido: {indicador!r} (hay {indicadores()})")
    return objetivos[indicador]


def _en(columna: str, valores: Sequence[Any] | None, params: list[Any]) -> str:
    """Filtro `columna IN valores` como parámetro de DuckDB; vacío si no hay valores."""
    if not valores:
        return ""
    params.append(list(valores))
    return f" AND list_contains(?, {columna})"


# --------------------------------------------------------------------------------------------
# Curvas de vintage y cohortes fuera de intervalo
# --------------------------------------------------------------------------------------------
def opciones(f: Fuentes) -> dict[str, Any]:
    """Valores para los filtros: cosechas y segmentos de cada estrategia del corte."""
    sql = """
        SELECT STRATEGY, list(DISTINCT VINTAGE ORDER BY VINTAGE),
               list(DISTINCT STRATEGY_SEGMENT ORDER BY STRATEGY_SEGMENT)
        FROM predicciones GROUP BY STRATEGY ORDER BY STRATEGY
    """
    with conexion(f) as con:
        filas = con.execute(sql).fetchall()
    return {
        "indicadores": indicadores(),
        "cosechas": {e: [int(v) for v in vs] for e, vs, _ in filas},
        "segmentos": {e: list(ss) for e, _, ss in filas},
    }


def resumen_corte(f: Fuentes) -> pd.DataFrame:
    """Por indicador: filas del mes del corte, % fuera de la banda (arriba y abajo) y candidatas
    a K-01 (fuera de intervalo con ENRACCTS ≥ `enraccts_min`), en el corte y en todos los MOB."""
    sql = """
        SELECT indicador,
               count(*) FILTER (WHERE fuera_de_tiempo) AS filas_corte,
               100 * avg(fuera_de_intervalo::INT) FILTER (WHERE fuera_de_tiempo) AS pct_fuera,
               100 * avg((observado > q95)::INT) FILTER (WHERE fuera_de_tiempo) AS pct_arriba,
               100 * avg((observado < q05)::INT) FILTER (WHERE fuera_de_tiempo) AS pct_abajo,
               count(*) FILTER (WHERE fuera_de_tiempo AND fuera_de_intervalo AND enraccts >= $m)
                   AS candidatas_k01_corte,
               count(*) FILTER (WHERE fuera_de_intervalo AND enraccts >= $m) AS candidatas_k01
        FROM predicciones
        WHERE observado IS NOT NULL
        GROUP BY indicador
        ORDER BY indicador
    """
    with conexion(f) as con:
        return con.execute(sql, {"m": enraccts_min()}).df()


def curvas_vintage(
    f: Fuentes,
    indicador: str,
    *,
    estrategias: Sequence[str] | None = None,
    cosechas: Sequence[int] | None = None,
    segmentos: Sequence[str] | None = None,
) -> pd.DataFrame:
    """Curva observada contra esperada por estrategia × cosecha × MOB.

    `observado` es Σ numerador / Σ denominador del corte y q05/q50/q95 se ponderan por ese
    denominador (ENRAMTS en NCL, ENRACCTS en Over30). Solo cuentan las cohortes con exposición.
    """
    obj = _objetivo(indicador)
    num, den = obj["numerador"], obj["denominador"]
    params: list[Any] = [indicador]
    filtros = (
        _en("p.STRATEGY", estrategias, params)
        + _en("p.VINTAGE", cosechas, params)
        + _en("p.STRATEGY_SEGMENT", segmentos, params)
    )
    bandas = ",\n".join(
        f"sum(p.{q} * c.{den}) / sum(c.{den}) AS {q}" for q in ("q05", "q50", "q95")
    )
    sql = f"""
        SELECT p.STRATEGY, p.VINTAGE, p.MOB,
               count(*) AS cohortes,
               sum(c.{den}) AS exposicion,
               sum(c.{num}) / sum(c.{den}) AS observado,
               {bandas}
        FROM predicciones p JOIN corte c USING ({", ".join(LLAVE_FILA)})
        WHERE p.indicador = ? AND c.{den} > 0{filtros}
        GROUP BY p.STRATEGY, p.VINTAGE, p.MOB
        ORDER BY p.STRATEGY, p.VINTAGE, p.MOB
    """
    with conexion(f) as con:
        return con.execute(sql, params).df()


def fuera_de_intervalo(
    f: Fuentes,
    *,
    indicador: str | None = None,
    solo_corte: bool = True,
    solo_k01: bool = False,
    limite: int = 500,
) -> pd.DataFrame:
    """Filas fuera de la banda 5–95, de mayor a menor desviación (insumo visual de K-01).

    `solo_corte`: solo las filas del mes del corte (PERF_MONTH = corte). `solo_k01`: solo las que
    K-01 revisa (ENRACCTS ≥ `enraccts_min`). `total` cuenta todas las filas del filtro.
    """
    params: list[Any] = []
    filtros = ""
    if indicador:
        _objetivo(indicador)
        filtros += " AND indicador = ?"
        params.append(indicador)
    if solo_corte:
        filtros += " AND fuera_de_tiempo"
    if solo_k01:
        filtros += " AND enraccts >= ?"
        params.append(enraccts_min())
    params.append(int(limite))
    sql = f"""
        SELECT {", ".join(COLUMNAS_FUERA)},
               CASE WHEN observado > q95 THEN 'arriba' ELSE 'abajo' END AS lado,
               enraccts >= {enraccts_min()} AS candidata_k01,
               count(*) OVER () AS total
        FROM predicciones
        WHERE fuera_de_intervalo{filtros}
        ORDER BY desviacion DESC, {", ".join(LLAVE_COHORTE)}, MOB, indicador
        LIMIT ?
    """
    with conexion(f) as con:
        return con.execute(sql, params).df()
