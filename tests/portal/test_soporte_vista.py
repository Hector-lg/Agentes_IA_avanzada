"""Sincronización de hallazgos K-01 → tickets para el portal."""

from __future__ import annotations

from streamlit.testing.v1 import AppTest

from basecards.modelo.config import ROOT
from basecards.portal import soporte_vista
from basecards.soporte.tickets import BandejaTickets
from tests.portal.conftest import CORTE, publicar_e2

PAGINA = str(ROOT / "dashboard" / "paginas" / "tickets.py")


def test_hallazgos_y_sincronizar_tickets(entorno, tmp_path):
    publicar_e2(entorno)
    hallazgos = soporte_vista.hallazgos_k01_detalle(CORTE)
    assert hallazgos
    tabla = soporte_vista.filas_hallazgos(hallazgos)
    assert "hallazgo_id" in tabla.columns
    assert len(tabla) == len(hallazgos)

    db = tmp_path / "bandeja.sqlite3"
    caja = BandejaTickets(ruta=db)
    res = soporte_vista.sincronizar_tickets(CORTE, bandeja_obj=caja)
    assert res["hallazgos"] == len(hallazgos)
    assert len(res["tickets_creados"]) == len(hallazgos)
    assert res["tickets_totales"] == len(hallazgos)

    # Idempotente: no duplica
    otra = soporte_vista.sincronizar_tickets(CORTE, bandeja_obj=caja)
    assert otra["tickets_creados"] == []
    assert otra["tickets_omitidos"] == len(hallazgos)
    assert otra["tickets_totales"] == len(hallazgos)


def test_pagina_soporte_muestra_hallazgos(entorno, monkeypatch, tmp_path):
    publicar_e2(entorno)
    monkeypatch.setenv("BANDEJA_TICKETS", str(tmp_path / "bandeja.sqlite3"))
    at = AppTest.from_file(PAGINA, default_timeout=60).run()
    assert not at.exception
    assert at.title[0].value == "Tickets"
    html = " ".join(h.proto.body for h in at.get("html"))
    assert "Hallazgos K-01" in html
    assert any(b.label == "Generar / actualizar tickets" for b in at.button)
