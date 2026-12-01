"""Herramientas de lectura del Copiloto (#43): cubo, MPDC y salida (Manual §4.2.2, RC-01).

`herramientas_copiloto(cubo, modelo)` arma la lista que recibe el nodo Análisis. Solo trae
nombres del catálogo del Copiloto de la plataforma (`herramientas_de("copiloto")`), todos de
lectura; si alguien registrara otra cosa, falla al armar la lista y no en plena corrida.
`herramientas_docs()` existe aparte: el grafo sigue con las ocho de `HERRAMIENTAS_COPILOTO`.
"""

from __future__ import annotations

from pathlib import Path

from langchain_core.tools import BaseTool

from basecards.copiloto.herramientas.cubo import BackendCubo, CuboDuckDB, herramientas_cubo
from basecards.copiloto.herramientas.docs import herramientas_docs
from basecards.copiloto.herramientas.modelo import (
    BackendModelo,
    ModeloFijo,
    ModeloMPDC,
    herramientas_modelo,
)
from basecards.copiloto.herramientas.salida import herramientas_salida
from basecards.plataforma.herramientas import efecto_de, herramientas_de

HERRAMIENTAS_COPILOTO: tuple[str, ...] = (
    "cubo_describir_corte",
    "cubo_consultar",
    "cubo_metricas_cohorte",
    "cubo_curva_vintage",
    "modelo_curva_esperada",
    "modelo_comparar_estrategias",
    "recommend_action",
    "draft_risk_memo",
)


def solo_lectura(herramientas: list[BaseTool]) -> list[BaseTool]:
    """Las devuelve tal cual si todas son de lectura y del catálogo del Copiloto."""
    catalogo = set(herramientas_de("copiloto"))
    ajenas = [
        h.name for h in herramientas if h.name not in catalogo or efecto_de(h.name) != "lectura"
    ]
    if ajenas:
        raise ValueError(
            f"El Copiloto solo usa herramientas de lectura; sobran: {', '.join(ajenas)}."
        )
    return herramientas


def herramientas_copiloto(
    cubo: BackendCubo, modelo: BackendModelo, *, dir_workspaces: str | Path | None = None
) -> list[BaseTool]:
    """Las 8 herramientas del Copiloto, en el orden de `HERRAMIENTAS_COPILOTO`."""
    return solo_lectura(
        [
            *herramientas_cubo(cubo, dir_workspaces=dir_workspaces),
            *herramientas_modelo(modelo),
            *herramientas_salida(),
        ]
    )


__all__ = [
    "HERRAMIENTAS_COPILOTO",
    "BackendCubo",
    "BackendModelo",
    "CuboDuckDB",
    "ModeloFijo",
    "ModeloMPDC",
    "herramientas_copiloto",
    "herramientas_docs",
    "solo_lectura",
]
