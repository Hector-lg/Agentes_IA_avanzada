"""Piezas comunes de las herramientas del Copiloto: cifras compactas y `llamada_id` (RC-03).

El loop ReAct registra cada llamada con el id del tool call, pero el modelo no siempre ve ese id
(Ollama no lo devuelve en la conversación). Por eso cada herramienta del Copiloto empieza su
respuesta con un `llamada_id` propio: el modelo lo copia en su evidencia y el nodo Análisis lo
traduce a la llamada real del registro.
"""

from __future__ import annotations

import functools
import math
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any

PATRON_LLAMADA_ID = re.compile(r'"llamada_id":\s*"(ll-[0-9a-f]{10})"')


def ids_de_llamadas(llamadas: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """llamada_id citable → id real del registro: el del tool call y el de la respuesta."""
    ids: dict[str, str] = {}
    for llamada in llamadas:
        real = str(llamada.get("id"))
        ids[real] = real
        for propio in PATRON_LLAMADA_ID.findall(str(llamada.get("resultado") or "")):
            ids[propio] = real
    return ids


def cifra(x: Any) -> Any:
    """Redondeo a 6 cifras significativas, para que el modelo no cargue decimales de más."""
    if isinstance(x, float):
        return None if math.isnan(x) else float(f"{x:.6g}")
    return x.item() if hasattr(x, "item") else x


def con_llamada_id(funcion: Callable[..., dict]) -> Callable[..., dict]:
    """La respuesta empieza con `llamada_id`, así sobrevive aunque el resto se recorte."""

    @functools.wraps(funcion)
    def envuelta(*args: Any, **kwargs: Any) -> dict:
        return {"llamada_id": f"ll-{uuid.uuid4().hex[:10]}", **funcion(*args, **kwargs)}

    return envuelta
