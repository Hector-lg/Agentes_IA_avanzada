"""Plataforma común (E0): configuración, cliente LLM, loop ReAct y seguridad.

Expone la configuración tipada por perfil de hardware y la fábrica del cliente
LLM local. Cambiar de modelo o de perfil debe ser solo configuración (``.env``),
nunca código (PRD §8.1).
"""

from __future__ import annotations

from basecards.plataforma.config import Perfil, PerfilHardware, Settings, obtener_settings
from basecards.plataforma.llm import (
    LLMError,
    crear_chat_model,
    crear_embeddings,
    leer_tokens,
    verificar_contexto,
)

__all__ = [
    "LLMError",
    "Perfil",
    "PerfilHardware",
    "Settings",
    "crear_chat_model",
    "crear_embeddings",
    "leer_tokens",
    "obtener_settings",
    "verificar_contexto",
]
