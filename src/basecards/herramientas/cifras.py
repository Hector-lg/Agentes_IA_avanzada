"""Cifras que un deck debe mostrar, derivadas de sus fuentes deterministas.

``documento_verificar_cifras`` compara contra lo que se ve en el archivo
(``8.66%``, ``$-2.7 M``), no contra el valor crudo de ``metricas_calcular``. Este
módulo arma ese mapa a partir del texto con marcadores, las series de las
gráficas y las celdas de las tablas. No calcula métricas.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from basecards.herramientas.marcadores import PATRON_MARCADOR, formatear_valor
from basecards.herramientas.verificacion import _extraer_numeros_texto, _sin_etiquetas


def _etiquetas_catalogo(skill_ruta: Path) -> list[str]:
    archivo = skill_ruta / "schema.json"
    if not archivo.is_file():
        return []
    catalogos = json.loads(archivo.read_text(encoding="utf-8")).get("catalogos", {})
    return [str(valor) for valores in catalogos.values() for valor in valores]


def _textos(valor: Any) -> list[str]:
    if isinstance(valor, str):
        return [valor]
    if isinstance(valor, Mapping):
        valor = list(valor.values())
    if isinstance(valor, (list, tuple)):
        return [texto for item in valor for texto in _textos(item)]
    return []


def _celdas(fila: Any, columnas: list[str]) -> list[Any]:
    if isinstance(fila, Mapping):
        return [fila.get(columna) for columna in columnas]
    return list(fila)


def cifras_esperadas(
    skill_ruta: Path | str,
    *,
    metricas: Mapping[str, float | int],
    contenido: Mapping[str, Any] | None = None,
    graficas: Mapping[str, Any] | None = None,
    tablas: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[dict[str, float], tuple[str, ...]]:
    """Devuelve ``(valores_esperados, etiquetas)`` para verificar un ``.pptx``."""
    tablas = tablas or {}
    etiquetas = _etiquetas_catalogo(Path(skill_ruta))
    for tabla in tablas.values():
        columnas = tabla.get("columnas", [])
        etiquetas += columnas  # encabezados como "tasa_over30"
        for fila in tabla.get("filas", []):
            etiquetas += [celda for celda in _celdas(fila, columnas) if isinstance(celda, str)]
    fijas = tuple(etiquetas)

    esperados: dict[str, float] = {}

    def agregar(clave: str, texto: str) -> None:
        for indice, (_, numero) in enumerate(_extraer_numeros_texto(_sin_etiquetas(texto, fijas))):
            esperados[f"{clave}.{indice}"] = float(numero)

    for texto in _textos(contenido or {}):
        for marcador in PATRON_MARCADOR.finditer(texto):
            clave = marcador.group(0)
            if clave in metricas:
                agregar(clave, formatear_valor(metricas[clave], marcador.group("formato")))

    for nombre, datos in (graficas or {}).items():
        if not isinstance(datos, Mapping):
            continue  # imagen: sus cifras no son texto verificable
        for etiqueta, valores in datos.get("series", {}).items():
            for indice, valor in enumerate(valores):
                esperados[f"grafica.{nombre}.{etiqueta}.{indice}"] = float(valor)

    for nombre, tabla in tablas.items():
        columnas = tabla.get("columnas", [])
        formatos = tabla.get("formatos", {})
        for indice, fila in enumerate(tabla.get("filas", [])):
            for columna, valor in zip(columnas, _celdas(fila, columnas), strict=False):
                if isinstance(valor, bool) or not isinstance(valor, (int, float)):
                    continue
                formato = formatos.get(columna)
                if formato:
                    texto = formatear_valor(valor, formato)
                else:
                    texto = f"{valor:,}" if isinstance(valor, int) else f"{valor:,.2f}"
                agregar(f"tabla.{nombre}.{columna}.{indice}", texto)

    return esperados, fijas


__all__ = ["cifras_esperadas"]
