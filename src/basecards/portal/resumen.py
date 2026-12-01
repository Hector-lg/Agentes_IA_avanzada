"""Lo que el portal resume del corte a partir de las salidas que publicó cada etapa.

Por ahora, lo de E1 (manifiesto y validación) para la página de ingesta. No corre la ingesta.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from basecards.ingesta.corte import NOMBRE_HALLAZGOS, NOMBRE_MANIFIESTO, ruta_corte
from basecards.soporte.config import cargar_reglas


def _leer(ruta: Path) -> dict[str, Any] | None:
    return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else None


def reglas_e1() -> int:
    """Reglas que corre la validación E1: todas las de la política menos K-01 (es de E3)."""
    return sum(regla != "K-01" for regla in cargar_reglas()["severidades"])


def publicado_e1(
    corte: int, dir_cortes: str | Path | None = None
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(manifiesto, validación E1) del corte; None si la etapa no los ha publicado."""
    carpeta = ruta_corte(corte, dir_cortes or os.environ.get("DIR_CORTES") or None)
    return _leer(carpeta / NOMBRE_MANIFIESTO), _leer(carpeta / NOMBRE_HALLAZGOS)


def duracion(segundos: float | None) -> str:
    """85.8 → '1 min 26 s'; 41 → '41 s'."""
    if segundos is None:
        return ""
    minutos, resto = divmod(round(float(segundos)), 60)
    return f"{minutos} min {resto} s" if minutos else f"{resto} s"
