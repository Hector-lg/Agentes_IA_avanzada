"""Herramientas del cubo para el Copiloto (#43, Manual §4.2.2 y §4.2.3).

`BackendCubo` es la interfaz que usan las herramientas. `CuboDuckDB` la implementa sobre el
Parquet de la ingesta (E1) o sobre un DataFrame (el cubo sintético de Soporte en las pruebas).
El cubo se copia una vez a un archivo DuckDB que se abre en solo lectura y sin acceso a archivos
externos (`read_only`, `enable_external_access=false` y la configuración bloqueada): aunque un
SQL pasara la política, no podría escribir ni leer otra cosa.

Las cifras salen de aquí ya calculadas, como razón de sumas (§2.6.4). Los denominadores vienen
de `config/modelo.yaml` y `config/indicadores.yaml`, y `MARGEN` es el mismo margen acumulado del
MPDC. `mob_max` y `cosecha_madura` también los calcula el código, no el LLM.
"""

from __future__ import annotations

import csv
import json
import os
import re
import tempfile
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import duckdb
import pandas as pd
from langchain_core.runnables.config import ensure_config
from langchain_core.tools import BaseTool

from basecards.copiloto.herramientas.comun import cifra, con_llamada_id
from basecards.ingesta.corte import (
    NOMBRE_HALLAZGOS,
    leer_corte,
    leer_manifiesto,
    meses_entre,
    ruta_corte,
    sumar_meses,
)
from basecards.modelo.config import LLAVE_COHORTE, ROOT, cargar_config, cargar_indicadores
from basecards.modelo.indicadores import calcular_margen
from basecards.plataforma.contexto import contexto_desde_config
from basecards.plataforma.herramientas import MAX_SALIDA_HERRAMIENTA, herramienta_segura

LIMITE_LLM = 50  # filas que ve el modelo
LIMITE_TOTAL = 1_000  # filas que quedan en el workspace
TIMEOUT_S = 20.0
MAX_MOBS = 24  # tramo máximo de cubo_metricas_cohorte
# Numeradores de §2.6.4 que no son objetivo del MPDC; sus denominadores están en indicadores.yaml
NUMERADORES = {
    "tasa_over30_saldo": "OVER30AMTS",
    "tasa_gcl": "GCLAMTS",
    "tasa_recuperacion": "RECOVERYAMTS",
    "utilizacion": "ENRAMTS",
    "activacion": "ENRACCTS",
}


class ErrorCubo(ValueError):
    """Argumento o consulta inválida. El texto dice qué estaba mal y de dónde salen los válidos."""


@dataclass(frozen=True)
class Consulta:
    columnas: list[str]
    filas: list[tuple]  # a lo más LIMITE_TOTAL
    filas_totales: int


class BackendCubo(Protocol):
    corte: int

    def describir(self, corte_id: int) -> dict[str, Any]: ...

    def consultar(self, sql: str, *, timeout_s: float = TIMEOUT_S) -> Consulta: ...

    def metricas_cohorte(self, llave: dict, mob_desde: int, mob_hasta: int) -> dict[str, Any]: ...

    def curva_vintage(self, llave: dict, indicador: str) -> dict[str, Any]: ...


def definiciones() -> dict[str, tuple[str, str]]:
    """Indicador → (numerador, denominador), razón de sumas (§2.6.4)."""
    defs = {
        k: (m["numerador"], m["denominador"])
        for k, m in cargar_config()["modelo"]["objetivos"].items()
    }
    denominadores = cargar_indicadores().get("denominadores") or {}
    for nombre, num in NUMERADORES.items():
        defs[nombre] = (num, denominadores.get(nombre, "ENRAMTS"))  # GCL sobre saldo (S-03)
    return defs


def mob_madurez() -> int:
    """MOB a partir del cual una cosecha cuenta como madura: el horizonte del MPDC (12)."""
    return int(cargar_config()["modelo"]["horizonte_ranking_mob"])


def _materializar(df: pd.DataFrame, ruta: Path) -> None:
    """Escribe el cubo (con MARGEN) a un archivo DuckDB, de forma atómica."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(f".{uuid.uuid4().hex}.tmp")
    with duckdb.connect(str(tmp)) as con:
        con.register("origen", df.assign(MARGEN=calcular_margen(df)))
        con.execute("CREATE TABLE cubo AS SELECT * FROM origen")
    os.replace(tmp, ruta)


class CuboDuckDB:
    """El corte en un archivo DuckDB de solo lectura, con la tabla `cubo`."""

    def __init__(
        self,
        ruta: Path,
        corte: int,
        *,
        manifiesto: dict | None = None,
        dictamen_e1: str | None = None,
    ) -> None:
        self.ruta, self.corte = Path(ruta), int(corte)
        self.manifiesto, self.dictamen_e1 = manifiesto or {}, dictamen_e1
        self._con = duckdb.connect(
            str(self.ruta),
            read_only=True,
            config={"enable_external_access": False, "lock_configuration": True},
        )

    @classmethod
    def desde_corte(
        cls,
        corte: int,
        *,
        dir_cortes: str | Path | None = None,
        dir_cache: str | Path | None = None,
    ) -> CuboDuckDB:
        """Usa el Parquet de la ingesta; la copia en DuckDB se reutiliza mientras no cambie."""
        dir_cortes = dir_cortes or os.environ.get("DIR_CORTES") or None
        manifiesto = leer_manifiesto(corte, dir_cortes=dir_cortes)
        sha = str((manifiesto.get("parquet") or {}).get("sha256", "sin-hash"))[:16]
        ruta = _dir_cache(dir_cache) / f"cubo_{int(corte)}_{sha}.duckdb"
        if not ruta.exists():
            _materializar(leer_corte(corte, dir_cortes=dir_cortes), ruta)
        hallazgos = ruta_corte(corte, dir_cortes) / NOMBRE_HALLAZGOS
        dictamen = (
            json.loads(hallazgos.read_text("utf-8")).get("dictamen") if hallazgos.exists() else None
        )
        return cls(ruta, corte, manifiesto=manifiesto, dictamen_e1=dictamen)

    @classmethod
    def desde_dataframe(
        cls, df: pd.DataFrame, corte: int, *, dir_cache: str | Path | None = None
    ) -> CuboDuckDB:
        """Cubo en memoria (por ejemplo, `soporte.sintetico.generar_cubo_sintetico`)."""
        ruta = _dir_cache(dir_cache) / f"cubo_{int(corte)}_{uuid.uuid4().hex[:12]}.duckdb"
        _materializar(df, ruta)
        return cls(ruta, corte)

    def cerrar(self) -> None:
        self._con.close()

    # --- consultas ---------------------------------------------------------------------------
    def _sql(
        self,
        sql: str,
        params: list | None = None,
        *,
        timeout_s: float = TIMEOUT_S,
        limite: int | None = None,
    ) -> tuple[list[str], list[tuple]]:
        cur = self._con.cursor()
        reloj = threading.Timer(timeout_s, cur.interrupt)
        reloj.start()
        try:
            cur.execute(sql, params or [])
            columnas = [d[0] for d in cur.description or []]
            filas = cur.fetchall() if limite is None else cur.fetchmany(limite)
            return columnas, filas
        except duckdb.InterruptException:
            raise ErrorCubo(
                f"La consulta pasó de {timeout_s:g} s y se canceló. "
                "Filtra por cosecha o estrategia, o agrega con GROUP BY."
            ) from None
        except duckdb.Error as e:
            raise ErrorCubo(
                f"DuckDB rechazó la consulta: {e}. La tabla se llama cubo; "
                "sus columnas salen de cubo_describir_corte."
            ) from None
        finally:
            reloj.cancel()
            cur.close()

    def consultar(self, sql: str, *, timeout_s: float = TIMEOUT_S) -> Consulta:
        """SELECT libre. Trae hasta LIMITE_TOTAL filas y cuenta las demás si hay más."""
        sql = sql.strip().rstrip(";")
        columnas, filas = self._sql(sql, timeout_s=timeout_s, limite=LIMITE_TOTAL + 1)
        total = len(filas)
        if total > LIMITE_TOTAL:
            filas = filas[:LIMITE_TOTAL]
            total = self._sql(f"SELECT count(*) FROM ({sql})", timeout_s=timeout_s)[1][0][0]
        return Consulta(columnas, [tuple(cifra(v) for v in f) for f in filas], int(total))

    def describir(self, corte_id: int) -> dict[str, Any]:
        self._mismo_corte(corte_id)
        _, [(filas, cohortes, n, primera, ultima, mob, estrategias)] = self._sql(
            f"SELECT count(*), count(DISTINCT ({', '.join(LLAVE_COHORTE)})), "
            "count(DISTINCT VINTAGE), min(VINTAGE), max(VINTAGE), max(MOB), "
            "count(DISTINCT STRATEGY) FROM cubo"
        )
        columnas = self._sql("SELECT * FROM cubo LIMIT 0")[0]
        parquet = self.manifiesto.get("parquet") or {}
        return {
            "corte": self.corte,
            "filas": filas,
            "cohortes": cohortes,
            "cosechas": {"n": n, "primera": primera, "ultima": ultima},
            "mob_max": mob,
            "estrategias": estrategias,
            "columnas": columnas,
            "archivo": {"nombre": parquet.get("ruta"), "sha256": parquet.get("sha256")},
            "dictamen_e1": self.dictamen_e1,
        }

    def metricas_cohorte(self, llave: dict, mob_desde: int, mob_hasta: int) -> dict[str, Any]:
        """Indicadores de §2.6.4 por MOB del grupo de cohortes, más su madurez."""
        if not 0 <= mob_desde <= mob_hasta or mob_hasta - mob_desde + 1 > MAX_MOBS:
            raise ErrorCubo(
                f"El tramo de MOB tiene que cumplir 0 ≤ mob_desde ≤ mob_hasta y abarcar a lo más "
                f"{MAX_MOBS} MOB; llegó {mob_desde}–{mob_hasta}."
            )
        donde, params = self._filtro(llave)
        defs = definiciones()
        columnas = sorted({c for par in defs.values() for c in par})
        sumas = ", ".join(f"sum({c})" for c in columnas)
        _, filas = self._sql(
            f"SELECT MOB, count(*), {sumas} FROM cubo WHERE {donde} AND MOB BETWEEN ? AND ? "
            "GROUP BY MOB ORDER BY MOB",
            [*params, mob_desde, mob_hasta],
        )
        nombres = list(defs)
        tabla = []
        for mob, n, *valores in filas:
            s = dict(zip(columnas, valores, strict=True))
            tabla.append([mob, n, s["ACCOUNTS"], *(_razon(s, *defs[k]) for k in nombres)])
        return {
            "llave": llave,
            **self._madurez(donde, params),
            "columnas": ["MOB", "cohortes", "cuentas", *nombres],
            "por_mob": tabla,
        }

    def curva_vintage(self, llave: dict, indicador: str) -> dict[str, Any]:
        """Serie por MOB de un indicador (razón de sumas), con `cosecha_madura` y `mob_max`."""
        defs = definiciones()
        if indicador not in defs:
            raise ErrorCubo(f"Indicador '{indicador}' no existe. Usa uno de: {', '.join(defs)}.")
        num, den = defs[indicador]
        donde, params = self._filtro(llave)
        _, filas = self._sql(
            f"SELECT MOB, sum({num}), sum({den}), count(*) FROM cubo WHERE {donde} "
            "GROUP BY MOB ORDER BY MOB",
            params,
        )
        serie = [[m, _razon({"n": a, "d": b}, "n", "d"), c] for m, a, b, c in filas]
        return {
            "llave": llave,
            "indicador": indicador,
            **self._madurez(donde, params),
            "columnas": ["MOB", indicador, "cohortes"],
            "serie": serie,
        }

    # --- apoyo -------------------------------------------------------------------------------
    def _mismo_corte(self, corte_id: int) -> None:
        if int(corte_id) != self.corte:
            raise ErrorCubo(f"El Copiloto tiene cargado el corte {self.corte}, no {corte_id}.")

    def _filtro(self, llave: dict) -> tuple[str, list]:
        """WHERE de la llave, validada contra las dimensiones y los catálogos del corte."""
        if not isinstance(llave, dict):
            raise ErrorCubo("La llave es un objeto {dimensión: valor}.")
        sobrantes = [k for k in llave if k not in LLAVE_COHORTE]
        if sobrantes:
            raise ErrorCubo(
                f"Dimensiones desconocidas: {', '.join(sobrantes)}. "
                f"La llave acepta {', '.join(LLAVE_COHORTE)} (todas opcionales)."
            )
        condiciones, params = ["TRUE"], []
        for dim, valor in llave.items():
            valor = int(valor) if dim == "VINTAGE" else str(valor).strip()
            if not self._sql(f"SELECT 1 FROM cubo WHERE {dim} = ? LIMIT 1", [valor])[1]:
                raise ErrorCubo(
                    f"{dim}={valor!r} no existe en el corte {self.corte}. Los valores válidos "
                    f"salen de cubo_consultar: SELECT DISTINCT {dim} FROM cubo."
                )
            condiciones.append(f"{dim} = ?")
            params.append(valor)
        return " AND ".join(condiciones), params

    def _madurez(self, donde: str, params: list) -> dict[str, Any]:
        """Cosechas del grupo y madurez, calculadas con el corte y no por el modelo.

        `mob_max` es el de la cosecha más joven (todas tienen al menos esos MOB); `maduras`
        cuenta las que ya llegaron al MOB de madurez.
        """
        madurez = mob_madurez()
        _, [(cohortes, n, primera, ultima, maduras)] = self._sql(
            f"SELECT count(DISTINCT ({', '.join(LLAVE_COHORTE)})), count(DISTINCT VINTAGE), "
            "min(VINTAGE), max(VINTAGE), count(DISTINCT VINTAGE) FILTER (WHERE VINTAGE <= ?) "
            f"FROM cubo WHERE {donde}",
            [sumar_meses(self.corte, -madurez), *params],
        )
        if ultima is None:
            raise ErrorCubo(
                "Ninguna cohorte cumple todas las dimensiones de la llave a la vez. Revisa las "
                "combinaciones con cubo_consultar (SELECT DISTINCT ... FROM cubo WHERE ...)."
            )
        mob_max = meses_entre(int(ultima), self.corte)
        return {
            "cohortes": cohortes,
            "cosechas": {"n": n, "primera": primera, "ultima": ultima, "maduras": maduras},
            "mob_max": mob_max,
            "cosecha_madura": mob_max >= madurez,
            "mob_madurez": madurez,
        }


def para_el_modelo(consulta: Consulta, archivo: str | None) -> dict[str, Any]:
    """Hasta 50 filas, y menos si no caben en el tope de salida de `herramienta_segura`.

    Así el JSON llega completo: el envoltorio corta el texto que pasa de su tope.
    """
    salida = {
        "columnas": consulta.columnas,
        "filas": [],
        "filas_totales": consulta.filas_totales,
        "truncado": False,
        "archivo_workspace": archivo,
    }
    disponible = MAX_SALIDA_HERRAMIENTA - len(json.dumps(salida, ensure_ascii=False)) - 40
    for fila in consulta.filas[:LIMITE_LLM]:
        disponible -= len(json.dumps(list(fila), ensure_ascii=False, default=str)) + 2
        if disponible < 0:
            break
        salida["filas"].append(list(fila))
    salida["truncado"] = len(salida["filas"]) < consulta.filas_totales
    return salida


def _razon(sumas: dict, num: str, den: str) -> float | None:
    d = sumas.get(den) or 0
    return cifra(float(sumas[num]) / float(d)) if d > 0 and sumas.get(num) is not None else None


def _dir_cache(dir_cache: str | Path | None) -> Path:
    return Path(
        dir_cache
        or os.environ.get("DIR_CACHE_CUBO")
        or Path(tempfile.gettempdir()) / "basecards-cubo"
    )


def _seguro(texto: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", texto) or "_"


def guardar_en_workspace(
    consulta: Consulta, *, dir_workspaces: str | Path | None = None
) -> str | None:
    """CSV completo (≤ 1,000 filas) en `workspaces/{user_id}/{session_id}/consultas/`.

    Devuelve la ruta relativa al workspace, o None si no hay contexto o no se pudo escribir.
    """
    contexto = contexto_desde_config(ensure_config())
    if contexto is None:
        return None
    base = Path(dir_workspaces or os.environ.get("DIR_WORKSPACES") or ROOT / "data" / "workspaces")
    relativa = Path("consultas") / f"{uuid.uuid4().hex[:12]}.csv"
    ruta = base / _seguro(contexto.user_id) / _seguro(str(contexto.session_id)) / relativa
    try:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        with ruta.open("w", newline="", encoding="utf-8") as f:
            escritor = csv.writer(f)
            escritor.writerow(consulta.columnas)
            escritor.writerows(consulta.filas)
    except OSError:
        return None
    return relativa.as_posix()


def herramientas_cubo(
    cubo: BackendCubo, *, dir_workspaces: str | Path | None = None
) -> list[BaseTool]:
    """Las 4 herramientas de lectura del cubo, envueltas por `herramienta_segura`."""

    @herramienta_segura
    @con_llamada_id
    def cubo_describir_corte(corte_id: int) -> dict:
        """Describe el corte cargado: filas, cohortes, cosechas, MOB máximo, columnas de la tabla
        cubo, hash del archivo y dictamen de la validación E1. Llámala primero: de aquí salen las
        columnas que acepta cubo_consultar."""
        return cubo.describir(corte_id)

    @herramienta_segura
    @con_llamada_id
    def cubo_consultar(sql: str) -> dict:
        """Ejecuta un solo SELECT de lectura sobre la tabla cubo (máximo 20 s). Devuelve hasta 50
        filas (menos si son muy anchas), filas_totales y truncado; el resultado completo (hasta
        1,000 filas) queda en el workspace del usuario. Las columnas salen de
        cubo_describir_corte. Pide solo las columnas que necesitas y agrega con GROUP BY: las
        tasas se calculan como razón de sumas, nunca como promedio de tasas."""
        r = cubo.consultar(sql)
        return para_el_modelo(r, guardar_en_workspace(r, dir_workspaces=dir_workspaces))

    @herramienta_segura
    @con_llamada_id
    def cubo_metricas_cohorte(llave: dict[str, Any], mob_desde: int, mob_hasta: int) -> dict:
        """Indicadores por MOB (tasas NCL, GCL y Over30, utilización, activación, recuperación y
        margen por cuenta, como razón de sumas) del grupo de cohortes de la llave, más mob_max y
        cosecha_madura. La llave filtra por cualquiera de las 7 dimensiones de cohorte; sus
        valores salen de cubo_consultar con SELECT DISTINCT. Tramo de a lo más 24 MOB."""
        return cubo.metricas_cohorte(llave, mob_desde, mob_hasta)

    @herramienta_segura
    @con_llamada_id
    def cubo_curva_vintage(llave: dict[str, Any], indicador: str) -> dict:
        """Curva observada de un indicador por MOB para el grupo de cohortes de la llave, con
        mob_max y cosecha_madura: una cosecha joven todavía no muestra sus pérdidas. Los
        indicadores válidos son las columnas de cubo_metricas_cohorte."""
        return cubo.curva_vintage(llave, indicador)

    return [cubo_describir_corte, cubo_consultar, cubo_metricas_cohorte, cubo_curva_vintage]
