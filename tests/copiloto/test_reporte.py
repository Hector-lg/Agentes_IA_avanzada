"""Reporte con LLM falso: un número literal en el memo se rechaza y se reescribe."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import pytest

from basecards.copiloto.estado import estado_inicial_copiloto
from basecards.copiloto.nodos.reporte import ReporteError, nodo_reporte

MARCADOR = "{{m.tasa_ncl.202401.MOB12|pct2}}"


@dataclass
class Respuesta:
    content: str
    response_metadata: dict = field(default_factory=dict)


class LLMFalso:
    def __init__(self, respuestas: list[str]) -> None:
        self._respuestas = iter(respuestas)
        self.llamadas: list[dict] = []

    def invoke(self, messages, **kwargs):
        self.llamadas.append({"messages": messages, **kwargs})
        return Respuesta(next(self._respuestas))


def _salida(memo: str, **cambios: object) -> str:
    datos: dict[str, object] = {
        "nivel_riesgo": "alto",
        "rentabilidad_esperada": MARCADOR,
        "confianza": 0.82,
        "evidencia": [
            {
                "herramienta": "cubo_metricas_cohorte",
                "cifra": MARCADOR,
                "llamada_id": "L-001",
            }
        ],
        "drivers": [{"feature": "SCORE_ORD", "contribucion": 0.0031}],
        "accion_sugerida": "monitorear",
        "borrador_memo": memo,
        "requiere_revision_humana": False,
    }
    datos.update(cambios)
    return json.dumps(datos, ensure_ascii=False)


def _estado():
    estado = estado_inicial_copiloto("¿Cómo va la tasa NCL de 202401?", "run-9")
    estado["triage"] = {"tipo": "riesgo", "cohortes": ["202401"], "filtros": {}}
    estado["llamadas"] = [{"id": "L-001", "herramienta": "cubo_metricas_cohorte"}]
    estado["evidencia"] = [{"herramienta": "cubo_metricas_cohorte", "llamada_id": "L-001"}]
    estado["contexto"] = {"user_id": "analista-secreto", "corte": "202401"}
    return estado


def test_rechaza_numero_literal_y_pide_reescribir() -> None:
    llm = LLMFalso(
        [
            _salida("La tasa observada es 2.34%."),
            _salida(f"La tasa observada es {MARCADOR}."),
        ]
    )

    resultado = nodo_reporte(llm, 32768)(_estado())

    assert MARCADOR in resultado["salida"]["borrador_memo"]
    assert "2.34" not in resultado["salida"]["borrador_memo"]
    assert len(llm.llamadas) == 2
    pedido = llm.llamadas[1]["messages"][1].content
    assert "número literal" in pedido
    assert "Reescríbela" in pedido
    assert all(llamada["options"] == {"num_ctx": 32768} for llamada in llm.llamadas)
    assert "analista-secreto" not in pedido


def test_dos_memos_con_cifra_literal_levantan_error() -> None:
    llm = LLMFalso([_salida("La tasa es 2.34%."), _salida("El saldo es $1,000.")])

    with pytest.raises(ReporteError, match="E-COP-002"):
        nodo_reporte(llm, 16384)(_estado())

    assert len(llm.llamadas) == 2


def test_memo_con_marcador_pasa_al_primer_intento() -> None:
    llm = LLMFalso([_salida(f"En MOB 12 la tasa es {MARCADOR}.")])

    resultado = nodo_reporte(llm, 8192)(_estado())

    assert resultado["salida"]["accion_sugerida"] == "monitorear"
    assert len(llm.llamadas) == 1
    assert "requiere_revision_humana" not in resultado


def test_exploracion_acepta_markdown_y_no_pide_revision() -> None:
    estado = _estado()
    estado["triage"] = {"tipo": "exploracion_cubo", "cohortes": [], "filtros": {}}
    llm = LLMFalso(["El cubo tiene varias cosechas y no pide un dictamen."])

    resultado = nodo_reporte(llm, 8192)(estado)

    assert resultado["requiere_revision_humana"] is False
    assert "cosechas" in resultado["salida"]["respuesta_texto"]
    assert resultado["salida"]["tipo"] == "exploracion_cubo"
    assert "nivel_riesgo" not in resultado["salida"]
    assert "exploracion_cubo" in llm.llamadas[0]["messages"][0].content


def test_exploracion_con_json_de_dictamen_publica_respaldo() -> None:
    estado = _estado()
    estado["triage"] = {"tipo": "exploracion_cubo", "cohortes": [], "filtros": {}}
    llm = LLMFalso([_salida("La tasa es 2.34%."), _salida("El saldo es 1000.")])

    resultado = nodo_reporte(llm, 8192)(estado)

    assert resultado["requiere_revision_humana"] is False
    assert "No alcancé a resumir el cubo" in resultado["salida"]["respuesta_texto"]
    assert "nivel_riesgo" not in resultado["salida"]
    assert len(llm.llamadas) == 2


def test_esquema_invalido_tambien_pide_reescribir() -> None:
    llm = LLMFalso(
        [
            _salida(f"La tasa es {MARCADOR}.", accion_sugerida="subir precio"),
            _salida(f"La tasa es {MARCADOR}.", accion_sugerida="ajustar"),
        ]
    )

    resultado = nodo_reporte(llm, 8192)(_estado())

    assert resultado["salida"]["accion_sugerida"] == "ajustar"
    assert "Reescríbela" in llm.llamadas[1]["messages"][1].content
