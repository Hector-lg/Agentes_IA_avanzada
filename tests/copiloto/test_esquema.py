"""El esquema de salida acepta el ejemplo del contrato y rechaza lo que no cabe."""

from __future__ import annotations

import pytest

from basecards.copiloto.esquema import (
    EsquemaError,
    interpretar_salida_conversacional,
    validar_salida,
    validar_salida_conversacional,
)

#: Reconstruido del Manual Anexo E.3 y del issue 09. El repo no trae el JSON del POC.
EJEMPLO_POC = {
    "nivel_riesgo": "alto",
    "rentabilidad_esperada": "{{m.margen.202401.MOB12|pct2}}",
    "confianza": 0.82,
    "evidencia": [
        {
            "herramienta": "cubo_metricas_cohorte",
            "cifra": "{{m.tasa_ncl.202401.MOB12|pct2}}",
            "llamada_id": "L-001",
        }
    ],
    "drivers": [{"feature": "SCORE_ORD", "contribucion": 0.0031}],
    "accion_sugerida": "escalar",
    "borrador_memo": "La tasa NCL de la cosecha es {{m.tasa_ncl.202401.MOB12|pct2}}.",
    "requiere_revision_humana": True,
}


def test_esquema_acepta_el_ejemplo_del_contrato() -> None:
    assert validar_salida(EJEMPLO_POC)["accion_sugerida"] == "escalar"


def test_esquema_acepta_rentabilidad_numerica() -> None:
    datos = {**EJEMPLO_POC, "rentabilidad_esperada": 0.124}
    assert validar_salida(datos)["rentabilidad_esperada"] == 0.124


def test_esquema_rechaza_campo_faltante() -> None:
    datos = dict(EJEMPLO_POC)
    del datos["nivel_riesgo"]
    with pytest.raises(EsquemaError, match="E-COP-010"):
        validar_salida(datos)


def test_esquema_rechaza_accion_sugerida_invalida() -> None:
    datos = {**EJEMPLO_POC, "accion_sugerida": "Escalar a Riesgo de Modelos"}
    with pytest.raises(EsquemaError, match="accion_sugerida"):
        validar_salida(datos)


def test_esquema_rechaza_campo_extra() -> None:
    datos = {**EJEMPLO_POC, "titulo": "Memo de riesgo"}
    with pytest.raises(EsquemaError, match="E-COP-010"):
        validar_salida(datos)


def test_contrato_ligero_no_exige_dictamen() -> None:
    datos = {
        "respuesta_texto": "El cubo tiene tres cortes.",
        "datos_resumen": {"cortes": 3},
    }
    assert validar_salida_conversacional(datos)["respuesta_texto"].startswith("El cubo")
    with pytest.raises(EsquemaError, match="E-COP-010"):
        validar_salida(datos)


def test_markdown_suelto_se_envuelve_sin_error_de_esquema() -> None:
    datos = interpretar_salida_conversacional(
        "Puedo orientar sobre riesgo sin consultar una cosecha.",
        tipo="consulta_general_o_ayuda",
    )
    assert datos["tipo"] == "consulta_general_o_ayuda"
    assert "cosecha" in datos["respuesta_texto"]
    assert "nivel_riesgo" not in datos
