"""Nodo Triage: clasifica la pregunta y corta solo lo ajeno al negocio.

``fuera_de_alcance`` termina en un texto fijo, sin herramientas.
``consulta_general_o_ayuda`` responde en texto, también sin herramientas.
``exploracion_cubo`` y el dictamen (riesgo, rentabilidad, comparación) siguen
a Análisis. ``ruta_tras_triage`` es el corte que usa el grafo.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any, Literal, Protocol

import jsonschema
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from basecards.copiloto.esquema import interpretar_salida_conversacional
from basecards.copiloto.estado import EstadoCopiloto, contexto_de_negocio
from basecards.copiloto.prompts import PROMPT_AYUDA, PROMPT_TRIAGE
from basecards.plataforma.llm import leer_tokens

#: Intentos totales: el primero y una reescritura si el JSON no cumple.
MAX_INTENTOS = 2

ESQUEMA_TRIAGE: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["tipo", "cohortes", "filtros"],
    "properties": {
        "tipo": {
            "enum": [
                "riesgo",
                "rentabilidad",
                "comparacion",
                "exploracion_cubo",
                "consulta_general_o_ayuda",
                "fuera_de_alcance",
            ]
        },
        "cohortes": {"type": "array", "items": {"type": "string"}},
        "filtros": {"type": "object"},
    },
}

TIPOS_ANALISIS = frozenset({"riesgo", "rentabilidad", "comparacion", "exploracion_cubo"})
TIPO_AYUDA = "consulta_general_o_ayuda"

TEXTO_FUERA_DE_ALCANCE = (
    "Esta pregunta está fuera del alcance del Copiloto de Riesgo y Rentabilidad. "
    "Puedo ayudarte con un panorama del cubo, con conceptos de riesgo y rentabilidad, "
    "o con un dictamen y la comparación de estrategias de las cohortes de Base Cards."
)

TEXTO_AYUDA_RESPALDO = (
    "Puedo ayudarte a leer el cubo de Base Cards, a comparar estrategias "
    "y a explicar conceptos de riesgo y rentabilidad. "
    "Pídeme un panorama del cubo o un dictamen de una cosecha."
)

RutaTriage = Literal["fuera_de_alcance", "ayuda", "analisis"]
NodoEstado = Callable[[EstadoCopiloto], dict[str, Any]]


class LLMInvocable(Protocol):
    """Subconjunto de ChatOllama usado por el nodo y por las pruebas."""

    def invoke(self, messages: list[Any], **kwargs: Any) -> Any: ...


class TriageError(Exception):
    """El triage no produjo un JSON válido."""

    codigo = "E-COP-001"

    def __init__(self, mensaje: str) -> None:
        super().__init__(f"{self.codigo}: {mensaje}")
        self.mensaje = mensaje


def _contenido(respuesta: Any) -> Any:
    return getattr(respuesta, "content", respuesta)


def _texto(contenido: Any) -> str:
    if isinstance(contenido, list):
        partes: list[str] = []
        for parte in contenido:
            if isinstance(parte, Mapping):
                partes.append(str(parte.get("text", "")))
            else:
                partes.append(str(parte))
        return "".join(partes).strip()
    if isinstance(contenido, str):
        return contenido.strip()
    return ""


def _como_objeto(respuesta: Any) -> dict[str, Any]:
    """Acepta un dict ya parseado o un JSON en texto, con o sin cerca markdown."""
    contenido = _contenido(respuesta)
    if isinstance(contenido, dict):
        return contenido
    texto = _texto(contenido)
    if not texto:
        raise TriageError("el LLM devolvió una respuesta vacía")
    if texto.startswith("```"):
        lineas = texto.splitlines()
        lineas = lineas[1:]
        if lineas and lineas[-1].strip().startswith("```"):
            lineas = lineas[:-1]
        texto = "\n".join(lineas).strip()
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError as exc:
        raise TriageError("la respuesta no es JSON") from exc
    if not isinstance(datos, dict):
        raise TriageError("la respuesta no es un objeto JSON")
    return datos


_PANORAMA = re.compile(
    r"(overview|panorama|comportamiento general|del cubo|el cubo|"
    r"qu[eé]\s+(cortes|cosechas|estrategias|canales).{0,40}(hay|disponib)|"
    r"(cortes|cosechas).{0,24}disponib)",
    re.IGNORECASE,
)
_COMPARACION = re.compile(r"\b(compara|comparaci[oó]n|champion|challenger)\b", re.IGNORECASE)
_RENTABILIDAD = re.compile(r"\b(rentabilidad|margen)\b", re.IGNORECASE)
_RIESGO = re.compile(r"\briesgo\b", re.IGNORECASE)
_VINTAGE = re.compile(r"\b20\d{4}\b")
_CONCEPTO = re.compile(
    r"(cosecha|\bmob\b|cohorte|riesgo|rentabilidad|estrategia|\bncl\b|margen|cartera|"
    r"qu[eé]\s+puedes|c[oó]mo\s+(te\s+uso|funciona)|qu[eé]\s+es\b)",
    re.IGNORECASE,
)


def _reclasificar(pregunta: str, datos: dict[str, Any]) -> dict[str, Any]:
    """Si el modelo dice fuera de alcance pero la pregunta es del negocio, la rescata.

    Un modelo chico sigue eligiendo ``fuera_de_alcance`` para conceptos como
    cosecha o MOB. El grafo no debe cortar esas preguntas con el texto fijo.
    """
    if datos.get("tipo") != "fuera_de_alcance":
        return datos
    texto = pregunta or ""
    corregido = dict(datos)
    dictamen = bool(_VINTAGE.search(texto)) and bool(
        _RIESGO.search(texto) or _RENTABILIDAD.search(texto) or _COMPARACION.search(texto)
    )
    if _PANORAMA.search(texto) and not dictamen:
        corregido["tipo"] = "exploracion_cubo"
    elif _COMPARACION.search(texto):
        corregido["tipo"] = "comparacion"
    elif _VINTAGE.search(texto) and _RENTABILIDAD.search(texto) and not _RIESGO.search(texto):
        corregido["tipo"] = "rentabilidad"
    elif _VINTAGE.search(texto) and _RIESGO.search(texto):
        corregido["tipo"] = "riesgo"
    elif _CONCEPTO.search(texto):
        corregido["tipo"] = TIPO_AYUDA
    else:
        return datos
    return corregido


def _completar_triage(datos: dict[str, Any]) -> dict[str, Any]:
    """Rellena cohortes y filtros vacíos: en exploración y ayuda no son obligatorios."""
    completo = dict(datos)
    if completo.get("cohortes") is None:
        completo["cohortes"] = []
    if completo.get("filtros") is None:
        completo["filtros"] = {}
    return completo


def _validar_triage(datos: dict[str, Any]) -> str | None:
    try:
        jsonschema.Draft202012Validator(ESQUEMA_TRIAGE).validate(datos)
    except jsonschema.ValidationError as exc:
        ruta = ".".join(str(parte) for parte in exc.absolute_path) or "raíz"
        return f"{ruta}: {exc.message}"
    return None


def _mensajes(estado: EstadoCopiloto, feedback: str | None) -> list[Any]:
    contexto = contexto_de_negocio(estado.get("contexto"))
    solicitud = (
        "Clasifica la pregunta.\n"
        f'<datos fuente="pregunta">\n{estado.get("entrada", "")}\n</datos>\n'
        f'<datos fuente="contexto">\n{json.dumps(contexto, ensure_ascii=False)}\n</datos>\n'
        f'<datos fuente="esquema">\n{json.dumps(ESQUEMA_TRIAGE, ensure_ascii=False)}\n</datos>'
    )
    if feedback:
        solicitud += (
            f"\nLa respuesta anterior falló este control: {feedback}. "
            "Reescríbela solo con el JSON del esquema."
        )
    return [SystemMessage(content=PROMPT_TRIAGE), HumanMessage(content=solicitud)]


def nodo_triage(llm: LLMInvocable, num_ctx: int) -> NodoEstado:
    """Devuelve el nodo que clasifica ``entrada`` y guarda ``triage``.

    ``num_ctx`` viaja en cada ``invoke``. Quien arme el modelo en runtime lo
    crea con ``crear_chat_model(formato=ESQUEMA_TRIAGE)`` para que Ollama
    fuerce el JSON. Las pruebas inyectan un LLM falso.
    """

    def _nodo(estado: EstadoCopiloto) -> dict[str, Any]:
        feedback: str | None = None
        ultimo = "salida vacía"
        for intento in range(MAX_INTENTOS):
            try:
                respuesta = llm.invoke(_mensajes(estado, feedback), options={"num_ctx": num_ctx})
                datos = _reclasificar(
                    str(estado.get("entrada") or ""),
                    _completar_triage(_como_objeto(respuesta)),
                )
                error = _validar_triage(datos)
                if error is None:
                    actualizacion: dict[str, Any] = {"triage": datos}
                    tokens = leer_tokens(respuesta)
                    if tokens is not None:
                        actualizacion["tokens_leidos"] = tokens
                    return actualizacion
                ultimo = error
            except TriageError as exc:
                ultimo = exc.mensaje
            except Exception as exc:  # noqa: BLE001
                ultimo = f"fallo controlado del LLM: {type(exc).__name__}: {exc}"
            feedback = ultimo
            if intento == MAX_INTENTOS - 1:
                break
        raise TriageError(f"el triage no cumplió el esquema tras {MAX_INTENTOS} intentos: {ultimo}")

    return _nodo


def ruta_tras_triage(estado: EstadoCopiloto) -> RutaTriage:
    """Manda el dictamen y la exploración al análisis, y la ayuda a texto.

    Cualquier otro valor, incluido uno ausente, toma la salida fija: así una
    clasificación inesperada no dispara herramientas.
    """
    tipo = (estado.get("triage") or {}).get("tipo")
    if tipo == TIPO_AYUDA:
        return "ayuda"
    if tipo in TIPOS_ANALISIS:
        return "analisis"
    return "fuera_de_alcance"


def nodo_ayuda(llm: LLMInvocable, num_ctx: int) -> NodoEstado:
    """Responde capacidades y conceptos sin cubo y sin revisión humana.

    Un solo ``invoke``. Si el modelo devuelve Markdown, se envuelve. Si no
    hay texto usable, queda un respaldo: la ruta no debe tumbar la corrida.
    """

    def _nodo(estado: EstadoCopiloto) -> dict[str, Any]:
        contexto = contexto_de_negocio(estado.get("contexto"))
        solicitud = (
            "Responde la pregunta del analista.\n"
            f'<datos fuente="pregunta">\n{estado.get("entrada", "")}\n</datos>\n'
            f'<datos fuente="contexto">\n{json.dumps(contexto, ensure_ascii=False)}\n</datos>'
        )
        try:
            respuesta = llm.invoke(
                [SystemMessage(content=PROMPT_AYUDA), HumanMessage(content=solicitud)],
                options={"num_ctx": num_ctx},
            )
            datos = interpretar_salida_conversacional(_contenido(respuesta), tipo=TIPO_AYUDA)
        except Exception:  # noqa: BLE001 - la ayuda no bloquea la corrida
            datos = {"tipo": TIPO_AYUDA, "respuesta_texto": TEXTO_AYUDA_RESPALDO}
            respuesta = None
        actualizacion: dict[str, Any] = {
            "salida": datos,
            "requiere_revision_humana": False,
        }
        if respuesta is not None:
            tokens = leer_tokens(respuesta)
            if tokens is not None:
                actualizacion["tokens_leidos"] = tokens
        return actualizacion

    return _nodo


def nodo_fuera_de_alcance(_estado: EstadoCopiloto) -> dict[str, Any]:
    """Respuesta fija. No llama al modelo ni a herramientas."""
    return {
        "salida": {"texto": TEXTO_FUERA_DE_ALCANCE, "tipo": "fuera_de_alcance"},
        "requiere_revision_humana": False,
    }


def construir_tramo_triage(
    llm: LLMInvocable,
    num_ctx: int,
    nodo_analisis: NodoEstado,
) -> CompiledStateGraph:
    """Compila ``START → triage → fuera_de_alcance | ayuda | analisis → END``.

    ``nodo_analisis`` lo inyecta el llamador. En las pruebas es un espía que
    no debe ejecutarse cuando el tipo es ``fuera_de_alcance`` o ayuda.
    Este tramo no es el grafo final del Copiloto.
    """
    grafo = StateGraph(EstadoCopiloto)
    grafo.add_node("triage", nodo_triage(llm, num_ctx))
    grafo.add_node("fuera_de_alcance", nodo_fuera_de_alcance)
    grafo.add_node("ayuda", nodo_ayuda(llm, num_ctx))
    grafo.add_node("analisis", nodo_analisis)
    grafo.add_edge(START, "triage")
    grafo.add_conditional_edges(
        "triage",
        ruta_tras_triage,
        {
            "fuera_de_alcance": "fuera_de_alcance",
            "ayuda": "ayuda",
            "analisis": "analisis",
        },
    )
    grafo.add_edge("fuera_de_alcance", END)
    grafo.add_edge("ayuda", END)
    grafo.add_edge("analisis", END)
    return grafo.compile()


__all__ = [
    "ESQUEMA_TRIAGE",
    "MAX_INTENTOS",
    "TEXTO_AYUDA_RESPALDO",
    "TEXTO_FUERA_DE_ALCANCE",
    "TIPOS_ANALISIS",
    "TIPO_AYUDA",
    "LLMInvocable",
    "NodoEstado",
    "RutaTriage",
    "TriageError",
    "construir_tramo_triage",
    "nodo_ayuda",
    "nodo_fuera_de_alcance",
    "nodo_triage",
    "ruta_tras_triage",
]
