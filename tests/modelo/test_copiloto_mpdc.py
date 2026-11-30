"""Herramientas del MPDC del Copiloto (#43) contra el modelo de prueba: mismas cifras que la API."""

from __future__ import annotations

import json

import pytest

from basecards.api import rutas_mpdc
from basecards.api.esquemas import SolicitudScore
from basecards.copiloto.herramientas.modelo import MOBS_POR_OMISION, ErrorModelo, ModeloMPDC
from basecards.modelo.config import LLAVE_COHORTE
from basecards.plataforma.herramientas import MAX_SALIDA_HERRAMIENTA


@pytest.fixture(scope="module")
def estado(modelo_entrenado):
    _, dir_modelos, dir_cortes = modelo_entrenado
    return rutas_mpdc.cargar_estado(202609, dir_modelos=dir_modelos, dir_cortes=dir_cortes)


@pytest.fixture(scope="module")
def cohorte(estado):
    o = estado.originacion.sort_values("MOB_ULTIMO", ascending=False).iloc[0]
    return {c: (int(o[c]) if c == "VINTAGE" else str(o[c])) for c in LLAVE_COHORTE}


def test_curva_esperada_es_la_de_score_cohorte(estado, cohorte):
    r = ModeloMPDC(estado).curva_esperada(cohorte, [0, 6, 12])
    api = rutas_mpdc.score_cohorte(SolicitudScore(cohorte=cohorte, mobs=[0, 6, 12]), estado)
    assert r["nivel_riesgo"] == api["nivel_riesgo"]
    assert r["cohorte_en_corte"] is True
    filas = {f[0]: dict(zip(r["curva"]["columnas"], f, strict=True)) for f in r["curva"]["filas"]}
    assert sorted(filas) == [0, 6, 12]
    for p in api["curva"]:
        assert filas[p["MOB"]]["tasa_ncl_q50"] == pytest.approx(p["q50"], rel=1e-5)
    for p in api["margen_esperado"]:
        assert filas[p["MOB"]]["margen_por_cuenta_q95"] == pytest.approx(p["q95"], rel=1e-5)
    assert len(r["drivers_ncl"]) == 3
    assert r["desviaciones"]["columnas"][0] == "indicador"


def test_curva_por_omision_cabe_en_la_salida_de_la_herramienta(estado, cohorte):
    r = ModeloMPDC(estado).curva_esperada(cohorte)
    assert [f[0] for f in r["curva"]["filas"]] == MOBS_POR_OMISION
    assert len(json.dumps(r, ensure_ascii=False)) < MAX_SALIDA_HERRAMIENTA
    with pytest.raises(ErrorModelo, match="a lo más 13 MOB"):
        ModeloMPDC(estado).curva_esperada(cohorte, list(range(14)))


def test_comparar_estrategias_es_el_ranking_con_nivel(estado):
    r = ModeloMPDC(estado).comparar_estrategias({"por_segmento": False, "top": 3})
    api = rutas_mpdc.ranking(estado, por_segmento=False, top=3)
    assert r["total"] == api["total"] and r["horizonte_mob"] == 12
    assert [f[1] for f in r["filas"]] == [f["STRATEGY"] for f in api["ranking"]]
    margen = r["columnas"].index("margen_por_cuenta_q50")
    assert [f[margen] for f in r["filas"]] == sorted((f[margen] for f in r["filas"]), reverse=True)
    nivel = r["columnas"].index("nivel_riesgo")
    assert {f[nivel] for f in r["filas"]} <= {"bajo", "medio", "alto", "critico"}


def test_cohorte_inexistente_y_estado_perezoso(estado, cohorte):
    llamadas = []
    modelo = ModeloMPDC(lambda: llamadas.append(1) or estado)
    r = modelo.curva_esperada(cohorte | {"VINTAGE": 202301}, [0, 1])
    assert r["cohorte_en_corte"] is False
    assert any("no está en el corte" in a for a in r["advertencias"])
    assert llamadas == [1]
