"""Ensamblado del contexto que ve el modelo (Manual §4.5, PRD §8.4).

Orden fijo: sistema, preferencias (≤ 300 tokens), resumen del hilo, últimos
6 mensajes, evidencia relevante y fragmentos RAG (≤ 5). El modelo no recuerda
nada entre llamadas: cada vuelta recibe este recorte, no el estado completo.

Los tokens de las preferencias se estiman como ``len(texto) // 4``, la misma
cuenta que usa el loop para saber si el historial cabe en la ventana.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from basecards.plataforma.guardrails import texto_mensaje

MAX_TOKENS_PREFERENCIAS = 300
MAX_MENSAJES = 6
MAX_FRAGMENTOS_RAG = 5


def estimar_tokens(texto: str) -> int:
    """Tokens aproximados: cuatro caracteres por token."""
    return len(texto) // 4


def recortar_a_tokens(texto: str, max_tokens: int) -> str:
    """Deja el texto en ``max_tokens`` o menos. Si ya cabe, no lo toca."""
    if max_tokens < 0:
        raise ValueError("max_tokens debe ser >= 0")
    if estimar_tokens(texto) <= max_tokens:
        return texto
    return texto[: max_tokens * 4]


@dataclass(frozen=True)
class ContextoPrompt:
    """Bloques ya recortados, en el orden en que se leen."""

    sistema: str
    preferencias: str
    resumen_hilo: str
    mensajes: tuple[Any, ...]
    evidencia: tuple[str, ...]
    fragmentos_rag: tuple[str, ...]

    def partes(self) -> tuple[str, ...]:
        """Textos no vacíos, en el orden del Manual §4.5."""
        bloques: list[str] = []
        if self.sistema:
            bloques.append(self.sistema)
        if self.preferencias:
            bloques.append(self.preferencias)
        if self.resumen_hilo:
            bloques.append(self.resumen_hilo)
        if self.mensajes:
            bloques.append("\n".join(_texto(mensaje) for mensaje in self.mensajes))
        if self.evidencia:
            bloques.append("\n".join(self.evidencia))
        if self.fragmentos_rag:
            bloques.append("\n".join(self.fragmentos_rag))
        return tuple(bloques)


def ensamblar_contexto(
    *,
    sistema: str,
    preferencias: str | Mapping[str, Any] | Sequence[str] | None = None,
    resumen_hilo: str | None = None,
    mensajes: Sequence[Any] | None = None,
    evidencia: Sequence[str] | None = None,
    fragmentos_rag: Sequence[str] | None = None,
    max_tokens_preferencias: int = MAX_TOKENS_PREFERENCIAS,
    max_mensajes: int = MAX_MENSAJES,
    max_fragmentos: int = MAX_FRAGMENTOS_RAG,
) -> ContextoPrompt:
    """Arma el contexto de una llamada al LLM con los topes del manual."""
    if max_mensajes < 0 or max_fragmentos < 0:
        raise ValueError("los topes deben ser >= 0")
    crudos = tuple(mensajes or ())
    fragmentos = tuple(fragmentos_rag or ())
    return ContextoPrompt(
        sistema=sistema,
        preferencias=recortar_a_tokens(_texto_preferencias(preferencias), max_tokens_preferencias),
        resumen_hilo=resumen_hilo or "",
        mensajes=crudos[-max_mensajes:] if max_mensajes else (),
        evidencia=tuple(evidencia or ()),
        fragmentos_rag=fragmentos[:max_fragmentos] if max_fragmentos else (),
    )


def _texto_preferencias(preferencias: str | Mapping[str, Any] | Sequence[str] | None) -> str:
    if preferencias is None:
        return ""
    if isinstance(preferencias, str):
        return preferencias
    if isinstance(preferencias, Mapping):
        return "\n".join(f"{clave}: {valor}" for clave, valor in preferencias.items())
    return "\n".join(str(parte) for parte in preferencias)


def _texto(mensaje: Any) -> str:
    if isinstance(mensaje, str):
        return mensaje
    return texto_mensaje(mensaje)


__all__ = [
    "MAX_FRAGMENTOS_RAG",
    "MAX_MENSAJES",
    "MAX_TOKENS_PREFERENCIAS",
    "ContextoPrompt",
    "ensamblar_contexto",
    "estimar_tokens",
    "recortar_a_tokens",
]
