"""Herramientas de lectura para el subagente diagnosticar (sin escritura)."""

from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import tool

from basecards.soporte.contexto import _fragmentos_docs, _texto_regla, incidentes_buscar_similares
from basecards.soporte.hallazgos import Hallazgo


def _hallazgo_minimo(regla_id: str, descripcion: str = "") -> Hallazgo:
    return Hallazgo(
        regla_id=regla_id,
        severidad="media",
        descripcion=descripcion or regla_id,
        filas_afectadas=1,
        total_filas=1,
        pct_filas=100.0,
        detalle={"hallazgo_id": f"{regla_id}-tool"},
    )


def construir_herramientas_lectura(hallazgo: Hallazgo) -> list[Any]:
    """Herramientas acotadas al hallazgo actual (cierran sobre su contexto)."""

    @tool("reglas_explicar")
    def reglas_explicar(regla_id: str = "") -> str:
        """Devuelve la plantilla/severidad de una regla del catálogo."""
        rid = regla_id or hallazgo.regla_id
        return json.dumps(_texto_regla(rid), ensure_ascii=False)

    @tool("incidentes_buscar_similares")
    def incidentes_tool(k: int = 5) -> str:
        """Busca hasta k incidentes similares al hallazgo actual (stub local)."""
        sims = incidentes_buscar_similares(hallazgo, k=max(1, min(int(k), 10)))
        return json.dumps(sims, ensure_ascii=False)

    @tool("docs_buscar")
    def docs_buscar(consulta: str = "") -> str:
        """Busca fragmentos en docs/ relacionados con la consulta."""
        q = consulta or f"{hallazgo.regla_id} {hallazgo.descripcion}"
        docs = _fragmentos_docs(q, k=5)
        return json.dumps(docs, ensure_ascii=False)

    @tool("cosecha_contexto")
    def cosecha_contexto() -> str:
        """Metadatos de madurez de la cosecha del hallazgo (si hay cohorte)."""
        cohorte = (hallazgo.detalle or {}).get("cohorte") or {}
        vintage = cohorte.get("VINTAGE")
        mob = (hallazgo.detalle or {}).get("MOB")
        payload = {
            "cohorte": cohorte,
            "MOB": mob,
            "cosecha_madura": bool(vintage and int(str(vintage)[:4]) <= 2025),
            "mob_max_estimado": 32,
        }
        return json.dumps(payload, ensure_ascii=False)

    return [reglas_explicar, incidentes_tool, docs_buscar, cosecha_contexto]
