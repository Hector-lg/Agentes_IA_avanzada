"""Diagnóstico determinista por regla (RA-13) — fallback sin LLM."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from basecards.soporte.config import cargar_plantillas_diagnostico
from basecards.soporte.hallazgos import Hallazgo

CATEGORIAS = {
    "carga_incompleta",
    "reexpresion",
    "regla_contable",
    "catalogo_nuevo",
    "cambio_estrategia",
    "deterioro_riesgo",
    "error_fuente",
    "desconocida",
}


@dataclass
class Diagnostico:
    hallazgo_id: str
    categoria_causa: str
    causa_probable: str
    solucion_sugerida: str
    evidencia: list[dict[str, str]] = field(default_factory=list)
    incidentes_similares: list[str] = field(default_factory=list)
    requiere_revision_humana: bool = False
    pendiente_de_diagnostico: bool = True
    fuente: str = "determinista"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def diagnosticar_determinista(
    hallazgo: Hallazgo,
    *,
    requiere_revision_humana: bool = False,
    incidentes_similares: list[str] | None = None,
) -> Diagnostico:
    """Arma el JSON base del Anexo E.2 desde plantillas por regla_id."""
    cfg = cargar_plantillas_diagnostico()
    plantilla = dict(cfg.get("default", {}))
    plantilla.update(cfg.get("plantillas", {}).get(hallazgo.regla_id, {}))

    categoria = str(plantilla.get("categoria_causa", "desconocida"))
    if categoria not in CATEGORIAS:
        categoria = "desconocida"

    hallazgo_id = str(hallazgo.detalle.get("hallazgo_id") or f"{hallazgo.regla_id}-sin-id")
    evidencia = [
        {
            "llamada_id": "det-001",
            "herramienta": "diagnostico_determinista",
            "hallazgo": hallazgo.descripcion[:200],
        }
    ]

    return Diagnostico(
        hallazgo_id=hallazgo_id,
        categoria_causa=categoria,
        causa_probable=str(plantilla.get("causa_probable", ""))[:800],
        solucion_sugerida=str(plantilla.get("solucion_sugerida", ""))[:800],
        evidencia=evidencia,
        incidentes_similares=list(incidentes_similares or [])[:5],
        requiere_revision_humana=requiere_revision_humana,
        pendiente_de_diagnostico=True,
        fuente="determinista",
    )
