"""Consultas de los tableros del MPDC (issue #11): se prueban sin UI contra el scoring del cubo de
prueba; las páginas se cargan con `streamlit.testing` para confirmar que corren sin error."""

from __future__ import annotations

import json
import shutil

import numpy as np
import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from basecards.ingesta.corte import leer_corte
from basecards.modelo import consultas
from basecards.modelo.config import LLAVE_FILA, ROOT
from basecards.modelo.puntuar import NOMBRE_EVENTO, puntuar

PAGINAS = ROOT / "dashboard" / "paginas"


@pytest.fixture(scope="module")
def salidas(modelo_entrenado, tmp_path_factory):
    """Scoring del cubo de prueba y las rutas de sus salidas, del corte y del bundle."""
    _, dir_modelos, dir_cortes = modelo_entrenado
    dir_pred = tmp_path_factory.mktemp("predicciones")
    puntuar(202609, dir_cortes=dir_cortes, dir_modelos=dir_modelos, dir_salida=dir_pred)
    dirs = {"dir_predicciones": dir_pred, "dir_cortes": dir_cortes, "dir_modelos": dir_modelos}
    return consultas.fuentes(202609, **dirs), dirs


@pytest.fixture
def entorno(salidas, monkeypatch):
    """Variables con que las páginas encuentran las salidas del cubo de prueba."""
    _, dirs = salidas
    monkeypatch.setenv("FECHA_CORTE", "202609")
    monkeypatch.setenv("DIR_PREDICCIONES", str(dirs["dir_predicciones"]))
    monkeypatch.setenv("DIR_CORTES", str(dirs["dir_cortes"]))
    monkeypatch.setenv("MPDC_DIR_MODELOS", str(dirs["dir_modelos"]))
    st.cache_data.clear()
    return dirs


def _tabla_corte(f: consultas.Fuentes, indicador: str) -> pd.DataFrame:
    """Predicciones de un indicador unidas al corte, con la llave como texto."""
    pred = pd.read_parquet(f.predicciones)
    corte = leer_corte(f.corte, dir_cortes=f.corte_parquet.parent.parent)
    for c in LLAVE_FILA[1:-1]:
        corte[c] = corte[c].astype(str)
    return pred.loc[pred["indicador"] == indicador].merge(corte, on=LLAVE_FILA)


def test_fuentes_sin_scoring_o_con_formato_anterior(salidas, tmp_path):
    f, dirs = salidas
    with pytest.raises(consultas.DatosNoDisponibles, match="puntuar"):
        consultas.fuentes(
            202609, dir_predicciones=tmp_path / "vacio", dir_cortes=dirs["dir_cortes"]
        )
    copia = tmp_path / "pred"
    shutil.copytree(f.dir_predicciones, copia / "202609")
    ancho = pd.DataFrame({"VINTAGE": [202401], "MOB": [0], "tasa_ncl_q50": [0.01]})
    ancho.to_parquet(copia / "202609" / "predicciones.parquet")
    viejo = consultas.fuentes(202609, **{**dirs, "dir_predicciones": copia})
    with pytest.raises(consultas.DatosNoDisponibles, match="formato anterior"):
        consultas.resumen_corte(viejo)


def test_opciones(salidas, cubo):
    f, _ = salidas
    op = consultas.opciones(f)
    assert op["indicadores"] == ["tasa_ncl", "tasa_over30"]
    assert set(op["cosechas"]) == set(cubo["STRATEGY"])
    daria = cubo.loc[cubo["STRATEGY"] == "DARIA 2.0"]
    assert op["cosechas"]["DARIA 2.0"] == sorted(daria["VINTAGE"].unique().tolist())
    assert set(op["segmentos"]["DARIA 2.0"]) == {s.strip() for s in daria["STRATEGY_SEGMENT"]}


def test_resumen_corte_coincide_con_el_scoring(salidas):
    f, _ = salidas
    evento = json.loads((f.dir_predicciones / NOMBRE_EVENTO).read_text(encoding="utf-8"))
    res = consultas.resumen_corte(f).set_index("indicador")
    for ind, r in evento["resumen"]["por_indicador"].items():
        assert res.at[ind, "filas_corte"] == r["filas_nuevas"]
        assert round(res.at[ind, "pct_fuera"], 2) == r["pct_fuera_de_intervalo_filas_nuevas"]
        assert res.at[ind, "candidatas_k01"] == r["candidatas_k01"]
    assert np.allclose(res["pct_arriba"] + res["pct_abajo"], res["pct_fuera"])


@pytest.mark.parametrize(
    ("indicador", "num", "den"),
    [
        ("tasa_ncl", "NCLAMTS", "ENRAMTS"),
        ("tasa_over30", "OVER30ACCTS", "ENRACCTS"),
    ],
)
def test_curvas_vintage_son_razon_de_sumas(salidas, indicador, num, den):
    f, _ = salidas
    estrategia, cosechas = "r.Reca champ", [202508, 202511]
    curvas = consultas.curvas_vintage(f, indicador, estrategias=[estrategia], cosechas=cosechas)
    assert set(curvas["STRATEGY"]) == {estrategia} and set(curvas["VINTAGE"]) <= set(cosechas)
    assert (curvas["q05"] <= curvas["q50"]).all() and (curvas["q50"] <= curvas["q95"]).all()

    t = _tabla_corte(f, indicador)
    t = t.loc[(t["STRATEGY"] == estrategia) & t["VINTAGE"].isin(cosechas) & (t[den] > 0)]
    g = t.assign(q50w=t["q50"] * t[den]).groupby(["VINTAGE", "MOB"])
    esperado = (g[num].sum() / g[den].sum()).rename("observado").to_frame()
    esperado["q50"] = g["q50w"].sum() / g[den].sum()
    esperado["cohortes"] = g.size()
    obtenido = curvas.set_index(["VINTAGE", "MOB"]).sort_index()
    assert np.allclose(obtenido["observado"], esperado["observado"])
    assert np.allclose(obtenido["q50"], esperado["q50"])
    assert (obtenido["cohortes"] == esperado["cohortes"]).all()
    with pytest.raises(ValueError, match="desconocido"):
        consultas.curvas_vintage(f, "margen_por_cuenta")  # no está en el contrato E2 → E3


def test_fuera_de_intervalo(salidas):
    f, _ = salidas
    pred = pd.read_parquet(f.predicciones)
    fuera = pred.loc[pred["fuera_de_intervalo"]]
    t = consultas.fuera_de_intervalo(f, limite=5)
    assert len(t) == 5 and t["total"].iat[0] == fuera["fuera_de_tiempo"].sum()
    assert (t["PERF_MONTH"] == 202609).all() and t["desviacion"].is_monotonic_decreasing
    assert (t["lado"] == np.where(t["observado"] > t["q95"], "arriba", "abajo")).all()
    todas = consultas.fuera_de_intervalo(f, indicador="tasa_ncl", solo_corte=False, limite=10**6)
    assert len(todas) == (fuera["indicador"] == "tasa_ncl").sum()
    k01 = consultas.fuera_de_intervalo(f, solo_corte=False, solo_k01=True, limite=10**6)
    assert len(k01) == (fuera["enraccts"] >= 200).sum() > 0
    assert k01["candidata_k01"].all() and k01["driver_1"].notna().all()


def test_pagina_vintage_carga(entorno):
    at = AppTest.from_file(str(PAGINAS / "mpdc_vintage.py"), default_timeout=60).run()
    assert not at.exception and not at.error
    assert [m.label.split(":")[0] for m in at.metric] == ["Tasa NCL", "Tasa Over30"]
    assert len(at.dataframe) == 2  # datos de la gráfica y cohortes fuera de intervalo
    at.sidebar.radio[0].set_value("tasa_over30")
    at.toggle[1].set_value(True)
    at.run()
    assert not at.exception and at.subheader[0].value.startswith("Tasa Over30")


def test_pagina_sin_scoring_explica_que_correr(entorno, monkeypatch, tmp_path):
    monkeypatch.setenv("DIR_PREDICCIONES", str(tmp_path))
    at = AppTest.from_file(str(PAGINAS / "mpdc_vintage.py"), default_timeout=60).run()
    assert not at.exception and "basecards.modelo.puntuar" in at.error[0].value


def test_riesgo_rentabilidad_es_el_ranking_del_scoring(salidas):
    f, _ = salidas
    rk = pd.read_parquet(f.ranking)
    rr = consultas.riesgo_rentabilidad(f)
    assert list(rr["ranking"]) == list(range(1, len(rk) + 1))
    assert list(rr["STRATEGY_SEGMENT"]) == list(rk["STRATEGY_SEGMENT"])
    for c in ("margen_por_cuenta_q50", "tasa_ncl_q50", "tasa_over30_q95"):
        assert np.allclose(rr[c], rk[c]), c
    assert (rr["cuentas"] == rk["cuentas"]).all() and (rr["cohortes"] == rk["cohortes"]).all()
    daria = consultas.riesgo_rentabilidad(f, por_segmento=False, familia="DARIA")
    assert set(daria["STRATEGY"]) <= {"DARIA 1.6", "DARIA 2.0"} and daria["STRATEGY"].is_unique
    assert daria["margen_por_cuenta_q50"].is_monotonic_decreasing
    recientes = consultas.riesgo_rentabilidad(f, vintage_desde=202601, vintage_hasta=202609)
    assert 0 < recientes["cohortes"].sum() < rr["cohortes"].sum()


def test_calidad_modelo(salidas):
    f, _ = salidas
    meta = json.loads((f.bundle / "bundle.json").read_text(encoding="utf-8"))
    q = consultas.calidad_modelo(f)
    res = q["resumen"].set_index("indicador")
    for obj, r in meta["metricas"]["objetivos"].items():
        assert res.at[obj, "cobertura_cqr"] == r["cobertura_cqr"]
        assert res.at[obj, "mejora_vs_arbol_pct"] == r["mejora_pinball_q50_vs_arbol_pct"]
    cob = q["cobertura"].set_index(["fuente", "indicador", "familia"])["cobertura"]
    assert cob[("backtest con CQR", "tasa_ncl", "Todas")] == res.at["tasa_ncl", "cobertura_cqr"]
    corte = consultas.resumen_corte(f).set_index("indicador")
    for ind in ("tasa_ncl", "tasa_over30"):
        assert np.isclose(
            cob[("filas del corte", ind, "Todas")], 1 - corte.at[ind, "pct_fuera"] / 100
        )
    pin = q["pinball"]
    assert (
        len(pin) == len(meta["metricas"]["origenes"]) * 3 * 2
        and pin["origen"].is_monotonic_increasing
    )
    assert q["kpis"]["mejora_vs_curva_pct"][0] == res["mejora_vs_curva_pct"].min()
    assert q["umbrales"] == meta["nivel_riesgo"]["umbrales"] and q["modelo"]["version"] == 1


def test_pagina_rentabilidad_carga(entorno):
    at = AppTest.from_file(str(PAGINAS / "mpdc_rentabilidad.py"), default_timeout=60).run()
    assert not at.exception and not at.error
    assert len(at.metric) == 4 and len(at.dataframe) == 2  # ranking y métricas del backtest
    at.sidebar.toggle[0].set_value(False)
    at.sidebar.selectbox[0].set_value("DARIA")
    at.run()
    assert not at.exception and set(at.dataframe[0].value["STRATEGY"]) <= {"DARIA 1.6", "DARIA 2.0"}
