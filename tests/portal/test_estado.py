"""Estado del corte y de los servicios que muestra el inicio del portal."""

from __future__ import annotations

import httpx
import pandas as pd

from basecards.portal import estado
from basecards.soporte.pipeline_e3 import comparar_curva_esperada
from tests.portal.conftest import CORTE, publicar_e1, publicar_e2


def test_corte_sin_publicar_dice_que_correr(dirs):
    e1, e2, e3 = estado.estado_corte(CORTE, **dirs)
    assert [e.estado for e in (e1, e2, e3)] == [estado.FALTA] * 3
    assert "basecards.ingesta" in e1.siguiente and "--validar" in e1.siguiente
    assert e2.siguiente == e3.siguiente == f"python -m basecards.modelo.puntuar --corte {CORTE}"
    assert estado.cortes_disponibles(dirs["dir_cortes"]) == []


def test_e1_dictamen_y_hallazgos(dirs):
    publicar_e1(dirs)
    e1 = estado.etapa_e1(CORTE, dir_cortes=dirs["dir_cortes"])
    assert e1.estado == estado.OK
    assert e1.resumen == "Dictamen: apto."
    assert e1.cifras["Filas"] == "1,234"
    assert e1.cifras["Hallazgos"] == "1 alta · 2 media · 1 info"
    assert estado.cortes_disponibles(dirs["dir_cortes"]) == [CORTE]


def test_e1_no_apto_o_sin_validar_piden_revision(dirs):
    publicar_e1(dirs, dictamen="no_apto")
    assert estado.etapa_e1(CORTE, dir_cortes=dirs["dir_cortes"]).estado == estado.ALERTA
    publicar_e1(dirs, dictamen=None, corte=202610)
    sin_validar = estado.etapa_e1(202610, dir_cortes=dirs["dir_cortes"])
    assert sin_validar.estado == estado.ALERTA and "--validar" in sin_validar.siguiente
    assert estado.cortes_disponibles(dirs["dir_cortes"]) == [202610, CORTE]


def test_e2_modelo_y_cobertura(dirs):
    publicar_e2(dirs)
    e2 = estado.etapa_e2(
        CORTE, dir_predicciones=dirs["dir_predicciones"], dir_modelos=dirs["dir_modelos"]
    )
    assert e2.estado == estado.OK
    assert e2.cifras["Modelo"] == "MPDC v1 (champion)"
    assert e2.cifras["Fuera de banda NCL"] == "5.4%"
    assert e2.cifras["Fuera de banda Over30"] == "7.0%"
    assert list(e2.cifras)[:2] == ["Predicciones", "Modelo"]


def test_e2_puntuado_con_un_modelo_que_ya_no_es_champion(dirs):
    publicar_e2(dirs, version=1, champion=2)
    e2 = estado.etapa_e2(
        CORTE, dir_predicciones=dirs["dir_predicciones"], dir_modelos=dirs["dir_modelos"]
    )
    assert e2.estado == estado.ALERTA
    assert "champion ahora es v2" in e2.resumen
    assert e2.cifras["Modelo"] == "MPDC v1"


def test_e3_es_k01_del_agente_de_soporte(dirs):
    publicar_e2(dirs)
    ruta = dirs["dir_predicciones"] / str(CORTE) / "predicciones.parquet"
    esperados = comparar_curva_esperada(predicciones=pd.read_parquet(ruta), corte=CORTE)
    assert esperados, "el mock siembra desviaciones; K-01 debe encontrarlas"
    e3 = estado.etapa_e3(CORTE, dir_predicciones=dirs["dir_predicciones"])
    assert e3.cifras["Hallazgos K-01"] == str(len(esperados))
    assert e3.cifras["Por severidad"] == estado.por_severidad([h.severidad for h in esperados])
    graves = any(h.severidad in ("critica", "alta") for h in esperados)
    assert e3.estado == (estado.ALERTA if graves else estado.OK)


def test_e3_con_predicciones_en_formato_anterior(dirs):
    salida = dirs["dir_predicciones"] / str(CORTE)
    salida.mkdir(parents=True)
    pd.DataFrame({"VINTAGE": [202601], "q50_tasa_ncl": [0.01]}).to_parquet(
        salida / "predicciones.parquet"
    )
    e3 = estado.etapa_e3(CORTE, dir_predicciones=dirs["dir_predicciones"])
    assert e3.estado == estado.ALERTA and "formato anterior" in e3.resumen


def _cliente(rutas: dict[str, tuple[int, dict]]) -> httpx.Client:
    def responder(peticion: httpx.Request) -> httpx.Response:
        if peticion.url.path not in rutas:
            raise httpx.ConnectError("sin conexión", request=peticion)
        codigo, cuerpo = rutas[peticion.url.path]
        return httpx.Response(codigo, json=cuerpo)

    return httpx.Client(transport=httpx.MockTransport(responder))


def test_servicios_con_la_api_arriba():
    salud = {"status": "degradado", "postgres": "ok", "redis": "ok", "ollama": "error"}
    mpdc = {"estado": "ok", "modelo": {"version": 1}, "corte": CORTE}
    cliente = _cliente({"/health": (503, salud), "/salud": (200, mpdc)})
    res = estado.salud_servicios("http://api:8000/", cliente=cliente)
    assert res["api"] == "http://api:8000"
    assert estado.resumen_servicios(res) == [
        ("Postgres", "ok", "ok"),
        ("Redis", "ok", "ok"),
        ("Ollama", "error", "error"),
        ("MPDC", f"v1 · corte {CORTE}", "ok"),
    ]


def test_servicios_sin_modelo_o_sin_conexion(monkeypatch):
    sin_modelo = _cliente({"/health": (200, {"status": "ok"}), "/salud": (503, {"estado": "x"})})
    res = estado.salud_servicios("http://api:8000", cliente=sin_modelo)
    assert estado.resumen_servicios(res) == [("MPDC", "x", "error")]

    solo_mpdc = _cliente({"/salud": (200, {"estado": "ok", "modelo": {"version": 2}, "corte": 1})})
    res = estado.salud_servicios("http://api:8000", cliente=solo_mpdc)
    assert estado.resumen_servicios(res) == [
        ("Plataforma", "sin respuesta", "error"),
        ("MPDC", "v2 · corte 1", "ok"),
    ]

    monkeypatch.setenv("PORTAL_API_URL", "http://otra:9000")
    res = estado.salud_servicios(cliente=_cliente({}))
    assert res == {"api": "http://otra:9000", "plataforma": None, "mpdc": None}
    assert estado.resumen_servicios(res) == []
