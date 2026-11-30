"""Herramientas del MPDC para el Copiloto (#43): curva esperada y comparación de estrategias.

`BackendModelo` es la interfaz. `ModeloMPDC` la implementa con el `Estado` de las rutas del MPDC
(`basecards.api.rutas_mpdc`): llama a las mismas funciones que `POST /score-cohorte` y
`GET /ranking-estrategias`, dentro del proceso de la API. Así las respuestas son idénticas a las
de la API, y el Copiloto no necesita el token del usuario para llamarse a sí mismo por HTTP (las
rutas del MPDC exigen ese JWT, y el modelo nunca debe verlo). `ModeloFijo` devuelve respuestas
fijas, para probar el Copiloto sin el modelo entrenado.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from fastapi import HTTPException
from langchain_core.tools import BaseTool
from pydantic import ValidationError

from basecards.api import rutas_mpdc
from basecards.api.esquemas import SolicitudScore
from basecards.copiloto.herramientas.comun import cifra, con_llamada_id
from basecards.modelo.config import LLAVE_COHORTE
from basecards.plataforma.herramientas import herramienta_segura

TOP_MAX = 20
# Sin MOB pedidos, la curva va hasta 24 cada 3 o 6 meses: cabe en el tope de herramienta_segura
MOBS_POR_OMISION = [0, 3, 6, 9, 12, 18, 24]
MAX_MOBS_CURVA = 13
FILTROS = ("vintage_desde", "vintage_hasta", "strategy", "familia", "por_segmento", "top")
INDICADORES = ("tasa_ncl", "tasa_over30", "margen_por_cuenta")
COLUMNAS_RANKING = [
    "ranking",
    "STRATEGY",
    "STRATEGY_SEGMENT",
    "cohortes",
    "cuentas",
    "margen_por_cuenta_q05",
    "margen_por_cuenta_q50",
    "margen_por_cuenta_q95",
    "tasa_ncl_q50",
    "tasa_over30_q50",
]


class ErrorModelo(ValueError):
    """Argumento inválido o modelo no disponible; el texto dice qué hacer."""


class BackendModelo(Protocol):
    def curva_esperada(self, llave: dict, mobs: list[int] | None = None) -> dict[str, Any]: ...

    def comparar_estrategias(self, filtro: dict) -> dict[str, Any]: ...


def _tabla(filas: list[dict], columnas: list[str]) -> dict[str, Any]:
    return {"columnas": columnas, "filas": [[cifra(f.get(c)) for c in columnas] for f in filas]}


class ModeloMPDC:
    """El MPDC cargado en la API (`app.state.mpdc`), o cualquier `Estado` de `cargar_estado`."""

    def __init__(self, estado: rutas_mpdc.Estado | Callable[[], rutas_mpdc.Estado]) -> None:
        self._estado = estado

    def _cargado(self) -> rutas_mpdc.Estado:
        e = self._estado() if callable(self._estado) else self._estado
        if e is None or e.mpdc is None:
            motivo = getattr(e, "error", None) or "no se cargó"
            raise ErrorModelo(
                f"El MPDC no está disponible ({motivo}); responde sin curva esperada."
            )
        return e

    def curva_esperada(self, llave: dict, mobs: list[int] | None = None) -> dict[str, Any]:
        """Banda q05–q95 por MOB de NCL, Over30 y margen, nivel de riesgo, desviación y drivers."""
        faltan = [d for d in LLAVE_COHORTE if d not in (llave or {})]
        if faltan:
            raise ErrorModelo(
                f"La curva esperada es de una cohorte: faltan {', '.join(faltan)} en la llave. "
                "Las cohortes completas salen de cubo_consultar (SELECT DISTINCT "
                f"{', '.join(LLAVE_COHORTE)} FROM cubo WHERE ...)."
            )
        mobs = sorted(set(mobs or MOBS_POR_OMISION))
        if len(mobs) > MAX_MOBS_CURVA:
            raise ErrorModelo(f"Pide a lo más {MAX_MOBS_CURVA} MOB; llegaron {len(mobs)}.")
        try:
            sol = SolicitudScore(cohorte=llave, mobs=mobs)
            r = rutas_mpdc.score_cohorte(sol, self._cargado())
        except ValidationError as e:
            raise ErrorModelo(f"Llave o MOB inválidos: {e.errors()[0]['msg']}.") from None
        except HTTPException as e:
            raise ErrorModelo(str(e.detail)) from None
        claves = {
            "tasa_ncl": "curva",
            "tasa_over30": "curva_over30",
            "margen_por_cuenta": "margen_esperado",
        }
        columnas = ["MOB"]
        por_mob: dict[int, list] = {p["MOB"]: [p["MOB"]] for p in r["curva"]}
        for ind, clave in claves.items():
            columnas += [f"{ind}_q05", f"{ind}_q50", f"{ind}_q95", f"{ind}_observado"]
            for p in r[clave]:
                por_mob[p["MOB"]] += [cifra(p[k]) for k in ("q05", "q50", "q95", "observado")]
        cols_desv = ["indicador", "MOB", "observado", "q05", "q50", "q95", "desviacion"]
        return {
            "modelo": {k: r["modelo"][k] for k in ("version", "alias")},
            "cohorte_en_corte": r["cohorte_en_corte"],
            "nivel_riesgo": r["nivel_riesgo"],
            "ncl_esperada_horizonte": {
                k: cifra(v) for k, v in r["ncl_esperada_horizonte"].items() if k != "umbrales"
            },
            "curva": {"columnas": columnas, "filas": list(por_mob.values())},
            "desviaciones": _tabla(r["desviaciones"], cols_desv),
            "drivers_ncl": [[d["feature"], cifra(d["contribucion"])] for d in r["drivers"][:3]],
            "advertencias": r["advertencias"],
        }

    def comparar_estrategias(self, filtro: dict) -> dict[str, Any]:
        """Ranking por margen por cuenta esperado al MOB horizonte, con el nivel de riesgo."""
        filtro = dict(filtro or {})
        sobrantes = [k for k in filtro if k not in FILTROS]
        if sobrantes:
            raise ErrorModelo(
                f"Filtros desconocidos: {', '.join(sobrantes)}. Se aceptan {', '.join(FILTROS)}."
            )
        top = int(filtro.pop("top", 10))
        if not 1 <= top <= TOP_MAX:
            raise ErrorModelo(f"top va de 1 a {TOP_MAX}; llegó {top}.")
        if isinstance(filtro.get("strategy"), str):
            filtro["strategy"] = [filtro["strategy"]]
        e = self._cargado()
        r = rutas_mpdc.ranking(e, **filtro, top=top)
        for fila in r["ranking"]:
            fila["nivel_riesgo"] = e.mpdc.nivel_riesgo(float(fila["tasa_ncl_q50"]))
        return {
            "horizonte_mob": r["horizonte_mob"],
            "total": r["total"],
            "orden": "margen_por_cuenta_q50 de mayor a menor",
            **_tabla(r["ranking"], [*COLUMNAS_RANKING, "nivel_riesgo"]),
        }


class ModeloFijo:
    """Respuestas fijas con la forma de `ModeloMPDC` (pruebas del Copiloto sin el modelo)."""

    def __init__(self, curva: dict[str, Any] | None = None, ranking: dict[str, Any] | None = None):
        self.curva = curva or {"nivel_riesgo": "medio", "curva": {"columnas": ["MOB"], "filas": []}}
        self.ranking = ranking or {"total": 0, "columnas": COLUMNAS_RANKING, "filas": []}

    def curva_esperada(self, llave: dict, mobs: list[int] | None = None) -> dict[str, Any]:
        return {**self.curva, "llave": llave}

    def comparar_estrategias(self, filtro: dict) -> dict[str, Any]:
        return {**self.ranking, "filtro": filtro}


def herramientas_modelo(modelo: BackendModelo) -> list[BaseTool]:
    """`modelo_curva_esperada` y `modelo_comparar_estrategias`, envueltas por `herramienta_segura`."""

    @herramienta_segura
    @con_llamada_id
    def modelo_curva_esperada(llave: dict[str, Any], mobs: list[int] | None = None) -> dict:
        """Curva esperada del MPDC (champion) para UNA cohorte: banda q05, q50 y q95 por MOB de
        tasa NCL, tasa Over30 y margen por cuenta, con lo observado, el nivel de riesgo, la
        desviación del último MOB y los 3 drivers de NCL. La llave necesita las 7 dimensiones de
        cohorte; sácalas de cubo_consultar. Sin mobs, devuelve MOB 0, 3, 6, 9, 12, 18 y 24
        (a lo más 13 MOB)."""
        return modelo.curva_esperada(llave, mobs)

    @herramienta_segura
    @con_llamada_id
    def modelo_comparar_estrategias(filtro: dict[str, Any]) -> dict:
        """Ranking de estrategias (× segmento) por margen por cuenta esperado al MOB 12, con
        tasas NCL y Over30 esperadas y nivel de riesgo, ya ordenado. Filtros opcionales:
        vintage_desde, vintage_hasta (AAAAMM), strategy (lista), familia (DARIA o
        Recalibration), por_segmento (bool) y top (1 a 20, por omisión 10)."""
        return modelo.comparar_estrategias(filtro)

    return [modelo_curva_esperada, modelo_comparar_estrategias]
