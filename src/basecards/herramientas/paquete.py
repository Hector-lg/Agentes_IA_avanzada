"""``paquete_validar``: compara el paquete de datos contra el ``schema.json`` de la skill.

Detecta lo que la skill todavía no conoce (RB-07): columnas que no declara y valores que no
están en sus catálogos. Todo se consulta con DuckDB sobre la fuente (``DESCRIBE`` y
``SELECT DISTINCT``); no se carga el cubo en memoria ni se calcula nada en Python (RB-03).

Si hay novedades, el grafo de presentaciones se desvía a ``proponer_skill``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb

from basecards.herramientas.metricas import MetricaError, _abrir_fuente, _ruta_datos

#: Más valores que estos en una columna de texto nueva ya no es un catálogo.
MAX_VALORES_CATALOGO = 50
_TIPOS_ENTEROS = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "UBIGINT")


class PaqueteError(Exception):
    def __init__(self, codigo: str, mensaje: str) -> None:
        super().__init__(f"{codigo}: {mensaje}")
        self.codigo = codigo
        self.mensaje = mensaje


@dataclass
class ResultadoPaquete:
    """Lo que el paquete trae y la skill no declara."""

    skill: str
    columnas_nuevas: dict[str, dict[str, Any]] = field(default_factory=dict)
    categorias_nuevas: dict[str, list[str]] = field(default_factory=dict)
    columnas_faltantes: list[str] = field(default_factory=list)

    @property
    def hay_novedades(self) -> bool:
        return bool(self.columnas_nuevas or self.categorias_nuevas)

    def a_dict(self) -> dict[str, Any]:
        return {
            "skill": self.skill,
            "columnas_nuevas": self.columnas_nuevas,
            "categorias_nuevas": self.categorias_nuevas,
            "columnas_faltantes": self.columnas_faltantes,
            "hay_novedades": self.hay_novedades,
        }


def _tipo_skill(tipo_duckdb: str) -> str:
    tipo = tipo_duckdb.upper()
    if tipo.startswith(_TIPOS_ENTEROS):
        return "entero"
    if tipo.startswith(("DOUBLE", "FLOAT", "REAL", "DECIMAL")):
        return "real"
    return "texto"  # texto, fechas y el resto se proponen como dimensión de catálogo


def _distintos(
    conexion: duckdb.DuckDBPyConnection,
    fuente: str,
    params: list[object],
    columna: str,
    limite: int,
) -> list[str]:
    consulta = (
        f'SELECT DISTINCT CAST("{columna}" AS VARCHAR) AS v FROM {fuente} '
        f'WHERE "{columna}" IS NOT NULL ORDER BY v LIMIT {int(limite)}'
    )
    return [str(fila[0]) for fila in conexion.execute(consulta, params).fetchall()]


def paquete_validar(
    skill_ruta: Path | str,
    *,
    datos: Path | str | None = None,
    tabla: str | None = None,
) -> ResultadoPaquete:
    """Columnas y categorías del paquete que no están en ``schema.json``.

    Una columna nueva de texto con pocos valores se propone como catálogo (dimensión); una
    numérica, como métrica. Los valores nuevos de un catálogo existente se listan por columna.
    """
    ruta = Path(skill_ruta).expanduser().resolve()
    try:
        esquema = json.loads((ruta / "schema.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PaqueteError("E-PAQ-001", f"no se pudo leer schema.json: {exc}") from exc
    declaradas: dict[str, Any] = esquema.get("columnas") or {}
    catalogos: dict[str, list[Any]] = esquema.get("catalogos") or {}

    try:
        fuente_ruta = _ruta_datos(datos)
        conexion, fuente, params = _abrir_fuente(fuente_ruta, tabla)
    except MetricaError as exc:
        raise PaqueteError("E-PAQ-002", exc.mensaje) from exc

    resultado = ResultadoPaquete(skill=ruta.name)
    try:
        descritas = conexion.execute(f"DESCRIBE SELECT * FROM {fuente}", params).fetchall()
        tipos = {str(fila[0]): str(fila[1]) for fila in descritas}
        for columna, tipo_duckdb in tipos.items():
            if columna in declaradas:
                continue
            tipo = _tipo_skill(tipo_duckdb)
            propuesta: dict[str, Any] = {"tipo": tipo, "rol": "metrica"}
            if tipo == "texto":
                valores = _distintos(conexion, fuente, params, columna, MAX_VALORES_CATALOGO + 1)
                if len(valores) <= MAX_VALORES_CATALOGO:
                    propuesta = {
                        "tipo": "catalogo",
                        "rol": "dimension",
                        "catalogo": columna.lower(),
                        "valores": valores,
                    }
                else:
                    # Demasiados valores para un catálogo cerrado: dimensión sin lista.
                    propuesta = {"tipo": "catalogo", "rol": "dimension"}
            resultado.columnas_nuevas[columna] = propuesta

        for columna, definicion in declaradas.items():
            if columna not in tipos:
                resultado.columnas_faltantes.append(columna)
                continue
            nombre = definicion.get("catalogo") if isinstance(definicion, dict) else None
            if not nombre or nombre not in catalogos:
                continue
            conocidos = {str(v) for v in catalogos[nombre]}
            observados = _distintos(conexion, fuente, params, columna, 10_000)
            nuevos = [v for v in observados if v not in conocidos]
            if nuevos:
                resultado.categorias_nuevas[columna] = nuevos
    except duckdb.Error as exc:
        raise PaqueteError("E-PAQ-003", f"DuckDB no pudo leer el paquete: {exc}") from exc
    finally:
        conexion.close()
    return resultado


__all__ = ["MAX_VALORES_CATALOGO", "PaqueteError", "ResultadoPaquete", "paquete_validar"]
