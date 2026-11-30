"""Lo que cada sección le entrega al LLM: pocos marcadores, definidos, y hechos.

No calcula métricas: elige valores ya calculados y describe el orden de las
tablas y gráficas que produjo ``graficas_generar``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from basecards.herramientas.marcadores import PATRON_MARCADOR, formatear_valor

MOBS_CLAVE = (6, 12, 24)


def _yaml(ruta: Path) -> dict[str, Any]:
    return yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}


def etiquetas_skill(skill_ruta: Path) -> list[str]:
    """Nombres de catálogo; sus dígitos no son cifras."""
    schema = json.loads((skill_ruta / "schema.json").read_text(encoding="utf-8"))
    return [str(v) for valores in schema.get("catalogos", {}).values() for v in valores]


def _metricas_de(definicion: Mapping[str, Any], todas: set[str]) -> set[str]:
    nombres = {serie["metrica"] for serie in definicion.get("series", [])}
    nombres |= set(definicion.get("columnas", []))
    if definicion.get("indicador"):
        nombres.add(definicion["indicador"])
    return nombres & todas


def titulos_graficas(skill_ruta: Path) -> dict[str, str]:
    graficas = _yaml(skill_ruta / "charts.yaml").get("graficas", {})
    return {nombre: grafica.get("titulo", nombre) for nombre, grafica in graficas.items()}


def marcadores_seccion(
    skill_ruta: Path, recurso: str | None, metricas: Mapping[str, float | int]
) -> dict[str, str]:
    """Marcadores relevantes (primer, intermedios y último MOB) con su descripción."""
    definiciones = _yaml(skill_ruta / "metrics.yaml").get("metricas", {})
    elegidas = set(definiciones)
    if recurso:
        graficas = _yaml(skill_ruta / "charts.yaml").get("graficas", {})
        # Una gráfica que compara cosechas no se describe con cifras de una sola:
        # el modelo concluía que el volumen era igual en todas.
        series = graficas.get(recurso, {}).get("series", [])
        if series and all(serie.get("agrupacion") == ["VINTAGE"] for serie in series):
            return {}
        elegidas = _metricas_de(graficas.get(recurso, {}), elegidas) or elegidas

    encontrados = [
        (match, clave, valor)
        for clave, valor in metricas.items()
        if (match := PATRON_MARCADOR.fullmatch(str(clave))) and match["metrica"] in elegidas
    ]
    mobs = sorted({int(match["mob"]) for match, _, _ in encontrados})
    clave_mobs = {*mobs[:1], *mobs[-1:], *MOBS_CLAVE}
    resultado: dict[str, str] = {}
    for match, clave, valor in encontrados:
        if int(match["mob"]) not in clave_mobs:
            continue
        descripcion = definiciones.get(match["metrica"], {}).get("descripcion", match["metrica"])
        if match["cohorte"] == "todas":
            descripcion += " de la cartera completa (no de una estrategia ni de un segmento)"
        resultado[clave] = (
            f"{descripcion}, MOB {match['mob']}: {formatear_valor(valor, match['formato'])}"
        )
    return resultado


def _orden(nombres: list[str]) -> str:
    return ", ".join(nombres)


def hechos_seccion(
    recurso: str | None,
    graficas: list[Mapping[str, Any]],
    titulos: Mapping[str, str] | None = None,
) -> list[str]:
    """Frases deterministas sobre tablas y gráficas (nombres y orden, sin cifras)."""
    hechos: list[str] = []
    for resultado in graficas:
        nombre = resultado.get("grafica_id")
        datos = resultado.get("datos")
        rotulo = f'"{(titulos or {}).get(str(nombre), nombre)}"'
        if recurso not in (None, nombre) or not isinstance(datos, Mapping):
            continue
        if "tabla" in datos:
            columnas = datos["tabla"].get("columnas", [])
            filas = datos["tabla"].get("filas", [])
            textos = [
                " / ".join(str(v) for v in fila if isinstance(v, str)) for fila in filas[:3]
            ]
            if textos and all(textos):
                hechos.append(
                    f"En la tabla {rotulo}, las primeras filas en orden son: {_orden(textos)}."
                )
            elif not columnas or not filas:
                hechos.append(f"La tabla {rotulo} no tiene filas.")
        elif datos.get("series"):
            categorias = datos.get("categorias", [])
            valores = next(iter(datos["series"].values()))
            if len(valores) > 1 and len(valores) == len(categorias):
                pares = sorted(zip(valores, categorias, strict=True), reverse=True)
                for extremo, (valor, _) in (("más alto", pares[0]), ("más bajo", pares[-1])):
                    empatadas = [str(c) for v, c in pares if v == valor]
                    hechos.append(
                        f"En la gráfica {rotulo}, el valor {extremo} corresponde a "
                        f"{_orden(sorted(empatadas))}."
                    )
    return hechos


__all__ = ["etiquetas_skill", "hechos_seccion", "marcadores_seccion", "titulos_graficas"]
