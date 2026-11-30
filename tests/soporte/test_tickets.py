from __future__ import annotations

import pytest

from basecards.soporte.enriquecer import enriquecer_hallazgo
from basecards.soporte.hallazgos import Hallazgo
from basecards.soporte.pipeline_e4 import validar_corte_e1_e4
from basecards.soporte.predicciones.mock import generar_predicciones_mock
from basecards.soporte.sintetico import generar_cubo_sintetico
from basecards.soporte.tickets import BandejaTickets, aplicar_acciones_politica


def _hallazgo_r14() -> Hallazgo:
    h = Hallazgo(
        regla_id="R-14",
        severidad="critica",
        descripcion="NCL inconsistente",
        filas_afectadas=20,
        total_filas=100,
        pct_filas=20.0,
        monto_involucrado=25_000,
        detalle={"hallazgo_id": "R-14-202609-test", "corte": 202609},
    )
    return enriquecer_hallazgo(h, fecha_corte=202609)


def test_ticket_crear_y_listar():
    bandeja = BandejaTickets(memoria=True)
    h = _hallazgo_r14()
    t = bandeja.ticket_crear(h, corte=202609)
    assert t.ticket_id.startswith("TCK-")
    assert t.regla_id == "R-14"
    assert len(bandeja.listar(corte=202609)) == 1


def test_comentar_actualizar_feedback_y_undo():
    bandeja = BandejaTickets(memoria=True)
    t = bandeja.ticket_crear(_hallazgo_r14(), corte=202609)
    bandeja.ticket_comentar(t.ticket_id, "comentario prueba")
    bandeja.ticket_actualizar_campos(t.ticket_id, etiquetas=["R-14", "manual"])
    bandeja.registrar_feedback(t.ticket_id, "util")
    actual = bandeja.obtener(t.ticket_id)
    assert actual is not None
    assert actual.feedback == "util"
    assert len(actual.comentarios) == 1

    bandeja.deshacer()  # feedback
    assert bandeja.obtener(t.ticket_id).feedback is None
    bandeja.deshacer()  # actualizar
    bandeja.deshacer()  # comentar
    assert bandeja.obtener(t.ticket_id).comentarios == []
    bandeja.deshacer()  # crear
    assert bandeja.listar() == []


def test_dictamen_no_apto_requiere_critico():
    bandeja = BandejaTickets(memoria=True)
    with pytest.raises(PermissionError):
        bandeja.corte_dictaminar(202609, "no_apto")
    bandeja.ticket_crear(_hallazgo_r14(), corte=202609)
    d = bandeja.corte_dictaminar(202609, "no_apto", motivo="crítico")
    assert d.dictamen == "no_apto"


def test_aplicar_acciones_politica():
    bandeja = BandejaTickets(memoria=True)
    h = _hallazgo_r14()
    res = aplicar_acciones_politica(bandeja, h, corte=202609)
    assert res["ticket_id"]
    assert "ticket_crear" in res["acciones"]


def test_pipeline_e1_e4_con_k01():
    cubo = generar_cubo_sintetico(mobs_por_cohorte=2)
    pred = generar_predicciones_mock(cubo, forzar_fuera=True)
    bandeja = BandejaTickets(memoria=True)
    res = validar_corte_e1_e4(cubo, fecha_corte=202609, predicciones=pred, bandeja=bandeja)
    assert res.tickets
    assert any(t["regla_id"] == "K-01" for t in res.tickets)
    # hallazgos enriquecidos traen contexto
    k01 = [h for h in res.hallazgos if h.regla_id == "K-01"]
    assert k01
    assert "contexto_precargado" in k01[0].detalle
