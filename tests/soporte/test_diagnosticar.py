from __future__ import annotations

import json

from langchain_core.messages import AIMessage

from basecards.plataforma import Settings
from basecards.soporte.consolidar import consolidar_hallazgos
from basecards.soporte.enriquecer import enriquecer_hallazgo
from basecards.soporte.grafo_diagnosticar import diagnosticar_hallazgo
from basecards.soporte.hallazgos import Hallazgo
from basecards.soporte.predicciones.mock import generar_predicciones_mock
from basecards.soporte.reglas.k_reglas import evaluar_k01


def _settings() -> Settings:
    return Settings(_env_file=None, perfil="S")


class LLMFalsoDiagnostico:
    """Primero pide herramienta; luego cierra con JSON válido del Anexo E.2."""

    def __init__(self, hallazgo_id: str) -> None:
        self.hallazgo_id = hallazgo_id
        self.n = 0
        self.call_id = "call-reglas-1"

    def bind_tools(self, tools, **kwargs):
        return self

    def invoke(self, mensajes, config=None, **kwargs):
        self.n += 1
        if self.n == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "reglas_explicar",
                        "args": {},
                        "id": self.call_id,
                        "type": "tool_call",
                    }
                ],
            )
        salida = {
            "hallazgo_id": self.hallazgo_id,
            "categoria_causa": "deterioro_riesgo",
            "causa_probable": "La cohorte sale del intervalo esperado del MPDC.",
            "solucion_sugerida": "Revisar drivers y escalar si persiste.",
            "evidencia": [
                {
                    "llamada_id": self.call_id,
                    "herramienta": "reglas_explicar",
                    "hallazgo": "Plantilla K-01 consultada",
                }
            ],
            "incidentes_similares": ["INC-003"],
            "requiere_revision_humana": False,
        }
        return AIMessage(content=json.dumps(salida, ensure_ascii=False))


def test_fallback_determinista_sin_llm():
    h = Hallazgo(
        regla_id="R-14",
        severidad="critica",
        descripcion="NCL roto",
        filas_afectadas=2,
        total_filas=10,
        pct_filas=20.0,
        detalle={"hallazgo_id": "R-14-x"},
    )
    h = enriquecer_hallazgo(h)
    d = diagnosticar_hallazgo(h, llm=None, forzar_determinista=True)
    assert d.fuente == "determinista"
    assert d.pendiente_de_diagnostico is True
    assert d.categoria_causa == "regla_contable"


def test_diagnosticar_con_llm_falso():
    pred = generar_predicciones_mock(forzar_fuera=True)
    k01 = consolidar_hallazgos(evaluar_k01(pred), corte=202609)[0]
    h = enriquecer_hallazgo(k01)
    hid = h.detalle["hallazgo_id"]
    llm = LLMFalsoDiagnostico(hid)
    d = diagnosticar_hallazgo(
        h,
        llm=llm,
        settings=_settings(),
        usar_llm_si_prioridad_baja=True,
    )
    assert d.fuente == "llm"
    assert d.pendiente_de_diagnostico is False
    assert d.categoria_causa == "deterioro_riesgo"
    assert d.evidencia and d.evidencia[0]["llamada_id"] == "call-reglas-1"
