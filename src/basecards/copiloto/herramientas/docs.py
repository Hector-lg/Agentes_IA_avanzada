"""``docs_buscar`` y ``reglas_explicar`` (issue 14).

No entran en ``HERRAMIENTAS_COPILOTO``: el grafo del issue 11 sigue con ocho
herramientas. Quien arme un grafo puede sumar ``herramientas_docs()``.

El área no es un argumento. ``docs_buscar`` la lee del ``RunContext`` y
``buscar`` solo devuelve fragmentos de esa área o de la etiqueta ``comun``.
"""

from __future__ import annotations

from typing import Any

from langchain_core.runnables.config import ensure_config
from langchain_core.tools import BaseTool

from basecards.copiloto.herramientas.comun import con_llamada_id
from basecards.plataforma.contexto import contexto_desde_config
from basecards.plataforma.herramientas import herramienta_segura
from basecards.plataforma.rag import buscar


def explicar_regla(regla_id: str) -> dict[str, Any]:
    """Severidad, plantilla y umbrales de una regla. No llama al LLM."""
    from basecards.soporte.config import cargar_plantillas_diagnostico, cargar_reglas

    rid = regla_id.strip()
    reglas = cargar_reglas()
    plantillas = cargar_plantillas_diagnostico()
    severidades = reglas.get("severidades") or {}
    catalogo = plantillas.get("plantillas") or {}
    if rid not in severidades and rid not in catalogo:
        return {"regla_id": rid, "encontrada": False}
    plantilla = catalogo.get(rid) or plantillas.get("default") or {}
    salida: dict[str, Any] = {
        "regla_id": rid,
        "encontrada": True,
        "severidad": severidades.get(rid),
        "causa_probable": plantilla.get("causa_probable"),
        "categoria_causa": plantilla.get("categoria_causa"),
        "solucion_sugerida": plantilla.get("solucion_sugerida"),
    }
    if rid == "K-01" and reglas.get("k01"):
        salida["umbrales"] = reglas["k01"]
    if rid in set(reglas.get("criticas_esquema") or []):
        salida["critica_de_esquema"] = True
    return salida


def herramientas_docs() -> list[BaseTool]:
    """Las dos herramientas de lectura. El grafo del Copiloto no las monta solo."""

    @herramienta_segura
    @con_llamada_id
    def docs_buscar(consulta: str, k: int = 5) -> dict[str, Any]:
        """Busca fragmentos de reglas, marca y políticas. Como máximo 10, con fuente.

        El área sale del contexto de la ejecución, no de esta llamada.
        """
        contexto = contexto_desde_config(ensure_config())
        area = contexto.area if contexto is not None else ""
        return {"fragmentos": buscar(consulta, k=k, area=area)}

    @herramienta_segura
    @con_llamada_id
    def reglas_explicar(regla_id: str) -> dict[str, Any]:
        """Severidad, umbrales y plantilla de una regla del catálogo."""
        return explicar_regla(regla_id)

    return [docs_buscar, reglas_explicar]


__all__ = ["explicar_regla", "herramientas_docs"]
