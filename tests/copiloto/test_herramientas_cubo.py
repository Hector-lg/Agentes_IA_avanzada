"""Herramientas del cubo del Copiloto (#43) sobre el cubo sintético de Soporte en DuckDB."""

from __future__ import annotations

import csv
import json

import duckdb
import pandas as pd
import pytest

from basecards.copiloto.herramientas import cubo as mod
from basecards.copiloto.herramientas.comun import PATRON_LLAMADA_ID
from basecards.copiloto.herramientas.cubo import ErrorCubo, herramientas_cubo
from basecards.ingesta.corte import meses_entre
from basecards.plataforma.herramientas import efecto_de, herramientas_de
from tests.copiloto.conftest import CORTE


@pytest.fixture
def tools(cubo, tmp_path):
    return {t.name: t for t in herramientas_cubo(cubo, dir_workspaces=tmp_path)}


def _invocar(tools, nombre, config, **args):
    texto = tools[nombre].invoke(args, config=config)
    try:
        return json.loads(texto)
    except json.JSONDecodeError:
        return texto


def test_son_las_herramientas_de_lectura_del_copiloto(tools):
    for nombre, herramienta in tools.items():
        assert nombre in herramientas_de("copiloto")
        assert efecto_de(nombre) == "lectura"
        assert not {"user_id", "roles", "area"} & set(herramienta.args), nombre


def test_describir_corte(cubo, cubo_df):
    d = cubo.describir(CORTE)
    assert d["filas"] == len(cubo_df)
    assert d["cohortes"] == len(cubo_df.drop_duplicates(mod.LLAVE_COHORTE))
    assert d["cosechas"] == {
        "n": cubo_df["VINTAGE"].nunique(),
        "primera": cubo_df["VINTAGE"].min(),
        "ultima": cubo_df["VINTAGE"].max(),
    }
    assert d["columnas"][-1] == "MARGEN" and "NCLAMTS" in d["columnas"]
    with pytest.raises(ErrorCubo, match="tiene cargado el corte 202609"):
        cubo.describir(202608)


def test_consultar_entrega_50_filas_y_el_resto_al_workspace(tools, config, contexto, tmp_path):
    r = _invocar(tools, "cubo_consultar", config, sql="SELECT VINTAGE, MOB, NCLAMTS FROM cubo;")
    assert len(r["filas"]) == mod.LIMITE_LLM
    assert r["truncado"] is True
    ruta = tmp_path / contexto.user_id / str(contexto.session_id) / r["archivo_workspace"]
    with ruta.open(encoding="utf-8") as f:
        filas = list(csv.reader(f))
    assert filas[0] == ["VINTAGE", "MOB", "NCLAMTS"]
    assert len(filas) - 1 == r["filas_totales"] == min(len(filas) - 1, mod.LIMITE_TOTAL)


def test_filas_anchas_no_rompen_el_json(tools, config):
    texto = tools["cubo_consultar"].invoke({"sql": "SELECT * FROM cubo"}, config=config)
    assert len(texto) <= mod.MAX_SALIDA_HERRAMIENTA
    r = json.loads(texto)
    assert 0 < len(r["filas"]) < mod.LIMITE_LLM and r["truncado"] is True
    assert len(r["filas"][0]) == len(r["columnas"])


def test_consultar_cuenta_aunque_pase_de_1000(cubo, monkeypatch):
    monkeypatch.setattr(mod, "LIMITE_TOTAL", 100)
    r = cubo.consultar("SELECT * FROM cubo")
    assert len(r.filas) == 100
    assert r.filas_totales == cubo.describir(CORTE)["filas"]


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO cubo SELECT * FROM cubo",
        "DELETE FROM cubo",
        "ATTACH 'otra.db'",
        "COPY cubo TO 'fuera.csv'",
        "SELECT 1; DROP TABLE cubo",
    ],
)
def test_politica_rechaza_lo_que_no_es_select(tools, config, sql):
    r = _invocar(tools, "cubo_consultar", config, sql=sql)
    assert isinstance(r, str) and r.startswith("No ejecuté cubo_consultar")


@pytest.mark.parametrize(
    ("sql", "motivo"),
    [
        ("INSERT INTO cubo SELECT * FROM cubo", "read-only"),
        ("SELECT * FROM read_csv('cualquiera.csv')", "file system operations are disabled"),
        ("SET enable_external_access = true", "configuration"),
    ],
)
def test_duckdb_es_de_solo_lectura_y_sin_archivos(cubo, sql, motivo):
    with pytest.raises(ErrorCubo, match=motivo):
        cubo.consultar(sql)


def test_consulta_que_pasa_del_tiempo_se_cancela(cubo):
    lenta = "SELECT count(*) FROM cubo a, cubo b, cubo c, cubo d WHERE a.MOB + b.MOB > c.MOB"
    with pytest.raises(ErrorCubo, match="se canceló"):
        cubo.consultar(lenta, timeout_s=0.2)
    assert cubo.consultar("SELECT count(*) AS n FROM cubo").filas_totales == 1


def test_metricas_son_razon_de_sumas(cubo, cubo_df):
    estrategia = cubo_df["STRATEGY"].iloc[0]
    m = cubo.metricas_cohorte({"STRATEGY": estrategia}, 0, 2)
    tabla = pd.DataFrame(m["por_mob"], columns=m["columnas"]).set_index("MOB")
    sub = cubo_df.loc[cubo_df["STRATEGY"] == estrategia].groupby("MOB").sum(numeric_only=True)
    for mob in (0, 1, 2):
        s = sub.loc[mob]
        assert tabla.loc[mob, "tasa_ncl"] == pytest.approx(s["NCLAMTS"] / s["ENRAMTS"], rel=1e-5)
        assert tabla.loc[mob, "tasa_over30"] == pytest.approx(
            s["OVER30ACCTS"] / s["ENRACCTS"], rel=1e-5
        )
        assert tabla.loc[mob, "cuentas"] == s["ACCOUNTS"]
    assert (
        m["cohortes"]
        == cubo_df.loc[cubo_df["STRATEGY"] == estrategia]
        .drop_duplicates(mod.LLAVE_COHORTE)
        .shape[0]
    )


@pytest.mark.parametrize(
    ("llave", "desde", "hasta", "mensaje"),
    [
        ({"ESTRATEGIA": "x"}, 0, 1, "Dimensiones desconocidas: ESTRATEGIA"),
        ({"STRATEGY": "No existe"}, 0, 1, "SELECT DISTINCT STRATEGY FROM cubo"),
        ({}, 3, 1, "0 ≤ mob_desde ≤ mob_hasta"),
        ({}, 0, 30, "a lo más 24 MOB"),
    ],
)
def test_errores_explican_que_se_acepta(cubo, llave, desde, hasta, mensaje):
    with pytest.raises(ErrorCubo, match=mensaje):
        cubo.metricas_cohorte(llave, desde, hasta)


@pytest.mark.parametrize("vintage", [202401, 202509, 202510, 202609])
def test_madurez_la_calcula_el_codigo(cubo, vintage):
    c = cubo.curva_vintage({"VINTAGE": vintage}, "tasa_ncl")
    assert c["mob_max"] == meses_entre(vintage, CORTE)
    assert c["cosecha_madura"] is (c["mob_max"] >= c["mob_madurez"] == 12)
    assert [p[0] for p in c["serie"]] == list(range(min(c["mob_max"], 13) + 1))


def test_curva_vintage_por_la_herramienta(tools, config):
    # Invocada sola, el error sale como excepción; el loop ReAct lo devuelve al modelo como texto
    with pytest.raises(ErrorCubo, match="Indicador 'x' no existe. Usa uno de: tasa_ncl"):
        _invocar(tools, "cubo_curva_vintage", config, llave={"VINTAGE": 202401}, indicador="x")
    c = _invocar(
        tools, "cubo_curva_vintage", config, llave={"VINTAGE": 202401}, indicador="tasa_ncl"
    )
    assert c["cosecha_madura"] is True and c["columnas"] == ["MOB", "tasa_ncl", "cohortes"]
    # El llamada_id va primero: el modelo lo copia en su evidencia (RC-03)
    texto = tools["cubo_describir_corte"].invoke({"corte_id": CORTE}, config=config)
    assert PATRON_LLAMADA_ID.match(texto[1:])


def test_desde_corte_reutiliza_la_copia(cubo_df, tmp_path, monkeypatch):
    from basecards.ingesta.corte import ingerir_dataframe

    ingerir_dataframe(cubo_df, CORTE, dir_cortes=tmp_path / "cortes")
    llamadas = []
    original = mod._materializar
    monkeypatch.setattr(mod, "_materializar", lambda df, r: llamadas.append(r) or original(df, r))
    a = mod.CuboDuckDB.desde_corte(CORTE, dir_cortes=tmp_path / "cortes", dir_cache=tmp_path)
    b = mod.CuboDuckDB.desde_corte(CORTE, dir_cortes=tmp_path / "cortes", dir_cache=tmp_path)
    assert len(llamadas) == 1 and a.ruta == b.ruta
    assert a.describir(CORTE)["archivo"]["sha256"]
    with pytest.raises(duckdb.Error):
        a._con.execute("CREATE TABLE x AS SELECT 1")
