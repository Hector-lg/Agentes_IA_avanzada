"""Plataforma común (E0): configuración, cliente LLM, loop ReAct y seguridad.

Expone la configuración tipada por perfil de hardware, la fábrica del cliente
LLM local y el ``StateGraph`` ReAct con guardrails en código (RP-02, RP-10).
Cambiar de modelo o de perfil debe ser solo configuración (``.env``), nunca
código (PRD §8.1).
"""

from __future__ import annotations

from basecards.plataforma.config import Perfil, PerfilHardware, Settings, obtener_settings
from basecards.plataforma.estado import EstadoReAct, ResultadoValidacion, estado_inicial
from basecards.plataforma.llm import (
    LLMError,
    crear_chat_model,
    crear_embeddings,
    leer_tokens,
    verificar_contexto,
)
from basecards.plataforma.loop_react import config_loop, construir_loop_react

__all__ = [
    "EstadoReAct",
    "LLMError",
    "Perfil",
    "PerfilHardware",
    "ResultadoValidacion",
    "Settings",
    "config_loop",
    "construir_loop_react",
    "crear_chat_model",
    "crear_embeddings",
    "estado_inicial",
    "leer_tokens",
    "obtener_settings",
    "verificar_contexto",
]
