"""StateGraph reutilizable del loop ReAct (Manual §3.6.1 y §3.6.2).

Cada agente (Análisis del Copiloto, ``diagnosticar``, ``redactar_seccion``)
recibe el mismo grafo y aporta su cliente LLM, sus herramientas y su
validador de cierre. El orden de los pasos es fijo: el modelo no decide si
se salta una etapa.

Reglas aplicadas:

- RP-02 / ADR-01: ``StateGraph`` explícito, no el agente prefabricado.
- RP-10: tope de pasos, antirrepetición, cierre sin evidencia, presupuesto
  de contexto y validación de salida viven en nodos y aristas.
- La identidad (``user_id``, ``roles``, ``area``) viaja en
  ``config["configurable"]`` y se reenvía a las herramientas; nunca se copia
  a los argumentos que elige el modelo.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Sequence
from typing import Any, Literal

from langchain_core.messages import HumanMessage, RemoveMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import REMOVE_ALL_MESSAGES
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from basecards.plataforma.config import Settings, obtener_settings
from basecards.plataforma.contexto import RunContext, thread_id
from basecards.plataforma.estado import EstadoReAct, ResultadoValidacion
from basecards.plataforma.guardrails import (
    AVISO_ERROR_HERRAMIENTA,
    AVISO_LLAMADA_REPETIDA,
    AVISO_SALIDA_INVALIDA,
    AVISO_SIN_EVIDENCIA,
    MAX_REINTENTOS_VALIDACION,
    MOTIVO_EVIDENCIA_INSUFICIENTE,
    MOTIVO_OK,
    MOTIVO_PRESUPUESTO_CONTEXTO,
    MOTIVO_SALIDA_INVALIDA,
    MOTIVO_SIN_EVIDENCIA,
    clave_llamada,
    excede_presupuesto,
    excede_tope,
    historial_no_cabe,
    recortar_resultado,
    texto_historial,
)
from basecards.plataforma.llm import leer_tokens

#: Firma del validador que cada agente inyecta en el cierre.
ValidadorCierre = Callable[[dict[str, Any], EstadoReAct], ResultadoValidacion]

RutaDecision = Literal["herramientas", "resumir", "sin_evidencia", "cierre"]
RutaTrasResumen = Literal["herramientas", "llm", "cierre"]

_RESUMEN_SIN_MEDIO = "Resumen del historial anterior: no había mensajes intermedios que compactar."
_RESUMEN_CON_MEDIO = (
    "Resumen del historial anterior (se compactó porque la ventana de contexto iba llena): "
)


def config_loop(
    settings: Settings | None = None,
    *,
    user_id: str | None = None,
    roles: tuple[str, ...] | list[str] | None = None,
    area: str | None = None,
    session_id: str | None = None,
    contexto: RunContext | None = None,
) -> dict[str, Any]:
    """Config de ejecución: concurrencia del LLM e identidad fuera de los argumentos.

    ``max_concurrency`` sale de ``LLM_MAX_CONCURRENCY``. ``recursion_limit``
    deja margen para las vueltas de herramientas, el resumen y los reintentos
    de validación. La identidad solo entra en ``configurable``.

    Si llega un ``RunContext``, ese modelo es la identidad: llena las claves
    planas y además ``contexto``, ``thread_id``, ``run_id``, ``agente`` y
    ``actuando_por``. Sin él, el dict queda como hasta ahora.
    """
    settings = settings or obtener_settings()
    if contexto is not None:
        configurable = {
            "user_id": contexto.user_id,
            "roles": list(contexto.roles),
            "area": contexto.area,
            "session_id": str(contexto.session_id),
            "contexto": contexto.model_dump(mode="json"),
            "thread_id": thread_id(contexto.user_id, contexto.session_id, contexto.agente),
            "run_id": str(contexto.run_id),
            "agente": contexto.agente,
            "actuando_por": contexto.actuando_por,
        }
    else:
        configurable = {}
        if user_id is not None:
            configurable["user_id"] = user_id
        if roles is not None:
            configurable["roles"] = list(roles)
        if area is not None:
            configurable["area"] = area
        if session_id is not None:
            configurable["session_id"] = session_id
    concurrencia = settings.llm_max_concurrency
    return {
        "max_concurrency": 1 if concurrencia is None else concurrencia,
        "recursion_limit": settings.max_pasos_react * 4 + 8,
        "configurable": configurable,
    }


def construir_loop_react(
    llm: Any,
    herramientas: Sequence[BaseTool],
    validador_cierre: ValidadorCierre | None = None,
    *,
    max_pasos: int | None = None,
    settings: Settings | None = None,
) -> CompiledStateGraph:
    """Compila el loop ``llm → decidir → herramientas | resumir | sin_evidencia | cierre``.

    ``max_pasos`` por omisión es ``Settings.max_pasos_react`` (8). Un paso es
    una vuelta del nodo de herramientas, no cada ``tool_call``: varias llamadas
    en la misma respuesta cuentan como un paso y se ejecutan todas.
    """
    settings = settings or obtener_settings()
    tope = settings.max_pasos_react if max_pasos is None else max_pasos
    num_ctx = int(settings.llm_num_ctx or 0)
    umbral = float(settings.llm_ctx_alerta)
    por_nombre = {herramienta.name: herramienta for herramienta in herramientas}
    modelo = llm.bind_tools(list(herramientas)) if herramientas else llm

    def nodo_llm(estado: EstadoReAct, config: RunnableConfig) -> dict[str, Any]:
        mensajes = list(estado.get("mensajes") or [])
        respuesta = modelo.invoke(mensajes, config=config)
        actualizacion: dict[str, Any] = {"mensajes": [respuesta]}
        tokens = leer_tokens(respuesta)
        if tokens is not None:
            actualizacion["tokens_leidos"] = tokens
        return actualizacion

    def nodo_herramientas(estado: EstadoReAct, config: RunnableConfig) -> dict[str, Any]:
        ultimo = _ultimo(estado)
        vistas = {
            clave_llamada(item["herramienta"], item.get("argumentos") or {})
            for item in (estado.get("llamadas") or [])
        }
        mensajes: list[ToolMessage] = []
        nuevas: list[dict[str, Any]] = []
        for cruda in getattr(ultimo, "tool_calls", None) or []:
            llamada = _como_dict(cruda)
            nombre = str(llamada.get("name") or "")
            args = _argumentos(llamada)
            call_id = str(llamada.get("id") or uuid.uuid4())
            clave = clave_llamada(nombre, args)
            if clave in vistas:
                mensajes.append(
                    ToolMessage(
                        content=AVISO_LLAMADA_REPETIDA.format(herramienta=nombre),
                        tool_call_id=call_id,
                        status="error",
                        name=nombre,
                    )
                )
                continue
            texto, es_error = _ejecutar(por_nombre.get(nombre), nombre, args, config)
            mensajes.append(
                ToolMessage(
                    content=texto,
                    tool_call_id=call_id,
                    status="error" if es_error else "success",
                    name=nombre,
                )
            )
            nuevas.append(
                {
                    "id": call_id,
                    "herramienta": nombre,
                    "argumentos": dict(args),
                    "resultado": recortar_resultado(texto),
                }
            )
            vistas.add(clave)
        return {
            "mensajes": mensajes,
            "llamadas": nuevas,
            "pasos_usados": estado.get("pasos_usados", 0) + 1,
        }

    def decidir(estado: EstadoReAct) -> RutaDecision:
        ultimo = _ultimo(estado)
        pendientes = bool(getattr(ultimo, "tool_calls", None))
        if pendientes and excede_tope(estado.get("pasos_usados", 0), tope):
            return "cierre"
        if pendientes and excede_presupuesto(estado.get("tokens_leidos", 0), num_ctx, umbral):
            if not estado.get("historial_resumido"):
                return "resumir"
            return "cierre"
        if pendientes:
            return "herramientas"
        sin_llamadas = not (estado.get("llamadas") or [])
        primer_intento = estado.get("intentos_cierre_sin_evidencia", 0) == 0
        if sin_llamadas and primer_intento:
            return "sin_evidencia"
        return "cierre"

    def nodo_resumir(estado: EstadoReAct) -> dict[str, Any]:
        # RemoveMessage(REMOVE_ALL) reemplaza la lista: el resumen queda
        # antes de la última respuesta y sus tool_calls siguen al final.
        compactados = _compactar_mensajes(list(estado.get("mensajes") or []), num_ctx)
        return {
            "mensajes": [RemoveMessage(id=REMOVE_ALL_MESSAGES), *compactados],
            "historial_resumido": True,
        }

    def despues_de_resumir(estado: EstadoReAct) -> RutaTrasResumen:
        if historial_no_cabe(texto_historial(estado.get("mensajes") or []), num_ctx):
            return "cierre"
        ultimo = _ultimo(estado)
        if getattr(ultimo, "tool_calls", None):
            return "herramientas"
        return "llm"

    def nodo_sin_evidencia(estado: EstadoReAct) -> dict[str, Any]:
        return {
            "mensajes": [HumanMessage(content=AVISO_SIN_EVIDENCIA)],
            "intentos_cierre_sin_evidencia": estado.get("intentos_cierre_sin_evidencia", 0) + 1,
        }

    def nodo_cierre(estado: EstadoReAct) -> dict[str, Any] | Command:
        motivo = _motivo_de_guardrail(estado, tope, num_ctx, umbral)
        if motivo is not None:
            return {
                "salida": None,
                "requiere_revision_humana": True,
                "motivo_cierre": motivo,
            }
        salida = _parsear_salida(_contenido(_ultimo(estado)))
        resultado = (
            validador_cierre(salida, estado)
            if validador_cierre is not None
            else ResultadoValidacion(valido=True)
        )
        reintentos = estado.get("reintentos_validacion", 0)
        if not resultado.valido and reintentos < MAX_REINTENTOS_VALIDACION:
            return Command(
                goto="llm",
                update={
                    "mensajes": [HumanMessage(content=_mensaje_validacion(resultado.error))],
                    "reintentos_validacion": reintentos + 1,
                },
            )
        if not resultado.valido:
            return {
                "salida": salida,
                "requiere_revision_humana": True,
                "motivo_cierre": MOTIVO_SALIDA_INVALIDA,
            }
        pide_modelo = salida.get("requiere_revision_humana") is True
        return {
            "salida": salida,
            "requiere_revision_humana": resultado.requiere_revision or pide_modelo,
            "motivo_cierre": MOTIVO_OK,
        }

    grafo = StateGraph(EstadoReAct)
    grafo.add_node("llm", nodo_llm)
    grafo.add_node("herramientas", nodo_herramientas)
    grafo.add_node("resumir", nodo_resumir)
    grafo.add_node("sin_evidencia", nodo_sin_evidencia)
    grafo.add_node("cierre", nodo_cierre)
    grafo.add_edge(START, "llm")
    grafo.add_conditional_edges(
        "llm",
        decidir,
        {
            "herramientas": "herramientas",
            "resumir": "resumir",
            "sin_evidencia": "sin_evidencia",
            "cierre": "cierre",
        },
    )
    grafo.add_edge("herramientas", "llm")
    grafo.add_conditional_edges(
        "resumir",
        despues_de_resumir,
        {"herramientas": "herramientas", "llm": "llm", "cierre": "cierre"},
    )
    grafo.add_edge("sin_evidencia", "llm")
    grafo.add_edge("cierre", END)
    compilado = grafo.compile()
    return compilado


def _ultimo(estado: EstadoReAct) -> Any:
    mensajes = estado.get("mensajes") or []
    return mensajes[-1] if mensajes else None


def _como_dict(llamada: Any) -> dict[str, Any]:
    if isinstance(llamada, dict):
        return llamada
    return {
        "name": getattr(llamada, "name", ""),
        "args": getattr(llamada, "args", {}) or {},
        "id": getattr(llamada, "id", None),
    }


def _argumentos(llamada: dict[str, Any]) -> dict[str, Any]:
    args = llamada.get("args") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            return {"_raw": args}
    if isinstance(args, dict):
        return args
    return {"_raw": args}


def _ejecutar(
    herramienta: BaseTool | None,
    nombre: str,
    args: dict[str, Any],
    config: RunnableConfig,
) -> tuple[str, bool]:
    """Ejecuta una herramienta. El error vuelve como texto; no sale del grafo."""
    if herramienta is None:
        texto = AVISO_ERROR_HERRAMIENTA.format(
            herramienta=nombre,
            tipo="KeyError",
            detalle="herramienta no registrada",
        )
        return texto, True
    try:
        resultado = herramienta.invoke(args, config=config)
    except Exception as exc:  # noqa: BLE001 - un fallo de herramienta vuelve al modelo
        texto = AVISO_ERROR_HERRAMIENTA.format(
            herramienta=nombre,
            tipo=type(exc).__name__,
            detalle=str(exc),
        )
        return texto, True
    return _a_texto(resultado), False


def _a_texto(resultado: Any) -> str:
    if isinstance(resultado, str):
        return resultado
    return json.dumps(resultado, ensure_ascii=False, default=str)


def _motivo_de_guardrail(
    estado: EstadoReAct,
    tope: int,
    num_ctx: int,
    umbral: float,
) -> str | None:
    """Razón de un cierre forzado, o ``None`` si el modelo puede entregar salida."""
    ultimo = _ultimo(estado)
    pendientes = bool(getattr(ultimo, "tool_calls", None))
    if pendientes and excede_tope(estado.get("pasos_usados", 0), tope):
        return MOTIVO_EVIDENCIA_INSUFICIENTE
    presupuesto = estado.get("historial_resumido") and (
        excede_presupuesto(estado.get("tokens_leidos", 0), num_ctx, umbral)
        or historial_no_cabe(texto_historial(estado.get("mensajes") or []), num_ctx)
    )
    if pendientes and presupuesto:
        return MOTIVO_PRESUPUESTO_CONTEXTO
    sin_llamadas = not (estado.get("llamadas") or [])
    if not pendientes and sin_llamadas and estado.get("intentos_cierre_sin_evidencia", 0) >= 1:
        return MOTIVO_SIN_EVIDENCIA
    return None


def _contenido(mensaje: Any) -> str:
    if mensaje is None:
        return ""
    contenido = getattr(mensaje, "content", "")
    if isinstance(contenido, str):
        return contenido
    if isinstance(contenido, list):
        return texto_historial([mensaje])
    return str(contenido or "")


def _parsear_salida(texto: str) -> dict[str, Any]:
    limpio = texto.strip()
    if limpio.startswith("```"):
        lineas = limpio.splitlines()
        if lineas and lineas[0].startswith("```"):
            lineas = lineas[1:]
        if lineas and lineas[-1].strip() == "```":
            lineas = lineas[:-1]
        limpio = "\n".join(lineas).strip()
    try:
        datos = json.loads(limpio)
    except json.JSONDecodeError:
        return {"texto": texto}
    if isinstance(datos, dict):
        return datos
    return {"texto": texto}


def _mensaje_validacion(error: str | None) -> str:
    detalle = error or AVISO_SALIDA_INVALIDA
    return (
        f"{detalle} Corrige la salida: el validador rechazó el cierre "
        "y hace falta una respuesta que cumpla el esquema."
    )


def _compactar_mensajes(mensajes: list, num_ctx: int) -> list:
    """Deja el mensaje inicial, un resumen del tramo medio y la última respuesta."""
    if not mensajes:
        return [HumanMessage(content=_RESUMEN_SIN_MEDIO)]
    ultimo = mensajes[-1]
    if len(mensajes) == 1:
        return [HumanMessage(content=_texto_resumen([], num_ctx)), ultimo]
    medio = mensajes[1:-1]
    return [mensajes[0], HumanMessage(content=_texto_resumen(medio, num_ctx)), ultimo]


def _texto_resumen(medio: list, num_ctx: int) -> str:
    if medio:
        texto = _RESUMEN_CON_MEDIO + texto_historial(medio)
    else:
        texto = _RESUMEN_SIN_MEDIO
    presupuesto = max(1, int(num_ctx * 0.2 * 4))
    if len(texto) <= presupuesto:
        return texto
    return texto[:presupuesto] + "..."


__all__ = [
    "ValidadorCierre",
    "config_loop",
    "construir_loop_react",
]
