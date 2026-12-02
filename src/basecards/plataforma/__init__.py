"""Plataforma común (E0): configuración, cliente LLM, loop ReAct y seguridad.

Expone la configuración tipada por perfil de hardware, la fábrica del cliente
LLM local, el ``StateGraph`` ReAct con guardrails en código (RP-02, RP-10),
el contexto de ejecución con ``policy.check`` (RNF-02, RC-01) y la memoria
en Postgres (checkpointer, preferencias y contexto acotado del prompt).
Cambiar de modelo o de perfil debe ser solo configuración (``.env``), nunca
código (PRD §8.1).
"""

from __future__ import annotations

from basecards.plataforma.aprobacion import encolar, esperar_aprobacion, reanudar
from basecards.plataforma.auditoria import exportar_jsonl, registrar, verificar_cadena
from basecards.plataforma.config import Perfil, PerfilHardware, Settings, obtener_settings
from basecards.plataforma.contexto import RunContext, thread_id
from basecards.plataforma.contexto_prompt import ensamblar_contexto
from basecards.plataforma.estado import EstadoReAct, ResultadoValidacion, estado_inicial
from basecards.plataforma.herramientas import herramienta_segura, herramientas_de
from basecards.plataforma.llm import (
    LLMError,
    crear_chat_model,
    crear_embeddings,
    leer_tokens,
    verificar_contexto,
)
from basecards.plataforma.loop_react import config_loop, construir_loop_react
from basecards.plataforma.memoria import (
    archivar_checkpoints,
    crear_checkpointer,
    crear_store,
    olvidar_preferencias,
)
from basecards.plataforma.policy import Decision, check
from basecards.plataforma.rag import buscar, fusion_rrf, indexar
from basecards.plataforma.semaforo import slot

__all__ = [
    "Decision",
    "EstadoReAct",
    "LLMError",
    "Perfil",
    "PerfilHardware",
    "ResultadoValidacion",
    "RunContext",
    "Settings",
    "archivar_checkpoints",
    "buscar",
    "check",
    "config_loop",
    "construir_loop_react",
    "crear_chat_model",
    "crear_checkpointer",
    "crear_embeddings",
    "crear_store",
    "encolar",
    "ensamblar_contexto",
    "esperar_aprobacion",
    "estado_inicial",
    "exportar_jsonl",
    "fusion_rrf",
    "herramienta_segura",
    "herramientas_de",
    "indexar",
    "leer_tokens",
    "obtener_settings",
    "olvidar_preferencias",
    "reanudar",
    "registrar",
    "slot",
    "thread_id",
    "verificar_cadena",
    "verificar_contexto",
]
