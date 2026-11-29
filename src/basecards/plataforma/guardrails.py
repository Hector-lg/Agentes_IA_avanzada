"""Guardrails puros del loop ReAct (Manual §3.6.2, RP-10).

Las decisiones que tienen que cumplirse siempre viven aquí, como funciones
sin I/O: antirrepetición, tope de pasos, presupuesto de contexto y los
avisos que el grafo le devuelve al modelo. El prompt solo explica la razón;
obligar es trabajo de estas funciones y de las aristas del grafo.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

#: vueltas de herramientas permitidas antes de cerrar con evidencia insuficiente.
TOPE_PASOS_DEFECTO = 8
#: reintentos de validación de salida antes de pedir revisión humana.
MAX_REINTENTOS_VALIDACION = 2
#: caracteres guardados en ``llamadas[].resultado``; el ``ToolMessage`` va completo.
MAX_RESULTADO_LLAMADA = 500

MOTIVO_OK = "ok"
MOTIVO_EVIDENCIA_INSUFICIENTE = "evidencia_insuficiente"
MOTIVO_PRESUPUESTO_CONTEXTO = "presupuesto_contexto"
MOTIVO_SIN_EVIDENCIA = "sin_evidencia"
MOTIVO_SALIDA_INVALIDA = "salida_invalida"

AVISO_LLAMADA_REPETIDA = (
    "No ejecuté {herramienta} con estos argumentos porque ya hubo una llamada igual. "
    "Repetirla no aporta evidencia nueva: usa el resultado anterior o pide datos distintos."
)
AVISO_ERROR_HERRAMIENTA = (
    "La herramienta {herramienta} falló ({tipo}: {detalle}). "
    "El grafo sigue en marcha: corrige los argumentos o elige otra herramienta."
)
AVISO_SIN_EVIDENCIA = (
    "Cerraste sin llamar ninguna herramienta. "
    "Llama una antes de afirmar algo: no conoces este cubo de memoria "
    "y la evidencia tiene que salir de una herramienta."
)
AVISO_SALIDA_INVALIDA = (
    "La salida no pasó la validación. "
    "Corrígela con el error indicado: el esquema es el contrato de la respuesta."
)


def clave_llamada(nombre: str, argumentos: dict[str, Any] | None) -> str:
    """Clave de herramienta + argumentos, independiente del orden de las claves."""
    normalizados = json.dumps(
        argumentos or {},
        sort_keys=True,
        ensure_ascii=False,
        default=str,
        separators=(",", ":"),
    )
    return f"{nombre}\n{normalizados}"


def excede_tope(pasos_usados: int, max_pasos: int) -> bool:
    """``pasos_usados >= max_pasos`` cierra con evidencia insuficiente."""
    return pasos_usados >= max_pasos


def excede_presupuesto(tokens_leidos: int, num_ctx: int, umbral: float) -> bool:
    """Indica si los tokens leídos superan ``umbral`` veces ``num_ctx``.

    El corte es estricto (``>``): estar exactamente en el 80 % todavía cabe.
    Sin ventana configurada no hay contra qué comparar y no se dispara.
    """
    if num_ctx <= 0:
        return False
    return tokens_leidos > umbral * num_ctx


def historial_no_cabe(texto: str, num_ctx: int) -> bool:
    """Estima tokens como ``len(texto) // 4`` y los compara con la ventana entera.

    Sirve después de resumir: si el historial compactado sigue por encima de
    ``LLM_NUM_CTX``, el grafo cierra en lugar de llamar otra vez al modelo.
    """
    if num_ctx <= 0:
        return False
    return (len(texto) // 4) > num_ctx


def recortar_resultado(texto: str, limite: int = MAX_RESULTADO_LLAMADA) -> str:
    """Recorta el resultado que se guarda en ``llamadas`` (no el que ve el modelo)."""
    if len(texto) <= limite:
        return texto
    return texto[: limite - 3] + "..."


def texto_mensaje(mensaje: Any) -> str:
    """Texto plano de un mensaje, para resumir y para estimar si el historial cabe."""
    contenido = getattr(mensaje, "content", "")
    if isinstance(contenido, str):
        texto = contenido
    elif isinstance(contenido, list):
        partes: list[str] = []
        for bloque in contenido:
            if isinstance(bloque, str):
                partes.append(bloque)
            elif isinstance(bloque, dict):
                partes.append(str(bloque.get("text", "")))
            else:
                partes.append(str(bloque))
        texto = "".join(partes)
    else:
        texto = str(contenido or "")
    if texto:
        return texto
    llamadas = getattr(mensaje, "tool_calls", None) or []
    nombres = [
        item.get("name", "") for item in llamadas if isinstance(item, dict) and item.get("name")
    ]
    if nombres:
        return "[llamadas: " + ", ".join(nombres) + "]"
    return ""


def texto_historial(mensajes: Sequence[Any]) -> str:
    """Une el texto de los mensajes con saltos de línea."""
    return "\n".join(texto_mensaje(mensaje) for mensaje in mensajes)
