from __future__ import annotations

from pathlib import Path

from basecards.soporte.pipeline_e4 import validar_corte_e1_e4
from basecards.soporte.predicciones.mock import generar_predicciones_mock
from basecards.soporte.sintetico import generar_cubo_sintetico
from basecards.soporte.tickets import BandejaTickets


def test_e1_e4_integracion_mock_completo(tmp_path: Path):
    cubo = generar_cubo_sintetico(mobs_por_cohorte=2)
    pred = generar_predicciones_mock(cubo, forzar_fuera=True)
    db = tmp_path / "tickets.db"
    bandeja = BandejaTickets(ruta=db)
    r = validar_corte_e1_e4(
        cubo,
        fecha_corte=202609,
        predicciones=pred,
        bandeja=bandeja,
    )
    assert r.dictamen_e1 in {"apto", "no apto"}
    assert r.tickets
    tid = r.tickets[0]["ticket_id"]
    assert bandeja.obtener(tid) is not None
    assert bandeja.deshacer() is not None

