"""Carga y validación del JSON de salida del Copiloto (RC-02).

``confianza`` y ``requiere_revision_humana`` están en el esquema porque el
modelo los escribe. El nodo Cierre (issue 11) recalcula ambos en código; el
valor del LLM queda solo como referencia (Manual Anexo E.3, §5.6).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema

RUTA_ESQUEMA = Path(__file__).resolve().parent / "schemas" / "copiloto_salida.schema.json"


class EsquemaError(Exception):
    """El JSON no cumple el contrato de salida del Copiloto."""

    codigo = "E-COP-010"

    def __init__(self, mensaje: str) -> None:
        super().__init__(f"{self.codigo}: {mensaje}")
        self.mensaje = mensaje


def cargar_esquema_salida() -> dict[str, Any]:
    """Lee el esquema de salida desde el paquete."""
    return json.loads(RUTA_ESQUEMA.read_text(encoding="utf-8"))


def validar_salida(datos: Any) -> dict[str, Any]:
    """Valida ``datos`` contra el esquema y lo devuelve si cumple.

    Un campo faltante, un tipo distinto o una ``accion_sugerida`` fuera de
    ``escalar | recortar | ajustar | monitorear`` lanza ``EsquemaError``.
    """
    if not isinstance(datos, dict):
        raise EsquemaError("la salida no es un objeto JSON")
    esquema = cargar_esquema_salida()
    try:
        jsonschema.Draft202012Validator(esquema).validate(datos)
    except jsonschema.ValidationError as exc:
        ruta = ".".join(str(parte) for parte in exc.absolute_path) or "raíz"
        raise EsquemaError(f"{ruta}: {exc.message}") from exc
    return datos


__all__ = [
    "RUTA_ESQUEMA",
    "EsquemaError",
    "cargar_esquema_salida",
    "validar_salida",
]
