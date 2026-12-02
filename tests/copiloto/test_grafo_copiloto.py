"""Grafo del Copiloto de punta a punta, con un LLM falso y el cubo sintético."""

from __future__ import annotations

import json

from langchain_core.messages import AIMessage, ToolMessage

from basecards.copiloto.estado import estado_inicial_copiloto
from basecards.copiloto.grafo import construir_grafo_copiloto
from basecards.copiloto.herramientas import ModeloFijo, herramientas_copiloto
from basecards.copiloto.herramientas.comun import PATRON_LLAMADA_ID
from basecards.copiloto.nodos.triage import TEXTO_FUERA_DE_ALCANCE
from tests.copiloto.conftest import CORTE

MARCADOR = "{{m.tasa_ncl.todas.MOB12|pct2}}"
SQL = f"SELECT 12 AS MOB, 0.0234 AS tasa_ncl FROM cubo WHERE VINTAGE = {CORTE} LIMIT 1"


class LLMFalso:
    """Triage y Reporte se distinguen por el prompt; Análisis sigue un guion."""

    def __init__(self, triage: str, analisis: list, reporte) -> None:
        self.triage = triage
        self.analisis = list(analisis)
        self.reporte = reporte
        self.invocaciones: list[list] = []

    def bind_tools(self, tools, **kwargs):
        return self

    def invoke(self, messages, **kwargs):
        self.invocaciones.append(list(messages))
        sistema = getattr(messages[0], "content", "") if messages else ""
        if "nodo de triage" in sistema:
            return AIMessage(content=self.triage)
        if "nodo de ayuda" in sistema:
            return AIMessage(
                content=json.dumps(
                    {
                        "respuesta_texto": "Puedo orientar sobre riesgo, rentabilidad y el cubo.",
                        "datos_resumen": None,
                    },
                    ensure_ascii=False,
                )
            )
        if "nodo de reporte" in sistema:
            contenido = self.reporte(messages) if callable(self.reporte) else self.reporte
            return AIMessage(content=contenido)
        paso = self.analisis.pop(0)
        return paso(messages) if callable(paso) else paso


def _triage(tipo: str) -> str:
    return json.dumps({"tipo": tipo, "cohortes": ["202401"], "filtros": {}})


def _pide_consulta() -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {"name": "cubo_consultar", "args": {"sql": SQL}, "id": "c1", "type": "tool_call"}
        ],
    )


def _ids_propios(mensajes) -> list[str]:
    return [
        PATRON_LLAMADA_ID.search(m.content).group(1)
        for m in mensajes
        if isinstance(m, ToolMessage) and PATRON_LLAMADA_ID.search(m.content)
    ]


def _cierra_analisis():
    def responder(mensajes):
        citado = _ids_propios(mensajes)[0]
        return AIMessage(
            content=json.dumps(
                {
                    "evidencia": [
                        {"llamada_id": citado, "herramienta": "cubo_consultar", "hallazgo": "NCL"}
                    ],
                    "pendientes": [],
                }
            )
        )

    return responder


def _reporte_valido(messages) -> str:
    texto = messages[-1].content
    datos = json.loads(texto.split("<datos", 1)[1].split(">", 1)[1].split("</datos>", 1)[0])
    evidencia = datos.get("evidencia") or []
    llamada = (datos.get("llamadas") or [{}])[0]
    citada = evidencia[0]["llamada_id"] if evidencia else llamada.get("id", "c1")
    cuerpo = {
        "nivel_riesgo": "alto",
        "rentabilidad_esperada": MARCADOR,
        "confianza": 0.82,
        "evidencia": [{"herramienta": "cubo_consultar", "cifra": MARCADOR, "llamada_id": citada}],
        "drivers": [{"feature": "SCORE_ORD", "contribucion": 0.0031}],
        "accion_sugerida": "monitorear",
        "borrador_memo": f"En MOB 12 la tasa es {MARCADOR}.",
        "requiere_revision_humana": False,
    }
    return json.dumps(cuerpo, ensure_ascii=False)


def _reporte_invalido(_messages) -> str:
    return json.dumps({"accion_sugerida": "subir precio"})


def _grafo(llm, herramientas):
    return construir_grafo_copiloto(llm, herramientas, None)


def _correr(llm, herramientas, config):
    estado = estado_inicial_copiloto(
        "¿Cómo va la tasa NCL?",
        "run-grafo",
        contexto={"user_id": "analista-secreto", "corte": "202401"},
    )
    return _grafo(llm, herramientas).invoke(estado, config=config)


def test_fuera_de_alcance_responde_texto_fijo_sin_herramientas(config, cubo, tmp_path) -> None:
    llm = LLMFalso(_triage("fuera_de_alcance"), [], _reporte_valido)
    herramientas = herramientas_copiloto(cubo, ModeloFijo(), dir_workspaces=tmp_path)

    final = _correr(llm, herramientas, config)

    assert final["salida"]["texto"] == TEXTO_FUERA_DE_ALCANCE
    assert final["llamadas"] == []
    assert len(llm.invocaciones) == 1
    assert llm.analisis == []


def test_ayuda_termina_sin_llamadas_ni_revision(config, cubo, tmp_path) -> None:
    llm = LLMFalso(_triage("consulta_general_o_ayuda"), [], _reporte_valido)
    herramientas = herramientas_copiloto(cubo, ModeloFijo(), dir_workspaces=tmp_path)

    final = _correr(llm, herramientas, config)

    assert final["llamadas"] == []
    assert final["requiere_revision_humana"] is False
    assert final["salida"]["tipo"] == "consulta_general_o_ayuda"
    assert "cubo" in final["salida"]["respuesta_texto"]
    assert "nivel_riesgo" not in final["salida"]
    assert "__interrupt__" not in final
    assert llm.analisis == []


def test_exploracion_consulta_el_cubo_y_cierra_en_texto(config, cubo, tmp_path) -> None:
    def reporte(_messages) -> str:
        return json.dumps(
            {
                "respuesta_texto": "El cubo cargado muestra la tasa del corte.",
                "datos_resumen": {"herramienta": "cubo_consultar"},
            },
            ensure_ascii=False,
        )

    llm = LLMFalso(
        json.dumps({"tipo": "exploracion_cubo", "cohortes": [], "filtros": {}}),
        [_pide_consulta(), _cierra_analisis()],
        reporte,
    )
    herramientas = herramientas_copiloto(cubo, ModeloFijo(), dir_workspaces=tmp_path)

    final = _correr(llm, herramientas, config)
    sistemas = [llamada[0].content for llamada in llm.invocaciones]

    assert final["llamadas"][0]["herramienta"] == "cubo_consultar"
    assert final["requiere_revision_humana"] is False
    assert final["salida"]["respuesta_texto"] == "El cubo cargado muestra la tasa del corte."
    assert final["salida"]["datos_resumen"] == {"herramienta": "cubo_consultar"}
    assert "nivel_riesgo" not in final["salida"]
    assert "__interrupt__" not in final
    assert any("No exigas cosecha" in texto for texto in sistemas)


def test_esquema_invalido_tras_dos_intentos_pide_revision(config, cubo, tmp_path) -> None:
    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.types import Command

    llm = LLMFalso(
        _triage("riesgo"),
        [_pide_consulta(), _cierra_analisis()],
        _reporte_invalido,
    )
    herramientas = herramientas_copiloto(cubo, ModeloFijo(), dir_workspaces=tmp_path)
    grafo = construir_grafo_copiloto(llm, herramientas, MemorySaver())
    estado = estado_inicial_copiloto(
        "¿Cómo va la tasa NCL?",
        "run-grafo",
        contexto={"user_id": "analista-secreto", "corte": "202401"},
    )

    final = grafo.invoke(estado, config=config)

    assert final["requiere_revision_humana"] is True
    assert "esquema_invalido" in final["motivo_cierre"]
    assert "__interrupt__" in final
    assert final["__interrupt__"][0].value["rol_requerido"] == "analista"
    assert final.get("entregada") is not True
    reportes = [llamada for llamada in llm.invocaciones if "nodo de reporte" in llamada[0].content]
    assert len(reportes) == 2
    antes = len(llm.invocaciones)

    reanudado = grafo.invoke(Command(resume={"decision": "rechazar"}), config=config)

    assert reanudado.get("decision_aprobacion") == "rechazar"
    assert reanudado.get("entregada") is not True
    assert len(llm.invocaciones) == antes


def test_punta_a_punta_sustituye_marcadores_y_descarta_la_confianza_del_modelo(
    config, cubo, tmp_path
) -> None:
    llm = LLMFalso(_triage("riesgo"), [_pide_consulta(), _cierra_analisis()], _reporte_valido)
    herramientas = herramientas_copiloto(cubo, ModeloFijo(), dir_workspaces=tmp_path)

    final = _correr(llm, herramientas, config)
    salida = final["salida"]

    assert final["llamadas"][0]["herramienta"] == "cubo_consultar"
    assert "2.34%" in salida["borrador_memo"]
    assert "{{m." not in salida["borrador_memo"]
    assert salida["confianza"] == 0.7
    assert salida["confianza"] != 0.82
    assert final["confianza_llm"] == 0.82
    assert salida["requiere_revision_humana"] is False
    visto = " ".join(
        getattr(m, "content", "") or "" for llamada in llm.invocaciones for m in llamada
    )
    assert "analista-secreto" not in visto
