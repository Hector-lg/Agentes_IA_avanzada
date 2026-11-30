"""Nodo Análisis del Copiloto (#43) de punta a punta: LLM falso, cubo sintético y MPDC fijo."""

from __future__ import annotations

import json

import pytest
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from basecards.copiloto.herramientas import (
    HERRAMIENTAS_COPILOTO,
    ModeloFijo,
    herramientas_copiloto,
    solo_lectura,
)
from basecards.copiloto.herramientas.comun import PATRON_LLAMADA_ID
from basecards.copiloto.nodos.analisis import construir_analisis, nodo_analisis
from basecards.plataforma.herramientas import (
    ESCRITURA_SOPORTE,
    herramienta_segura,
    herramientas_de,
)
from tests.copiloto.conftest import CORTE

COHORTE = {"VINTAGE": 202401, "STRATEGY": "x", "STRATEGY_SEGMENT": "x", "PRODUCT": "x"}


class LLMGuion:
    """Responde con el guion en orden; un paso puede ser función de los mensajes recibidos."""

    def __init__(self, *pasos) -> None:
        self.pasos, self.recibidos = list(pasos), []

    def bind_tools(self, tools, **kwargs):
        self.herramientas = [t.name for t in tools]
        return self

    def invoke(self, mensajes, config=None, **kwargs):
        self.recibidos.append(list(mensajes))
        paso = self.pasos.pop(0)
        return paso(mensajes) if callable(paso) else paso


def _pide(*llamadas: tuple[str, dict, str]) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": n, "args": a, "id": i, "type": "tool_call"} for n, a, i in llamadas],
    )


def _ids_propios(mensajes) -> list[str]:
    """Los llamada_id que el modelo leyó en las respuestas de las herramientas."""
    return [
        PATRON_LLAMADA_ID.search(m.content).group(1)
        for m in mensajes
        if isinstance(m, ToolMessage) and PATRON_LLAMADA_ID.search(m.content)
    ]


def _cierra(*hallazgos: str, ids=None):
    def responder(mensajes):
        citados = ids if ids is not None else _ids_propios(mensajes)
        evidencia = [
            {"llamada_id": i, "herramienta": "cubo", "hallazgo": h}
            for i, h in zip(citados, hallazgos, strict=False)
        ]
        return AIMessage(content=json.dumps({"evidencia": evidencia, "pendientes": []}))

    return responder


@pytest.fixture
def herramientas(cubo, tmp_path):
    curva = {"nivel_riesgo": "alto", "curva": {"columnas": ["MOB"], "filas": [[12]]}}
    return herramientas_copiloto(cubo, ModeloFijo(curva=curva), dir_workspaces=tmp_path)


def _correr(llm, herramientas, config, **estado):
    nodo = nodo_analisis(construir_analisis(llm, herramientas))
    return nodo({"entrada": "¿Cómo va 202401 contra lo esperado?", **estado}, config)


def test_registro_solo_lectura_del_catalogo(herramientas):
    assert tuple(h.name for h in herramientas) == HERRAMIENTAS_COPILOTO
    assert set(HERRAMIENTAS_COPILOTO) <= set(herramientas_de("copiloto"))
    assert not set(HERRAMIENTAS_COPILOTO) & set(ESCRITURA_SOPORTE)


def test_rechaza_herramientas_de_escritura(herramientas):
    @herramienta_segura(efecto="escritura")
    def ticket_crear(titulo: str) -> str:
        """Crea un ticket."""
        return titulo

    with pytest.raises(ValueError, match="sobran: ticket_crear"):
        solo_lectura([*herramientas, ticket_crear])
    with pytest.raises(ValueError, match="solo usa herramientas de lectura"):
        construir_analisis(LLMGuion(), [ticket_crear])


def test_dos_herramientas_y_cierre_con_evidencia(herramientas, config):
    llm = LLMGuion(
        _pide(
            (
                "cubo_metricas_cohorte",
                {"llave": {"VINTAGE": 202401}, "mob_desde": 0, "mob_hasta": 2},
                "c1",
            ),
            ("modelo_curva_esperada", {"llave": COHORTE}, "c2"),
        ),
        _cierra("NCL de 202401 a MOB 2", "Riesgo alto según el MPDC"),
    )
    r = _correr(llm, herramientas, config, triage={"tipo": "riesgo", "cohortes": [COHORTE]})
    assert [ll["herramienta"] for ll in r["llamadas"]] == [
        "cubo_metricas_cohorte",
        "modelo_curva_esperada",
    ]
    # La evidencia cita el llamada_id de la respuesta y sale con el id real del registro
    assert [e["llamada_id"] for e in r["evidencia"]] == ["c1", "c2"]
    assert r["requiere_revision_humana"] is False
    assert r["pasos_usados"] == 1
    sistema, entrada = llm.recibidos[0][:2]
    assert isinstance(sistema, SystemMessage) and "máximo 8 rondas" in sistema.content
    assert "<triage>" in entrada.content and str(CORTE) not in sistema.content
    assert llm.herramientas == list(HERRAMIENTAS_COPILOTO)


def test_evidencia_inventada_se_rechaza_y_se_corrige(herramientas, config):
    llm = LLMGuion(
        _pide(("cubo_describir_corte", {"corte_id": CORTE}, "c1")),
        _cierra("Dato sin llamada", ids=["ll-0000000000"]),
        _cierra("Filas del corte"),
    )
    r = _correr(llm, herramientas, config)
    reclamo = llm.recibidos[-1][-1].content
    assert "'ll-0000000000' no corresponde a ninguna llamada" in reclamo
    assert [e["llamada_id"] for e in r["evidencia"]] == ["c1"]
    assert r["requiere_revision_humana"] is False


def test_sin_evidencia_pide_revision_humana(herramientas, config):
    llm = LLMGuion(
        _pide(("cubo_describir_corte", {"corte_id": CORTE}, "c1")),
        AIMessage(content=json.dumps({"evidencia": [], "pendientes": ["No hay datos de MOB 24"]})),
    )
    r = _correr(llm, herramientas, config)
    assert r["evidencia"] == [] and r["requiere_revision_humana"] is True
    assert "MOB 24" in r["mensajes"][0].content


def test_evidencia_que_nunca_cuadra_termina_en_revision(herramientas, config):
    inventada = _cierra("x", ids=["ll-0000000000"])
    llm = LLMGuion(
        _pide(("cubo_describir_corte", {"corte_id": CORTE}, "c1")), inventada, inventada, inventada
    )
    r = _correr(llm, herramientas, config)
    assert r["requiere_revision_humana"] is True
