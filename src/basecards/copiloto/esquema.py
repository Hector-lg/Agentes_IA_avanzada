"""Carga y validación del JSON de salida del Copiloto (RC-02).

``confianza`` y ``requiere_revision_humana`` están en el esquema de dictamen
porque el modelo los escribe. El nodo Cierre recalcula ambos en código; el
valor del LLM queda solo como referencia (Manual Anexo E.3, §5.6).

``exploracion_cubo`` y ``consulta_general_o_ayuda`` usan el esquema ligero:
``respuesta_texto`` y, si aporta, ``datos_resumen``. No exigen nivel de
riesgo ni acción sugerida.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema

RUTA_ESQUEMA = Path(__file__).resolve().parent / "schemas" / "copiloto_salida.schema.json"
RUTA_ESQUEMA_CONVERSACIONAL = (
    Path(__file__).resolve().parent / "schemas" / "copiloto_salida_conversacional.schema.json"
)


class EsquemaError(Exception):
    """El JSON no cumple el contrato de salida del Copiloto."""

    codigo = "E-COP-010"

    def __init__(self, mensaje: str) -> None:
        super().__init__(f"{self.codigo}: {mensaje}")
        self.mensaje = mensaje


def cargar_esquema_salida() -> dict[str, Any]:
    """Lee el esquema de dictamen desde el paquete."""
    return json.loads(RUTA_ESQUEMA.read_text(encoding="utf-8"))


def cargar_esquema_conversacional() -> dict[str, Any]:
    """Lee el esquema ligero de exploración y de ayuda."""
    return json.loads(RUTA_ESQUEMA_CONVERSACIONAL.read_text(encoding="utf-8"))


def validar_salida(datos: Any) -> dict[str, Any]:
    """Valida ``datos`` contra el esquema de dictamen y lo devuelve si cumple.

    Un campo faltante, un tipo distinto o una ``accion_sugerida`` fuera de
    ``escalar | recortar | ajustar | monitorear`` lanza ``EsquemaError``.
    Una respuesta solo con ``respuesta_texto`` no pasa por aquí.
    """
    return _validar(datos, cargar_esquema_salida())


def validar_salida_conversacional(datos: Any) -> dict[str, Any]:
    """Valida el JSON ligero: texto en Markdown y resumen opcional.

    No exige ``nivel_riesgo``, ``accion_sugerida`` ni ``requiere_revision_humana``.
    """
    return _validar(datos, cargar_esquema_conversacional())


def interpretar_salida_conversacional(contenido: Any, *, tipo: str) -> dict[str, Any]:
    """Acepta el JSON ligero o Markdown suelto y lo deja en el contrato.

    Un párrafo que no es JSON se guarda en ``respuesta_texto``: una respuesta
    exploratoria no debe fallar el esquema por no venir en un objeto.
    """
    if isinstance(contenido, dict):
        datos = dict(contenido)
    else:
        texto = _sin_cerca(_texto_modelo(contenido))
        if not texto:
            raise EsquemaError("la respuesta está vacía")
        parsed = _objeto_json(texto)
        datos = parsed if parsed is not None else {"respuesta_texto": texto}
    datos["tipo"] = tipo
    respuesta = datos.get("respuesta_texto")
    if not isinstance(respuesta, str) or not respuesta.strip():
        suelto = datos.get("texto")
        if isinstance(suelto, str) and suelto.strip():
            datos["respuesta_texto"] = suelto.strip()
            datos.pop("texto", None)
    return validar_salida_conversacional(datos)


def _validar(datos: Any, esquema: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(datos, dict):
        raise EsquemaError("la salida no es un objeto JSON")
    try:
        jsonschema.Draft202012Validator(esquema).validate(datos)
    except jsonschema.ValidationError as exc:
        ruta = ".".join(str(parte) for parte in exc.absolute_path) or "raíz"
        raise EsquemaError(f"{ruta}: {exc.message}") from exc
    return datos


def _texto_modelo(contenido: Any) -> str:
    if isinstance(contenido, str):
        return contenido.strip()
    if isinstance(contenido, list):
        partes: list[str] = []
        for parte in contenido:
            if isinstance(parte, dict):
                partes.append(str(parte.get("text", "")))
            else:
                partes.append(str(parte))
        return "".join(partes).strip()
    return ""


def _sin_cerca(texto: str) -> str:
    if not texto.startswith("```"):
        return texto.strip()
    lineas = texto.splitlines()
    lineas = lineas[1:]
    if lineas and lineas[-1].strip().startswith("```"):
        lineas = lineas[:-1]
    return "\n".join(lineas).strip()


def _objeto_json(texto: str) -> dict[str, Any] | None:
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError:
        return None
    if isinstance(datos, dict):
        return datos
    return None


__all__ = [
    "RUTA_ESQUEMA",
    "RUTA_ESQUEMA_CONVERSACIONAL",
    "EsquemaError",
    "cargar_esquema_conversacional",
    "cargar_esquema_salida",
    "interpretar_salida_conversacional",
    "validar_salida",
    "validar_salida_conversacional",
]
