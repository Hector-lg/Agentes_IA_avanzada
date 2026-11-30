"""Generación de gráficas y tablas a partir de ``charts.yaml``.

La herramienta es determinista: los datos salen del DSL de métricas (DuckDB) o
del contrato de predicciones (``config/predicciones.yaml``). El LLM nunca calcula
ni inventa puntos de una serie.
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import duckdb
import yaml
from pydantic import ValidationError

from basecards.herramientas.metricas import MetricaError, metricas_agrupar
from basecards.herramientas.skills import Grafica, GraficasDoc, MetricasDoc

RAIZ_REPO = Path(__file__).resolve().parents[3]
_COHORTE_RE = re.compile(r"^\d{6}$")
_COLUMNA_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_FILTRO_RE = re.compile(
    r"^\s*(?P<columna>[A-Za-z_][A-Za-z0-9_]*)\s*"
    r"(?P<operador>=|!=|>=|<=|>|<)\s*"
    r"(?P<valor>true|false|-?\d+(?:\.\d+)?)\s*$",
    re.IGNORECASE,
)
_FORMATOS_TABLA = {
    "observado": "pct2",
    "q05": "pct2",
    "q50": "pct2",
    "q95": "pct2",
    "enraccts": "int",
    "nclamts": "mxn",
}
_COLUMNAS_DIMENSION = frozenset(
    {"VINTAGE", "STRATEGY", "STRATEGY_SEGMENT", "PRODUCT", "CHANNEL", "AGE_TAG", "SCORE_TAG", "MOB"}
)


class GraficaError(Exception):
    """Error de generación de gráficas con un código estable."""

    def __init__(self, codigo: str, mensaje: str, ruta: str = "") -> None:
        super().__init__(f"{codigo}: {mensaje}")
        self.codigo = codigo
        self.mensaje = mensaje
        self.ruta = ruta


# ---------------------------------------------------------------------------
# Carga de documentos
# ---------------------------------------------------------------------------


def _cargar_yaml(ruta: Path, modelo: type, codigo: str, archivo: str) -> Any:
    if not ruta.is_file():
        raise GraficaError(codigo, f"falta {ruta}", archivo)
    try:
        datos = yaml.safe_load(ruta.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise GraficaError(codigo, f"no se pudo leer {archivo}: {exc}", archivo) from exc
    if not isinstance(datos, dict):
        raise GraficaError(codigo, f"{archivo} debe ser un mapa YAML", archivo)
    try:
        return modelo.model_validate(datos)
    except ValidationError as exc:
        raise GraficaError(codigo, f"{archivo} inválido: {exc}", archivo) from exc


def _cargar_graficas(ruta: Path) -> GraficasDoc:
    return _cargar_yaml(ruta / "charts.yaml", GraficasDoc, "E-GRF-001", "charts.yaml")


def _cargar_metricas(ruta: Path) -> MetricasDoc:
    return _cargar_yaml(ruta / "metrics.yaml", MetricasDoc, "E-GRF-001", "metrics.yaml")


def _mob_max(ruta: Path) -> int:
    import json

    archivo = ruta / "schema.json"
    if not archivo.is_file():
        raise GraficaError("E-GRF-001", f"falta {archivo}", "schema.json")
    try:
        datos = json.loads(archivo.read_text(encoding="utf-8"))
        columnas = datos.get("columnas", {})
        tope = columnas["MOB"]["max"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise GraficaError("E-GRF-001", f"schema.json sin MOB.max: {exc}", "schema.json") from exc
    return int(tope)


# ---------------------------------------------------------------------------
# Predicciones
# ---------------------------------------------------------------------------


def _config_predicciones() -> dict[str, Any]:
    archivo = RAIZ_REPO / "config" / "predicciones.yaml"
    if not archivo.is_file():
        raise GraficaError("E-GRF-004", f"falta {archivo}", "predicciones")
    try:
        datos = yaml.safe_load(archivo.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise GraficaError(
            "E-GRF-004", f"no se pudo leer {archivo}: {exc}", "predicciones"
        ) from exc
    if not isinstance(datos, dict):
        raise GraficaError("E-GRF-004", "config/predicciones.yaml debe ser un mapa", "predicciones")
    return datos


def _ruta_predicciones() -> Path:
    """Resuelve el Parquet de predicciones del corte de datos."""
    entorno = os.environ.get("BASECARDS_PREDICCIONES")
    if entorno:
        ruta = Path(entorno).expanduser().resolve()
        if not ruta.is_file():
            raise GraficaError(
                "E-GRF-004", f"no existe BASECARDS_PREDICCIONES={ruta}", "predicciones"
            )
        return ruta

    config = _config_predicciones()
    corte = os.environ.get("BASECARDS_CORTE", "").strip() or str(config.get("corte_default", ""))
    if not _COHORTE_RE.fullmatch(corte):
        raise GraficaError(
            "E-GRF-004",
            f"no se puede resolver el corte de predicciones: {corte!r}",
            "predicciones",
        )
    fuente = str(config.get("fuente", "mock"))
    if fuente == "mock":
        base = Path(str(config.get("ruta_mock", "data/predicciones/mock")))
        ruta = (RAIZ_REPO / base / f"{corte}.parquet").resolve()
    elif fuente == "parquet":
        plantilla = str(
            config.get("ruta_parquet", "data/predicciones/{corte}/predicciones.parquet")
        )
        ruta = (RAIZ_REPO / plantilla.format(corte=corte)).resolve()
    else:
        raise GraficaError(
            "E-GRF-004",
            f"fuente de predicciones no soportada por graficas_generar: {fuente!r}",
            "predicciones",
        )
    if not ruta.is_file():
        raise GraficaError(
            "E-GRF-004", f"no existe el Parquet de predicciones {ruta}", "predicciones"
        )
    return ruta


def predicciones_son_de_prueba() -> bool:
    """True si las bandas salen del mock y no del modelo."""
    try:
        return "mock" in _ruta_predicciones().parts
    except GraficaError:
        return False


def _indicador_de(metrica: str, documento: MetricasDoc) -> str:
    """Traduce ``q05_over30`` a la métrica del indicador ``tasa_over30``."""
    if documento.esperadas is None:
        raise GraficaError(
            "E-GRF-003", "metrics.yaml no declara esperadas para resolver la banda", "metrics.yaml"
        )
    for indicador in documento.esperadas.indicadores:
        for cuantil in documento.esperadas.cuantiles:
            if f"{cuantil}_{indicador.nombre}" == metrica:
                return indicador.metrica
    raise GraficaError(
        "E-GRF-003", f"no se pudo resolver el indicador de {metrica!r}", "metrics.yaml"
    )


def _bandas(
    ruta: Path,
    cohorte: str,
    indicador: str,
    metricas: Sequence[str],
) -> list[dict[str, float]]:
    """Agrega las bandas de predicción por MOB, ponderadas por exposición.

    ``metricas`` son los nombres generados (``q05_over30``, ``q50_over30``,
    ``q95_over30``); la columna del Parquet es el prefijo del cuantil (``q05``).
    """
    pares = [(metrica, metrica.split("_", 1)[0]) for metrica in metricas]
    seleccion = []
    for metrica, columna in pares:
        seleccion.append(
            f'SUM("{columna}" * COALESCE("enraccts", 0)) '
            f'/ NULLIF(SUM(COALESCE("enraccts", 0)), 0) AS "{metrica}"'
        )
    filtros = ['"indicador" = ?']
    parametros: list[Any] = [indicador]
    if _COHORTE_RE.fullmatch(cohorte):
        filtros.append('"VINTAGE" = ?')
        parametros.append(int(cohorte))
    sql = (
        f'SELECT "MOB", {", ".join(seleccion)} FROM read_parquet(?) '
        f'WHERE {" AND ".join(filtros)} GROUP BY "MOB" ORDER BY "MOB"'
    )
    conexion = duckdb.connect()
    try:
        filas = conexion.execute(sql, [str(ruta), *parametros]).fetchall()
    except duckdb.Error as exc:
        raise GraficaError(
            "E-GRF-008", f"error al leer predicciones: {exc}", "predicciones"
        ) from exc
    finally:
        conexion.close()
    resultado = []
    for fila in filas:
        registro = {"MOB": int(fila[0])}
        for (metrica, _), valor in zip(pares, fila[1:], strict=True):
            registro[metrica] = float(valor) if valor is not None else 0.0
        resultado.append(registro)
    if not resultado:
        raise GraficaError(
            "E-GRF-004",
            f"las predicciones no tienen filas para el indicador {indicador!r}",
            "predicciones",
        )
    return resultado


def metricas_esperadas(skill_ruta: Path | str, cohorte: str) -> dict[str, float]:
    """Curva esperada de la cohorte como marcadores ``{{m.q50_over30...}}``.

    Es la misma agregación por MOB que dibuja la banda de las gráficas. Sin
    cohorte concreta o sin ``esperadas`` en ``metrics.yaml`` no devuelve nada.
    """
    ruta = Path(skill_ruta).expanduser().resolve()
    documento = _cargar_metricas(ruta)
    if documento.esperadas is None or not _COHORTE_RE.fullmatch(cohorte):
        return {}
    predicciones = _ruta_predicciones()
    resultado: dict[str, float] = {}
    for indicador in documento.esperadas.indicadores:
        formato = documento.metricas[indicador.metrica].formato
        nombres = [f"{q}_{indicador.nombre}" for q in documento.esperadas.cuantiles]
        for fila in _bandas(predicciones, cohorte, indicador.metrica, nombres):
            for nombre in nombres:
                clave = "{{m." + f"{nombre}.{cohorte}.MOB{fila['MOB']}|{formato}" + "}}"
                resultado[clave] = fila[nombre]
    return resultado


# ---------------------------------------------------------------------------
# Series observadas
# ---------------------------------------------------------------------------


def _observado(
    metricas: Mapping[str, Any] | None,
    metrica: str,
    cohorte: str,
) -> list[tuple[int, float]]:
    if not metricas:
        raise GraficaError("E-GRF-003", "faltan métricas calculadas para la serie observada")
    patron = re.compile(
        rf"^\{{{{m\.{re.escape(metrica)}\.{re.escape(cohorte)}\.MOB(?P<mob>\d+)\|[a-z0-9_]+\}}}}$"
    )
    puntos: list[tuple[int, float]] = []
    for clave, valor in metricas.items():
        match = patron.match(str(clave))
        if match and isinstance(valor, (int, float)) and not isinstance(valor, bool):
            puntos.append((int(match.group("mob")), float(valor)))
    if not puntos:
        raise GraficaError(
            "E-GRF-003",
            f"no hay valores de {metrica!r} para la cohorte {cohorte!r}",
        )
    return sorted(puntos)


# ---------------------------------------------------------------------------
# Gráficas
# ---------------------------------------------------------------------------


def _grafica_nativa(
    grafica: Grafica,
    skill_ruta: Path,
    cohorte: str,
    datos: Path | str | None,
    tabla: str | None,
) -> dict[str, Any]:
    if not grafica.series:
        raise GraficaError("E-GRF-002", "la gráfica no declara series", "charts.yaml")
    agrupacion = list(grafica.series[0].agrupacion)
    if not agrupacion:
        raise GraficaError("E-GRF-005", "la gráfica no declara agrupación", "charts.yaml")
    if cohorte == "todas" and "MOB" in agrupacion and any(d != "MOB" for d in agrupacion):
        raise GraficaError(
            "E-GRF-005",
            "una gráfica por MOB y otra dimensión requiere una cohorte concreta",
            "charts.yaml",
        )
    # Una gráfica que solo agrupa por VINTAGE es una vista de todas las cosechas;
    # la cohorte seleccionada no la restringe.
    cohorte_consulta = "todas" if agrupacion == ["VINTAGE"] else cohorte
    try:
        filas = metricas_agrupar(
            skill_ruta,
            cohorte_consulta,
            grafica.mob or 0,
            _mob_max(skill_ruta),
            agrupacion,
            datos=datos,
            tabla=tabla,
        )
    except MetricaError as exc:
        raise GraficaError(exc.codigo, exc.mensaje, exc.ruta) from exc
    if not filas:
        raise GraficaError("E-GRF-003", "la agrupación no devolvió filas", "charts.yaml")

    eje = grafica.eje_x or agrupacion[0]
    if eje not in filas[0]:
        raise GraficaError("E-GRF-005", f"el eje {eje!r} no está en la agrupación", "charts.yaml")
    categorias = [str(fila[eje]) for fila in filas]
    series: dict[str, list[float]] = {}
    for serie in grafica.series:
        if serie.metrica not in filas[0]:
            raise GraficaError(
                "E-GRF-003", f"la métrica {serie.metrica!r} no está calculada", "metrics.yaml"
            )
        series[serie.etiqueta or serie.metrica] = [float(fila[serie.metrica]) for fila in filas]
    return {"categorias": categorias, "series": series}


def _grafica_abanico(
    grafica: Grafica,
    grafica_id: str,
    skill_ruta: Path,
    cohorte: str,
    metricas: Mapping[str, Any] | None,
    salida_dir: Path,
    estilos: Mapping[str, Any],
) -> str:
    documento = _cargar_metricas(skill_ruta)
    observada: str | None = None
    etiqueta_observada: str | None = None
    bandas: dict[str, str] = {}
    for serie in grafica.series:
        if serie.banda:
            bandas[serie.banda] = serie.metrica
        else:
            observada = serie.metrica
            etiqueta_observada = serie.etiqueta
    if observada is None:
        raise GraficaError(
            "E-GRF-002", "la gráfica abanico no declara serie observada", "charts.yaml"
        )
    if not {"inferior", "superior"} <= set(bandas):
        raise GraficaError(
            "E-GRF-002", "la gráfica abanico necesita banda inferior y superior", "charts.yaml"
        )

    puntos = _observado(metricas, observada, cohorte)
    indicador = _indicador_de(bandas["inferior"], documento)
    cuantiles = [bandas[banda] for banda in ("inferior", "central", "superior") if banda in bandas]
    predicciones = _bandas(_ruta_predicciones(), cohorte, indicador, cuantiles)

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter

    figura, eje = plt.subplots(figsize=(8.0, 4.2), dpi=int(estilos.get("dpi", 200)))
    try:
        mobs_pred = [fila["MOB"] for fila in predicciones]
        inferior = [fila[bandas["inferior"]] for fila in predicciones]
        superior = [fila[bandas["superior"]] for fila in predicciones]
        eje.fill_between(
            mobs_pred, inferior, superior, color="#1f4e79", alpha=0.18, label="q05–q95"
        )
        if "central" in bandas:
            central = [fila[bandas["central"]] for fila in predicciones]
            eje.plot(mobs_pred, central, color="#1f4e79", linewidth=1.6, label="q50")
        eje.plot(
            [mob for mob, _ in puntos],
            [valor for _, valor in puntos],
            color="#c00000",
            linewidth=2.0,
            marker="o",
            markersize=3,
            label=etiqueta_observada or observada,
        )
        eje.set_xlabel(grafica.eje_x or "MOB")
        eje.set_ylabel("Tasa")
        eje.yaxis.set_major_formatter(PercentFormatter(xmax=1.0, decimals=1))
        eje.set_title(grafica.titulo or grafica_id)
        eje.grid(True, axis="y", alpha=0.25)
        eje.legend(loc="best", fontsize=8)
        figura.tight_layout()
        salida_dir.mkdir(parents=True, exist_ok=True)
        destino = salida_dir / f"{grafica_id}.png"
        figura.savefig(destino, bbox_inches="tight")
    finally:
        plt.close(figura)
    return str(destino)


# ---------------------------------------------------------------------------
# Tablas
# ---------------------------------------------------------------------------


def _compilar_filtro(filtro: str | None) -> str:
    if not filtro:
        return "TRUE"
    match = _FILTRO_RE.fullmatch(filtro)
    if not match:
        raise GraficaError("E-GRF-007", f"filtro no soportado {filtro!r}", "charts.yaml")
    columna = match.group("columna")
    if not _COLUMNA_RE.fullmatch(columna):
        raise GraficaError("E-GRF-007", f"columna inválida en filtro {columna!r}", "charts.yaml")
    valor = match.group("valor")
    if valor.lower() in {"true", "false"}:
        valor = valor.lower()
    return f'"{columna}" {match.group("operador")} {valor}'


def _agregado_columna(columna: str) -> str:
    if columna in {"observado", "q05", "q50", "q95", "desviacion"}:
        return (
            f'SUM("{columna}" * COALESCE("enraccts", 0)) / NULLIF(SUM(COALESCE("enraccts", 0)), 0)'
        )
    if columna in {"enraccts", "nclamts"}:
        return f'SUM("{columna}")'
    return f'MAX("{columna}")'


def _tabla(grafica: Grafica, cohorte: str) -> dict[str, Any]:
    if grafica.origen != "modelo_curva_esperada":
        raise GraficaError(
            "E-GRF-007",
            f"origen de tabla no soportado {grafica.origen!r}",
            "charts.yaml",
        )
    columnas = list(grafica.columnas)
    if not columnas:
        raise GraficaError("E-GRF-002", "la tabla no declara columnas", "charts.yaml")
    for columna in columnas:
        if not _COLUMNA_RE.fullmatch(columna):
            raise GraficaError("E-GRF-007", f"columna inválida {columna!r}", "charts.yaml")
    dimensiones = [columna for columna in columnas if columna in _COLUMNAS_DIMENSION]
    agregados = [columna for columna in columnas if columna not in dimensiones]
    if not dimensiones:
        raise GraficaError("E-GRF-007", "la tabla no declara dimensiones", "charts.yaml")

    seleccion = [f'"{columna}"' for columna in dimensiones]
    seleccion += [f'{_agregado_columna(columna)} AS "{columna}"' for columna in agregados]
    grupo = ", ".join(f'"{columna}"' for columna in dimensiones)
    filtros = [_compilar_filtro(grafica.filtro)]
    parametros: list[Any] = [str(_ruta_predicciones())]
    if grafica.indicador is not None:
        filtros.append('"indicador" = ?')
        parametros.append(grafica.indicador)
    # Igual que K-01: solo filas con exposición suficiente, las más desviadas primero.
    minimo = _config_predicciones().get("enraccts_min")
    if grafica.filtro and isinstance(minimo, (int, float)):
        filtros.append(f'"enraccts" >= {float(minimo)!r}')
    orden = f'"desviacion" DESC, {grupo}' if "desviacion" in agregados else grupo
    limite = f" LIMIT {int(grafica.max_filas)}" if grafica.max_filas else ""
    sql = (
        f"SELECT {', '.join(seleccion)} FROM read_parquet(?) "
        f"WHERE {' AND '.join(filtros)} GROUP BY {grupo} ORDER BY {orden}{limite}"
    )
    conexion = duckdb.connect()
    try:
        filas = conexion.execute(sql, parametros).fetchall()
    except duckdb.Error as exc:
        raise GraficaError("E-GRF-008", f"error al leer la tabla: {exc}", "predicciones") from exc
    finally:
        conexion.close()

    formatos = {
        columna: formato for columna, formato in _FORMATOS_TABLA.items() if columna in columnas
    }
    indice_vintage = columnas.index("VINTAGE") if "VINTAGE" in columnas else None
    registros: list[list[Any]] = []
    for fila in filas:
        valores = list(fila)
        if indice_vintage is not None and valores[indice_vintage] is not None:
            valores[indice_vintage] = str(int(valores[indice_vintage]))
        registros.append(valores)
    return {
        "columnas": columnas,
        "filas": registros,
        "formatos": formatos,
    }


def _tabla_metricas(
    grafica: Grafica,
    skill_ruta: Path,
    cohorte: str,
    datos: Path | str | None,
    tabla: str | None,
) -> dict[str, Any]:
    """Tabla de métricas del DSL agrupadas por las dimensiones de ``columnas``."""
    documento = _cargar_metricas(skill_ruta)
    columnas = list(grafica.columnas)
    dimensiones = [columna for columna in columnas if columna not in documento.metricas]
    if not dimensiones or grafica.mob is None:
        raise GraficaError(
            "E-GRF-007", "la tabla de métricas exige dimensiones y mob", "charts.yaml"
        )
    try:
        filas = metricas_agrupar(
            skill_ruta,
            cohorte,
            grafica.mob,
            _mob_max(skill_ruta),
            dimensiones,
            datos=datos,
            tabla=tabla,
        )
    except MetricaError as exc:
        raise GraficaError(exc.codigo, exc.mensaje, exc.ruta) from exc
    if not filas:
        raise GraficaError("E-GRF-003", "la agrupación no devolvió filas", "charts.yaml")
    if grafica.orden is not None:
        filas.sort(key=lambda fila: fila[grafica.orden], reverse=True)
    if grafica.max_filas:
        filas = filas[: grafica.max_filas]
    return {
        "columnas": columnas,
        "filas": [[fila[columna] for columna in columnas] for fila in filas],
        "formatos": {
            columna: documento.metricas[columna].formato
            for columna in columnas
            if columna in documento.metricas
        },
    }


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------


def graficas_generar(
    skill_ruta: Path | str,
    grafica_id: str,
    cohorte: str,
    metricas: Mapping[str, Any] | None = None,
    *,
    datos: Path | str | None = None,
    tabla: str | None = None,
    salida_dir: Path | str | None = None,
) -> dict[str, Any] | str:
    """Genera la gráfica o tabla ``grafica_id`` declarada en ``charts.yaml``.

    Returns:
        Para gráficas nativas, ``{"categorias": [...], "series": {...}}``. Para
        tablas, ``{"tabla": {"columnas", "filas", "formatos"}}``. Para gráficas de
        imagen (abanico), la ruta del PNG generado.
    """
    ruta = Path(skill_ruta).expanduser().resolve()
    if not ruta.is_dir():
        raise GraficaError("E-GRF-001", f"no existe la skill {ruta}", "skill")
    documento = _cargar_graficas(ruta)
    grafica = documento.graficas.get(grafica_id)
    if grafica is None:
        raise GraficaError(
            "E-GRF-002", f"la gráfica {grafica_id!r} no está en charts.yaml", "charts.yaml"
        )

    if grafica.tipo == "tabla" and grafica.origen == "metricas":
        return {"tabla": _tabla_metricas(grafica, ruta, cohorte, datos, tabla)}
    if grafica.tipo == "tabla":
        return {"tabla": _tabla(grafica, cohorte)}
    if grafica.tipo in {"abanico", "mapa_calor"}:
        if salida_dir is None:
            salida_dir = Path(tempfile.mkdtemp(prefix="basecards-graficas-"))
        return _grafica_abanico(
            grafica,
            grafica_id,
            ruta,
            cohorte,
            metricas,
            Path(salida_dir),
            documento.estilos,
        )
    return _grafica_nativa(grafica, ruta, cohorte, datos, tabla)


__all__ = ["GraficaError", "graficas_generar"]
