"""Nodo Reporte: redacta el JSON y el memo con marcadores, sin cifras literales.

Reutiliza ``parsear`` y ``contiene_cifras_literales`` de presentaciones. No
sustituye los marcadores ni recalcula ``confianza``: eso es el nodo Cierre
(issue 11).
"""

from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from basecards.copiloto.esquema import (
    EsquemaError,
    interpretar_salida_conversacional,
    validar_salida,
)
from basecards.copiloto.estado import EstadoCopiloto, contexto_de_negocio
from basecards.copiloto.nodos.triage import LLMInvocable, NodoEstado
from basecards.copiloto.prompts import PROMPT_REPORTE, PROMPT_REPORTE_EXPLORACION
from basecards.plataforma.llm import leer_tokens
from basecards.presentaciones.marcadores import MarcadorError, contiene_cifras_literales, parsear

#: Intentos totales: el primero y una reescritura si el memo trae un número literal
#: o el JSON no cumple el esquema (RB-04, igual que ``redactar_seccion``).
MAX_INTENTOS = 2

_AVISO_CIFRA = (
    "borrador_memo contiene un número literal. "
    "Reescríbelo con marcadores {{m.<metrica>.<cohorte>.MOB<n>|<formato>}} "
    "y sin cifras de negocio fuera de esos marcadores."
)


class ReporteError(Exception):
    """El reporte no produjo un JSON válido sin cifras literales."""

    codigo = "E-COP-002"

    def __init__(self, mensaje: str) -> None:
        super().__init__(f"{self.codigo}: {mensaje}")
        self.mensaje = mensaje


def _contenido(respuesta: Any) -> Any:
    return getattr(respuesta, "content", respuesta)


def _texto(contenido: Any) -> str:
    if isinstance(contenido, list):
        partes: list[str] = []
        for parte in contenido:
            if isinstance(parte, dict):
                partes.append(str(parte.get("text", "")))
            else:
                partes.append(str(parte))
        return "".join(partes).strip()
    if isinstance(contenido, str):
        return contenido.strip()
    return ""


def _como_objeto(respuesta: Any) -> dict[str, Any]:
    contenido = _contenido(respuesta)
    if isinstance(contenido, dict):
        return contenido
    texto = _texto(contenido)
    if not texto:
        raise ReporteError("el LLM devolvió una respuesta vacía")
    if texto.startswith("```"):
        lineas = texto.splitlines()
        lineas = lineas[1:]
        if lineas and lineas[-1].strip().startswith("```"):
            lineas = lineas[:-1]
        texto = "\n".join(lineas).strip()
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError as exc:
        raise ReporteError("la respuesta no es JSON") from exc
    if not isinstance(datos, dict):
        raise ReporteError("la respuesta no es un objeto JSON")
    return datos


def error_memo(texto: Any) -> str | None:
    """Devuelve el motivo de rechazo del memo, o ``None`` si los marcadores cuadran.

    Un marcador mal formado y un número fuera de marcador se rechazan por la
    misma razón: la cifra tiene que salir del código, no del modelo.
    """
    if not isinstance(texto, str):
        return "borrador_memo debe ser texto"
    try:
        parsear(texto)
    except MarcadorError as exc:
        return exc.mensaje
    if contiene_cifras_literales(texto):
        return _AVISO_CIFRA
    return None


def _mensajes_exploracion(estado: EstadoCopiloto, feedback: str | None) -> list[Any]:
    paquete = {
        "pregunta": estado.get("entrada", ""),
        "contexto": contexto_de_negocio(estado.get("contexto")),
        "triage": estado.get("triage") or {},
        "llamadas": estado.get("llamadas") or [],
        "evidencia": estado.get("evidencia") or [],
    }
    solicitud = (
        "Redacta el panorama del cubo en texto.\n"
        f'<datos fuente="analisis">\n{json.dumps(paquete, ensure_ascii=False)}\n</datos>'
    )
    if feedback:
        solicitud += (
            f"\nLa respuesta anterior falló este control: {feedback}. "
            "Reescríbela con respuesta_texto, sin nivel_riesgo ni accion_sugerida."
        )
    return [SystemMessage(content=PROMPT_REPORTE_EXPLORACION), HumanMessage(content=solicitud)]


def _prosa_util(texto: str) -> str:
    """Markdown suelto que sí se puede publicar. Un JSON fallido no se muestra."""
    limpio = texto.strip()
    if limpio.startswith("```"):
        lineas = limpio.splitlines()
        lineas = lineas[1:]
        if lineas and lineas[-1].strip().startswith("```"):
            lineas = lineas[:-1]
        limpio = "\n".join(lineas).strip()
    if not limpio or limpio[0] in "{[":
        return ""
    return limpio


def _redactar_exploracion(
    llm: LLMInvocable, num_ctx: int, estado: EstadoCopiloto
) -> dict[str, Any]:
    """JSON ligero o Markdown. Si se agotan los intentos, publica el texto que haya."""
    feedback: str | None = None
    ultimo = "salida vacía"
    ultima_prosa = ""
    for intento in range(MAX_INTENTOS):
        try:
            respuesta = llm.invoke(
                _mensajes_exploracion(estado, feedback), options={"num_ctx": num_ctx}
            )
            prosa = _texto(_contenido(respuesta))
            if prosa:
                ultima_prosa = prosa
            datos = interpretar_salida_conversacional(
                _contenido(respuesta), tipo="exploracion_cubo"
            )
            actualizacion: dict[str, Any] = {
                "salida": datos,
                "requiere_revision_humana": False,
            }
            tokens = leer_tokens(respuesta)
            if tokens is not None:
                actualizacion["tokens_leidos"] = tokens
            return actualizacion
        except EsquemaError as exc:
            ultimo = exc.mensaje
        except Exception as exc:  # noqa: BLE001
            ultimo = f"fallo controlado del LLM: {type(exc).__name__}: {exc}"
        feedback = ultimo
        if intento == MAX_INTENTOS - 1:
            break
    texto = _prosa_util(ultima_prosa) or (
        "No alcancé a resumir el cubo. Puedes pedir los cortes o las cosechas disponibles."
    )
    return {
        "salida": {"tipo": "exploracion_cubo", "respuesta_texto": texto},
        "requiere_revision_humana": False,
    }


def _mensajes(estado: EstadoCopiloto, feedback: str | None) -> list[Any]:
    paquete = {
        "pregunta": estado.get("entrada", ""),
        "contexto": contexto_de_negocio(estado.get("contexto")),
        "triage": estado.get("triage") or {},
        "llamadas": estado.get("llamadas") or [],
        "evidencia": estado.get("evidencia") or [],
    }
    solicitud = (
        "Redacta el JSON de salida y el borrador de memo.\n"
        f'<datos fuente="analisis">\n{json.dumps(paquete, ensure_ascii=False)}\n</datos>'
    )
    if feedback:
        solicitud += (
            f"\nLa respuesta anterior falló este control: {feedback}. "
            "Reescríbela completa, con el JSON del esquema y sin repetir el error."
        )
    return [SystemMessage(content=PROMPT_REPORTE), HumanMessage(content=solicitud)]


def nodo_reporte(llm: LLMInvocable, num_ctx: int) -> NodoEstado:
    """Devuelve el nodo que escribe ``salida`` a partir de la evidencia ya reunida.

    No llama herramientas. ``requiere_revision_humana`` del estado no se toca:
    el booleano que venga en el JSON es referencia del modelo hasta el Cierre.
    """

    def _nodo(estado: EstadoCopiloto) -> dict[str, Any]:
        if (estado.get("triage") or {}).get("tipo") == "exploracion_cubo":
            return _redactar_exploracion(llm, num_ctx, estado)
        feedback: str | None = None
        ultimo = "salida vacía"
        for intento in range(MAX_INTENTOS):
            try:
                respuesta = llm.invoke(_mensajes(estado, feedback), options={"num_ctx": num_ctx})
                datos = _como_objeto(respuesta)
                try:
                    validar_salida(datos)
                except EsquemaError as exc:
                    ultimo = exc.mensaje
                    feedback = ultimo
                    continue
                error = error_memo(datos.get("borrador_memo"))
                if error is None:
                    actualizacion: dict[str, Any] = {"salida": datos}
                    tokens = leer_tokens(respuesta)
                    if tokens is not None:
                        actualizacion["tokens_leidos"] = tokens
                    return actualizacion
                ultimo = error
            except ReporteError as exc:
                ultimo = exc.mensaje
            except Exception as exc:  # noqa: BLE001
                ultimo = f"fallo controlado del LLM: {type(exc).__name__}: {exc}"
            feedback = ultimo
            if intento == MAX_INTENTOS - 1:
                break
        raise ReporteError(
            f"el reporte no cumplió el contrato tras {MAX_INTENTOS} intentos: {ultimo}"
        )

    return _nodo


__all__ = [
    "MAX_INTENTOS",
    "ReporteError",
    "error_memo",
    "nodo_reporte",
]
