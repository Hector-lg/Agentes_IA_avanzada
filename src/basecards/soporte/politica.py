"""Tabla de decisión del Agente de Soporte (Manual §7.3 / RA-09, RA-10)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from basecards.soporte.config import cargar_politica


@dataclass
class DecisionPolitica:
    prioridad: str
    confianza: float
    acciones: list[str] = field(default_factory=list)
    marcar_no_apto: bool = False
    notificar_lider_riesgo: bool = False
    revision_manual: bool = False
    detalle: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def aplicar_politica(
    *,
    prioridad: str,
    confianza: float,
    requiere_revision_humana: bool = False,
    politica: dict[str, Any] | None = None,
) -> DecisionPolitica:
    """Devuelve las acciones permitidas según prioridad y umbral de confianza."""
    cfg = politica or cargar_politica()
    umbral = float(cfg.get("confianza_min", 0.6))
    prio = prioridad.lower()

    if confianza < umbral or requiere_revision_humana:
        acciones = list(cfg.get("si_confianza_baja", ["ticket_crear", "marcar_revision_manual"]))
        return DecisionPolitica(
            prioridad=prio,
            confianza=confianza,
            acciones=acciones,
            marcar_no_apto=False,
            notificar_lider_riesgo=False,
            revision_manual=True,
            detalle={"motivo": "confianza_baja_o_revision", "umbral": umbral},
        )

    tabla = cfg.get("acciones", {})
    # Aceptar claves con/sin acento
    acciones = list(
        tabla.get(prio)
        or tabla.get(prio.capitalize())
        or tabla.get(
            {"critica": "Critica", "alta": "Alta", "media": "Media", "baja": "Baja"}.get(prio, prio)
        )
        or []
    )

    return DecisionPolitica(
        prioridad=prio,
        confianza=confianza,
        acciones=acciones,
        marcar_no_apto="corte_dictaminar:no_apto" in acciones,
        notificar_lider_riesgo="notificar:lider_riesgo" in acciones,
        revision_manual=False,
        detalle={"tabla": prio},
    )
