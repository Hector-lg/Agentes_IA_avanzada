"""Traducción del DSL cerrado de ``metrics.yaml`` a SQL de DuckDB.

Ninguna fórmula se ejecuta en Python: se tokeniza, se analiza con una gramática
recursiva y se emite SQL. Solo se admiten columnas del ``schema.json`` de la
skill, ``sum``, ``count``, números, paréntesis y los operadores ``+ - * /``.
"""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import yaml
from pydantic import ValidationError

from basecards.herramientas.skills import Agregado, Metrica, MetricasDoc

FUNCIONES_DSL = frozenset({"sum", "count"})
FORMATOS_VALOR = frozenset({"pct1", "pct2", "mxn", "mxn_millones", "int"})

RAIZ_REPO = Path(__file__).resolve().parents[3]

_COHORTE_RE = re.compile(r"^(?:\d{6}|todas)$")
_IDENTIFICADOR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SUFIJOS_TABLA = frozenset({".parquet", ".csv"})
_SUFIJOS_DUCKDB = frozenset({".duckdb", ".db"})

_TOKEN_RE = re.compile(
    r"(?P<espacio>\s+)"
    r"|(?P<numero>\d+(?:\.\d+)?)"
    r"|(?P<identificador>[A-Za-z_][A-Za-z0-9_]*)"
    r"|(?P<operador>[-+*/(),])"
)


class MetricaError(Exception):
    """Error del DSL de métricas con un código estable."""

    def __init__(self, codigo: str, mensaje: str, ruta: str = "") -> None:
        super().__init__(f"{codigo}: {mensaje}")
        self.codigo = codigo
        self.mensaje = mensaje
        self.ruta = ruta


@dataclass(frozen=True)
class _Token:
    tipo: str
    valor: str


@dataclass(frozen=True)
class _Numero:
    valor: float


@dataclass(frozen=True)
class _Columna:
    nombre: str
    agregacion: str


@dataclass(frozen=True)
class _Binaria:
    operador: str
    izquierda: _Nodo
    derecha: _Nodo


@dataclass(frozen=True)
class _Negativo:
    operando: _Nodo


_Nodo = _Numero | _Columna | _Binaria | _Negativo


def _tokenizar(expresion: str) -> list[_Token]:
    tokens: list[_Token] = []
    posicion = 0
    while posicion < len(expresion):
        coincidencia = _TOKEN_RE.match(expresion, posicion)
        if coincidencia is None:
            raise MetricaError(
                "E-MET-010",
                f"carácter no permitido {expresion[posicion]!r} en la posición {posicion}",
                "metrics.yaml",
            )
        posicion = coincidencia.end()
        if coincidencia.lastgroup == "espacio":
            continue
        tokens.append(_Token(coincidencia.lastgroup or "", coincidencia.group()))
    if not tokens:
        raise MetricaError("E-MET-011", "la expresión está vacía", "metrics.yaml")
    return tokens


class _Parser:
    def __init__(self, tokens: list[_Token], columnas: set[str], ruta: str) -> None:
        self._tokens = tokens
        self._columnas = columnas
        self._ruta = ruta
        self._posicion = 0

    def analizar(self) -> _Nodo:
        nodo = self._expresion()
        if self._posicion != len(self._tokens):
            token = self._tokens[self._posicion]
            raise MetricaError(
                "E-MET-011",
                f"token inesperado {token.valor!r}",
                self._ruta,
            )
        return nodo

    def _mirar(self) -> _Token | None:
        if self._posicion < len(self._tokens):
            return self._tokens[self._posicion]
        return None

    def _es_operador(self, valor: str) -> bool:
        token = self._mirar()
        return token is not None and token.tipo == "operador" and token.valor == valor

    def _consumir(self) -> _Token:
        token = self._mirar()
        if token is None:
            raise MetricaError(
                "E-MET-011",
                "se esperaba un token y la expresión terminó",
                self._ruta,
            )
        self._posicion += 1
        return token

    def _esperar(self, valor: str) -> _Token:
        token = self._mirar()
        if token is None or token.valor != valor:
            encontrado = "fin de la expresión" if token is None else repr(token.valor)
            raise MetricaError(
                "E-MET-011",
                f"se esperaba {valor!r} y se encontró {encontrado}",
                self._ruta,
            )
        self._posicion += 1
        return token

    def _expresion(self) -> _Nodo:
        nodo = self._termino()
        while self._es_operador("+") or self._es_operador("-"):
            operador = self._consumir().valor
            nodo = _Binaria(operador, nodo, self._termino())
        return nodo

    def _termino(self) -> _Nodo:
        nodo = self._factor()
        while self._es_operador("*") or self._es_operador("/"):
            operador = self._consumir().valor
            nodo = _Binaria(operador, nodo, self._factor())
        return nodo

    def _factor(self) -> _Nodo:
        token = self._mirar()
        if token is None:
            raise MetricaError(
                "E-MET-011",
                "se esperaba un número, una función o un paréntesis",
                self._ruta,
            )
        if token.tipo == "numero":
            self._posicion += 1
            return _Numero(float(token.valor))
        if token.tipo == "operador" and token.valor in {"+", "-"}:
            self._posicion += 1
            operando = self._factor()
            return operando if token.valor == "+" else _Negativo(operando)
        if token.tipo == "operador" and token.valor == "(":
            self._posicion += 1
            nodo = self._expresion()
            self._esperar(")")
            return nodo
        if token.tipo == "identificador":
            return self._funcion()
        raise MetricaError(
            "E-MET-011",
            f"token inesperado {token.valor!r}",
            self._ruta,
        )

    def _funcion(self) -> _Nodo:
        nombre = self._consumir().valor
        if nombre not in FUNCIONES_DSL:
            raise MetricaError(
                "E-MET-013",
                f"función no permitida {nombre!r}; solo se admite sum y count",
                self._ruta,
            )
        self._esperar("(")
        columna = self._mirar()
        if columna is None or columna.tipo != "identificador":
            raise MetricaError(
                "E-MET-011",
                f"{nombre} requiere un nombre de columna",
                self._ruta,
            )
        self._posicion += 1
        self._esperar(")")
        if columna.valor not in self._columnas:
            raise MetricaError(
                "E-MET-012",
                f"columna inexistente {columna.valor!r} en el schema de la skill",
                self._ruta,
            )
        return _Columna(columna.valor, nombre)


def _ventana_acumulada(agregado: str, particion: tuple[str, ...]) -> str:
    """Envuelve ``SUM(col)`` en una ventana acumulada por MOB."""
    over = ""
    if particion:
        columnas = ", ".join(f'"{columna}"' for columna in particion)
        over = f"PARTITION BY {columnas} "
    return (
        f"SUM({agregado}) OVER ({over}ORDER BY \"MOB\" "
        "ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)"
    )


def _sql(
    nodo: _Nodo,
    acumulados: frozenset[str] = frozenset(),
    particion: tuple[str, ...] = (),
) -> str:
    if isinstance(nodo, _Numero):
        return repr(nodo.valor)
    if isinstance(nodo, _Columna):
        agregado = f'{nodo.agregacion.upper()}("{nodo.nombre}")'
        if nodo.agregacion == "sum" and nodo.nombre in acumulados:
            return _ventana_acumulada(agregado, particion)
        return agregado
    if isinstance(nodo, _Negativo):
        return f"-({_sql(nodo.operando, acumulados, particion)})"
    izquierda = _sql(nodo.izquierda, acumulados, particion)
    derecha = _sql(nodo.derecha, acumulados, particion)
    if nodo.operador == "/":
        return f"({izquierda}) / NULLIF(({derecha}), 0)"
    return f"({izquierda}) {nodo.operador} ({derecha})"


def _agregado_sql(
    agregado: Agregado,
    columnas: set[str],
    *,
    acumulados: frozenset[str] = frozenset(),
    particion: tuple[str, ...] = (),
) -> str:
    columna = agregado.sum if agregado.sum is not None else agregado.count
    if columna is None or not _IDENTIFICADOR_RE.fullmatch(columna):
        raise MetricaError(
            "E-MET-012",
            f"columna inválida {columna!r} en metrics.yaml",
            "metrics.yaml",
        )
    if columna not in columnas:
        raise MetricaError(
            "E-MET-012",
            f"columna inexistente {columna!r} en el schema de la skill",
            "metrics.yaml",
        )
    funcion = "SUM" if agregado.sum is not None else "COUNT"
    base = f'{funcion}("{columna}")'
    if funcion == "SUM" and columna in acumulados:
        return _ventana_acumulada(base, particion)
    return base


def compilar_expresion(
    expresion: str,
    columnas: Iterable[str],
    *,
    acumulados: Iterable[str] = (),
    particion: Iterable[str] = (),
) -> str:
    """Convierte una expresión del DSL en SQL de DuckDB, sin ejecutarla."""
    permitidas = set(columnas)
    if not permitidas:
        raise MetricaError(
            "E-MET-002",
            "el schema de la skill no declara columnas",
            "schema.json",
        )
    nodo = _Parser(_tokenizar(expresion), permitidas, "metrics.yaml").analizar()
    return _sql(nodo, frozenset(acumulados), tuple(particion))


def compilar_metrica(
    metrica: Metrica,
    columnas: Iterable[str],
    *,
    acumulados: Iterable[str] = (),
    particion: Iterable[str] = (),
) -> str:
    """Compila una métrica completa: expresión o razón de sumas."""
    permitidas = set(columnas)
    acumuladas = frozenset(acumulados)
    partes = tuple(particion)
    if metrica.expresion is not None:
        return compilar_expresion(
            metrica.expresion,
            permitidas,
            acumulados=acumuladas,
            particion=partes,
        )
    if metrica.numerador is None or metrica.denominador is None:
        raise MetricaError(
            "E-MET-002",
            "la métrica no declara expresion ni numerador/denominador",
            "metrics.yaml",
        )
    numerador = _agregado_sql(
        metrica.numerador,
        permitidas,
        acumulados=acumuladas,
        particion=partes,
    )
    denominador = _agregado_sql(
        metrica.denominador,
        permitidas,
        acumulados=acumuladas,
        particion=partes,
    )
    return f"({numerador}) / NULLIF(({denominador}), 0)"


# ---------------------------------------------------------------------------
# Carga de la definición y de la fuente de datos
# ---------------------------------------------------------------------------


def _cargar_metricas(ruta: Path) -> MetricasDoc:
    archivo = ruta / "metrics.yaml"
    if not archivo.is_file():
        raise MetricaError("E-MET-001", f"falta {archivo}", "metrics.yaml")
    try:
        datos = yaml.safe_load(archivo.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise MetricaError(
            "E-MET-002", f"no se pudo leer metrics.yaml: {exc}", "metrics.yaml"
        ) from exc
    if not isinstance(datos, dict):
        raise MetricaError("E-MET-002", "metrics.yaml debe ser un mapa YAML", "metrics.yaml")
    try:
        return MetricasDoc.model_validate(datos)
    except ValidationError as exc:
        error = exc.errors()[0]
        ubicacion = ".".join(str(parte) for parte in error["loc"])
        raise MetricaError(
            "E-MET-002",
            f"metrics.yaml inválido en {ubicacion}: {error['msg']}",
            "metrics.yaml",
        ) from exc


def _cargar_columnas(ruta: Path) -> dict[str, Any]:
    archivo = ruta / "schema.json"
    if not archivo.is_file():
        raise MetricaError("E-MET-001", f"falta {archivo}", "schema.json")
    try:
        datos = json.loads(archivo.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MetricaError(
            "E-MET-002", f"no se pudo leer schema.json: {exc}", "schema.json"
        ) from exc
    columnas = datos.get("columnas") if isinstance(datos, dict) else None
    if not isinstance(columnas, dict) or not columnas:
        raise MetricaError("E-MET-002", "schema.json no declara columnas", "schema.json")
    return columnas


def _ruta_por_corte() -> Path:
    """Resuelve ``BASECARDS_CORTE`` dentro de ``data/cortes/{corte}/``."""
    corte = os.environ.get("BASECARDS_CORTE", "").strip()
    if not corte:
        return RAIZ_REPO / "data" / "base_cards.parquet"
    if not re.fullmatch(r"\d{6}", corte):
        raise MetricaError(
            "E-MET-020",
            f"BASECARDS_CORTE inválido {corte!r}; usa AAAAMM",
            "datos",
        )
    base = RAIZ_REPO / "data" / "cortes" / corte
    for nombre in ("base_cards.parquet", "base_cards.csv", "base_cards_sintetica.csv"):
        candidata = base / nombre
        if candidata.is_file():
            return candidata
    raise MetricaError(
        "E-MET-020",
        f"no se encontró el corte {corte!r} en {base}: "
        "se esperaba base_cards.parquet, base_cards.csv o base_cards_sintetica.csv",
        "datos",
    )


def _ruta_datos(datos: Path | str | None) -> Path:
    if datos is not None:
        ruta = Path(datos).expanduser()
    else:
        entorno = os.environ.get("BASECARDS_DATOS")
        ruta = Path(entorno).expanduser() if entorno else _ruta_por_corte()
    ruta = ruta.resolve()
    if not ruta.is_file():
        raise MetricaError("E-MET-020", f"no existe la fuente de datos {ruta}", "datos")
    if ruta.suffix.lower() not in _SUFIJOS_TABLA | _SUFIJOS_DUCKDB:
        raise MetricaError(
            "E-MET-020",
            f"extensión no soportada {ruta.suffix!r}; usa .parquet, .csv, .duckdb o .db",
            "datos",
        )
    return ruta


def _tabla_duckdb(conexion: duckdb.DuckDBPyConnection, tabla: str | None) -> str:
    if tabla is not None:
        if not _IDENTIFICADOR_RE.fullmatch(tabla):
            raise MetricaError("E-MET-020", f"nombre de tabla inválido {tabla!r}", "datos")
        return tabla
    filas = conexion.execute("SHOW TABLES").fetchall()
    if not filas:
        raise MetricaError("E-MET-020", "la base DuckDB no tiene tablas", "datos")
    if len(filas) > 1:
        raise MetricaError(
            "E-MET-020",
            "la base DuckDB tiene varias tablas; indica el parámetro tabla",
            "datos",
        )
    nombre = filas[0][0]
    if not isinstance(nombre, str) or not _IDENTIFICADOR_RE.fullmatch(nombre):
        raise MetricaError("E-MET-020", f"nombre de tabla inválido {nombre!r}", "datos")
    return nombre


def _abrir_fuente(
    ruta: Path, tabla: str | None
) -> tuple[duckdb.DuckDBPyConnection, str, list[object]]:
    sufijo = ruta.suffix.lower()
    if sufijo in _SUFIJOS_DUCKDB:
        try:
            conexion = duckdb.connect(str(ruta), read_only=True)
        except duckdb.Error as exc:
            raise MetricaError("E-MET-020", f"no se pudo abrir {ruta}: {exc}", "datos") from exc
        try:
            nombre = _tabla_duckdb(conexion, tabla)
        except MetricaError:
            conexion.close()
            raise
        return conexion, f'"{nombre}"', []
    conexion = duckdb.connect()
    fuente = "read_parquet(?)" if sufijo == ".parquet" else "read_csv_auto(?)"
    return conexion, fuente, [str(ruta)]


def _filtro_maduras(fuente: str, mob: int) -> str:
    """Limita la consulta a las cosechas que ya alcanzaron ``mob``.

    Sin esto, al acumular gastos sobre varias cosechas, las jóvenes aportarían
    gastos a MOB tempranos sin aportar el ingreso ni la pérdida del MOB reportado.
    """
    return f'"VINTAGE" IN (SELECT DISTINCT "VINTAGE" FROM {fuente} WHERE "MOB" = {mob})'


def _validar_rango(mob_min: int, mob_max: int) -> None:
    for valor in (mob_min, mob_max):
        if isinstance(valor, bool) or not isinstance(valor, int):
            raise MetricaError("E-MET-004", "mob_min y mob_max deben ser enteros", "parámetros")
    if mob_min < 0 or mob_max < mob_min:
        raise MetricaError(
            "E-MET-004",
            f"rango MOB inválido: mob_min={mob_min} y mob_max={mob_max}",
            "parámetros",
        )


def _convertir(valor: Any, formato: str) -> float | int:
    if valor is None:
        return 0 if formato == "int" else 0.0
    if formato == "int":
        return int(valor)
    return float(valor)


def _clave(metrica: str, cohorte: str, mob: int, formato: str) -> str:
    return "{{m." + metrica + "." + cohorte + f".MOB{mob}|" + formato + "}}"


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------


def metricas_calcular(
    skill_ruta: Path,
    cohorte: str,
    mob_min: int,
    mob_max: int,
    *,
    datos: Path | str | None = None,
    tabla: str | None = None,
) -> dict[str, float | int]:
    """Calcula las métricas de ``metrics.yaml`` por cohorte y MOB.

    Devuelve un diccionario con claves ``{{m.<metrica>.<cohorte>.<MOBn>|<formato>}}``
    y valores ya convertidos al tipo del formato. La fuente de datos se toma de
    ``datos``, de ``BASECARDS_DATOS``, del corte indicado en ``BASECARDS_CORTE``
    (``data/cortes/{corte}/base_cards.parquet``, ``.csv`` o
    ``base_cards_sintetica.csv``) o de ``data/base_cards.parquet``.

    Cada métrica se traduce a SQL de DuckDB y se agrega con razón de sumas:
    ``SUM(numerador) / NULLIF(SUM(denominador), 0)``. Las filas se filtran por
    ``VINTAGE`` (salvo ``cohorte="todas"``) y el filtro de exposición se evalúa
    sobre la exposición agregada de la cohorte × MOB. Las columnas declaradas en
    ``acumulados`` se suman con una ventana hasta el MOB reportado. Solo aparecen
    las claves de los MOB con datos que pasan el filtro de exposición.
    """
    ruta = Path(skill_ruta).expanduser().resolve()
    if not ruta.is_dir():
        raise MetricaError("E-MET-001", f"no existe la skill {ruta}", "skill")
    if not _COHORTE_RE.fullmatch(cohorte):
        raise MetricaError(
            "E-MET-003",
            f"cohorte inválida {cohorte!r}; usa AAAAMM o 'todas'",
            "parámetros",
        )
    _validar_rango(mob_min, mob_max)

    documento = _cargar_metricas(ruta)
    columnas = _cargar_columnas(ruta)
    nombres = set(columnas)
    if "MOB" not in nombres:
        raise MetricaError("E-MET-002", "schema.json no declara la columna MOB", "schema.json")
    if cohorte != "todas" and "VINTAGE" not in nombres:
        raise MetricaError("E-MET-002", "schema.json no declara la columna VINTAGE", "schema.json")
    tope = columnas["MOB"].get("max") if isinstance(columnas["MOB"], dict) else None
    if isinstance(tope, (int, float)) and not isinstance(tope, bool) and mob_max > int(tope):
        raise MetricaError(
            "E-MET-004",
            f"mob_max={mob_max} supera el máximo del schema ({int(tope)})",
            "parámetros",
        )

    acumulados = frozenset(documento.acumulados)
    seleccion: list[str] = []
    for nombre, metrica in documento.metricas.items():
        if metrica.formato not in FORMATOS_VALOR:
            raise MetricaError(
                "E-MET-014",
                f"formato desconocido {metrica.formato!r} en la métrica {nombre!r}",
                "metrics.yaml",
            )
        seleccion.append(
            f'{compilar_metrica(metrica, nombres, acumulados=acumulados)} AS "m{len(seleccion)}"'
        )
    columnas_metricas = [f'"m{indice}"' for indice in range(len(seleccion))]

    # La acumulación necesita ver todos los MOB desde 0 hasta mob_max; el rango
    # solicitado se aplica en la consulta exterior.
    filtros = [f'"MOB" <= {mob_max}']
    if cohorte != "todas":
        filtros.append(f'"VINTAGE" = {int(cohorte)}')

    exposicion = documento.filtro_exposicion
    filtro_exposicion: str | None = None
    if exposicion is not None:
        if not _IDENTIFICADOR_RE.fullmatch(exposicion.columna) or exposicion.columna not in nombres:
            raise MetricaError(
                "E-MET-012",
                f"columna de exposición inválida {exposicion.columna!r}",
                "metrics.yaml",
            )
        if not math.isfinite(exposicion.min):
            raise MetricaError(
                "E-MET-002", "el mínimo de exposición debe ser finito", "metrics.yaml"
            )
        # El umbral se evalúa sobre la exposición agregada de la cohorte × MOB,
        # no sobre cada fila: el cubo es granular y una cohorte puede tener
        # muchas filas pequeñas.
        seleccion.append(
            f'SUM(COALESCE("{exposicion.columna}", 0)) AS "_exposicion"'
        )
        filtro_exposicion = f'"_exposicion" >= {exposicion.min!r}'

    fuente_ruta = _ruta_datos(datos)
    conexion, fuente, parametros = _abrir_fuente(fuente_ruta, tabla)
    # Con varias cosechas y columnas acumuladas, cada MOB se calcula solo con las
    # cosechas que ya llegaron a él.
    por_madurez = cohorte == "todas" and bool(acumulados) and "VINTAGE" in nombres
    if por_madurez:
        rangos = [(mob, mob) for mob in range(mob_min, mob_max + 1)]
    else:
        rangos = [(mob_min, mob_max)]
    filas: list[tuple[Any, ...]] = []
    try:
        for desde, hasta in rangos:
            condiciones = list(filtros)
            valores = list(parametros)
            if por_madurez:
                condiciones.append(_filtro_maduras(fuente, hasta))
                valores += parametros
            sql = (
                f'WITH agregado AS (SELECT "MOB", {", ".join(seleccion)} FROM {fuente} '
                f'WHERE {" AND ".join(condiciones)} GROUP BY "MOB") '
                f'SELECT "MOB", {", ".join(columnas_metricas)} FROM agregado '
                f'WHERE "MOB" BETWEEN {desde} AND {hasta}'
            )
            if filtro_exposicion is not None:
                sql += f" AND {filtro_exposicion}"
            sql += ' ORDER BY "MOB"'
            filas += conexion.execute(sql, valores).fetchall()
    except duckdb.Error as exc:
        raise MetricaError(
            "E-MET-021", f"error al ejecutar la consulta: {exc}", "metrics.yaml"
        ) from exc
    finally:
        conexion.close()

    resultado: dict[str, float | int] = {}
    for fila in filas:
        mob = int(fila[0])
        for (nombre, metrica), valor in zip(documento.metricas.items(), fila[1:], strict=True):
            resultado[_clave(nombre, cohorte, mob, metrica.formato)] = _convertir(
                valor, metrica.formato
            )
    return resultado


def metricas_agrupar(
    skill_ruta: Path,
    cohorte: str,
    mob_min: int,
    mob_max: int,
    agrupacion: Sequence[str],
    *,
    datos: Path | str | None = None,
    tabla: str | None = None,
) -> list[dict[str, Any]]:
    """Calcula las métricas agrupadas por dimensiones del schema.

    Devuelve una fila por combinación de ``agrupacion`` con una clave por métrica
    (nombre de la métrica, sin marcador) y el valor ya convertido al formato. Si
    ``agrupacion`` incluye ``MOB`` se devuelven los MOB del rango; si no, se
    devuelve un corte transversal en ``mob_min``.

    La acumulación de columnas de ``acumulados`` se particiona por el resto de las
    dimensiones de la agrupación. El filtro de exposición se evalúa sobre el grupo
    reportado.
    """
    ruta = Path(skill_ruta).expanduser().resolve()
    if not ruta.is_dir():
        raise MetricaError("E-MET-001", f"no existe la skill {ruta}", "skill")
    if not _COHORTE_RE.fullmatch(cohorte):
        raise MetricaError(
            "E-MET-003",
            f"cohorte inválida {cohorte!r}; usa AAAAMM o 'todas'",
            "parámetros",
        )
    _validar_rango(mob_min, mob_max)

    dimensiones = tuple(dict.fromkeys(agrupacion))
    if not dimensiones:
        raise MetricaError("E-MET-005", "la agrupación no puede estar vacía", "parámetros")
    if len(dimensiones) != len(agrupacion):
        raise MetricaError("E-MET-005", "la agrupación tiene dimensiones duplicadas", "parámetros")

    documento = _cargar_metricas(ruta)
    columnas = _cargar_columnas(ruta)
    nombres = set(columnas)
    if "MOB" not in nombres:
        raise MetricaError("E-MET-002", "schema.json no declara la columna MOB", "schema.json")
    for dimension in dimensiones:
        if dimension not in columnas or columnas[dimension].get("rol") != "dimension":
            raise MetricaError(
                "E-MET-005",
                f"la agrupación '{dimension}' no es una dimensión del schema",
                "parámetros",
            )
    if cohorte != "todas" and "VINTAGE" not in nombres:
        raise MetricaError("E-MET-002", "schema.json no declara la columna VINTAGE", "schema.json")
    tope = columnas["MOB"].get("max") if isinstance(columnas["MOB"], dict) else None
    if isinstance(tope, (int, float)) and not isinstance(tope, bool) and mob_max > int(tope):
        raise MetricaError(
            "E-MET-004",
            f"mob_max={mob_max} supera el máximo del schema ({int(tope)})",
            "parámetros",
        )

    con_mob = "MOB" in dimensiones
    columnas_grupo = list(dimensiones)
    columnas_internas = list(dimensiones) if con_mob else [*dimensiones, "MOB"]
    particion = tuple(dimension for dimension in columnas_internas if dimension != "MOB")
    mob_tope = mob_max if con_mob else mob_min

    acumulados = frozenset(documento.acumulados)
    seleccion: list[str] = []
    for nombre, metrica in documento.metricas.items():
        if metrica.formato not in FORMATOS_VALOR:
            raise MetricaError(
                "E-MET-014",
                f"formato desconocido {metrica.formato!r} en la métrica {nombre!r}",
                "metrics.yaml",
            )
        seleccion.append(
            f"{compilar_metrica(metrica, nombres, acumulados=acumulados, particion=particion)}"
            f' AS "m{len(seleccion)}"'
        )
    columnas_metricas = [f'"m{indice}"' for indice in range(len(seleccion))]

    filtros = [f'"MOB" <= {mob_tope}']
    if cohorte != "todas":
        filtros.append(f'"VINTAGE" = {int(cohorte)}')

    exposicion = documento.filtro_exposicion
    filtro_exposicion: str | None = None
    if exposicion is not None:
        if not _IDENTIFICADOR_RE.fullmatch(exposicion.columna) or exposicion.columna not in nombres:
            raise MetricaError(
                "E-MET-012",
                f"columna de exposición inválida {exposicion.columna!r}",
                "metrics.yaml",
            )
        if not math.isfinite(exposicion.min):
            raise MetricaError(
                "E-MET-002", "el mínimo de exposición debe ser finito", "metrics.yaml"
            )
        seleccion.append(f'SUM(COALESCE("{exposicion.columna}", 0)) AS "_exposicion"')
        filtro_exposicion = f'"_exposicion" >= {exposicion.min!r}'

    fuente_ruta = _ruta_datos(datos)
    conexion, fuente, parametros = _abrir_fuente(fuente_ruta, tabla)
    grupo_interno = ", ".join(f'"{columna}"' for columna in columnas_internas)
    grupo_externo = ", ".join(f'"{columna}"' for columna in columnas_grupo)
    # El parámetro de la fuente aparece una vez más en la subconsulta de madurez.
    if (
        cohorte == "todas"
        and acumulados
        and not con_mob
        and "VINTAGE" not in dimensiones
        and "VINTAGE" in nombres
    ):
        filtros.append(_filtro_maduras(fuente, mob_tope))
        parametros = parametros * 2
    sql = (
        f'WITH agregado AS (SELECT {grupo_interno}, {", ".join(seleccion)} FROM {fuente} '
        f'WHERE {" AND ".join(filtros)} GROUP BY {grupo_interno}) '
        f'SELECT {grupo_externo}, {", ".join(columnas_metricas)} FROM agregado WHERE '
    )
    if con_mob:
        sql += f'"MOB" BETWEEN {mob_min} AND {mob_max}'
    else:
        sql += f'"MOB" = {mob_min}'
    if filtro_exposicion is not None:
        sql += f" AND {filtro_exposicion}"
    sql += f" ORDER BY {grupo_externo}"
    try:
        filas = conexion.execute(sql, parametros).fetchall()
    except duckdb.Error as exc:
        raise MetricaError(
            "E-MET-021", f"error al ejecutar la consulta: {exc}", "metrics.yaml"
        ) from exc
    finally:
        conexion.close()

    resultado: list[dict[str, Any]] = []
    for fila in filas:
        registro: dict[str, Any] = {}
        for dimension, valor in zip(columnas_grupo, fila[: len(columnas_grupo)], strict=True):
            registro[dimension] = valor
        for (nombre, metrica), valor in zip(
            documento.metricas.items(), fila[len(columnas_grupo) :], strict=True
        ):
            registro[nombre] = _convertir(valor, metrica.formato)
        resultado.append(registro)
    return resultado
