"""Herramientas de salida del Copiloto (#43, POC): `recommend_action` y `draft_risk_memo`.

Solo producen JSON y texto, sin leer ni escribir nada más. La acción sale de una regla fija sobre
cifras que ya trajeron las herramientas del MPDC (nivel de riesgo y margen esperado), así que el
LLM no la elige de memoria (PRD §7.3: escalar, recortar, ajustar o monitorear).
"""

from __future__ import annotations

from typing import Literal

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from basecards.copiloto.herramientas.comun import con_llamada_id
from basecards.plataforma.herramientas import herramienta_segura

Nivel = Literal["bajo", "medio", "alto", "critico"]
Accion = Literal["escalar", "recortar", "ajustar", "monitorear"]

# Nivel de riesgo × signo del margen esperado → acción. Riesgo bajo y margen positivo es lo único
# que se escala; lo crítico se recorta siempre; en medio se ajusta lo que pierde y se vigila lo
# que gana. Cambiar la política es cambiar esta tabla.
MATRIZ_ACCION: dict[tuple[str, bool], Accion] = {
    ("bajo", True): "escalar",
    ("bajo", False): "ajustar",
    ("medio", True): "monitorear",
    ("medio", False): "ajustar",
    ("alto", True): "ajustar",
    ("alto", False): "recortar",
    ("critico", True): "recortar",
    ("critico", False): "recortar",
}


class EvidenciaAccion(BaseModel):
    nivel_riesgo: Nivel = Field(
        description="De modelo_curva_esperada o modelo_comparar_estrategias"
    )
    margen_por_cuenta_q50: float = Field(description="Margen por cuenta esperado (q50)")
    llamada_id: str = Field(min_length=1, description="Llamada de donde salieron las cifras")


class ItemEvidencia(BaseModel):
    llamada_id: str = Field(min_length=1)
    herramienta: str = Field(min_length=1)
    hallazgo: str = Field(min_length=1, max_length=400)


def accion_sugerida(evidencia: EvidenciaAccion | dict) -> dict:
    e = EvidenciaAccion.model_validate(evidencia)
    positivo = e.margen_por_cuenta_q50 > 0
    accion = MATRIZ_ACCION[(e.nivel_riesgo, positivo)]
    signo = "positivo" if positivo else "negativo o cero"
    return {
        "accion_sugerida": accion,
        "regla": f"riesgo {e.nivel_riesgo} con margen esperado {signo} → {accion}",
        "llamada_id": e.llamada_id,
    }


def memo(evidencia: list[ItemEvidencia | dict]) -> dict:
    items = [ItemEvidencia.model_validate(i) for i in evidencia]
    if not items:
        raise ValueError("Sin evidencia no hay memo: primero consulta el cubo o el MPDC.")
    lineas = ["Borrador de memo de riesgo (pendiente de revisión del analista)", "", "Hallazgos:"]
    lineas += [
        f"{n}. {i.hallazgo} (fuente: {i.herramienta}, llamada {i.llamada_id})"
        for n, i in enumerate(items, 1)
    ]
    return {"memo": "\n".join(lineas), "citas": [i.llamada_id for i in items]}


def herramientas_salida() -> list[BaseTool]:
    """`recommend_action` y `draft_risk_memo`, envueltas por `herramienta_segura`."""

    @herramienta_segura
    @con_llamada_id
    def recommend_action(evidencia: EvidenciaAccion) -> dict:
        """Acción sugerida (escalar, recortar, ajustar o monitorear) según el nivel de riesgo y el
        margen por cuenta esperado que devolvió una herramienta del MPDC. Cita su llamada_id."""
        return accion_sugerida(evidencia)

    @herramienta_segura
    @con_llamada_id
    def draft_risk_memo(evidencia: list[ItemEvidencia]) -> dict:
        """Arma el borrador del memo de riesgo con los hallazgos, cada uno con la herramienta y el
        llamada_id de donde salió. No agrega cifras: solo ordena lo que ya traes."""
        return memo(evidencia)

    return [recommend_action, draft_risk_memo]
