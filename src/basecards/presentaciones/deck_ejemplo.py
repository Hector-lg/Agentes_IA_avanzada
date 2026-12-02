"""Deck de ejemplo de una skill propuesta, para que el ``lider_riesgo`` lo vea antes de aprobar.

Es determinista y no usa el LLM: las métricas salen del DSL (DuckDB, RB-03), las gráficas de
``graficas_generar`` y el texto es fijo, con un marcador del indicador clave (RB-04). El deck
pasa por ``documento_verificar_cifras`` (RB-06); con discrepancias no se pide la aprobación.

Devuelve también las cifras clave ya formateadas: las primeras métricas del cálculo, tal como
las vería el aprobador en el deck.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from basecards.herramientas.cifras import cifras_esperadas
from basecards.herramientas.docx_reporte import (
    cifras_esperadas_reporte,
    reporte_docx_ensamblar,
)
from basecards.herramientas.graficas import graficas_generar
from basecards.herramientas.metricas import metricas_calcular
from basecards.herramientas.pptx_ensamblar import (
    formatear_valor,
    leer_secciones_skill,
    pptx_ensamblar,
)
from basecards.herramientas.skills import skill_formato_principal
from basecards.herramientas.verificacion import documento_verificar_cifras
from basecards.presentaciones.marcadores import parsear

MAX_CIFRAS_CLAVE = 8


def _cifras_clave(metricas: Mapping[str, Any]) -> dict[str, str]:
    clave: dict[str, str] = {}
    for marcador, valor in metricas.items():
        if len(clave) >= MAX_CIFRAS_CLAVE:
            break
        try:
            formato = parsear(marcador)[0].formato
            clave[marcador] = formatear_valor(float(valor), formato)
        except Exception:  # noqa: BLE001, S112 - un marcador raro no impide mostrar los demás
            continue
    return clave


def _verificacion_dict(resultado: Any) -> dict[str, Any]:
    datos = asdict(resultado) if is_dataclass(resultado) else dict(vars(resultado))
    datos["archivo"] = str(datos.get("archivo", ""))
    datos["detalle"] = [
        asdict(d) if is_dataclass(d) else dict(d) for d in datos.get("detalle") or []
    ]
    return datos


def generar_deck_ejemplo(
    skill_ruta: Path | str,
    salida: Path | str,
    *,
    cohorte: str,
    mob_min: int,
    mob_max: int,
    datos: Path | str | None = None,
    corte: str | None = None,
) -> dict[str, Any]:
    """Arma y verifica el deck de ejemplo. Devuelve ruta, verificación y cifras clave."""
    skill = Path(skill_ruta).expanduser().resolve()
    destino = Path(salida).expanduser().resolve()
    es_reporte = skill_formato_principal(skill) == "docx"
    if es_reporte:
        destino = destino.with_suffix(".docx")
    metricas = metricas_calcular(skill, cohorte, mob_min, mob_max, datos=datos)
    marcador = next(iter(metricas), None)

    graficas: dict[str, Any] = {}
    tablas: dict[str, Any] = {}
    contenido: dict[str, Any] = {}
    for seccion in leer_secciones_skill(skill):
        if seccion.tipo == "portada":
            contenido[seccion.clave] = {
                "titulo": f"Ejemplo · {seccion.titulo}",
                **({"subtitulo": f"Corte {corte}"} if corte else {}),
            }
        elif seccion.tipo == "resumen":
            vinetas = ["Deck de ejemplo de la skill propuesta, sin redacción del LLM."]
            if marcador:
                vinetas.insert(0, f"El primer indicador de la skill cerró en {marcador}.")
            contenido[seccion.clave] = {"titulo": seccion.titulo, "vinetas": vinetas}
        elif seccion.tipo == "texto":
            contenido[seccion.clave] = {
                "titulo": seccion.titulo,
                "vinetas": ["Conclusiones de ejemplo: el reporte final las redacta el LLM."],
            }
        elif seccion.tipo == "cierre":
            contenido[seccion.clave] = {
                "titulo": seccion.titulo,
                "vinetas": ["Revisar el diff de la skill antes de aprobarla."],
            }
        else:
            resultado = graficas_generar(
                skill,
                seccion.clave,
                cohorte,
                metricas,
                datos=datos,
                salida_dir=destino.parent / "graficas",
            )
            if isinstance(resultado, dict) and "tabla" in resultado:
                tablas[seccion.clave] = resultado["tabla"]
            else:
                graficas[seccion.clave] = resultado

    (reporte_docx_ensamblar if es_reporte else pptx_ensamblar)(
        skill,
        destino,
        metricas=metricas,
        contenido=contenido,
        graficas=graficas,
        tablas=tablas,
        corte=corte,
    )
    esperar = cifras_esperadas_reporte if es_reporte else cifras_esperadas
    esperadas, etiquetas = esperar(
        skill, metricas=metricas, contenido=contenido, graficas=graficas, tablas=tablas
    )
    verificacion = documento_verificar_cifras(destino, esperadas, etiquetas=etiquetas)
    return {
        "ruta": str(destino),
        "verificacion": _verificacion_dict(verificacion),
        "cifras_clave": _cifras_clave(metricas),
    }


__all__ = ["generar_deck_ejemplo"]
