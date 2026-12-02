"""Triage con LLM falso: fuera de alcance no entra al análisis."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import pytest

from basecards.copiloto.estado import contexto_de_negocio, estado_inicial_copiloto
from basecards.copiloto.nodos.triage import (
    TEXTO_FUERA_DE_ALCANCE,
    TriageError,
    construir_tramo_triage,
    ruta_tras_triage,
)
from basecards.copiloto.prompts import PROMPT_TRIAGE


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
        return Respuesta(next(self._respuestas), {"prompt_eval_count": 120})


def _json_triage(tipo: str, cohortes: list[str] | None = None) -> str:
    return json.dumps(
        {"tipo": tipo, "cohortes": cohortes or [], "filtros": {}},
        ensure_ascii=False,
    )


def _textos(llm: LLMFalso) -> str:
    pedazos: list[str] = []
    for llamada in llm.llamadas:
        for mensaje in llamada["messages"]:
            pedazos.append(mensaje.content)
    return "\n".join(pedazos)


def test_fuera_de_alcance_termina_sin_analisis() -> None:
    llm = LLMFalso([_json_triage("fuera_de_alcance")])
    visitas: list[dict] = []

    def espia(estado):
        visitas.append(estado)
        return {"pasos_usados": 99}

    resultado = construir_tramo_triage(llm, 8192, espia).invoke(
        estado_inicial_copiloto("¿Qué hora es en la Ciudad de México?", "run-1")
    )

    assert visitas == []
    assert resultado["pasos_usados"] == 0
    assert resultado["salida"]["texto"] == TEXTO_FUERA_DE_ALCANCE
    assert resultado["salida"]["tipo"] == "fuera_de_alcance"
    assert resultado["requiere_revision_humana"] is False
    assert resultado["tokens_leidos"] == 120
    assert len(llm.llamadas) == 1
    assert llm.llamadas[0]["options"] == {"num_ctx": 8192}


def test_riesgo_sigue_al_nodo_de_analisis() -> None:
    llm = LLMFalso([_json_triage("riesgo", ["202401"])])
    visitas: list[str] = []

    def espia(estado):
        visitas.append(estado["triage"]["tipo"])
        return {}

    resultado = construir_tramo_triage(llm, 4096, espia).invoke(
        estado_inicial_copiloto("¿Cómo va el riesgo de la cosecha 202401?", "run-2")
    )

    assert visitas == ["riesgo"]
    assert resultado["triage"]["cohortes"] == ["202401"]
    assert resultado["salida"] is None


@pytest.mark.parametrize("tipo", ["riesgo", "rentabilidad", "comparacion"])
def test_ruta_de_analisis(tipo: str) -> None:
    assert ruta_tras_triage({"triage": {"tipo": tipo}}) == "analisis"


def test_ruta_desconocida_no_entra_a_analisis() -> None:
    assert ruta_tras_triage({"triage": {}}) == "fuera_de_alcance"
    assert ruta_tras_triage({}) == "fuera_de_alcance"


def test_prompt_solo_rechaza_lo_ajeno_al_negocio() -> None:
    assert "exploracion_cubo" in PROMPT_TRIAGE
    assert "consulta_general_o_ayuda" in PROMPT_TRIAGE
    assert "receta de cocina" in PROMPT_TRIAGE
    assert "fuera_de_alcance solo cuando" in PROMPT_TRIAGE


def test_exploracion_sin_filtros_llega_al_analisis() -> None:
    llm = LLMFalso([json.dumps({"tipo": "exploracion_cubo"})])
    visitas: list[dict] = []

    def espia(estado):
        visitas.append(estado["triage"])
        return {}

    construir_tramo_triage(llm, 8192, espia).invoke(
        estado_inicial_copiloto("Dame un overview del cubo.", "run-exp")
    )

    assert visitas == [{"tipo": "exploracion_cubo", "cohortes": [], "filtros": {}}]
    assert ruta_tras_triage({"triage": visitas[0]}) == "analisis"


def test_concepto_clasificado_fuera_responde_como_ayuda() -> None:
    llm = LLMFalso(
        [
            _json_triage("fuera_de_alcance"),
            "Una cosecha agrupa cuentas por mes de origen. El MOB es la edad en meses.",
        ]
    )
    visitas: list[dict] = []

    def espia(estado):
        visitas.append(estado)
        return {}

    resultado = construir_tramo_triage(llm, 8192, espia).invoke(
        estado_inicial_copiloto("¿Qué es una cosecha y qué es el MOB?", "run-concepto")
    )

    assert visitas == []
    assert resultado["triage"]["tipo"] == "consulta_general_o_ayuda"
    assert resultado["salida"]["tipo"] == "consulta_general_o_ayuda"
    assert "MOB" in resultado["salida"]["respuesta_texto"]
    assert resultado["salida"].get("texto") != TEXTO_FUERA_DE_ALCANCE


def test_panorama_clasificado_fuera_entra_al_analisis() -> None:
    llm = LLMFalso([_json_triage("fuera_de_alcance")])
    visitas: list[str] = []

    def espia(estado):
        visitas.append(estado["triage"]["tipo"])
        return {}

    construir_tramo_triage(llm, 8192, espia).invoke(
        estado_inicial_copiloto("Dame un overview del cubo.", "run-panorama")
    )

    assert visitas == ["exploracion_cubo"]


def test_receta_sigue_fuera_de_alcance() -> None:
    llm = LLMFalso([_json_triage("fuera_de_alcance")])
    visitas: list[dict] = []

    def espia(estado):
        visitas.append(estado)
        return {}

    resultado = construir_tramo_triage(llm, 8192, espia).invoke(
        estado_inicial_copiloto("Dame una receta de mole.", "run-receta")
    )

    assert visitas == []
    assert resultado["salida"]["tipo"] == "fuera_de_alcance"
    assert resultado["salida"]["texto"] == TEXTO_FUERA_DE_ALCANCE


def test_ayuda_responde_sin_entrar_al_analisis() -> None:
    llm = LLMFalso(
        [
            _json_triage("consulta_general_o_ayuda"),
            "Puedo explicarte la tasa NCL y cómo pedir un panorama del cubo.",
        ]
    )
    visitas: list[dict] = []

    def espia(estado):
        visitas.append(estado)
        return {}

    resultado = construir_tramo_triage(llm, 8192, espia).invoke(
        estado_inicial_copiloto("¿Qué puedes hacer?", "run-ayuda")
    )

    assert visitas == []
    assert resultado["requiere_revision_humana"] is False
    assert resultado["salida"]["tipo"] == "consulta_general_o_ayuda"
    assert "panorama del cubo" in resultado["salida"]["respuesta_texto"]
    assert "nivel_riesgo" not in resultado["salida"]
    assert ruta_tras_triage({"triage": {"tipo": "consulta_general_o_ayuda"}}) == "ayuda"


def test_triage_pide_reescribir_si_el_json_no_cumple() -> None:
    llm = LLMFalso(["no es json", _json_triage("rentabilidad")])
    visitas: list[str] = []

    def espia(estado):
        visitas.append(estado["triage"]["tipo"])
        return {}

    construir_tramo_triage(llm, 8192, espia).invoke(
        estado_inicial_copiloto("¿El margen de 202401 se sostiene?", "run-3")
    )

    assert visitas == ["rentabilidad"]
    assert len(llm.llamadas) == 2
    assert "Reescríbela" in llm.llamadas[1]["messages"][1].content
    assert all(llamada["options"] == {"num_ctx": 8192} for llamada in llm.llamadas)


def test_triage_falla_tras_dos_intentos() -> None:
    llm = LLMFalso(["{}", "{}"])

    def espia(_estado):
        raise AssertionError("el análisis no debe correr si el triage no clasificó")

    with pytest.raises(TriageError, match="E-COP-001"):
        construir_tramo_triage(llm, 8192, espia).invoke(
            estado_inicial_copiloto("compara estrategias", "run-4")
        )
    assert len(llm.llamadas) == 2


def test_la_identidad_no_viaja_en_el_prompt() -> None:
    llm = LLMFalso([_json_triage("comparacion")])
    secreto = "analista-secreto"

    def espia(_estado):
        return {}

    construir_tramo_triage(llm, 8192, espia).invoke(
        estado_inicial_copiloto(
            "Compara la estrategia champion contra la challenger.",
            "run-5",
            contexto={
                "user_id": secreto,
                "roles": ["rol-que-no-va"],
                "area": "area-que-no-va",
                "corte": "202511",
            },
        )
    )

    texto = _textos(llm)
    assert secreto not in texto
    assert "rol-que-no-va" not in texto
    assert "area-que-no-va" not in texto
    assert "202511" in texto
    assert contexto_de_negocio({"user_id": secreto, "corte": "202511"}) == {"corte": "202511"}
