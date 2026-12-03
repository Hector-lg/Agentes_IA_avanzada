"""Monitoreo del modelo de IA: cálculos de `basecards.portal.monitoreo` y la página en el portal."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from basecards.plataforma import metricas_llm
from basecards.portal import monitoreo, sesion
from tests.portal.test_portal import claims, portal  # noqa: F401  (fixture del portal)

AHORA = datetime(2026, 12, 3, 18, 0, tzinfo=UTC)


def _fila(minutos: int, **extra) -> dict:
    fila = {
        "fecha": (AHORA - timedelta(minutes=minutos)).isoformat(),
        "modelo": "qwen3.8:latest",
        "prioridad": "copiloto",
        "agente": "copiloto",
        "tokens_entrada": 1000,
        "tokens_salida": 100,
        "duracion_s": 2.0,
        "error": None,
    }
    fila.update(extra)
    return fila


FILAS = [
    _fila(10),
    _fila(20, duracion_s=4.0),
    _fila(30, agente=None, prioridad="presentacion", tokens_entrada=2000, duracion_s=6.0),
    _fila(
        90,
        agente="soporte",
        prioridad="ticket",
        modelo="qwen3.5:9b",
        tokens_entrada=None,
        tokens_salida=None,
        duracion_s=10.0,
        error="ReadTimeout",
    ),
]


def test_indicadores_del_periodo():
    ind = monitoreo.indicadores(monitoreo.tabla(FILAS))
    assert ind["llamadas"] == 4
    assert (ind["tokens_entrada"], ind["tokens_salida"], ind["tokens_total"]) == (4000, 300, 4300)
    assert ind["p50_s"] == pytest.approx(5.0)
    assert ind["p95_s"] == pytest.approx(9.4)
    assert ind["errores"] == 1
    assert ind["tasa_error"] == pytest.approx(0.25)


def test_sin_llamadas_no_inventa_numeros():
    ind = monitoreo.indicadores(monitoreo.tabla([]))
    assert ind["llamadas"] == 0
    assert ind["p50_s"] is None and ind["tasa_error"] is None
    assert monitoreo.segundos(ind["p95_s"]) == "Sin datos"
    assert monitoreo.por_tiempo(monitoreo.tabla([]), por_hora=True).empty
    assert monitoreo.desglose(monitoreo.tabla([]), "agente").empty


def test_nombre_del_agente_o_de_su_prioridad():
    assert [monitoreo.nombre_agente(f) for f in FILAS] == [
        "Copiloto",
        "Copiloto",
        "Presentaciones y documentos",
        "Soporte (tickets)",
    ]
    assert monitoreo.nombre_agente({"prioridad": "segundo_plano"}) == "Tareas en segundo plano"


def test_fechas_en_hora_del_centro_de_mexico():
    df = monitoreo.tabla([_fila(0)])
    assert df["fecha"].iloc[0].strftime("%Y-%m-%d %H:%M") == "2026-12-03 12:00"


def test_desglose_por_agente_y_por_modelo():
    df = monitoreo.tabla(FILAS)
    agentes = monitoreo.desglose(df, "agente")
    assert agentes["Agente"].iloc[0] == "Copiloto"  # de más a menos peticiones
    assert set(agentes["Agente"]) == {
        "Copiloto",
        "Presentaciones y documentos",
        "Soporte (tickets)",
    }
    copiloto = agentes.set_index("Agente").loc["Copiloto"]
    assert copiloto["Llamadas"] == 2
    assert copiloto["Tiempo típico (s)"] == pytest.approx(3.0)
    assert agentes["Participación en tokens"].sum() == pytest.approx(1.0)
    modelos = monitoreo.desglose(df, "modelo").set_index("Modelo")
    assert modelos.loc["qwen3.5:9b", "Errores"] == 1
    assert modelos.loc["qwen3.8:latest", "Llamadas"] == 3


def test_series_por_hora_y_por_dia():
    df = monitoreo.tabla(FILAS)
    horas = monitoreo.por_tiempo(df, por_hora=True)
    assert list(horas["Llamadas"]) == [1, 3]  # 16:30 UTC y 17:xx UTC
    dias = monitoreo.por_tiempo(df, por_hora=False)
    assert list(dias["Llamadas"]) == [4]
    barras = monitoreo.llamadas_por_agente(df, por_hora=False)
    assert barras["Llamadas"].sum() == 4


def test_cargar_filtra_por_periodo(tmp_path, monkeypatch):
    ruta = tmp_path / "llamadas.jsonl"
    monkeypatch.setenv("METRICAS_LLM", str(ruta))
    for dias in (0, 3, 20, 60):
        metricas_llm.registrar(
            fecha=AHORA - timedelta(days=dias, minutes=1),
            modelo="m",
            prioridad="copiloto",
            agente="copiloto",
            tokens_entrada=1,
            tokens_salida=1,
            duracion_s=1.0,
            error=None,
        )
    cuentas = {p: len(monitoreo.cargar(p, AHORA)) for p in monitoreo.PERIODOS}
    assert cuentas == {
        "Últimas 24 horas": 1,
        "Últimos 7 días": 2,
        "Últimos 30 días": 3,
        "Todo": 4,
    }


def test_ejemplo_tiene_la_forma_del_jsonl():
    filas = monitoreo.ejemplo(AHORA)
    assert filas and filas == monitoreo.ejemplo(AHORA)  # misma semilla, mismos datos
    assert set(filas[0]) == {
        "fecha",
        "modelo",
        "prioridad",
        "agente",
        "tokens_entrada",
        "tokens_salida",
        "duracion_s",
        "error",
    }
    assert all(f["fecha"] <= AHORA.isoformat() for f in filas)


def test_solo_lider_y_admin_ven_la_pagina():
    ven = {
        rol
        for rol in ("analista", "dueno_datos", "lider_riesgo", "admin", "auditor")
        if sesion.Usuario("u", "u", (rol,), "riesgo").puede("monitoreo")
    }
    assert ven == {"lider_riesgo", "admin"}
    assert sesion.USUARIO_LOCAL.puede("monitoreo")  # el modo local de la demo la ve


# --- La página dentro del portal ---------------------------------------------------------------


def _guardar_recientes():
    for fila in FILAS:
        datos = {k: v for k, v in fila.items() if k != "fecha"}
        metricas_llm.registrar(
            fecha=datetime.now(UTC) - (AHORA - datetime.fromisoformat(fila["fecha"])), **datos
        )


def test_lider_ve_el_monitoreo_con_las_llamadas_guardadas(portal):  # noqa: F811
    _guardar_recientes()
    portal.user = claims("lider_riesgo")
    at = portal.run().switch_page("paginas/monitoreo.py").run()
    assert not at.exception
    assert at.title[0].value == "Monitoreo del modelo de IA"
    html = " ".join(h.proto.body for h in at.get("html"))
    assert '<p class="bc-ceja">Peticiones</p><div class="bc-valor">4</div>' in html
    assert '<div class="bc-valor">4,300</div>' in html
    assert '<div class="bc-valor">25.0%</div>' in html
    assert "Datos de ejemplo" not in html
    agentes = at.dataframe[0].value
    assert set(agentes["Agente"]) == {
        "Copiloto",
        "Presentaciones y documentos",
        "Soporte (tickets)",
    }


def test_sin_llamadas_lo_dice(portal):  # noqa: F811
    portal.user = claims("admin")
    at = portal.run().switch_page("paginas/monitoreo.py").run()
    assert not at.exception
    assert "Todavía no hay peticiones al modelo" in at.info[0].value


def test_analista_no_tiene_la_pagina(portal):  # noqa: F811
    portal.user = claims("analista")
    at = portal.run()
    with pytest.raises(ValueError, match="Could not find a navigation page"):
        at.switch_page("paginas/monitoreo.py")


def test_modo_local_muestra_datos_de_ejemplo(portal, monkeypatch):  # noqa: F811
    monkeypatch.setenv("PORTAL_SIN_LOGIN", "1")
    at = portal.run().switch_page("paginas/monitoreo.py").run()
    assert not at.exception
    html = " ".join(h.proto.body for h in at.get("html"))
    assert "Datos de ejemplo · modo local" in html
    assert len(at.dataframe) >= 2
