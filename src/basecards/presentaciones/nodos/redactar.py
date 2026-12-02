"""Nodo LLM para redactar una sección con marcadores y sin cifras literales."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from langchain_core.messages import HumanMessage, SystemMessage

from basecards.presentaciones.marcadores import (
    cifras_literales,
    parsear,
)


class LLMInvocable(Protocol):
    """Subconjunto de ChatOllama usado por el nodo y por las pruebas."""

    def invoke(self, messages: list[Any], **kwargs: Any) -> Any: ...


class RedaccionError(Exception):
    """Error de dominio de redacción."""

    codigo = "E-RED-002"

    def __init__(self, mensaje: str) -> None:
        super().__init__(f"{self.codigo}: {mensaje}")
        self.mensaje = mensaje


def _contenido(respuesta: Any) -> str:
    contenido = getattr(respuesta, "content", respuesta)
    if isinstance(contenido, list):
        contenido = "".join(
            parte.get("text", "") if isinstance(parte, Mapping) else str(parte)
            for parte in contenido
        )
    if not isinstance(contenido, str) or not contenido.strip():
        raise RedaccionError("el LLM devolvió una respuesta vacía")
    return contenido.strip()


# Formas de salida por tipo de sección: (máximo de líneas, máximo de palabras por línea).
LIMITES = {"titulo": (1, 22), "vinetas": (3, 40), "analisis": (4, 35), "libre": (None, None)}
_FORMAS = {
    "titulo": (
        "Escribe UNA sola oración de máximo 15 palabras que sea el título de la diapositiva "
        "y diga el hallazgo. No expliques nada más."
    ),
    "vinetas": (
        "Escribe exactamente 3 viñetas, una por línea, de 20 a 35 palabras cada una. "
        "Cada viñeta da un hallazgo: qué pasa, contra qué se compara y por qué importa. "
        "Sin encabezados ni introducción."
    ),
    "analisis": (
        "Escribe exactamente 4 líneas. La primera es el título: una oración de máximo "
        "15 palabras con el hallazgo principal. Las otras 3 explican la gráfica o tabla, "
        "de 15 a 30 palabras cada una: qué se ve, cómo se compara (contra lo esperado, "
        "entre momentos o entre grupos) y qué implica. Sin encabezados."
    ),
    "libre": "Escribe un texto breve, accionable y compatible con una diapositiva.",
}
MAX_TOKENS = 700
TEMPERATURA = 0.1


def _limpiar(texto: str) -> str:
    """Quita adornos de Markdown y numeración; deja una idea por línea."""
    lineas = []
    for linea in texto.splitlines():
        linea = re.sub(r"^\s*(?:#{1,6}|[-*•]|\d+[.)])\s+", "", linea)
        linea = linea.replace("**", "").replace("`", "").strip().strip('"')
        if linea:
            lineas.append(linea)
    return "\n".join(lineas)


def _validar(
    texto: str,
    forma: str,
    disponibles: Mapping[str, Any],
    etiquetas: Sequence[str],
    permite_marcadores: bool,
) -> str | None:
    try:
        marcadores = parsear(texto)
    except Exception as exc:  # noqa: BLE001
        return str(exc)
    if marcadores and not permite_marcadores:
        return "esta sección no admite marcadores ni cifras"
    inventados = [m.texto for m in marcadores if m.texto not in disponibles]
    if inventados:
        return f"el marcador {inventados[0]} no está en la lista disponible"
    sin_nombres = texto
    for etiqueta in sorted(etiquetas, key=len, reverse=True):
        if any(caracter.isalpha() for caracter in etiqueta):
            sin_nombres = sin_nombres.replace(etiqueta, " ")
    sueltas = cifras_literales(sin_nombres)
    if sueltas:
        # Se le dice al LLM cuáles fueron para que el segundo intento las quite.
        return (
            "la respuesta contiene cifras literales fuera de marcadores "
            f"({', '.join(dict.fromkeys(sueltas))}); no escribas ningún número, ni cantidades "
            "de meses, cuentas o cosechas: usa un marcador de la lista o palabras como "
            "'varios', 'pocos' o 'la mayoría'"
        )
    max_lineas, max_palabras = LIMITES[forma]
    lineas = texto.splitlines()
    if max_lineas is not None and len(lineas) > max_lineas:
        return f"hay {len(lineas)} líneas; el máximo es {max_lineas}"
    if forma == "analisis" and len(lineas) < 2:
        return "faltan las líneas que explican la gráfica o tabla"
    if max_palabras is not None and any(len(linea.split()) > max_palabras for linea in lineas):
        return f"una línea supera {max_palabras} palabras; acórtala"
    return None


def _mensajes(
    objetivo: str,
    resumen_metricas: Mapping[str, Any],
    feedback: str | None = None,
    *,
    forma: str = "libre",
    hechos: Sequence[str] = (),
    permite_marcadores: bool = True,
) -> list[Any]:
    sistema = (
        "Redactas diapositivas ejecutivas de riesgo de tarjetas de crédito (Base Cards). "
        "Devuelve únicamente texto en español, sin JSON, sin Markdown y sin encabezados. "
        "Nunca escribas cifras de negocio: usa exclusivamente los marcadores {{m.*}} de la "
        "lista, copiados exactos. Puedes escribir MOB, fechas y nombres de estrategias. "
        "Usa solo los datos entregados: no inventes metas, benchmarks, presupuestos, "
        "umbrales ni causas. Si no hay datos para algo que pide el objetivo, omítelo. "
        "No compares una tasa con un importe. Escribe los nombres de estrategias completos. "
        "Llama a cada indicador por su nombre: la tasa NCL no es un importe de pérdida. "
        "Si dos valores son casi iguales, dilo en lugar de destacar a uno. "
        "Over30 es la proporción de cuentas con más de 30 días de atraso. "
        "NCL es la pérdida neta por incumplimiento sobre el saldo. MOB son los meses desde "
        "la apertura de la cuenta."
    )
    datos = "\n".join(f"{clave} → {valor}" for clave, valor in resumen_metricas.items())
    solicitud = f"Objetivo de la sección:\n{objetivo}\n\n"
    if permite_marcadores:
        solicitud += f"Marcadores disponibles (marcador → qué es y su valor):\n{datos}\n\n"
    else:
        solicitud += "Esta sección no lleva cifras ni marcadores.\n\n"
    if hechos:
        solicitud += "Hechos ya calculados:\n" + "\n".join(f"- {h}" for h in hechos) + "\n\n"
    solicitud += _FORMAS[forma]
    if feedback:
        solicitud += (
            f"\nLa respuesta anterior falló este control: {feedback}. Reescribe sin repetirlo."
        )
    return [SystemMessage(content=sistema), HumanMessage(content=solicitud)]


def redactar_seccion(
    objetivo: str,
    resumen_metricas: Mapping[str, Any],
    *,
    llm: LLMInvocable,
    num_ctx: int,
    max_intentos: int = 2,
    forma: str = "libre",
    hechos: Sequence[str] = (),
    etiquetas: Sequence[str] = (),
    permite_marcadores: bool = True,
) -> str:
    """Redacta una sección y reintenta como máximo una vez.

    ``num_ctx`` se envía explícitamente en cada llamada mediante ``options``,
    que es el contrato real de ``ChatOllama._chat_params`` en la versión fijada.
    ``options`` reemplaza a las del modelo, así que también lleva la temperatura y
    el tope de tokens. El razonamiento se apaga: solo alarga la respuesta.
    """
    if max_intentos != 2:
        raise ValueError("RB-04 exige exactamente dos intentos máximos")
    feedback: str | None = None
    for intento in range(max_intentos):
        try:
            respuesta = llm.invoke(
                _mensajes(
                    objetivo,
                    resumen_metricas,
                    feedback,
                    forma=forma,
                    hechos=hechos,
                    permite_marcadores=permite_marcadores,
                ),
                options={
                    "num_ctx": num_ctx,
                    "num_predict": MAX_TOKENS,
                    "temperature": TEMPERATURA,
                },
                reasoning=False,
            )
            texto = _limpiar(_contenido(respuesta))
            error = _validar(texto, forma, resumen_metricas, etiquetas, permite_marcadores)
            if error is None and texto:
                return texto
            feedback = error or "la respuesta quedó vacía"
        except RedaccionError as exc:
            feedback = exc.mensaje
        except Exception as exc:  # noqa: BLE001
            feedback = f"fallo controlado del LLM: {type(exc).__name__}: {exc}"
        if intento == max_intentos - 1:
            break
    raise RedaccionError(
        f"la sección no pudo cumplir el contrato tras {max_intentos} intentos: {feedback}"
    )


__all__ = ["LLMInvocable", "RedaccionError", "redactar_seccion"]
