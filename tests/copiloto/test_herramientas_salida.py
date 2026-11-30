"""Herramientas del MPDC (sin modelo) y de salida del Copiloto (#43)."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from basecards.copiloto.herramientas.modelo import (
    ErrorModelo,
    ModeloFijo,
    ModeloMPDC,
    herramientas_modelo,
)
from basecards.copiloto.herramientas.salida import (
    MATRIZ_ACCION,
    accion_sugerida,
    herramientas_salida,
    memo,
)
from basecards.modelo.config import LLAVE_COHORTE
from basecards.plataforma.herramientas import efecto_de, herramientas_de


def test_son_herramientas_de_lectura_del_copiloto():
    for herramienta in [*herramientas_modelo(ModeloFijo()), *herramientas_salida()]:
        assert herramienta.name in herramientas_de("copiloto")
        assert efecto_de(herramienta.name) == "lectura"
        assert not {"user_id", "roles", "area"} & set(herramienta.args)


@pytest.mark.parametrize(
    ("nivel", "margen", "accion"),
    [
        ("bajo", 120.0, "escalar"),
        ("bajo", -5.0, "ajustar"),
        ("medio", 80.0, "monitorear"),
        ("alto", 15.0, "ajustar"),
        ("alto", 0.0, "recortar"),
        ("critico", 999.0, "recortar"),
    ],
)
def test_accion_sale_de_la_matriz(nivel, margen, accion):
    r = accion_sugerida(
        {"nivel_riesgo": nivel, "margen_por_cuenta_q50": margen, "llamada_id": "c1"}
    )
    assert r["accion_sugerida"] == accion and r["llamada_id"] == "c1"
    assert r["regla"].startswith(f"riesgo {nivel} con margen esperado")


def test_matriz_cubre_cada_nivel_y_signo():
    assert set(MATRIZ_ACCION.values()) == {"escalar", "recortar", "ajustar", "monitorear"}
    assert len(MATRIZ_ACCION) == 8


def test_accion_rechaza_nivel_desconocido_o_sin_llamada():
    with pytest.raises(ValidationError):
        accion_sugerida({"nivel_riesgo": "regular", "margen_por_cuenta_q50": 1, "llamada_id": "c"})
    with pytest.raises(ValidationError):
        accion_sugerida({"nivel_riesgo": "bajo", "margen_por_cuenta_q50": 1, "llamada_id": ""})


def test_memo_cita_cada_llamada(config):
    items = [
        {"llamada_id": "c1", "herramienta": "cubo_curva_vintage", "hallazgo": "NCL sube en 202605"},
        {"llamada_id": "c2", "herramienta": "modelo_curva_esperada", "hallazgo": "Fuera de banda"},
    ]
    (draft,) = [t for t in herramientas_salida() if t.name == "draft_risk_memo"]
    r = json.loads(draft.invoke({"evidencia": items}, config=config))
    assert r["citas"] == ["c1", "c2"]
    assert "1. NCL sube en 202605 (fuente: cubo_curva_vintage, llamada c1)" in r["memo"]
    with pytest.raises(ValueError, match="Sin evidencia no hay memo"):
        memo([])


def test_curva_esperada_pide_la_cohorte_completa():
    modelo = ModeloMPDC(lambda: None)
    with pytest.raises(ErrorModelo, match="faltan CHANNEL, AGE_TAG, SCORE_TAG"):
        modelo.curva_esperada({d: "x" for d in LLAVE_COHORTE[:4]})
    with pytest.raises(ErrorModelo, match="El MPDC no está disponible"):
        modelo.curva_esperada(dict.fromkeys(LLAVE_COHORTE, "x") | {"VINTAGE": 202401})


@pytest.mark.parametrize(
    ("filtro", "mensaje"),
    [
        ({"estrategia": "DARIA"}, "Filtros desconocidos: estrategia"),
        ({"top": 50}, "top va de 1 a 20"),
    ],
)
def test_comparar_estrategias_valida_el_filtro(filtro, mensaje):
    with pytest.raises(ErrorModelo, match=mensaje):
        ModeloMPDC(lambda: None).comparar_estrategias(filtro)


def test_modelo_fijo_por_la_herramienta(config):
    curva = {"nivel_riesgo": "alto", "curva": {"columnas": ["MOB"], "filas": [[0]]}}
    tools = {t.name: t for t in herramientas_modelo(ModeloFijo(curva=curva))}
    llave = dict.fromkeys(LLAVE_COHORTE, "x")
    r = json.loads(tools["modelo_curva_esperada"].invoke({"llave": llave}, config=config))
    assert r["nivel_riesgo"] == "alto" and r["llave"] == llave
    assert r["llamada_id"].startswith("ll-")
    r = json.loads(tools["modelo_comparar_estrategias"].invoke({"filtro": {}}, config=config))
    assert r["total"] == 0
